import tempfile
import unittest
from pathlib import Path

from bb_load.reader import read_file
from tests.helpers import make_file, registry, write_raw


class ReaderTests(unittest.TestCase):
    def test_all_tables_read_cleanly(self):
        for table, e in registry()["tables"].items():
            path, header, rows = make_file(table, 30)
            res = read_file(str(path), e["file_format"])
            self.assertEqual(len(res.rows), 30, table)
            self.assertEqual(res.header, header, table)
            self.assertEqual(res.rows_bad_length, 0, table)
            self.assertEqual(res.mode, "standard", table)

    def test_blank_lines_are_skipped(self):
        fmt = dict(delimiter=";", encoding="utf-8")
        p = Path(tempfile.mkdtemp()) / "a.csv"
        write_raw(p, "a;b;c\r\n1;2;3\r\n;;\r\n\r\n4;5;6\r\n")
        res = read_file(str(p), fmt)
        self.assertEqual(len(res.rows), 2)
        self.assertEqual(res.lines_blank, 2)
        self.assertEqual(res.source_lines, [2, 5])

    def test_bad_row_length_is_counted_not_loaded(self):
        fmt = dict(delimiter=";", encoding="utf-8")
        p = Path(tempfile.mkdtemp()) / "a.csv"
        write_raw(p, "a;b;c\r\n1;2;3\r\n1;2\r\n")
        res = read_file(str(p), fmt)
        self.assertEqual((len(res.rows), res.rows_bad_length), (1, 1))
        self.assertEqual(res.bad_length_lines, [3])

    def test_quotes_and_newlines_inside_values(self):
        fmt = dict(delimiter="$", encoding="utf-8")
        p = Path(tempfile.mkdtemp()) / "a.csv"
        write_raw(p, '"id"$"name"\r\n1$"line one\r\nline two"\r\n2$"say ""hi"""\r\n')
        res = read_file(str(p), fmt)
        self.assertEqual(res.header, ["id", "name"])
        self.assertEqual(res.rows[0][1], "line one\r\nline two")
        self.assertEqual(res.rows[1][1], 'say "hi"')
        self.assertEqual(res.source_lines, [2, 4])

    def test_wrapped_format_fallback(self):
        fmt = dict(delimiter="$", encoding="utf-8", expected_columns=3, allow_wrapped_fallback=True)
        p = Path(tempfile.mkdtemp()) / "a.csv"
        write_raw(p, '"id$""name""$""note""";\r\n1$a$b$\r\n'.replace("b$", "b"))
        res = read_file(str(p), fmt)
        self.assertEqual(res.mode, "wrapped")
        self.assertEqual(res.header, ["id", "name", "note"])
        self.assertEqual(len(res.rows), 1)
        self.assertEqual(res.source_lines, [2])
