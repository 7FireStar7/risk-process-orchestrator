"""Реестр правил: чтение YAML и синхронизация с таблицей validation_rule."""
import os

import yaml
from psycopg.types.json import Jsonb

# Быстрый загрузчик YAML (на C), если он есть в установке PyYAML
_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
_cache = {}   # путь -> (время изменения файла, разобранный реестр)
_RULE_KEYS = ("column", "severity", "mode", "type", "date_format", "unique", "required_when", "sentinel_values")


def load_registry(path: str) -> dict:
    """Читает YAML-реестр. Результат кэшируется и перечитывается только при изменении файла,
    поэтому правка правил применяется без перезапуска, а лишнего разбора на каждый запрос нет."""
    mtime = os.path.getmtime(path)
    hit = _cache.get(path)
    if hit and hit[0] == mtime:
        return hit[1]
    with open(path, encoding="utf-8") as f:
        data = yaml.load(f, Loader=_LOADER)
    _cache[path] = (mtime, data)
    return data


def _configured_rows(entry):
    rows = []
    for column in entry["columns"]:
        values = column.get("sentinel_values")
        rows.append((
            column["name"], column["severity"], "VALUE", column.get("type"),
            column.get("date_format"), bool(column.get("unique")),
            column.get("required_when") or None, list(map(str, values)) if values else None,
            column.get("note"),
        ))
    for name in entry.get("presence_only", []):
        rows.append((name, "WARNING", "PRESENCE_ONLY", None, None, False, None, None, None))
    for name in entry.get("unclassified", []):
        rows.append((name, "WARNING", "PRESENCE_ONLY", None, None, False, None, None,
                     "не классифицирован: проверяется только наличие"))
    return rows


def _stored_rows(conn, table):
    return conn.execute(
        "SELECT column_name, severity, check_mode, data_type, date_format, "
        "is_unique, required_when, sentinel_values, note FROM validation_rule "
        "WHERE table_name = %s ORDER BY column_name", (table,),
    ).fetchall()


def _indexed_rows(rows):
    return {row[0]: row for row in rows}


def sync_and_load_rules(conn, registry: dict, table: str) -> list:
    """Возвращает действующие правила и обновляет их копию при расхождении с YAML."""
    desired = _configured_rows(registry["tables"][table])
    expected = _indexed_rows(desired)
    if len(expected) != len(desired):
        raise ValueError(f"В реестре {table} есть повторяющиеся имена столбцов")

    stored = _stored_rows(conn, table)
    if _indexed_rows(stored) != expected:
        with conn.transaction(), conn.cursor() as cursor:
            # Два запроса могут заметить изменение одновременно. Перепроверяем после блокировки.
            cursor.execute(
                "SELECT pg_advisory_xact_lock(hashtext(current_schema()::text), hashtext(%s))",
                (table,),
            )
            stored = _stored_rows(conn, table)
            if _indexed_rows(stored) != expected:
                cursor.execute("DELETE FROM validation_rule WHERE table_name = %s", (table,))
                cursor.executemany(
                    "INSERT INTO validation_rule (table_name, column_name, severity, check_mode, "
                    "data_type, date_format, is_unique, required_when, sentinel_values, note) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    [
                        (table, *fields, Jsonb(required) if required else None,
                         Jsonb(sentinels) if sentinels else None, note)
                        for *fields, required, sentinels, note in desired
                    ],
                )
                stored = _stored_rows(conn, table)
    return [dict(zip(_RULE_KEYS, row)) for row in stored]


def sync_rules(conn, registry: dict, table: str) -> int:
    return len(sync_and_load_rules(conn, registry, table))


def load_rules(conn, table: str) -> list:
    return [dict(zip(_RULE_KEYS, row)) for row in _stored_rows(conn, table)]
