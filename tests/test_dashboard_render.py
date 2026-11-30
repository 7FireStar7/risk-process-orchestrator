import datetime as dt
import unittest
import uuid

import dashboard as dash

NOW = dt.datetime(2030, 1, 1, 12, 0, 0)
PID = uuid.uuid4()


class RenderTests(unittest.TestCase):
    def test_index_collapses_many_tables(self):
        runs = [(PID, "OK", NOW, "a, b, c, d, e", 120, 0), (uuid.uuid4(), "ERROR", NOW, "a", 50, 2)]
        page = dash.render_index(runs, [("process_run", 2)], True, extra_html="<p>форма</p>")
        self.assertIn("5 таблиц", page)
        self.assertIn("форма", page)
        self.assertIn("Сбросить данные", page)

    def test_run_page_shows_table_per_step_and_escapes_values(self):
        steps = [(1, "bb_load", "read", "OK", 10, 5, None, 0, "<b>x</b>", "t_one"),
                 (2, "bb_load", "read", "ERROR", 12, 5, None, 0, "m", "t_two")]
        issues = [("ERROR", "read", "col", "NO_DATA", None, 0, "t_two")]
        params = {"jobs": [{"table": "t_one", "file": "t_one_1.csv"}, {"table": "t_two", "file": "t_two_1.csv"}]}
        proc = (PID, "ERROR", NOW, NOW, NOW, params)
        previews = [("stg_t_one", ["id"], [("<script>",)])]
        page = dash.render_run((proc, steps, issues, previews))
        for text in ("t_one", "t_two", "t_one_1.csv", "&lt;b&gt;x&lt;/b&gt;", "&lt;script&gt;", "NO_DATA"):
            self.assertIn(text, page)
        self.assertNotIn("<script>", page)

    def test_old_single_table_run_still_renders(self):
        proc = (PID, "OK", NOW, NOW, NOW, {"table": "t_one", "file": "f.csv"})
        steps = [(1, "bb_load", "read", "OK", 10, 5, None, 0, "m", None)]
        self.assertIn("f.csv", dash.render_run((proc, steps, [], [])))

    def test_finished_run_stops_auto_refresh(self):
        proc = (PID, "OK", NOW, NOW, NOW, {})
        self.assertNotIn('http-equiv="refresh"', dash.render_run((proc, [], [], [])))
        proc = (PID, "IN_PROGRESS", NOW, NOW, None, {})
        self.assertIn('http-equiv="refresh"', dash.render_run((proc, [], [], [])))
