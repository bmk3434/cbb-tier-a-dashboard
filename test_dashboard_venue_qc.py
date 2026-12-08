#!/usr/bin/env python3
"""Prove historical venue QC exceptions cannot contaminate clean model results."""
import unittest

from dashboard_sync import mark_venue_qc_exceptions, summarize, summarize_combined


class TestDashboardVenueException(unittest.TestCase):
    def test_wichita_stays_in_audit_but_not_clean_record(self):
        state = {
            "plays": {
                "374768": {
                    "game_id": "374768",
                    "entry_line": 6.5, "result": "L", "profit_units": -1.0,
                    "game_date": "2026-11-08", "snapshots": [],
                },
                "other": {
                    "game_id": "other", "entry_line": 7.0, "result": "W",
                    "profit_units": 0.909090909, "game_date": "2026-11-09",
                    "snapshots": [],
                },
            },
            "totals_plays": {},
        }
        self.assertEqual(mark_venue_qc_exceptions(state), 1)
        self.assertTrue(state["plays"]["374768"]["qc_excluded"])
        self.assertEqual(state["plays"]["374768"]["entry_line"], 6.5)
        self.assertEqual(state["plays"]["374768"]["result"], "L")
        ats = summarize(state)
        combined = summarize_combined(state)
        self.assertEqual(ats["qc_excluded_entries"], 1)
        self.assertEqual(ats["entered_plays"], 1)
        self.assertEqual(ats["completed_plays"], 1)
        self.assertEqual(ats["wins"], 1)
        self.assertEqual(ats["losses"], 0)
        self.assertEqual(combined["ats_entered"], 1)
        self.assertEqual(combined["wins"], 1)
        self.assertEqual(combined["losses"], 0)


if __name__ == "__main__":
    unittest.main()

class ScheduleQuarantineTests(__import__("unittest").TestCase):
    def test_conflict_holds_all_models_without_rewriting_frozen_fields(self):
        from cbb_ledger_integrity import quarantine_conflict,preserve
        import copy
        p=dict(game_id="1",game_date="2026-12-07",home_team="H",away_team="A",start_utc="2026-12-08T02:00:00Z",entry_line=5.5,entry_total=150,bet_side="Away",bet_team="A",snapshots=[])
        s=dict(plays={"1":copy.deepcopy(p)},totals_plays={"1":copy.deepcopy(p)},totals_v2_plays={},totals_v3_plays={})
        old=copy.deepcopy(s)
        r=dict(Game_ID="1",Game_Date=p["game_date"],Home_Team="H",Away_Team="A",Start_UTC="2026-12-08T03:00:00Z")
        self.assertTrue(quarantine_conflict(s,"1",r,"2026-12-07T12:00:00-08:00"))
        self.assertTrue(s["plays"]["1"]["schedule_hold"])
        self.assertTrue(s["totals_plays"]["1"]["schedule_hold"])
        preserve(old,s)
        self.assertFalse(quarantine_conflict(s,"2",{**r,"Game_ID":"2"},"2026-12-07T12:00:00-08:00"))
        self.assertTrue(quarantine_conflict(s,"1",{**r,"Start_UTC":p["start_utc"]},"2026-12-07T12:00:00-08:00"))
