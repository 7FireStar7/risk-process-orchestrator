"""Проверка содержимого сырой таблицы SQL-запросами по правилам validation_rule."""
from datetime import date

from psycopg import sql

from .loader import raw_source
from .stager import DATE_SPEC, TYPE_RX, valid_date

DATE_RX = {fmt: pattern for fmt, (_, pattern) in DATE_SPEC.items()}
MIN_FILLED_PERCENT = 70


def _empty(col: str):
    return sql.SQL("nullif(nullif(btrim({c}), ''), 'None') IS NULL").format(c=sql.Identifier(col))


def structural_issues(rules: list, res) -> list:
    """Проблемы структуры файла: (столбец, серьёзность, тип, плохих, всего)."""
    out, header = [], set(res.header)
    known = {r["column"] for r in rules}
    total = len(res.rows) + res.rows_bad_length
    for r in rules:
        if r["column"] not in header:
            sev = r["severity"] if r["mode"] == "VALUE" else "WARNING"
            out.append((r["column"], sev, "MISSING_COLUMN", None, None))
    for h in res.header:
        if h not in known:
            out.append((h, "WARNING", "UNEXPECTED_COLUMN", None, None))
    if res.rows_bad_length:
        out.append((None, "ERROR", "BAD_ROW_LENGTH", res.rows_bad_length, total))
    if res.stray_quotes:
        out.append((None, "WARNING", "STRAY_QUOTE", res.stray_quotes, total))
    if not res.rows:
        out.append((None, "ERROR", "NO_DATA", None, 0))
    return out


def build_checks(table: str, rules: list, header: list, *, duplicates=()) -> list:
    """Список проверок: (столбец, серьёзность, тип проблемы, запрос, параметры)."""
    raw, present, checks = raw_source(table, duplicates), set(header), []
    for r in rules:
        col, sev = r["column"], r["severity"]
        if r["mode"] != "VALUE" or col not in present:
            continue
        c = sql.Identifier(col)
        # 1. пустое значение (с условием required_when, если оно задано)
        rw = r.get("required_when")
        if rw and rw.get("column") in present:
            q = sql.SQL("SELECT count(*) FILTER (WHERE {empty}), count(*) FROM {table} AS source "
                        "WHERE process_id = %(process_id)s AND strpos(coalesce({column}, ''), %(contains)s) > 0").format(
                empty=_empty(col), column=sql.Identifier(rw["column"]), table=raw,
            )
            checks.append((col, sev, "EMPTY_CONDITIONAL", q, {"contains": rw["contains"]}))
        else:
            q = sql.SQL("SELECT count(*) FILTER (WHERE {e}), count(*) FROM {t} AS source "
                        "WHERE process_id = %(process_id)s").format(e=_empty(col), t=raw)
            checks.append((col, sev, "EMPTY", q, {}))
        # 2. тип значения
        date_format = r["date_format"] if r["type"] == "date" else None
        value = sql.SQL("btrim({})").format(c)
        checked_value = sql.SQL('{} COLLATE "C"').format(value) if date_format else value
        pattern = DATE_RX.get(date_format) if date_format else TYPE_RX.get(r["type"])
        if pattern:
            q = sql.SQL("SELECT count(*) FILTER (WHERE NOT ({empty}) AND {value} !~ %(pattern)s), "
                        "count(*) FROM {table} AS source WHERE process_id = %(process_id)s").format(
                empty=_empty(col), value=checked_value, table=raw,
            )
            issue = "BAD_DATE_FORMAT" if date_format else "NOT_NUMBER"
            checks.append((col, sev, issue, q, {"pattern": pattern}))
        if date_format in DATE_SPEC:
            q = sql.SQL("""
                SELECT count(*) FILTER (WHERE {value} ~ %(pattern)s AND NOT ({valid})), count(*)
                FROM {table} AS source WHERE process_id = %(process_id)s
            """).format(value=checked_value, valid=valid_date(value, date_format), table=raw)
            checks.append((col, sev, "BAD_DATE_VALUE", q, {"pattern": pattern}))
        # 3. дубликаты ключа
        if r["unique"]:
            q = sql.SQL("SELECT count(*), (SELECT count(*) FROM {t} AS source WHERE process_id = %(process_id)s) FROM ("
                        "SELECT {c} FROM {t} AS source WHERE process_id = %(process_id)s AND NOT ({e}) "
                        "GROUP BY {c} HAVING count(*) > 1) d").format(t=raw, c=c, e=_empty(col))
            checks.append((col, "ERROR", "DUPLICATE", q, {}))
    return checks


def run_checks(conn, process_id: str, checks: list) -> list:
    """Выполняет проверки, возвращает только найденные проблемы."""
    found = []
    with conn.cursor() as cur:
        for column, severity, issue, query, params in checks:
            cur.execute(query, {"process_id": str(process_id), **params})
            bad, total = cur.fetchone()
            if not bad:
                continue
            if severity == "WARNING" and issue in ("EMPTY", "EMPTY_CONDITIONAL"):
                if (total - bad) * 100 >= total * MIN_FILLED_PERCENT:
                    continue
            found.append((column, severity, issue, bad, total))
    return found


def _sentinel_predicate(rule, values):
    value = sql.SQL("btrim({})").format(sql.Identifier(rule["column"]))
    fmt = rule["date_format"]
    if rule["type"] != "date" or fmt not in DATE_RX:
        return sql.SQL("{} = ANY(%s)").format(value), [values]

    pattern = "%Y-%m-%d"
    if fmt.startswith("DD.MM.YYYY"):
        pattern = "%d.%m.%Y"
    elif fmt == "YYYYMMDD":
        pattern = "%Y%m%d"
    prefixes = [date.fromisoformat(item).strftime(pattern) for item in values]
    condition = sql.SQL("{valid} AND left({value}, %s) = ANY(%s)").format(valid=valid_date(value, fmt), value=value)
    return condition, [len(prefixes[0]), prefixes]


def validation_message(conn, process_id, table, rules, header, found, *, duplicates=()):
    """Пишет число известных заглушек в сообщение шага без изменения статуса."""
    present = set(header)
    columns, counts, params = [], [], []
    for rule in rules:
        values = rule.get("sentinel_values")
        if rule["mode"] == "VALUE" and rule["column"] in present and values:
            columns.append(rule["column"])
            condition, arguments = _sentinel_predicate(rule, list(map(str, values)))
            counts.append(sql.SQL("count(*) FILTER (WHERE {})").format(condition))
            params.extend(arguments)

    message = f"найдено проблем: {len(found)}"
    if not counts:
        return message
    query = sql.SQL("SELECT {} FROM {} AS source WHERE process_id = %s").format(
        sql.SQL(", ").join(counts), raw_source(table, duplicates),
    )
    totals = conn.execute(query, (*params, str(process_id))).fetchone()
    markers = ", ".join(f"{name} — {total}" for name, total in zip(columns, totals) if total)
    return f"{message}; заглушки: {markers}" if markers else message
