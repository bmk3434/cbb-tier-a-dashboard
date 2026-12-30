import copy, json, tempfile, unittest
from pathlib import Path
from cbb_ledger_integrity import load_pair, write_pair, preserve

class ScanStatusSplit(unittest.TestCase):
    def sample(self):
        play = dict(game_id="1", game_date="2026-12-06", home_team="H", away_team="A",
                    start_utc="2026-12-07T02:00:00Z", first_actionable_pt="2026-12-07T01:00:00Z",
                    entry_line=5.5, bet_team="A", bet_side="Away", snapshots=[], result="W",
                    profit_units=0.909091)
        runs = [
            {"timestamp_pt": "2026-12-06T07:20:00-08:00", "date": "2026-12-06",
             "workflow_run_id": "11", "workflow_run_attempt": "1"},
            {"timestamp_pt": "2026-12-06T12:35:00-08:00", "date": "2026-12-06",
             "workflow_run_id": "12", "workflow_run_attempt": "1"},
        ]
        return dict(version=4, status="OK", last_updated_pt=runs[-1]["timestamp_pt"],
                    runs=runs, plays={"1": play}, totals_plays={}, totals_v2_plays={},
                    totals_v3_plays={})

    def test_live_write_keeps_full_history_and_ledger(self):
        state = self.sample()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir(); (root / "site" / "data").mkdir(parents=True)
            a = root / "data" / "state.json"
            b = root / "site" / "data" / "state.json"
            write_pair(a, b, state)
            slim = json.loads(a.read_text())
            self.assertEqual(len(slim["runs"]), 1)
            self.assertEqual(slim["runs"][0]["workflow_run_id"], "12")
            self.assertEqual(slim["plays"]["1"]["result"], "W")
            self.assertEqual(slim["plays"]["1"]["profit_units"], 0.909091)
            loaded = load_pair(a, b)
            self.assertEqual(loaded["runs"], state["runs"])
            preserve(state, loaded)
            status = json.loads((root / "site" / "data" / "scan-status.json").read_text())
            self.assertEqual(status["workflow_run_id"], "12")
            self.assertEqual(status["last_updated_pt"], state["last_updated_pt"])
            self.assertLess(a.stat().st_size, 1_000_000)

    def test_committed_ledger_history_is_unchanged(self):
        root = Path(__file__).resolve().parent
        state = load_pair(root / "data/state.json", root / "site/data/state.json")
        self.assertGreater(len(state["runs"]), 1)
        self.assertEqual(state["combined_summary"]["wins"], 54)
        self.assertEqual(state["combined_summary"]["losses"], 30)
        entered_ats = [p for p in state["plays"].values() if p.get("entry_line") is not None and not p.get("qc_excluded")]
        entered_tot = [p for p in state["totals_plays"].values() if p.get("entry_total") is not None and not p.get("qc_excluded")]
        self.assertEqual(sum(p.get("result") == "W" for p in entered_ats), 10)
        self.assertEqual(sum(p.get("result") == "L" for p in entered_ats), 6)
        self.assertEqual(sum(p.get("result") == "W" for p in entered_tot), 44)
        self.assertEqual(sum(p.get("result") == "L" for p in entered_tot), 24)
        slim = json.loads((root / "data/state.json").read_text())
        self.assertEqual(len(slim["runs"]), 1)
        self.assertLess((root / "data/state.json").stat().st_size, 1_000_000)
        self.assertLess((root / "site/data/scan-status.json").stat().st_size, 10_000)

if __name__ == "__main__":
    unittest.main()
