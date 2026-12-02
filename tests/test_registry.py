import os
import tempfile
import unittest

from bb_load.registry import load_registry
from bb_load.stager import DATE_SPEC
from tests.helpers import ROOT, SERVICES, registry

TYPES = {"integer", "number", "date", "text", None}


class RegistryTests(unittest.TestCase):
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
