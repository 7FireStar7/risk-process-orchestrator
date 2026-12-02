import tempfile
import unittest
from pathlib import Path

from bb_load.stager import DATE_SPEC
from tests.helpers import make_file, registry
from tools import profile_csv as pc


class ProfilerTests(unittest.TestCase):
    def test_every_date_format_is_supported_by_staging(self):
        for name, _ in pc.DATE_PATTERNS:
            self.assertIn(name, DATE_SPEC, name)

    def test_type_inference(self):
        self.assertEqual(pc.infer_type(["1", "-5"])[0], "integer")
        self.assertEqual(pc.infer_type(["1.5", "2"])[0], "number")
        self.assertEqual(pc.infer_type(["2024-01-02 10:00:00"])[:2], ("date", "YYYY-MM-DD HH:MI:SS"))
        self.assertEqual(pc.infer_type(["20241130", "20241201"])[:2], ("date", "YYYYMMDD"))
        self.assertEqual(pc.infer_type(["abc"])[0], "text")
        typ, fmt, note = pc.infer_type(["1,5", "2,25"])
        self.assertEqual(typ, "text")
        self.assertIn("запятой", note)

    def test_mixed_date_formats_are_flagged(self):
        typ, fmt, note = pc.infer_type(["2024-01-02", "02.01.2024"])
        self.assertIsNone(fmt)
        self.assertIn("формат", note)

    def test_table_name_from_file_name(self):
        self.assertEqual(pc.table_from_name(Path("olb_rtscontract_202610211743.csv")), "olb_rtscontract")
        self.assertEqual(pc.table_from_name(Path("cbonds_tradings_stocks__ok.csv")), "cbonds_tradings_stocks")
        self.assertEqual(pc.table_from_name(Path("calypso_trade.csv")), "calypso_trade")

    def test_delimiter_encoding_and_draft_for_every_table(self):
        for table, e in registry()["tables"].items():
            path, header, rows = make_file(table, 40)
            res, fmt, cols = pc.profile(path, table)
            self.assertEqual(fmt["delimiter"], e["file_format"]["delimiter"], table)
            self.assertEqual(res.header, header, table)
            entry = pc.build_entry(res, fmt, cols, table)
            total = len(entry["columns"]) + len(entry["presence_only"])
            self.assertEqual(total, len(header), table)
            self.assertEqual(entry["file_format"]["expected_columns"], len(header), table)
            keys = [c["name"] for c in entry["columns"] if c.get("unique")]
            self.assertEqual(len(keys), 1, table)                    # ключ найден (уникальный столбец)

    def test_cp1251_file_is_detected(self):
        p = Path(tempfile.mkdtemp()) / "t_1.csv"
        p.write_bytes("id;имя\r\n1;Привет\r\n2;Мир\r\n".encode("cp1251"))
        self.assertEqual(pc.detect_encoding(p), "cp1251")
        self.assertEqual(pc.detect_delimiter(p, "cp1251"), ";")

    def test_empty_columns_and_constants_in_large_samples_become_presence_only(self):
        p = Path(tempfile.mkdtemp()) / "t_1.csv"
        rows = "".join(f"{i};x;;{i}.5\r\n" for i in range(1, 151))
        p.write_text("id;always;blank;val\r\n" + rows, encoding="utf-8")
        res, fmt, cols = pc.profile(p, "t")
        entry = pc.build_entry(res, fmt, cols, "t")
        self.assertEqual(sorted(entry["presence_only"]), ["always", "blank"])
        self.assertEqual([c["name"] for c in entry["columns"]], ["id", "val"])

    def test_constants_stay_checked_in_small_samples(self):
        p = Path(tempfile.mkdtemp()) / "t_1.csv"
        p.write_text("id;always;blank\r\n1;x;\r\n2;x;\r\n3;x;\r\n", encoding="utf-8")
        res, fmt, cols = pc.profile(p, "t")
        entry = pc.build_entry(res, fmt, cols, "t")
        self.assertEqual(entry["presence_only"], ["blank"])
        always = [c for c in entry["columns"] if c["name"] == "always"][0]
        self.assertIn("значение одно", always["note"])

    def test_wrapped_file_is_detected_without_hints(self):
        p = Path(tempfile.mkdtemp()) / "t_1.csv"
        p.write_bytes(('"id$""name""$""note""";\r\n1$a$b;\r\n2$c$d;\r\n').encode("utf-8"))
        res, fmt, cols = pc.profile(p, "t")
        self.assertEqual((fmt["delimiter"], len(res.header), res.mode), ("$", 3, "wrapped"))
        self.assertTrue(pc.build_entry(res, fmt, cols, "t")["file_format"]["allow_wrapped_fallback"])

    def test_new_date_formats_are_recognised(self):
        self.assertEqual(pc.infer_type(["2023-03-10T00:00:00"])[:2], ("date", "YYYY-MM-DDTHH:MI:SS"))
        self.assertEqual(pc.infer_type(["2024-07-01 00:00:00.000"])[:2], ("date", "YYYY-MM-DD HH:MI:SS.MS"))
