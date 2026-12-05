"""Схема сервиса в БД: у каждого сервиса своя схема (bb_load, bi_load).

В схеме сервиса лежат его таблицы validation_rule, raw_* и stg_*. Сервис подключается
с search_path = <схема сервиса>, public, поэтому код обращается к таблицам без указания схемы,
а одноимённые таблицы разных сервисов (например, cbonds_tradings_stocks) не пересекаются.
Таблицы оркестратора (process_run, step_run, validation_issue) остаются в схеме public.
"""
import psycopg
from psycopg import sql

from .config import db_conninfo

VALIDATION_RULE_DDL = """
CREATE TABLE IF NOT EXISTS validation_rule (
    table_name     text        NOT NULL,
    column_name    text        NOT NULL,
    severity       text        NOT NULL CHECK (severity IN ('ERROR', 'WARNING')),
    check_mode     text        NOT NULL DEFAULT 'VALUE'
                               CHECK (check_mode IN ('VALUE', 'PRESENCE_ONLY')),
    data_type      text,
    date_format    text,
    is_unique      boolean     NOT NULL DEFAULT false,
    note           text,
    required_when  jsonb,
    sentinel_values jsonb,
    PRIMARY KEY (table_name, column_name)
)
"""


def connect(service: str):
    """Соединение с БД, у которого схема сервиса стоит первой в search_path."""
    return psycopg.connect(db_conninfo(), options=f"-c search_path={service},public")


def ensure_schema(conn, service: str) -> None:
    """Создаёт схему сервиса и таблицу правил, если их ещё нет (безопасно повторять)."""
    conn.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(service)))
    conn.execute(VALIDATION_RULE_DDL)
