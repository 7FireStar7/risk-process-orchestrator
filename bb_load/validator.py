"""Проверка содержимого сырой таблицы SQL-запросами по правилам validation_rule."""
from datetime import date
from typing import NamedTuple

from psycopg import sql

from .loader import SOURCE_LINE_COLUMN, raw_source
from .reader import ISSUE_LINE_LIMIT
from .stager import DATE_SPEC, TYPE_RX, valid_date

DATE_RX = {fmt: pattern for fmt, (_, pattern) in DATE_SPEC.items()}
MIN_FILLED_PERCENT = 70


class Finding(NamedTuple):
    column: str | None
    severity: str
    issue_type: str
    rows_bad: int | None
    rows_total: int | None
    source_lines: list[int] | None = None


def _empty(col: str):
    return sql.SQL("nullif(nullif(btrim({c}), ''), 'None') IS NULL").format(c=sql.Identifier(col))


def structural_issues(rules: list, res) -> list:
    """Проблемы структуры файла и номера строк, если запись можно определить."""
    out, header = [], set(res.header)
    known = {r["column"] for r in rules}
    total = len(res.rows) + res.rows_bad_length
    for r in rules:
        if r["column"] not in header:
            sev = r["severity"] if r["mode"] == "VALUE" else "WARNING"
            out.append(Finding(r["column"], sev, "MISSING_COLUMN", None, None))
    for h in res.header:
        if h not in known:
            out.append(Finding(h, "WARNING", "UNEXPECTED_COLUMN", None, None))
    if res.rows_bad_length:
        out.append(Finding(None, "ERROR", "BAD_ROW_LENGTH", res.rows_bad_length, total, res.bad_length_lines))
    if res.stray_quotes:
        out.append(Finding(None, "WARNING", "STRAY_QUOTE", res.stray_quotes, total, res.stray_quote_lines))
    if not res.rows:
        out.append(Finding(None, "ERROR", "NO_DATA", None, 0))
    return out


def _sample_query(source, condition):
    line = sql.Identifier(SOURCE_LINE_COLUMN)
    return sql.SQL("SELECT {line} {source} AND {line} IS NOT NULL AND ({condition}) "
                   "ORDER BY {line} LIMIT {limit}").format(
        line=line, source=source, condition=condition, limit=sql.Literal(ISSUE_LINE_LIMIT))


def build_checks(table: str, rules: list, header: list, *, duplicates=()) -> list:
    """Готовит подсчёт ошибок и выборку исходных строк по одному условию."""
    raw, present, checks = raw_source(table, duplicates), set(header), []
    all_rows = sql.SQL("FROM {} AS source WHERE process_id = %(process_id)s").format(raw)

    def add(column, severity, issue, condition, params, *, source=all_rows):
        counts = sql.SQL("SELECT count(*) FILTER (WHERE {}), count(*) {}").format(condition, source)
        checks.append((column, severity, issue, counts, params, _sample_query(source, condition)))

    for r in rules:
        col, sev = r["column"], r["severity"]
        if r["mode"] != "VALUE" or col not in present:
            continue
        c = sql.Identifier(col)
        # 1. пустое значение (с условием required_when, если оно задано)
        rw = r.get("required_when")
        if rw and rw.get("column") in present:
            source = sql.SQL("{} AND strpos(coalesce({}, ''), %(contains)s) > 0").format(
                all_rows, sql.Identifier(rw["column"]))
            add(col, sev, "EMPTY_CONDITIONAL", _empty(col), {"contains": rw["contains"]}, source=source)
        else:
            add(col, sev, "EMPTY", _empty(col), {})
        # 2. тип значения
        date_format = r["date_format"] if r["type"] == "date" else None
        value = sql.SQL("btrim({})").format(c)
        checked_value = sql.SQL('{} COLLATE "C"').format(value) if date_format else value
        pattern = DATE_RX.get(date_format) if date_format else TYPE_RX.get(r["type"])
        if pattern:
            condition = sql.SQL("NOT ({}) AND {} !~ %(pattern)s").format(_empty(col), checked_value)
            issue = "BAD_DATE_FORMAT" if date_format else "NOT_NUMBER"
            add(col, sev, issue, condition, {"pattern": pattern})
        if date_format in DATE_SPEC:
            condition = sql.SQL("{} ~ %(pattern)s AND NOT ({})").format(
                checked_value, valid_date(value, date_format))
            add(col, sev, "BAD_DATE_VALUE", condition, {"pattern": pattern})
        # 3. дубликаты ключа
        if r["unique"]:
            keys = sql.SQL("SELECT {c} {source} AND NOT ({empty}) GROUP BY {c} HAVING count(*) > 1").format(
                c=c, source=all_rows, empty=_empty(col))
            counts = sql.SQL("SELECT count(*), (SELECT count(*) {}) FROM ({}) AS repeated").format(all_rows, keys)
            sample = _sample_query(all_rows, sql.SQL("{} IN ({})").format(c, keys))
            checks.append((col, "ERROR", "DUPLICATE", counts, {}, sample))
    return checks


def run_checks(conn, process_id: str, checks: list) -> list:
    """Выполняет проверки, возвращает только найденные проблемы."""
    found = []
    with conn.cursor() as cur:
        for column, severity, issue, query, params, sample in checks:
            arguments = {"process_id": str(process_id), **params}
            cur.execute(query, arguments)
            bad, total = cur.fetchone()
            if not bad:
                continue
            if severity == "WARNING" and issue in ("EMPTY", "EMPTY_CONDITIONAL"):
                if (total - bad) * 100 >= total * MIN_FILLED_PERCENT:
                    continue
            cur.execute(sample, arguments)
            found.append(Finding(column, severity, issue, bad, total, [line for line, in cur.fetchall()]))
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
