import unittest

from orchestrator.routing import load_config, match_files, problem_text
from tests.helpers import ROOT, registry


def cfg():
    return {"services": {
        "svc_a": {"default_url": "http://a", "steps": ["read", "load"],
                  "tables": {"t_one": "t_one_*.csv", "t_two": "t_two_*.csv"}},
        "svc_b": {"default_url": "http://b", "steps": ["read"],
                  "tables": {"t_one": "t_one_*.csv", "t_three": "t_three_*.csv"}},
    }}


class RoutingTests(unittest.TestCase):
    def test_shipped_config_matches_registry(self):
        config = load_config(str(ROOT / "orchestrator" / "processes.yaml"))
        reg = registry()["tables"]
        for table in config["services"]["bb_load"]["tables"]:
            self.assertIn(table, reg, table)
        self.assertEqual(set(config["services"]["bb_load"]["tables"]), set(reg))

    def test_real_file_names_are_recognised(self):
        config = load_config(str(ROOT / "orchestrator" / "processes.yaml"))
        names = ["cbonds_tradings_stocks_202610221644.csv", "olb_rtscontract_202610211743.csv",
                 "olb_rtsposition__ok.csv", "OLB_RTSCLIENTS_202610211731 (1).csv".replace(" (1)", "_1_")]
        jobs, unmatched, ambiguous = match_files(config, names)
        self.assertEqual((unmatched, ambiguous), ([], []))
        self.assertEqual(len(jobs), 4)

    def test_order_follows_config_not_upload_order(self):
        jobs, _, _ = match_files(cfg(), ["t_two_1.csv", "t_one_1.csv"])
        self.assertEqual([j["table"] for j in jobs if j["service"] == "svc_a"], ["t_one", "t_two"])

    def test_one_file_can_feed_two_services(self):
        jobs, unmatched, _ = match_files(cfg(), ["t_one_5.csv"])
        self.assertEqual([(j["service"], j["table"]) for j in jobs], [("svc_a", "t_one"), ("svc_b", "t_one")])
        self.assertEqual(unmatched, [])

    def test_unknown_file_is_reported(self):
        jobs, unmatched, _ = match_files(cfg(), ["readme.txt", "t_two_1.csv"])
        self.assertEqual(unmatched, ["readme.txt"])
        self.assertEqual(len(jobs), 1)
        text = " ".join(problem_text(cfg(), unmatched, []))
        self.assertIn("readme.txt", text)
        self.assertIn("t_two_*.csv", text)

    def test_two_files_for_one_table_are_ambiguous(self):
        _, _, ambiguous = match_files(cfg(), ["t_two_1.csv", "t_two_2.csv"])
        self.assertEqual(len(ambiguous), 1)

    def test_overlapping_patterns_inside_one_service_are_ambiguous(self):
        c = cfg()
        c["services"]["svc_a"]["tables"]["t_all"] = "t_*.csv"
        jobs, _, ambiguous = match_files(c, ["t_one_1.csv"])
        self.assertTrue(any(j["service"] == "svc_b" for j in jobs))
        self.assertEqual(len(ambiguous), 1)

    def test_matching_ignores_case(self):
        jobs, unmatched, _ = match_files(cfg(), ["T_TWO_1.CSV"])
        self.assertEqual((len(jobs), unmatched), (1, []))
