"""Простой дашборд: показывает запуски, шаги, проблемы и состояние БД.

Запуск:  python dashboard.py     затем открыть  http://localhost:8080
Журнал обновляется автоматически: запусти run_file.py в другом
терминале и смотри, как появляется новый запуск.

Кнопка «Сбросить данные» видна только если в .env есть DEMO_MODE=true.
"""
import os
import uuid
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from jinja2 import Environment, FileSystemLoader, select_autoescape

import psycopg
from psycopg import sql

from bb_load.config import db_conninfo, load_env
from bb_load.reader import ISSUE_LINE_LIMIT

PORT = 8080
RUN_LIMIT = 50
STATUS_CLASS = {"OK": "ok", "WARNING": "warn", "ERROR": "err",
                "IN_PROGRESS": "run", "NEW": "idle", "PENDING": "idle"}

RESET_SQL = """
DO $$
DECLARE r record;
BEGIN
    FOR r IN SELECT schemaname, tablename FROM pg_tables
             WHERE schemaname NOT IN ('pg_catalog', 'information_schema')
               AND (tablename LIKE 'raw\\_%' OR tablename LIKE 'stg\\_%')
    LOOP
        EXECUTE format('TRUNCATE TABLE %I.%I', r.schemaname, r.tablename);
    END LOOP;
    TRUNCATE TABLE process_run RESTART IDENTITY CASCADE;
END;
$$;
"""


# ---------------------------------------------------------------- данные
def fetch_runs(conn):
    return conn.execute(
        "SELECT p.process_id, p.status, p.created_at, "
        "       COALESCE((SELECT string_agg(DISTINCT s.table_name, ', ' ORDER BY s.table_name) "
        "                 FROM step_run s WHERE s.process_id = p.process_id AND s.table_name IS NOT NULL), "
        "                p.params->>'table'), "
        "       round(extract(epoch FROM (p.finished_at - p.started_at)) * 1000)::int, "
        "       (SELECT count(*) FROM validation_issue i WHERE i.process_id = p.process_id), "
        "       (SELECT count(DISTINCT (s.service, s.table_name)) "
        "        FROM step_run s WHERE s.process_id = p.process_id) "
        "FROM process_run p ORDER BY p.created_at DESC, p.process_id DESC LIMIT %s", (RUN_LIMIT,)).fetchall()


def count_runs(conn):
    return conn.execute("SELECT count(*) FROM process_run").fetchone()[0]


def render_journal(conn, *, export_available=False):
    return templates.get_template("journal.html").render(
        runs=fetch_runs(conn), run_total=count_runs(conn), services={}, export_available=export_available)


def fetch_state(conn):
    """Число строк в каждой таблице; таблицы сервисов подписаны схемой (bb_load.raw_..., bi_load.raw_...)."""
    pairs = conn.execute(
        "SELECT schemaname, tablename FROM pg_tables "
        "WHERE schemaname NOT IN ('pg_catalog', 'information_schema') "
        "ORDER BY (schemaname <> 'public'), schemaname, tablename").fetchall()
    out = []
    for schema, name in pairs:
        cnt = conn.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(schema, name))).fetchone()[0]
        out.append((name if schema == "public" else f"{schema}.{name}", cnt))
    return out


def fetch_run(conn, pid):
    """Возвращает (запуск, шаги, проблемы) или None."""
    proc = conn.execute(
        "SELECT process_id, status, created_at, started_at, finished_at, params "
        "FROM process_run WHERE process_id = %s", (pid,)).fetchone()
    if not proc:
        return None
    steps = conn.execute(
        "SELECT step_order, service, step_name, status, duration_ms, rows_read, rows_loaded, "
        "rows_rejected, message, table_name FROM v_step_timeline WHERE process_id = %s "
        "ORDER BY step_order", (pid,)).fetchall()
    issues = conn.execute(
        "SELECT i.severity, s.step_name, i.column_name, i.issue_type, i.rows_bad, i.rows_total, "
        "i.table_name, s.service, i.source_lines "
        "FROM validation_issue i LEFT JOIN step_run s ON s.step_id = i.step_id "
        "WHERE i.process_id = %s ORDER BY i.table_name, s.service, i.severity, i.column_name", (pid,)).fetchall()
    return proc, steps, issues


def reset_all(conn):
    conn.execute(RESET_SQL)
    conn.commit()


# ------------------------------------------------------------- представление
FRONTEND = Path(__file__).resolve().parent / "frontend"
ASSETS = {"dashboard.css": "text/css", "dashboard.js": "text/javascript"}
templates = Environment(loader=FileSystemLoader(FRONTEND / "templates"), autoescape=select_autoescape())


def service_label(service):
    return {
        "bb_load": "Брокерский бизнес",
        "bi_load": "Раскладка по торговой книге",
    }.get(service, service)


def fmt_dt(value):
    return value.strftime("%d.%m.%Y %H:%M:%S") if value else "—"


def fmt_ms(ms):
    if ms is None:
        return "—"
    return f"{ms} мс" if ms < 1000 else f"{ms / 1000:.2f} с"


def fmt_issue_rows(kind, bad, total):
    if bad is None:
        return "—"
    if total is None:
        return str(bad)
    count = f"{bad} из {total}"
    if kind in ("EMPTY", "EMPTY_CONDITIONAL") and total > 0:
        percent = f"{bad / total:.1%}".replace(".", ",")
        return f"{count} ({percent})"
    return count


def short_tables(names):
    if not names:
        return "—"
    parts = names.split(", ")
    return names if len(parts) <= 2 else f"{len(parts)} таблиц"


templates.globals.update(status_class=STATUS_CLASS, service_label=service_label,
                         fmt_dt=fmt_dt, fmt_ms=fmt_ms, fmt_issue_rows=fmt_issue_rows, short_tables=short_tables,
                         issue_line_limit=ISSUE_LINE_LIMIT,
                         style_version=sha256((FRONTEND / "static" / "dashboard.css").read_bytes()).hexdigest()[:12],
                         script_version=sha256((FRONTEND / "static" / "dashboard.js").read_bytes()).hexdigest()[:12])


def render_message(title, message):
    return templates.get_template("message.html").render(title=title, message=message)


def render_index(runs, state, demo_mode, *, run_total, services=None, patterns=None):
    return templates.get_template("index.html").render(
        title="Журнал запусков", runs=runs, state=state, demo_mode=demo_mode,
        run_total=run_total, services=services, patterns=patterns or {},
        export_available=services is not None)


def run_report_ready(data):
    proc, steps, _ = data
    status, params = proc[1], proc[5] or {}
    if status not in ("OK", "WARNING", "ERROR"):
        return False
    if "processing_complete" in params:
        return params["processing_complete"] is True
    return bool(steps) and all(step[3] in ("OK", "WARNING", "ERROR") for step in steps)


def render_run(data, *, export_available=False):
    proc, steps, issues = data
    pid, status, created, _, _, params = proc
    params = params or {}
    jobs = params.get("jobs") or ([params] if params.get("table") else [])
    files = list(dict.fromkeys(job["file"] for job in jobs if job.get("file")))
    issue_files = {(job.get("service"), job.get("table")): job.get("file") for job in jobs}
    groups = {}
    for step in steps:
        groups.setdefault((step[1], step[9]), []).append(step)
    active = (params.get("processing_complete") is False or status in ("NEW", "IN_PROGRESS")
              or any(step[3] == "IN_PROGRESS" for step in steps))
    return templates.get_template("run.html").render(
        title="Запуск " + str(pid)[:8], pid=pid, status=status, created=created,
        files=files, job_count=len(jobs), groups=groups, issues=issues, issue_files=issue_files,
        active=active, export_available=export_available,
        report_ready=run_report_ready(data))


# ------------------------------------------------------------------ сервер
def demo_mode():
    return os.environ.get("DEMO_MODE", "").strip().lower() == "true"


class Handler(BaseHTTPRequestHandler):
    def respond(self, code, text, location=None, content_type="text/html"):
        data = text.encode("utf-8")
        self.send_response(code)
        if location:
            self.send_header("Location", location)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urlparse(self.path).path
        if path.startswith("/static/"):
            name = path.removeprefix("/static/")
            if name in ASSETS:
                content = (FRONTEND / "static" / name).read_text(encoding="utf-8")
                return self.respond(200, content, content_type=ASSETS[name])
        try:
            with psycopg.connect(db_conninfo()) as conn:
                if path == "/journal":
                    return self.respond(200, render_journal(conn))
                if path in ("", "/"):
                    return self.respond(200, render_index(fetch_runs(conn), fetch_state(conn), demo_mode(),
                                                          run_total=count_runs(conn)))
                if path.startswith("/run/"):
                    try:
                        pid = uuid.UUID(path[5:])
                    except ValueError:
                        return self.respond(404, render_message("Не найдено", "Неверный идентификатор."))
                    data = fetch_run(conn, str(pid))
                    if not data:
                        return self.respond(404, render_message("Не найдено", "Запуск не найден."))
                    return self.respond(200, render_run(data))
            self.respond(404, render_message("Не найдено", "Страница не найдена."))
        except Exception as e:  # показываем причину на странице, а не пустой экран
            self.respond(500, render_message("Ошибка", str(e)))

    def do_POST(self):
        if urlparse(self.path).path != "/reset":
            return self.respond(404, render_message("Не найдено", "Не найдено."))
        if not demo_mode():
            return self.respond(403, render_message("Запрещено", "Сброс доступен только при DEMO_MODE=true в .env."))
        try:
            with psycopg.connect(db_conninfo()) as conn:
                reset_all(conn)
            self.respond(303, "", location="/")
        except Exception as e:
            self.respond(500, render_message("Ошибка", str(e)))

    def log_message(self, *args):  # без шума в терминале
        pass


def main():
    load_env()
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"Дашборд: http://localhost:{PORT}   (остановить: Ctrl+C)")
    print("Кнопка сброса данных:", "включена" if demo_mode() else "выключена (нужен DEMO_MODE=true в .env)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nОстановлено.")


if __name__ == "__main__":
    main()
