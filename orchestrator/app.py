"""Оркестратор (FastAPI): запускает процесс из одного или нескольких файлов, создаёт сквозной
process_id, вызывает сервисы по порядку из processes.yaml, записывает шаги и показывает дашборд.

Запуск:  uvicorn orchestrator.app:app --port 8000
Дашборд: http://localhost:8000      Swagger: http://localhost:8000/docs
"""
import re
import shutil
import uuid
from pathlib import Path
from typing import Literal

import httpx
import psycopg
from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse

import dashboard as dash
from bb_load.config import db_conninfo, load_env
from .db import create_process
from .pipeline import run_pipeline
from .routing import load_config, match_files, patterns_of, problem_text, service_url

load_env()
INCOMING = Path("incoming")

app = FastAPI(
    title="Оркестратор бизнес-процессов",
    description="Запускает обработку файлов, передаёт сервисам сквозной идентификатор "
                "(X-Correlation-ID) и записывает статус и время каждого шага. "
                "Какому сервису и таблице принадлежит файл, определяется по имени файла (processes.yaml).",
    version="0.2.0",
)


def _safe_name(upload: UploadFile) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", Path(upload.filename or "file.csv").name)


def _services_status(config) -> dict:
    status = {}
    for name, svc in config["services"].items():
        try:
            status[name] = httpx.get(service_url(svc) + "/health", timeout=2).status_code == 200
        except Exception:
            status[name] = False
    return status


def _launch_form(config, status) -> str:
    badges = " ".join(
        f'<span class="badge {"ok" if ok else "err"}">{dash.esc(n)} {"доступен" if ok else "недоступен"}</span>'
        for n, ok in status.items())
    patterns = "".join(
        f"<tr><td class='mono'>{dash.esc(', '.join(patterns_of(pat)))}</td><td>{dash.esc(sname)}</td><td>{dash.esc(t)}</td></tr>"
        for sname, svc in config["services"].items() for t, pat in svc["tables"].items())
    return ('<div class="card"><h2>Запуск процесса &nbsp;' + badges + "</h2>"
            '<form method="post" action="/launch" enctype="multipart/form-data" '
            'style="display:flex;gap:12px;flex-wrap:wrap;align-items:center">'
            '<input type="file" name="files" id="file" accept=".csv" multiple required>'
            '<button type="submit" class="go">Запустить</button>'
            '<span class="muted">Можно выбрать несколько файлов: таблица определяется по имени файла.</span></form>'
            "<details style='margin-top:10px'><summary class='muted'>Какие имена файлов распознаются</summary>"
            "<table><tr><th>Шаблон имени</th><th>Сервис</th><th>Таблица</th></tr>" + patterns +
            "</table></details></div>")


def _start(files, background: BackgroundTasks, trigger_source: str = "MANUAL") -> str:
    """Определяет таблицы по именам файлов, создаёт процесс, сохраняет файлы, запускает обработку."""
    config = load_config()
    uploads = {}
    for f in files:
        name = _safe_name(f)
        if name in uploads:
            raise ValueError(f"Файл {name} выбран дважды")
        uploads[name] = f
    jobs, unmatched, ambiguous = match_files(config, list(uploads))
    if unmatched or ambiguous or not jobs:
        raise ValueError("\n".join(problem_text(config, unmatched, ambiguous)) or "Файлы не выбраны")
    with psycopg.connect(db_conninfo()) as conn:
        pid = create_process(conn, jobs, trigger_source=trigger_source)
    INCOMING.mkdir(exist_ok=True)
    saved = {}
    for job in jobs:
        name = job["file_name"]
        if name not in saved:
            dest = (INCOMING / f"{pid}__{name}").resolve()
            with open(dest, "wb") as out:
                shutil.copyfileobj(uploads[name].file, out)
            saved[name] = str(dest)
        job["file_path"] = saved[name]
    background.add_task(_run, pid, jobs, config)
    return pid


def _run(pid, jobs, config):
    with psycopg.connect(db_conninfo()) as conn:
        run_pipeline(conn, pid, jobs, config)


def _uuid_or_404(value: str) -> str:
    try:
        return str(uuid.UUID(value))
    except ValueError:
        raise HTTPException(404, "Неверный идентификатор")


def _error_page(message: str) -> HTMLResponse:
    lines = "<br>".join(dash.esc(m) for m in message.split("\n"))
    body = ('<p><a class="row" href="/">← назад</a></p>'
            f'<div class="card"><h2>Запуск не создан</h2><p>{lines}</p></div>')
    return HTMLResponse(dash.page("Ошибка запуска", body, False), status_code=400)


# -------------------------------------------------------------- веб-интерфейс
@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def index():
    config = load_config()
    status = _services_status(config)
    with psycopg.connect(db_conninfo()) as conn:
        runs, state = dash.fetch_runs(conn), dash.fetch_state(conn)
    return dash.render_index(runs, state, dash.demo_mode(),
                             extra_html=_launch_form(config, status), refresh="smart")


@app.post("/launch", include_in_schema=False)
def launch(background: BackgroundTasks, files: list[UploadFile] = File(...)):
    try:
        pid = _start(files, background)
    except ValueError as e:
        return _error_page(str(e))
    return RedirectResponse(f"/run/{pid}", status_code=303)


@app.get("/run/{process_id}", response_class=HTMLResponse, include_in_schema=False)
def run_page(process_id: str):
    pid = _uuid_or_404(process_id)
    with psycopg.connect(db_conninfo()) as conn:
        data = dash.fetch_run(conn, pid)
    if not data:
        raise HTTPException(404, "Запуск не найден")
    return dash.render_run(data)


@app.post("/reset", include_in_schema=False)
def reset():
    if not dash.demo_mode():
        raise HTTPException(403, "Сброс доступен только при DEMO_MODE=true в .env")
    with psycopg.connect(db_conninfo()) as conn:
        dash.reset_all(conn)
    for f in INCOMING.glob("*"):
        try:
            f.unlink()
        except OSError:
            pass
    return RedirectResponse("/", status_code=303)


# ------------------------------------------------------------------------ API
@app.get("/health", summary="Проверка, что оркестратор и сервисы работают")
def health():
    config = load_config()
    return {"status": "ok", "service": "orchestrator", "services": _services_status(config)}


@app.get("/api/config", summary="Какие сервисы, шаги и шаблоны имён файлов настроены")
def api_config():
    config = load_config()
    return {"process": config.get("process"), "on_job_error": config.get("on_job_error", "continue"),
            "services": {n: {"url": service_url(s), "steps": s["steps"], "tables": s["tables"]}
                         for n, s in config["services"].items()}}


@app.post("/api/processes", status_code=202,
          summary="Запустить процесс: один или несколько CSV-файлов, таблица определяется по имени файла")
def api_start(
    background: BackgroundTasks,
    files: list[UploadFile] = File(...),
    trigger_source: Literal["MANUAL", "SCHEDULE"] = Form("MANUAL"),
):
    try:
        pid = _start(files, background, trigger_source)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"process_id": pid, "status_url": f"/api/processes/{pid}", "page": f"/run/{pid}"}


@app.get("/api/processes", summary="Список запусков")
def api_list():
    with psycopg.connect(db_conninfo()) as conn:
        runs = dash.fetch_runs(conn)
    return [{"process_id": str(r[0]), "status": r[1], "created_at": r[2].isoformat(),
             "tables": r[3], "duration_ms": r[4], "issues": r[5]} for r in runs]


@app.get("/api/processes/{process_id}", summary="Цепочка шагов запуска по сквозному ID")
def api_process(process_id: str):
    pid = _uuid_or_404(process_id)
    with psycopg.connect(db_conninfo()) as conn:
        data = dash.fetch_run(conn, pid)
    if not data:
        raise HTTPException(404, "Запуск не найден")
    proc, steps, issues, _ = data
    return {
        "process_id": str(proc[0]), "status": proc[1], "created_at": proc[2].isoformat(),
        "jobs": (proc[5] or {}).get("jobs", []),
        "steps": [{"order": s[0], "service": s[1], "table": s[9], "step": s[2], "status": s[3],
                   "duration_ms": s[4], "rows_read": s[5], "rows_loaded": s[6],
                   "rows_rejected": s[7], "message": s[8]} for s in steps],
        "issues": [{"severity": i[0], "service": i[7], "table": i[6], "step": i[1], "column": i[2], "issue_type": i[3],
                    "rows_bad": i[4], "rows_total": i[5]} for i in issues],
    }
