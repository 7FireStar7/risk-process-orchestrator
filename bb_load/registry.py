"""Реестр правил: чтение YAML и синхронизация с таблицей validation_rule."""
import os

import yaml
from psycopg.types.json import Jsonb

# Быстрый загрузчик YAML (на C), если он есть в установке PyYAML
_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
_cache = {}   # путь -> (время изменения файла, разобранный реестр)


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


def sync_rules(conn, registry: dict, table: str) -> int:
    t = registry["tables"][table]
    rows = []
    for c in t["columns"]:
        rw = c.get("required_when")
        sentinels = c.get("sentinel_values")
        rows.append((table, c["name"], c["severity"], "VALUE", c.get("type"),
                     c.get("date_format"), bool(c.get("unique")), c.get("note"),
                     Jsonb(rw) if rw else None, Jsonb(sentinels) if sentinels else None))
    for name in t.get("presence_only", []):
        rows.append((table, name, "WARNING", "PRESENCE_ONLY", None, None, False, None, None, None))
    for name in t.get("unclassified", []):
        rows.append((table, name, "WARNING", "PRESENCE_ONLY", None, None, False,
                     "не классифицирован: проверяется только наличие", None, None))
    with conn.cursor() as cur:
        cur.execute("DELETE FROM validation_rule WHERE table_name = %s", (table,))
        cur.executemany(
            "INSERT INTO validation_rule (table_name, column_name, severity, check_mode, "
            "data_type, date_format, is_unique, note, required_when, sentinel_values) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)", rows)
    return len(rows)


def load_rules(conn, table: str) -> list:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT column_name, severity, check_mode, data_type, date_format, "
            "is_unique, required_when, sentinel_values FROM validation_rule WHERE table_name = %s "
            "ORDER BY column_name", (table,))
        keys = ["column", "severity", "mode", "type", "date_format", "unique", "required_when", "sentinel_values"]
        return [dict(zip(keys, r)) for r in cur.fetchall()]
