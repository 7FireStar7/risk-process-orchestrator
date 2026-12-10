"""Загрузка прочитанных строк в сырую таблицу raw_<таблица> (все столбцы - text)."""
from psycopg import sql


def raw_name(table: str) -> str:
    return "raw_" + table


def exact_duplicate_rows(conn, table, process_id, header):
    """Номера повторов полных CSV-записей в нумерации raw."""
    fields = sql.SQL(", ").join(sql.SQL('{} COLLATE "C"').format(sql.Identifier(col)) for col in header)
    query = sql.SQL(
        "SELECT row_num FROM (SELECT row_num, "
        "row_number() OVER (PARTITION BY {} ORDER BY row_num) AS occurrence "
        "FROM {} WHERE process_id = %s) AS source WHERE occurrence > 1"
    ).format(fields, sql.Identifier(raw_name(table)))
    return [row_num for row_num, in conn.execute(query, (str(process_id),))]


def raw_source(table, duplicates=()):
    raw = sql.Identifier(raw_name(table))
    if not duplicates:
        return raw
    return sql.SQL("(SELECT * FROM {} WHERE NOT (row_num = ANY({})))").format(
        raw, sql.Literal(duplicates))


def ensure_raw_table(conn, table: str, header: list) -> None:
    raw = raw_name(table)
    with conn.cursor() as cur:
        cur.execute(sql.SQL("CREATE TABLE IF NOT EXISTS {} (process_id uuid NOT NULL, "
                            "row_num int NOT NULL)").format(sql.Identifier(raw)))
        for col in header:
            cur.execute(sql.SQL("ALTER TABLE {} ADD COLUMN IF NOT EXISTS {} text")
                        .format(sql.Identifier(raw), sql.Identifier(col)))
        cur.execute(sql.SQL("CREATE INDEX IF NOT EXISTS {} ON {} (process_id)")
                    .format(sql.Identifier("ix_" + raw + "_pid"), sql.Identifier(raw)))


def copy_rows(conn, table: str, process_id: str, header: list, rows: list) -> int:
    """Пакетная загрузка через COPY. Значения не меняются."""
    cols = ["process_id", "row_num"] + header
    q = sql.SQL("COPY {} ({}) FROM STDIN").format(
        sql.Identifier(raw_name(table)),
        sql.SQL(", ").join(sql.Identifier(c) for c in cols))
    with conn.cursor() as cur, cur.copy(q) as cp:
        for i, r in enumerate(rows, 1):
            cp.write_row([str(process_id), i] + r)
    return len(rows)
