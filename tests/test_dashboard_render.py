import datetime as dt
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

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
        issues = [("ERROR", "read", "col", "NO_DATA", None, 0, "t_two", "bb_load")]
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

    def test_shared_source_shows_each_service_but_lists_one_file(self):
        table = "cbonds_tradings_stocks"
        filename = f"{table}_example.csv"
        jobs = [{"service": service, "table": table, "file": filename} for service in ("bb_load", "bi_load")]
        proc = (PID, "WARNING", NOW, NOW, NOW, {"jobs": jobs})
        issues = [("WARNING", "validate", "col", "EMPTY", 1, 10, table, job["service"]) for job in jobs]

        page = dash.render_run((proc, [], issues, []))

        self.assertIn("<span>Заданий</span>2", page)
        self.assertEqual(page.count(filename), 1)
        for service in ("bb_load", "bi_load"):
            self.assertIn(f"<td>{service}</td><td class='mono'>{table}</td><td>validate</td>", page)

    def test_old_bi_load_run_uses_the_bi_schema_for_preview(self):
        conn = MagicMock()
        result = conn.execute.return_value
        result.fetchone.side_effect = [(PID, "OK", NOW, NOW, NOW, {"service": "bi_load", "table": "t_one"}), (1,)]
        result.fetchall.side_effect = [
            [(1, "bi_load", "read", "OK", 10, 5, None, 0, "m", None)],
            [],
            [("example",)],
        ]
        result.description = [SimpleNamespace(name="id")]

        _, _, _, previews = dash.fetch_run(conn, PID)

        self.assertEqual(previews, [("bi_load.stg_t_one", ["id"], [("example",)])])
        self.assertEqual(conn.execute.call_args_list[3].args[1], ("bi_load", "stg_t_one"))

    def test_finished_run_stops_auto_refresh(self):
        proc = (PID, "OK", NOW, NOW, NOW, {})
        self.assertNotIn('http-equiv="refresh"', dash.render_run((proc, [], [], [])))
        proc = (PID, "IN_PROGRESS", NOW, NOW, None, {})
        self.assertIn('http-equiv="refresh"', dash.render_run((proc, [], [], [])))

    def test_error_run_keeps_refreshing_while_another_step_is_active(self):
        proc = (PID, "ERROR", NOW, NOW, NOW, {})
        steps = [(1, "bb_load", "read", "ERROR", 5, None, None, None, "Ошибка", "one"),
                 (2, "bi_load", "stage", "IN_PROGRESS", None, None, None, None, "", "two")]

        self.assertIn('http-equiv="refresh"', dash.render_run((proc, steps, [], [])))
