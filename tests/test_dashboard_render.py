import datetime as dt
import unittest
import uuid

import dashboard as dash

NOW = dt.datetime(2030, 1, 1, 12, 0, 0)
PID = uuid.uuid4()


class RenderTests(unittest.TestCase):
    def test_error_report_waits_for_processing_to_complete(self):
        steps = [(1, "bb_load", "read", "ERROR", 5, None, None, None, "Ошибка", "one"),
                 (2, "bi_load", "read", "PENDING", None, None, None, None, None, "two")]
        params = {"processing_complete": False}
        proc = (PID, "ERROR", NOW, NOW, NOW, params)
        pending = dash.render_run((proc, steps, []), export_available=True)
        self.assertIn("Отчёт доступен после завершения обработки", pending)
        self.assertNotIn("/report.xlsx", pending)
        params["processing_complete"] = True
        completed = dash.render_run((proc, steps, []), export_available=True)
        self.assertIn("/report.xlsx", completed)

    def test_index_collapses_many_tables(self):
        runs = [(PID, "OK", NOW, "a, b, c, d, e", 120, 0, 5), (uuid.uuid4(), "ERROR", NOW, "a", 50, 2, 1)]
        page = dash.render_index(runs, [("process_run", 2)], True, run_total=53, services={"bb_load": True})
        self.assertIn("Последние 2 (всего 53)", page)
        self.assertIn("5 таблиц", page)
        self.assertIn('name="service" value="bb_load"', page)
        self.assertIn("Сбросить данные", page)
        self.assertIn("Доступно только в режиме демо", page)
        self.assertIn('href="/journal.xlsx" download', page)

    def test_run_page_shows_table_per_step_and_escapes_values(self):
        steps = [(1, "bb_load", "read", "OK", 10, 5, None, 0, "<b>x</b>", "t_one"),
                 (2, "bb_load", "read", "ERROR", 12, 5, None, 0, "m", "t_two")]
        issues = [("ERROR", "read", "col", "NO_DATA", None, 0, "t_two", "bb_load")]
        params = {"jobs": [{"table": "t_one", "file": "t_one_1.csv"}, {"table": "t_two", "file": "t_two_1.csv"}]}
        proc = (PID, "ERROR", NOW, NOW, NOW, params)
        page = dash.render_run((proc, steps, issues))
        for text in ("t_one", "t_two", "t_one_1.csv", "&lt;b&gt;x&lt;/b&gt;", "NO_DATA"):
            self.assertIn(text, page)
        self.assertNotIn("<b>x</b>", page)

    def test_old_single_table_run_still_renders(self):
        proc = (PID, "OK", NOW, NOW, NOW, {"table": "t_one", "file": "f.csv"})
        steps = [(1, "bb_load", "read", "OK", 10, 5, None, 0, "m", None)]
        self.assertIn("f.csv", dash.render_run((proc, steps, [])))

    def test_run_page_shows_missing_share_for_empty_issues(self):
        proc = (PID, "WARNING", NOW, NOW, NOW, {})
        rows = [("EMPTY", 6889, 15726), ("EMPTY_CONDITIONAL", 4, 10), ("NOT_NUMBER", 1, 5), ("EMPTY", 0, 0)]
        issues = [("WARNING", "validate", "col", kind, bad, total, "trades", "bi_load")
                  for kind, bad, total in rows]

        page = dash.render_run((proc, [], issues))

        for expected in ("6889 из 15726 (43,8%)", "4 из 10 (40,0%)", "1 из 5", "0 из 0"):
            self.assertIn(f'<span class="nowrap tabular">{expected}</span>', page)

    def test_numeric_issue_shows_physical_line_and_source_filename(self):
        params = {"jobs": [{"file": "trades_02.csv", "table": "trades", "service": "bi_load"}]}
        proc = (PID, "ERROR", NOW, NOW, NOW, params)
        issues = [("ERROR", "validate", "trade_id", "NOT_NUMBER", 1, 5, "trades", "bi_load", [17])]

        page = dash.render_run((proc, [], issues))

        self.assertIn("Строка CSV 17", page)
        self.assertIn('<code class="issue-file">trades_02.csv</code>', page)

    def test_shared_source_shows_each_service_but_lists_one_file(self):
        table = "cbonds_tradings_stocks"
        filename = f"{table}_example.csv"
        jobs = [{"service": service, "table": table, "file": filename} for service in ("bb_load", "bi_load")]
        proc = (PID, "WARNING", NOW, NOW, NOW, {"jobs": jobs})
        issues = [("WARNING", "validate", "col", "EMPTY", 1, 10, table, job["service"]) for job in jobs]

        page = dash.render_run((proc, [], issues))

        self.assertIn('<dt>Заданий</dt><dd class="tabular">2</dd>', page)
        self.assertEqual(page.count(filename), 1)
        self.assertIn("Найденные проблемы: 2", page)
        for label in ("Брокерский бизнес", "Раскладка по торговой книге"):
            self.assertIn(f"<td>{label}</td><td class='mono'>{table}</td><td>validate</td>", page)

    def test_only_active_run_shows_refresh_indicator(self):
        proc = (PID, "OK", NOW, NOW, NOW, {})
        self.assertNotIn("Шаги обновляются автоматически", dash.render_run((proc, [], [])))
        proc = (PID, "IN_PROGRESS", NOW, NOW, None, {})
        self.assertIn("Шаги обновляются автоматически", dash.render_run((proc, [], [])))

    def test_error_run_keeps_refreshing_while_another_step_is_active(self):
        proc = (PID, "ERROR", NOW, NOW, NOW, {})
        steps = [(1, "bb_load", "read", "ERROR", 5, None, None, None, "Ошибка", "one"),
                 (2, "bi_load", "stage", "IN_PROGRESS", None, None, None, None, "", "two")]

        self.assertIn("Шаги обновляются автоматически", dash.render_run((proc, steps, [])))
