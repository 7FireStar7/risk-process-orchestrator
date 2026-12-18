import os
import unittest
from datetime import date, datetime
from uuid import uuid4

import psycopg

from bb_load.loader import copy_rows
from bb_load.stager import DATE_SPEC, stage_rows
from bb_load.validator import build_checks, run_checks, validation_message

DSN = os.getenv("RISK_TEST_POSTGRES_DSN")
FORMATS = {
    "YYYY-MM-DD": ("2000-02-29", "1900-02-29", date(2000, 2, 29)),
    "YYYY-MM-DD HH:MI:SS": ("2000-02-29 12:34:56", "2000-02-29 12:60:00", datetime(2000, 2, 29, 12, 34, 56)),
    "YYYY-MM-DD HH:MI:SS.MS": ("2000-02-29 23:59:59.123456", "2000-02-29 24:00:00.1",
                              datetime(2000, 2, 29, 23, 59, 59, 123456)),
    "YYYY-MM-DDTHH:MI:SS": ("2000-02-29T24:00:00", "2000-13-01T10:00:00", datetime(2000, 3, 1)),
    "DD.MM.YYYY": ("29.02.2000", "31.04.2000", date(2000, 2, 29)),
    "DD.MM.YYYY H:MI": ("29.02.2000 7:05", "29.02.2000 25:05", datetime(2000, 2, 29, 7, 5)),
    "YYYYMMDD": ("20000229", "00000101", date(2000, 2, 29)),
}


def date_rule(column, severity, date_format="YYYY-MM-DD", **kwargs):
    return {"column": column, "severity": severity, "mode": "VALUE", "type": "date",
            "date_format": date_format, "unique": False, **kwargs}


@unittest.skipUnless(DSN, "Set RISK_TEST_POSTGRES_DSN to run PostgreSQL date checks")
class DateValidationTests(unittest.TestCase):
    def setUp(self):
        self.conn = psycopg.connect(DSN)
        self.addCleanup(self.conn.close)
        self.conn.execute("SET LOCAL DateStyle TO 'ISO, DMY'")
        self.pid = uuid4()

    def test_calendar_and_format_errors_are_separate_for_every_supported_format(self):
        self.assertEqual(set(FORMATS), set(DATE_SPEC))
        for date_format, (valid, impossible, expected) in FORMATS.items():
            with self.subTest(date_format=date_format), self.conn.transaction(force_rollback=True):
                self.conn.execute("CREATE TEMP TABLE raw_dates (process_id uuid, row_num integer, __rpo_csv_line int, value text)")
                pg_type = DATE_SPEC[date_format][0]
                self.conn.execute(f"CREATE TEMP TABLE stg_dates (process_id uuid, row_num integer, value {pg_type})")
                header = ["value"]
                rules = [date_rule("value", "ERROR", date_format)]
                copy_rows(self.conn, "dates", self.pid, header, [[valid], [impossible], ["wrong"], ["None"]], [2, 4, 17, 18])

                issues = run_checks(self.conn, self.pid, build_checks("dates", rules, header))
                self.assertEqual(issues, [
                    ("value", "ERROR", "EMPTY", 1, 4, [18]),
                    ("value", "ERROR", "BAD_DATE_FORMAT", 1, 4, [17]),
                    ("value", "ERROR", "BAD_DATE_VALUE", 1, 4, [4]),
                ])
                self.assertEqual(stage_rows(self.conn, "dates", self.pid, header, rules), (1, 3, 4))
                self.assertEqual(self.conn.execute("SELECT row_num, value FROM stg_dates").fetchall(), [(1, expected)])

    def test_warning_date_becomes_null_and_error_date_rejects_only_its_row(self):
        self.conn.execute("CREATE TEMP TABLE raw_dates (process_id uuid, row_num integer, __rpo_csv_line int, required text, optional text)")
        self.conn.execute("CREATE TEMP TABLE stg_dates (process_id uuid, row_num integer, required date, optional timestamp)")
        header = ["required", "optional"]
        rules = [date_rule("required", "ERROR"),
                 date_rule("optional", "WARNING", "YYYY-MM-DD HH:MI:SS", sentinel_values=["2000-01-01"])]
        copy_rows(self.conn, "dates", self.pid, header, [
            ["2030-01-01", "2000-01-01 08:00:00"],
            ["2030-02-31", "2000-01-01 08:00:00"],
            ["2030-01-01", "2000-01-01 24:15:00"],
        ], [2, 5, 6])

        issues = run_checks(self.conn, self.pid, build_checks("dates", rules, header))
        self.assertEqual(issues, [
            ("required", "ERROR", "BAD_DATE_VALUE", 1, 3, [5]),
            ("optional", "WARNING", "BAD_DATE_VALUE", 1, 3, [6]),
        ])
        self.assertIn("optional — 2", validation_message(self.conn, self.pid, "dates", rules, header, issues))
        self.assertEqual(stage_rows(self.conn, "dates", self.pid, header, rules), (2, 1, 3))
        self.assertEqual(self.conn.execute("SELECT row_num, optional FROM stg_dates ORDER BY row_num").fetchall(),
                         [(1, datetime(2000, 1, 1, 8)), (3, None)])

    def test_fractional_seconds_do_not_extend_past_end_of_day(self):
        self.conn.execute("CREATE TEMP TABLE raw_dates (process_id uuid, row_num integer, __rpo_csv_line int, value text)")
        self.conn.execute("CREATE TEMP TABLE stg_dates (process_id uuid, row_num integer, value timestamp)")
        header = ["value"]
        rules = [date_rule("value", "ERROR", "YYYY-MM-DD HH:MI:SS.MS")]
        copy_rows(self.conn, "dates", self.pid, header, [
            ["2000-02-29 12:00:60.999999"],
            ["2000-02-29 23:59:60.000001"],
            ["2000-02-29 23:59:60.000000"],
            ["2000-02-29 24:00:00.000000"],
        ], [2, 3, 4, 5])

        self.assertEqual(run_checks(self.conn, self.pid, build_checks("dates", rules, header)),
                         [("value", "ERROR", "BAD_DATE_VALUE", 1, 4, [3])])
        self.assertEqual(stage_rows(self.conn, "dates", self.pid, header, rules), (3, 1, 4))
        self.assertEqual(self.conn.execute("SELECT row_num, value FROM stg_dates ORDER BY row_num").fetchall(), [
            (1, datetime(2000, 2, 29, 12, 1, 0, 999999)),
            (3, datetime(2000, 3, 1)),
            (4, datetime(2000, 3, 1)),
        ])
