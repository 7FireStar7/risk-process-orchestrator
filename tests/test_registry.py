import os
import tempfile
import unittest
from unittest.mock import MagicMock

from bb_load.registry import load_registry, sync_and_load_rules
from bb_load.stager import DATE_SPEC
from tests.helpers import ROOT, SERVICES, registry

TYPES = {"integer", "number", "date", "text", None}
REGISTRY = {"tables": {"contracts": {"columns": [{
    "name": "days", "type": "integer", "severity": "WARNING",
    "sentinel_values": [-20033], "note": "Срок",
}]}}}
STORED_RULE = ("days", "WARNING", "VALUE", "integer", None, False, None, ["-20033"], "Срок")


class RegistryTests(unittest.TestCase):
    def test_matching_rules_are_loaded_with_one_query(self):
        conn = MagicMock()
        conn.execute.return_value.fetchall.return_value = [STORED_RULE]

        rules = sync_and_load_rules(conn, REGISTRY, "contracts")

        self.assertEqual(rules[0]["sentinel_values"], ["-20033"])
        conn.execute.assert_called_once()
        conn.transaction.assert_not_called()

    def test_concurrent_refresh_is_rechecked_before_writing(self):
        conn = MagicMock()
        conn.execute.return_value.fetchall.side_effect = [[], [STORED_RULE]]

        rules = sync_and_load_rules(conn, REGISTRY, "contracts")

        self.assertEqual(rules[0]["column"], "days")
        cursor = conn.cursor.return_value.__enter__.return_value
        self.assertIn("pg_advisory_xact_lock", cursor.execute.call_args.args[0])
        cursor.execute.assert_called_once()
        cursor.executemany.assert_not_called()

    def test_every_column_is_valid(self):
        for svc in SERVICES:
            for table, e in registry(svc)["tables"].items():
                for c in e["columns"]:
                    self.assertIn(c["severity"], ("ERROR", "WARNING"), (svc, table, c["name"]))
                    self.assertIn(c.get("type"), TYPES, (svc, table, c["name"]))
                    if c.get("type") == "date":
                        self.assertIn(c["date_format"], DATE_SPEC, (svc, table, c["name"]))

    def test_column_counts_match_file_format(self):
        for svc in SERVICES:
            for table, e in registry(svc)["tables"].items():
                total = len(e["columns"]) + len(e.get("presence_only", [])) + len(e.get("unclassified", []))
                self.assertEqual(total, e["file_format"]["expected_columns"], (svc, table))

    def test_no_duplicate_columns(self):
        for svc in SERVICES:
            for table, e in registry(svc)["tables"].items():
                names = [c["name"] for c in e["columns"]] + e.get("presence_only", []) + e.get("unclassified", [])
                self.assertEqual(len(names), len(set(names)), (svc, table))

    def test_registry_names_its_service(self):
        for svc in SERVICES:
            self.assertEqual(registry(svc)["service"], svc)

    def test_cache_reloads_when_file_changes(self):
        path = os.path.join(tempfile.mkdtemp(), "r.yaml")
        with open(path, "w", encoding="utf-8") as f:
            f.write("tables: {a: 1}")
        first = load_registry(path)
        self.assertIs(load_registry(path), first)            # из кэша
        with open(path, "w", encoding="utf-8") as f:
            f.write("tables: {a: 2}")
        os.utime(path, (os.path.getmtime(path) + 5,) * 2)    # файл изменился
        self.assertEqual(load_registry(path)["tables"]["a"], 2)

    def test_postgres_identifier_limits(self):
        """Имена объектов в PostgreSQL ограничены 63 символами (длиннее обрезаются молча)."""
        for svc in SERVICES:
            for table, e in registry(svc)["tables"].items():
                self.assertLessEqual(len("ix_stg_" + table + "_pid"), 63, (svc, table))
                for c in e["columns"] + [{"name": n} for n in e.get("presence_only", [])]:
                    self.assertLessEqual(len(c["name"]), 63, (svc, table, c["name"]))

    def test_validator_and_stager_share_date_formats(self):
        from bb_load.validator import DATE_RX
        self.assertEqual(set(DATE_RX), set(DATE_SPEC))
