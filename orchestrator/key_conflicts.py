"""Сводка расхождений между строками с одинаковым ключом."""

from pathlib import Path

from psycopg import sql

from bb_load.loader import SOURCE_LINE_COLUMN
from bb_load.registry import load_registry


def _column_differences(conn, process_id, relation, key):
    query = sql.SQL("""
        WITH ranked AS (
            SELECT r AS row_data, btrim(r.{key}) AS key_value,
                   count(*) OVER (PARTITION BY btrim(r.{key})) AS group_size
            FROM {relation} AS r
            WHERE r.process_id = %(pid)s
              AND nullif(nullif(btrim(r.{key}), ''), 'None') IS NOT NULL
        ), differing_fields AS MATERIALIZED (
            SELECT v.key_value, f.key AS column_name
            FROM (SELECT row_data, key_value FROM ranked WHERE group_size > 1) AS v
            CROSS JOIN LATERAL jsonb_each(to_jsonb(v.row_data) - 'process_id' - 'row_num' - %(source_line)s) AS f
            GROUP BY v.key_value, f.key HAVING count(DISTINCT f.value) > 1
        )
        SELECT (SELECT count(DISTINCT key_value) FROM differing_fields),
               coalesce(jsonb_agg(jsonb_build_array(column_name, n) ORDER BY n DESC, column_name), '[]')
        FROM (SELECT column_name, count(*) AS n FROM differing_fields GROUP BY column_name) grouped
    """).format(key=sql.Identifier(key), relation=relation)
    return conn.execute(query, {"pid": process_id, "source_line": SOURCE_LINE_COLUMN}).fetchone()


def summarize_key_conflicts(conn, data):
    proc, steps, _ = data
    params = proc[5] or {}
    loaded_tables = dict.fromkeys((step[1], step[9] or params.get("table")) for step in steps
                                  if step[2] == "load" and step[3] == "OK")
    results = []
    checked = 0
    for service, table in loaded_tables:
        registry_path = Path("rules") / f"{service}.yaml"
        if not table or not registry_path.is_file():
            continue
        entry = load_registry(str(registry_path))["tables"].get(table)
        if not entry:
            continue
        keys = dict.fromkeys([field["name"] for field in entry["columns"] if field.get("unique")]
                             + entry.get("compare_keys", []))
        if not keys:
            continue
        available = {name for name, in conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_schema=%s AND table_name=%s",
            (service, f"raw_{table}"),
        )}
        relation = sql.Identifier(service, f"raw_{table}")
        for key in keys:
            if key not in available:
                continue
            groups, columns = _column_differences(conn, proc[0], relation, key)
            checked += 1
            if groups:
                results.append((service, table, key, groups, columns))
    return results, checked
