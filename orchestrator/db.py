"""Запись состояния процесса в БД: process_run, step_run, validation_issue."""
from psycopg.types.json import Jsonb


def create_process(conn, jobs):
    """Создаёт один запуск и шаги всех заданий (статус PENDING).

    jobs: список {service, table, file_name, steps}. В каждое задание добавляется
    job["sids"] = {шаг: step_id}. Номера шагов сквозные по всему процессу.
    Возвращает process_id.
    """
    summary = [{"service": j["service"], "table": j["table"], "file": j["file_name"]} for j in jobs]
    pid = str(conn.execute(
        "INSERT INTO process_run (process_type, params) VALUES (%s, %s) RETURNING process_id",
        ("PIPELINE", Jsonb({"jobs": summary, "processing_complete": False}))).fetchone()[0])
    order = 0
    for job in jobs:
        job["sids"] = {}
        for step in job["steps"]:
            order += 1
            job["sids"][step] = conn.execute(
                "INSERT INTO step_run (process_id, service, step_name, step_order, table_name) "
                "VALUES (%s, %s, %s, %s, %s) RETURNING step_id",
                (pid, job["service"], step, order, job["table"])).fetchone()[0]
    conn.commit()
    return pid


def mark_process_complete(conn, pid):
    conn.execute(
        "UPDATE process_run SET params = params || %s WHERE process_id = %s",
        (Jsonb({"processing_complete": True}), pid),
    )


def start_step(conn, sid):
    conn.execute("UPDATE step_run SET status = 'IN_PROGRESS', started_at = clock_timestamp() "
                 "WHERE step_id = %s", (sid,))
    conn.commit()


def finish_step(conn, sid, status, message=None, read=None, loaded=None, rejected=None):
    conn.execute("UPDATE step_run SET status = %s, finished_at = clock_timestamp(), message = %s, "
                 "rows_read = %s, rows_loaded = %s, rows_rejected = %s WHERE step_id = %s",
                 (status, message, read, loaded, rejected, sid))
    conn.commit()


def write_issues(conn, pid, sid, table, issues):
    if not issues:
        return
    with conn.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO validation_issue (process_id, step_id, table_name, column_name, severity, "
            "issue_type, rows_bad, rows_total, source_lines) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            [
                (pid, sid, table, issue.get("column"), issue["severity"], issue["issue_type"],
                 issue.get("rows_bad"), issue.get("rows_total"), issue.get("source_lines"))
                for issue in issues
            ],
        )
