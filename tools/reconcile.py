"""Сверяет CSV, raw и stg по process_id и печатает только счётчики."""

import argparse
import json
import uuid
from pathlib import Path

import psycopg
from psycopg import sql

from bb_load.config import db_conninfo
from bb_load.reader import read_file
from bb_load.registry import load_registry
from bb_load.stager import _convert, _v, spec


def relation(conn, service, name):
    columns = conn.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = %s AND table_name = %s ORDER BY ordinal_position",
        (service, name),
    ).fetchall()
    return sql.Identifier(service, name), [column for (column,) in columns]


def stats(conn, table, columns, pid, null_columns=()):
    if not columns:
        return None, {}
    expressions = [sql.SQL("count(*)")]
    expressions.extend(
        sql.SQL("count(*) FILTER (WHERE {} IS NULL)").format(sql.Identifier(column))
        for column in null_columns
    )
    count, *nulls = conn.execute(sql.SQL("SELECT {} FROM {} WHERE process_id = %s").format(
        sql.SQL(", ").join(expressions), table,
    ), (pid,)).fetchone()
    return count, dict(zip(null_columns, nulls))


def source_path(pid, job):
    name = job.get("file")
    if not name:
        return None
    if job.get("uploaded", True):
        return Path("incoming") / f"{pid}__{Path(name).name}"
    return Path(name)


def raw_sample(conn, raw, columns, pid, parsed, sample_size):
    if parsed is None or not columns:
        return None
    fields = [name for name in parsed.header if name in columns and name not in ("process_id", "row_num")]
    if not fields:
        return None
    indexes = [parsed.header.index(field) for field in fields]
    query = sql.SQL(
        "SELECT row_num, {} FROM {} WHERE process_id = %s ORDER BY row_num LIMIT %s"
    ).format(sql.SQL(", ").join(map(sql.Identifier, fields)), raw)
    sample = conn.execute(query, (pid, sample_size)).fetchall()
    differences = sum(
        not 0 < number <= len(parsed.rows)
        or tuple(parsed.rows[number - 1][index] for index in indexes) != tuple(row)
        for number, *row in sample
    )
    return {
        "проверено": len(sample), "расхождений": differences,
        "столбцов CSV вне raw": len(parsed.header) - len(fields),
    }


def stg_sample(conn, raw, raw_columns, stg, stg_columns, pid, entry, sample_size):
    if not raw_columns or not stg_columns:
        return None
    comparisons = []
    for column in entry["columns"]:
        name = column["name"]
        if name in raw_columns and name in stg_columns:
            rule = {"type": column.get("type"), "date_format": column.get("date_format")}
            _, regex, convert = spec(rule)
            expected = _convert(_v("r", name), regex, convert)
            comparisons.append(sql.SQL("{}::text IS DISTINCT FROM ({})::text").format(
                sql.Identifier("s", name), expected,
            ))
    mismatched = sql.SQL(" OR ").join([sql.SQL("r.row_num IS NULL"), *comparisons])
    query = sql.SQL(
        "SELECT count(*), count(*) FILTER (WHERE {}) "
        "FROM (SELECT * FROM {} WHERE process_id = %s ORDER BY row_num LIMIT %s) s "
        "LEFT JOIN {} r USING (process_id, row_num)"
    ).format(mismatched, stg, raw)
    count, differences = conn.execute(query, (pid, sample_size)).fetchone()
    return {"проверено": count, "расхождений": differences}


def reconcile_job(conn, pid, job, sample_size):
    service, table = job["service"], job["table"]
    entry = load_registry(f"rules/{service}.yaml")["tables"][table]
    path = source_path(pid, job)
    parsed = read_file(str(path), entry["file_format"]) if path and path.is_file() else None
    raw, raw_columns = relation(conn, service, f"raw_{table}")
    stg, stg_columns = relation(conn, service, f"stg_{table}")
    data_columns = [column for column in stg_columns if column not in ("process_id", "row_num", "loaded_at")]
    raw_count, _ = stats(conn, raw, raw_columns, pid)
    stg_count, stg_nulls = stats(conn, stg, stg_columns, pid, data_columns)
    steps = {step: (read, rejected) for step, read, rejected in conn.execute(
        "SELECT step_name, rows_read, rows_rejected FROM step_run WHERE process_id = %s "
        "AND service = %s AND (table_name = %s OR table_name IS NULL)",
        (pid, service, table),
    ).fetchall()}
    stage_read, rejected = steps.get("stage", (None, None))
    duplicates = raw_count - stage_read if raw_count is not None and stage_read is not None else None
    raw_values = raw_sample(conn, raw, raw_columns, pid, parsed, sample_size)
    stg_values = stg_sample(conn, raw, raw_columns, stg, stg_columns, pid, entry, sample_size)
    csv_count = len(parsed.rows) if parsed is not None else None
    complete = None not in (csv_count, raw_count, stg_count, rejected, duplicates)
    matches = (
        complete and duplicates >= 0 and csv_count == raw_count == stg_count + rejected + duplicates
        and raw_values is not None and not raw_values["расхождений"] and not raw_values["столбцов CSV вне raw"]
        and stg_values is not None and not stg_values["расхождений"]
        and parsed.rows_bad_length == steps.get("read", (None, None))[1]
    )
    return {
        "сервис": service, "таблица": table,
        "строк CSV после разбора": csv_count,
        "отброшено при чтении": parsed.rows_bad_length if parsed is not None else None,
        "строк raw": raw_count, "строк stg": stg_count,
        "удалено точных дубликатов": duplicates,
        "отклонено на stage": rejected, "NULL в stg": stg_nulls,
        "выборка CSV и raw": raw_values, "выборка raw и stg": stg_values,
        "итог": "OK" if matches else "РАСХОЖДЕНИЕ" if complete else "НЕПОЛНАЯ СВЕРКА",
    }


def reconcile(conn, pid, sample_size):
    run = conn.execute("SELECT params FROM process_run WHERE process_id = %s", (pid,)).fetchone()
    if run is None:
        raise ValueError(f"Процесс {pid} не найден")
    params = run[0] or {}
    jobs = params.get("jobs", [])
    if not jobs and params.get("table"):
        jobs = [{
            "service": params.get("service", "bb_load"), "table": params["table"],
            "file": params.get("file"), "uploaded": False,
        }]
    if not jobs:
        raise ValueError("У процесса нет сведений о загруженных файлах")
    return [reconcile_job(conn, pid, job, sample_size) for job in jobs]


def main():
    parser = argparse.ArgumentParser(description="Сверить строки CSV, raw и stg")
    parser.add_argument("process_id", type=uuid.UUID)
    parser.add_argument("--sample-size", type=int, default=5, help="Сколько строк сверить в каждой выборке")
    args = parser.parse_args()
    if args.sample_size < 1:
        parser.error("--sample-size должен быть больше нуля")
    try:
        with psycopg.connect(db_conninfo()) as conn, conn.transaction():
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            results = reconcile(conn, args.process_id, args.sample_size)
    except (OSError, ValueError, psycopg.Error) as error:
        raise SystemExit(f"Сверка не завершена: {error}") from None
    print(json.dumps(results, ensure_ascii=False, indent=2))
    return int(any(result["итог"] != "OK" for result in results))


if __name__ == "__main__":
    raise SystemExit(main())
