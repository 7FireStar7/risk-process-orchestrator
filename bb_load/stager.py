"""Раскладка: из сырой таблицы raw_<t> в чистую stg_<t>.

В stg попадают только описанные в реестре столбцы, с настоящими типами.
Правила отбора строк:
  - значения '' и 'None' становятся NULL;
  - строка с проблемой уровня WARNING попадает в stg (плохое значение -> NULL);
  - строка, где столбец уровня ERROR пуст или не подходит по типу, в stg не попадает;
  - при дубликатах уникального ключа остаётся первая строка, остальные отклоняются.
"""
from psycopg import sql
from .loader import raw_source

PG_TYPE = {"integer": "bigint", "number": "numeric", "text": "text"}
TYPE_RX = {"integer": r"^-?\d+$", "number": r"^-?\d+(\.\d+)?$"}
ISO_DATE_RX = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
DOTTED_DATE_RX = r"[0-9]{2}\.[0-9]{2}\.[0-9]{4}"
TIME_RX = r"[0-9]{2}:[0-9]{2}:[0-9]{2}"
# Формат даты -> (тип PostgreSQL, шаблон исходного значения).
DATE_SPEC = {
    "YYYY-MM-DD": ("date", rf"^{ISO_DATE_RX}$"),
    "YYYY-MM-DD HH:MI:SS": ("timestamp", rf"^{ISO_DATE_RX} {TIME_RX}$"),
    "YYYY-MM-DD HH:MI:SS.MS": ("timestamp", rf"^{ISO_DATE_RX} {TIME_RX}\.[0-9]{{1,6}}$"),
    "YYYY-MM-DDTHH:MI:SS": ("timestamp", rf"^{ISO_DATE_RX}T{TIME_RX}$"),
    "DD.MM.YYYY": ("date", rf"^{DOTTED_DATE_RX}$"),
    "DD.MM.YYYY H:MI": ("timestamp", rf"^{DOTTED_DATE_RX} [0-9]{{1,2}}:[0-9]{{2}}$"),
    "YYYYMMDD": ("date", r"^[0-9]{8}$"),
}
# Как в PostgreSQL, секунда 60 допустима, если итоговое время не превышает 24:00.
CLOCK_RX = (
    r"^(?!23:59:60\.0*[1-9])([01]?[0-9]|2[0-3]):[0-5][0-9](:([0-5][0-9]|60)(\.[0-9]{1,6})?)?$"
    r"|^24:00(:00(\.0{1,6})?)?$"
)


def stg_name(table: str) -> str:
    return "stg_" + table


def spec(rule: dict):
    """(тип PostgreSQL, регулярка проверки или None, способ преобразования)."""
    t = rule["type"]
    if t == "date" and rule["date_format"] in DATE_SPEC:
        date_format = rule["date_format"]
        pg_type, pattern = DATE_SPEC[date_format]
        return pg_type, pattern, date_format
    if t in ("integer", "number"):
        return PG_TYPE[t], TYPE_RX[t], PG_TYPE[t]
    return "text", None, "text"


def _v(alias: str, col: str):
    """Значение столбца без пробелов; '' и 'None' -> NULL."""
    return sql.SQL("nullif(nullif(btrim({c}), ''), 'None')").format(c=sql.Identifier(alias, col))


def _iso_date(value, date_format):
    if date_format.startswith("DD.MM.YYYY"):
        return sql.SQL("substr({v}, 7, 4) || '-' || substr({v}, 4, 2) || '-' || left({v}, 2) || substr({v}, 11)").format(
            v=value,
        )
    if date_format == "YYYYMMDD":
        return sql.SQL("left({v}, 4) || '-' || substr({v}, 5, 2) || '-' || right({v}, 2)").format(v=value)
    return value


def valid_date(value, date_format):
    """SQL-условие, общее для проверки и раскладки календарной даты."""
    pg_type, pattern = DATE_SPEC[date_format]
    iso = _iso_date(value, date_format)
    clock = sql.SQL("TRUE")
    if pg_type == "timestamp":
        clock = sql.SQL('substr({iso}, 12) COLLATE "C" ~ {pattern}').format(iso=iso, pattern=sql.Literal(CLOCK_RX))
    # CASE защищает приведения частей даты и make_date от некорректного ввода.
    return sql.SQL("""
        CASE WHEN {value} COLLATE "C" ~ {pattern} THEN
            CASE WHEN {year} BETWEEN 1 AND 9999 AND {month} BETWEEN 1 AND 12 THEN
                {day} BETWEEN 1 AND extract(day FROM make_date({year}, {month}, 1) + interval '1 month' - interval '1 day')
                AND {clock}
            ELSE FALSE END
        ELSE FALSE END
    """).format(
        value=value, pattern=sql.Literal(pattern), clock=clock,
        year=sql.SQL("left({}, 4)::integer").format(iso),
        month=sql.SQL("substr({}, 6, 2)::integer").format(iso),
        day=sql.SQL("substr({}, 9, 2)::integer").format(iso),
    )


def _convert(value, pattern, conversion):
    if conversion == "text":
        return value
    if conversion in DATE_SPEC:
        pg_type, _ = DATE_SPEC[conversion]
        valid = valid_date(value, conversion)
        value = _iso_date(value, conversion)
    else:
        pg_type = conversion
        valid = sql.SQL("{} ~ {}").format(value, sql.Literal(pattern))
    return sql.SQL("CASE WHEN {valid} THEN ({value})::{type} END").format(
        valid=valid, value=value, type=sql.SQL(pg_type),
    )


def ensure_stg_table(conn, table: str, rules: list) -> None:
    stg = sql.Identifier(stg_name(table))
    with conn.cursor() as cur:
        cur.execute(sql.SQL("CREATE TABLE IF NOT EXISTS {} (process_id uuid NOT NULL, "
                            "row_num int NOT NULL, loaded_at timestamptz NOT NULL DEFAULT now())")
                    .format(stg))
        for r in rules:
            if r["mode"] == "VALUE":
                cur.execute(sql.SQL("ALTER TABLE {} ADD COLUMN IF NOT EXISTS {} " + spec(r)[0])
                            .format(stg, sql.Identifier(r["column"])))
        cur.execute(sql.SQL("CREATE INDEX IF NOT EXISTS {} ON {} (process_id)")
                    .format(sql.Identifier("ix_" + stg_name(table) + "_pid"), stg))


def build_stage_sql(table: str, process_id: str, header: list, rules: list, *, duplicates=()):
    """Собирает INSERT ... SELECT. Возвращает SQL или None, если нет столбцов."""
    present = set(header)
    cols = [r for r in rules if r["mode"] == "VALUE"]
    if not cols:
        return None
    names, exprs, conds, windows = [], [], [], []
    for r in cols:
        c = r["column"]
        pg_type, pattern, conversion = spec(r)
        names.append(sql.Identifier(c))
        if c not in present:
            exprs.append(sql.SQL("NULL::" + pg_type))
            continue
        v = _v("r", c)
        exprs.append(_convert(v, pattern, conversion))
        if r["severity"] == "ERROR":
            conds.append(sql.SQL("{v} IS NOT NULL").format(v=v))
            if conversion in DATE_SPEC:
                conds.append(valid_date(v, conversion))
            elif pattern:
                conds.append(sql.SQL("{v} ~ {pattern}").format(v=v, pattern=sql.Literal(pattern)))
        if r["unique"]:
            k = "rn_%d" % len(windows)
            windows.append(sql.SQL("row_number() OVER (PARTITION BY {v} ORDER BY t.row_num) AS {k}")
                           .format(v=_v("t", c), k=sql.Identifier(k)))
            conds.append(sql.SQL("r.{k} = 1").format(k=sql.Identifier(k)))
    inner_extra = sql.SQL("").join(sql.SQL(", ") + w for w in windows) if windows else sql.SQL("")
    where = sql.SQL(" AND ").join(conds) if conds else sql.SQL("TRUE")
    return sql.SQL(
        "INSERT INTO {stg} (process_id, row_num, {names}) "
        "SELECT r.process_id, r.row_num, {exprs} "
        "FROM (SELECT t.*{extra} FROM {raw} t WHERE t.process_id = {pid}) r "
        "WHERE {where}").format(
        stg=sql.Identifier(stg_name(table)),
        names=sql.SQL(", ").join(names), exprs=sql.SQL(", ").join(exprs),
        extra=inner_extra, raw=raw_source(table, duplicates),
        pid=sql.Literal(str(process_id)), where=where)


def stage_rows(conn, table: str, process_id: str, header: list, rules: list, *, duplicates=()):
    """Возвращает (загружено в stg, отклонено, всего в raw)."""
    q = build_stage_sql(table, process_id, header, rules, duplicates=duplicates)
    with conn.cursor() as cur:
        cur.execute(sql.SQL("SELECT count(*) FROM {} AS source WHERE process_id = %s").format(
            raw_source(table, duplicates)), (str(process_id),))
        total = cur.fetchone()[0]
        inserted = 0
        if q is not None:
            cur.execute(q)
            inserted = cur.rowcount
    return inserted, total - inserted, total


def stage_message(table, inserted, rejected, duplicates):
    return (f"в {stg_name(table)}: {inserted}, отклонено: {rejected}; "
            f"удалено точных дубликатов: {len(duplicates)}")
