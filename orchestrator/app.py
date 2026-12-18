"""Оркестратор (FastAPI): запускает процесс из одного или нескольких файлов, создаёт сквозной
process_id, вызывает сервисы по порядку из processes.yaml, записывает шаги и показывает дашборд.

Запуск:  uvicorn orchestrator.app:app --port 8000
Дашборд: http://localhost:8000      Swagger: http://localhost:8000/docs
"""
import re
import shutil
import uuid
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from typing import Annotated

import httpx
import psycopg
from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

import dashboard as dash
from bb_load.config import db_conninfo, load_env
from .db import create_process, mark_process_complete
from .excel_reports import XLSX_MIME, export_journal, export_run
from .key_conflicts import summarize_key_conflicts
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

app.mount("/static", StaticFiles(directory=dash.FRONTEND / "static"), name="static")


def _safe_name(upload: UploadFile) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", Path(upload.filename or "file.csv").name)


def _services_status(services) -> dict:
    def probe(item):
        name, service = item
        try:
            available = httpx.get(service_url(service) + "/health", timeout=0.75).status_code == 200
        except (httpx.HTTPError, httpx.InvalidURL):
            available = False
        return name, available

    with ThreadPoolExecutor() as pool:
        return dict(pool.map(probe, services.items()))


def _start(files, background: BackgroundTasks, service: str | None = None, *, from_folder: bool = False) -> str:
    """Определяет таблицы по именам файлов, создаёт процесс, сохраняет файлы, запускает обработку."""
    config = load_config()
    if service is not None:
        selected = config["services"].get(service)
        if selected is None:
            raise ValueError("Неизвестный сервис")
        config = {**config, "services": {service: selected}}
    uploads = {}
    for upload in files:
        name = _safe_name(upload)
        if from_folder and not name.lower().endswith(".csv"):
            continue
        if name in uploads:
            if from_folder:
                continue
            raise ValueError(f"Файл {name} выбран дважды")
        uploads[name] = upload
    names = sorted(uploads, key=str.casefold) if from_folder else list(uploads)
    jobs, unmatched, ambiguous = match_files(config, names, keep_first=from_folder)
    if from_folder:
        if not jobs and not ambiguous:
            raise ValueError("В выбранной папке нет CSV с подходящими именами для этого сервиса")
        unmatched = []
    if unmatched or ambiguous or not jobs:
        raise ValueError("\n".join(problem_text(config, unmatched, ambiguous)) or "Файлы не выбраны")
    required_services = {job["service"]: config["services"][job["service"]] for job in jobs}
    availability = _services_status(required_services)
    unavailable = [dash.service_label(name) for name, ready in availability.items() if not ready]
    if unavailable:
        raise HTTPException(503, f"Запуск не создан. Нет связи с сервисами: {', '.join(unavailable)}.")
    with psycopg.connect(db_conninfo()) as conn:
        pid = create_process(conn, jobs)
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
        mark_process_complete(conn, pid)


def _uuid_or_404(value: str) -> str:
    try:
        return str(uuid.UUID(value))
    except ValueError:
        raise HTTPException(404, "Неверный идентификатор")


# -------------------------------------------------------------- веб-интерфейс
@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def index():
    config = load_config()
    status = _services_status(config["services"])
    with psycopg.connect(db_conninfo()) as conn:
        runs, state = dash.fetch_runs(conn), dash.fetch_state(conn)
        run_total = dash.count_runs(conn)
    patterns = {
        name: list(dict.fromkeys(pattern for rule in service["tables"].values() for pattern in patterns_of(rule)))
        for name, service in config["services"].items()
    }
    return dash.render_index(runs, state, dash.demo_mode(), run_total=run_total, services=status, patterns=patterns)


@app.post("/launch", include_in_schema=False)
def launch(
    background: BackgroundTasks,
    files: list[UploadFile] = File(...),
    service: Annotated[str | None, Form()] = None,
):
    try:
        pid = _start(files, background, service)
    except ValueError as e:
        return HTMLResponse(dash.render_message("Запуск не создан", str(e)), status_code=400)
    except HTTPException as e:
        return HTMLResponse(dash.render_message("Сервис недоступен", e.detail), status_code=e.status_code)
    return RedirectResponse(f"/run/{pid}", status_code=303)


@app.post("/launch-folder", include_in_schema=False)
def launch_folder(
    background: BackgroundTasks,
    service: Annotated[str, Form()],
    files: Annotated[list[UploadFile], File()],
):
    try:
        pid = _start(files, background, service, from_folder=True)
    except ValueError as e:
        return JSONResponse({"detail": str(e)}, status_code=400)
    return JSONResponse({"process_id": pid}, status_code=202)


@app.get("/journal", response_class=HTMLResponse, include_in_schema=False)
def journal():
    with psycopg.connect(db_conninfo()) as conn:
        return dash.render_journal(conn, export_available=True)


@app.get("/journal.xlsx", include_in_schema=False)
def journal_excel():
    with psycopg.connect(db_conninfo()) as conn:
        runs = dash.fetch_runs(conn)
    return Response(export_journal(runs), media_type=XLSX_MIME,
                    headers={"Content-Disposition": 'attachment; filename="risk-process-journal.xlsx"'})


@app.get("/run/{process_id}", response_class=HTMLResponse, include_in_schema=False)
def run_page(process_id: str):
    pid = _uuid_or_404(process_id)
    with psycopg.connect(db_conninfo()) as conn:
        data = dash.fetch_run(conn, pid)
    if not data:
        raise HTTPException(404, "Запуск не найден")
    return dash.render_run(data, export_available=True)


@lru_cache(maxsize=128)
def _completed_key_conflicts(pid):
    with psycopg.connect(db_conninfo()) as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        conn.execute("SET LOCAL statement_timeout = '8s'")
        data = dash.fetch_run(conn, pid)
        if not data:
            raise HTTPException(404, "Запуск не найден")
        if not dash.run_report_ready(data):
            raise HTTPException(409, "Сравнение доступно после завершения обработки")
        return summarize_key_conflicts(conn, data)


@app.get("/run/{process_id}/key-conflicts", response_class=HTMLResponse, include_in_schema=False)
def run_key_conflicts(process_id: str):
    pid = _uuid_or_404(process_id)
    try:
        conflicts, checked = _completed_key_conflicts(pid)
    except psycopg.errors.QueryCanceled as error:
        raise HTTPException(503, "Сравнение заняло слишком много времени. Обновите карточку.") from error
    return dash.templates.get_template("key_conflicts.html").render(conflicts=conflicts, checked=checked)


@app.get("/run/{process_id}/report.xlsx", include_in_schema=False)
def run_excel(process_id: str):
    pid = _uuid_or_404(process_id)
    with psycopg.connect(db_conninfo()) as conn:
        data = dash.fetch_run(conn, pid)
    if not data:
        raise HTTPException(404, "Запуск не найден")
    if not dash.run_report_ready(data):
        raise HTTPException(409, "Отчёт будет доступен после завершения обработки")
    return Response(export_run(data), media_type=XLSX_MIME,
                    headers={"Content-Disposition": f'attachment; filename="risk-process-{pid}.xlsx"'})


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
    return {"status": "ok", "service": "orchestrator", "services": _services_status(config["services"])}


@app.get("/api/config", summary="Какие сервисы, шаги и шаблоны имён файлов настроены")
def api_config():
    config = load_config()
    return {"process": config.get("process"), "on_job_error": config.get("on_job_error", "continue"),
            "services": {n: {"url": service_url(s), "steps": s["steps"], "tables": s["tables"]}
                         for n, s in config["services"].items()}}


@app.post("/api/processes", status_code=202,
          summary="Запустить процесс: один или несколько CSV-файлов, таблица определяется по имени файла")
def api_start(background: BackgroundTasks, files: list[UploadFile] = File(...)):
    try:
        pid = _start(files, background)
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
    proc, steps, issues = data
    return {
        "process_id": str(proc[0]), "status": proc[1], "created_at": proc[2].isoformat(),
        "jobs": (proc[5] or {}).get("jobs", []),
        "steps": [{"order": s[0], "service": s[1], "table": s[9], "step": s[2], "status": s[3],
                   "duration_ms": s[4], "rows_read": s[5], "rows_loaded": s[6],
                   "rows_rejected": s[7], "message": s[8]} for s in steps],
        "issues": [{"severity": i[0], "service": i[7], "table": i[6], "step": i[1], "column": i[2], "issue_type": i[3],
                    "rows_bad": i[4], "rows_total": i[5], "source_lines": i[8]} for i in issues],
    }
