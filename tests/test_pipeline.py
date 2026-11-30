import unittest

from orchestrator.pipeline import run_job, run_pipeline


class FakeConn:
    """Записывает обращения к БД: (вид, параметры)."""
    def __init__(self):
        self.steps = {}           # step_id -> (статус, сообщение)
        self.issues = 0

    def execute(self, query, params=()):
        if query.startswith("UPDATE step_run SET status = %s"):
            self.steps[params[-1]] = (params[0], params[1])
        elif query.startswith("INSERT INTO validation_issue"):
            self.issues += 1
        return self

    def commit(self):
        pass


def make_job(service, table, first_id):
    steps = ["read", "load", "validate", "stage"]
    return {"service": service, "table": table, "file_path": "f.csv", "steps": steps,
            "sids": {s: first_id + i for i, s in enumerate(steps)}}


CONFIG = {"services": {"svc": {"default_url": "http://x", "steps": []}}, "on_job_error": "continue"}
PID = "11111111-1111-1111-1111-111111111111"


def ok(step, **extra):
    return {"step": step, "status": "OK", "message": "m", "stop": False, "issues": [], **extra}


class PipelineTests(unittest.TestCase):
    def test_success_runs_all_steps_in_order(self):
        calls, conn = [], FakeConn()

        def call(url, step, pid, table, path):
            calls.append((step, pid))
            return 200, pid, ok(step), ""
        self.assertTrue(run_job(conn, PID, make_job("svc", "t", 1), "u", call))
        self.assertEqual([c[0] for c in calls], ["read", "load", "validate", "stage"])
        self.assertTrue(all(c[1] == PID for c in calls))             # сквозной ID в каждом вызове
        self.assertEqual({v[0] for v in conn.steps.values()}, {"OK"})

    def test_service_down_marks_first_step_error_only(self):
        conn = FakeConn()

        def call(*a):
            raise ConnectionError("refused")
        self.assertFalse(run_job(conn, PID, make_job("svc", "t", 1), "u", call))
        self.assertEqual(list(conn.steps), [1])
        self.assertEqual(conn.steps[1][0], "ERROR")
        self.assertIn("недоступен", conn.steps[1][1])

    def test_stop_flag_aborts_job(self):
        calls, conn = [], FakeConn()

        def call(url, step, pid, table, path):
            calls.append(step)
            return 200, pid, ok(step, status="ERROR", stop=True,
                                issues=[{"column": None, "severity": "ERROR", "issue_type": "NO_DATA"}]), ""
        self.assertFalse(run_job(conn, PID, make_job("svc", "t", 1), "u", call))
        self.assertEqual(calls, ["read"])
        self.assertEqual(conn.issues, 1)

    def test_foreign_correlation_id_is_error(self):
        conn = FakeConn()
        self.assertFalse(run_job(conn, PID, make_job("svc", "t", 1), "u",
                                 lambda u, s, p, t, f: (200, "other", ok(s), "")))
        self.assertIn("сквозной ID", conn.steps[1][1])

    def test_http_error_detail_is_recorded(self):
        conn = FakeConn()
        run_job(conn, PID, make_job("svc", "t", 1), "u",
                lambda u, s, p, t, f: (404, p, {"detail": "нет таблицы"}, ""))
        self.assertIn("нет таблицы", conn.steps[1][1])

    def test_failed_job_does_not_block_next_job_by_default(self):
        seen = []

        def call(url, step, pid, table, path):
            seen.append((table, step))
            return (200, pid, ok(step, status="ERROR", stop=True), "") if table == "bad" else (200, pid, ok(step), "")
        jobs = [make_job("svc", "bad", 1), make_job("svc", "good", 10)]
        run_pipeline(FakeConn(), PID, jobs, CONFIG, call)
        self.assertIn(("good", "stage"), seen)

    def test_stop_policy_halts_pipeline(self):
        seen = []

        def call(url, step, pid, table, path):
            seen.append(table)
            return (200, pid, ok(step, status="ERROR", stop=True), "")
        jobs = [make_job("svc", "bad", 1), make_job("svc", "good", 10)]
        run_pipeline(FakeConn(), PID, jobs, dict(CONFIG, on_job_error="stop"), call)
        self.assertNotIn("good", seen)
