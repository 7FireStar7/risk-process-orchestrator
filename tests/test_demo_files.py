import unittest

from tests.helpers import gen, registry


def empty(rows, col):
    return sum(1 for r in rows if r[col] == "")


class DemoFileTests(unittest.TestCase):
    def setUp(self):
        self.entry = registry()["tables"]["cbonds_tradings_stocks"]
        self.header, self.v = gen.make_variants(self.entry, 60, seed=3)

    def test_ok_variant_is_clean(self):
        keys = [r["id"] for r in self.v["ok"]]
        self.assertEqual(len(keys), len(set(keys)))                       # ключ уникален
        for c in self.entry["columns"]:
            self.assertEqual(empty(self.v["ok"], c["name"]), 0, c["name"])   # всё заполнено

    def test_warning_variant_has_only_soft_blanks(self):
        soft = [c["name"] for c in self.entry["columns"] if c["severity"] == "WARNING"][:3]
        rows = self.v["warning"]
        self.assertTrue(all(empty(rows, name) * 100 > len(rows) * 30 for name in soft))
        for c in self.entry["columns"]:
            if c["severity"] == "ERROR":
                self.assertEqual(empty(self.v["warning"], c["name"]), 0, c["name"])

    def test_error_variant_has_blank_mandatory_and_duplicate_key(self):
        hard = [c["name"] for c in self.entry["columns"] if c["severity"] == "ERROR" and not c.get("unique")][0]
        self.assertEqual(empty(self.v["error"], hard), 3)
        keys = [r["id"] for r in self.v["error"]]
        self.assertEqual(len(keys) - len(set(keys)), 1)

    def test_generator_is_deterministic(self):
        entry = registry()["tables"]["olb_rtsposition"]
        self.assertEqual(gen.build_rows(entry, 10, seed=5), gen.build_rows(entry, 10, seed=5))
