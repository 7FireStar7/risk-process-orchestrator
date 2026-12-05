"""Оркестрация: вызывает шаги сервисов по порядку и записывает результат каждого шага."""
from contextlib import nullcontext
from functools import partial

import httpx

from bb_load.config import load_env
from .db import finish_step, start_step, write_issues
from .routing import service_url

load_env()


def call_service(url, step, pid, table, file_path, *, client=None):
    """Один HTTP-вызов шага. Сквозной process_id передаётся в заголовке X-Correlation-ID."""
    post = client.post if client is not None else httpx.post
    r = post(f"{url}/v1/steps/{step}",
             json={"table": table, "file_path": file_path},
             headers={"X-Correlation-ID": pid}, timeout=60)
    try:
        data = r.json()
    except ValueError:
        data = None
    return r.status_code, r.headers.get("X-Correlation-ID"), data, r.text


def run_job(conn, pid, job, url, call=call_service) -> bool:
    """Выполняет шаги одного задания (сервис + таблица + файл).

    Задание прерывается, если сервис недоступен, ответил ошибкой, не подтвердил сквозной ID
    или сообщил stop=true. Возвращает True, если все шаги выполнены и ни один не закончился ERROR.
    """
    clean = True
    for step in job["steps"]:
        sid = job["sids"][step]
        start_step(conn, sid)
        try:
            code, echoed, data, text = call(url, step, pid, job["table"], job["file_path"])
        except Exception as e:
            finish_step(conn, sid, "ERROR", f"сервис {job['service']} недоступен ({type(e).__name__})")
            return False
        if code != 200 or not isinstance(data, dict):
            detail = data.get("detail") if isinstance(data, dict) else None
            finish_step(conn, sid, "ERROR", f"сервис ответил {code}: {detail or (text or '')[:200]}")
            return False
        if echoed != pid:
            finish_step(conn, sid, "ERROR", "сервис не подтвердил сквозной ID")
            return False
        write_issues(conn, pid, sid, job["table"], data.get("issues", []))
        finish_step(conn, sid, data["status"], data.get("message"),
                    data.get("rows_read"), data.get("rows_loaded"), data.get("rows_rejected"))
        if data["status"] == "ERROR":
            clean = False
        if data.get("stop"):
            return False
    return clean


def run_pipeline(conn, pid, jobs, config, call=None):
    """Выполняет все задания процесса по порядку из конфигурации.
    on_job_error: continue - ошибка одного задания не мешает остальным, stop - остановка."""
    stop_on_error = config.get("on_job_error", "continue") == "stop"
    with httpx.Client() if call is None else nullcontext() as client:
        invoke = partial(call_service, client=client) if call is None else call
        for job in jobs:
            url = service_url(config["services"][job["service"]])
            if not run_job(conn, pid, job, url, invoke) and stop_on_error:
                return
