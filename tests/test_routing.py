import unittest

from orchestrator.routing import load_config, match_files, problem_text
from tests.helpers import ROOT, SERVICES, registry


def cfg():
    return {"services": {
        "svc_a": {"default_url": "http://a", "steps": ["read", "load"],
                  "tables": {"t_one": "t_one_*.csv", "t_two": "t_two_*.csv"}},
        "svc_b": {"default_url": "http://b", "steps": ["read"],
                  "tables": {"t_one": "t_one_*.csv", "t_three": "t_three_*.csv"}},
    }}


class RoutingTests(unittest.TestCase):
    def test_shipped_config_matches_registries(self):
        config = load_config(str(ROOT / "orchestrator" / "processes.yaml"))
        for svc in SERVICES:
            reg = registry(svc)["tables"]
            tables = config["services"][svc]["tables"]
            for table in tables:
                self.assertIn(table, reg, (svc, table))
            self.assertEqual(set(tables), set(reg), svc)

    def test_real_file_names_are_recognised(self):
        config = load_config(str(ROOT / "orchestrator" / "processes.yaml"))
        names = ["cbonds_tradings_stocks_202610221644.csv", "olb_rtscontract_202610211743.csv",
                 "olb_rtsposition__ok.csv", "OLB_RTSCLIENTS_202610211731 (1).csv".replace(" (1)", "_1_")]
        jobs, unmatched, ambiguous = match_files(config, names)
        self.assertEqual((unmatched, ambiguous), ([], []))
        self.assertEqual(len(jobs), 5)           # cbonds идёт в оба сервиса: bb_load и bi_load
        self.assertEqual(sorted(j["service"] for j in jobs if j["table"] == "cbonds_tradings_stocks"),
                         ["bb_load", "bi_load"])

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

    def test_several_patterns_for_one_table(self):
        c = {"services": {"s": {"default_url": "http://x", "steps": ["read"],
                                "tables": {"t": ["t.csv", "t_*.csv"]}}}}
        for name in ("t.csv", "t_20241130.csv"):
            jobs, unmatched, _ = match_files(c, [name])
            self.assertEqual((len(jobs), unmatched), (1, []), name)
        self.assertEqual(match_files(c, ["other.csv"])[1], ["other.csv"])

    def test_bi_load_file_names_are_recognised(self):
        config = load_config(str(ROOT / "orchestrator" / "processes.yaml"))
        names = ["calypso_live_trades.csv", "rudata_ratingshistory_202610271258.csv",
                 "cbonds_trading_grounds_202610221707.csv",
                 "calypso_marketdataexportreport_vtb_allcurvesquotes2_202610271235.csv",
                 "calypso_marketdataexportreport_vtb_allcurvesquotes_202610271235.csv"]
        for name in names:
            jobs, unmatched, ambiguous = match_files(config, [name])
            self.assertEqual((len(jobs), unmatched, ambiguous), (1, [], []), name)
            self.assertEqual(jobs[0]["service"], "bi_load", name)
