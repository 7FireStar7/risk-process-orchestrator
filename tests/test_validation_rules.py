import unittest

from bb_load.reader import read_file
from bb_load.validator import structural_issues
from tests.helpers import make_file, read_raw, registry, rules_of, write_raw


def issues_for(table, mutate=None):
    e = registry()["tables"][table]
    path, header, rows = make_file(table, 20)
    if mutate:
        text = read_raw(path)
        write_raw(path, mutate(text, e["file_format"]["delimiter"]))
    res = read_file(str(path), e["file_format"])
    return res, structural_issues(rules_of(e), res)


class StructuralTests(unittest.TestCase):
    def test_clean_file_has_no_structural_issues(self):
        for table in registry()["tables"]:
            _, issues = issues_for(table)
            self.assertEqual(issues, [], table)

    def test_missing_error_column_is_reported(self):
        def drop_key(text, d):
            return text.replace(d + "isin" + d, d + "isin_x" + d, 1)
        _, issues = issues_for("olb_rtscontract", drop_key)
        kinds = {(i[0], i[1], i[2]) for i in issues}
        self.assertIn(("isin", "ERROR", "MISSING_COLUMN"), kinds)
        self.assertIn(("isin_x", "WARNING", "UNEXPECTED_COLUMN"), kinds)

    def test_header_only_file_is_no_data(self):
        def header_only(text, d):
            return text.splitlines()[0] + "\r\n"
        res, issues = issues_for("olb_rtsclients", header_only)
        self.assertEqual(len(res.rows), 0)
        self.assertIn("NO_DATA", [i[2] for i in issues])

    def test_presence_only_column_missing_is_only_warning(self):
        def drop_presence(text, d):
            return text.replace(d + "partition_actualdate", d + "partition_x", 1)
        _, issues = issues_for("olb_rtsclients", drop_presence)
        found = [i for i in issues if i[2] == "MISSING_COLUMN"]
        self.assertTrue(found and all(i[1] == "WARNING" for i in found))