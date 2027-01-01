"""Line-shopped manual plays: validation, grading, and record breakdown."""
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from cbb_manual_plays import apply_manual_plays, validate_entry, validate_plays
from cbb_public_settlement import apply_public
from dashboard_sync import summarize_combined, summarize_totals


def sample_entry(**changes):
    entry = {
        "id": "totals-v1-376282-2026-12-31",
        "model": "Totals v1",
        "game_id": "376282",
        "game_date": "2026-12-31",
        "start_utc": "2027-01-01T02:00:00.000Z",
        "away_team": "UC Santa Barbara",
        "home_team": "California Baptist",
        "side": "Over",
        "line": 140,
        "price": -110,
        "book": "Circa Sports NV",
        "scanner_line": 140.5,
        "scanner_edge": 1.673,
        "shopped_edge": 2.173,
        "recorded_at": "2026-12-31T00:55:00-08:00",
        "units": 1,
        "stake_basis": "flat_1u_to_win",
    }
    entry.update(changes)
    return entry


class ManualPlayValidationTests(unittest.TestCase):
    def test_accepts_pre_tip_shopped_totals_play(self):
        clean = validate_entry(sample_entry())
        self.assertEqual(clean["line"], 140)
        self.assertEqual(clean["shopped_edge"], 2.173)

    def test_rejects_entry_at_or_after_tip(self):
        with self.assertRaises(ValueError):
            validate_entry(sample_entry(recorded_at="2027-01-01T02:00:00.000Z"))
        with self.assertRaises(ValueError):
            validate_entry(sample_entry(recorded_at="2027-01-01T02:00:01.000Z"))

    def test_rejects_edge_that_does_not_move_one_for_one(self):
        with self.assertRaises(ValueError):
            validate_entry(sample_entry(shopped_edge=2.000))

    def test_rejects_shopped_edge_below_frozen_threshold(self):
        with self.assertRaises(ValueError):
            validate_entry(sample_entry(line=140.25, shopped_edge=1.923))

    def test_rejects_official_scanner_entry_for_same_game(self):
        state = {"totals_plays": {"376282": {"entry_total": 140.5}}}
        with self.assertRaises(ValueError):
            validate_entry(sample_entry(), state)

    def test_under_improvement_uses_higher_line(self):
        clean = validate_entry(sample_entry(
            side="Under", line=141.0, scanner_line=140.5, scanner_edge=1.70, shopped_edge=2.20
        ))
        self.assertEqual(clean["side"], "Under")

    def test_duplicate_game_model_rejected(self):
        with self.assertRaises(ValueError):
            validate_plays([sample_entry(), sample_entry(id="other")])

    def test_committed_manual_plays_file_is_valid(self):
        payload = json.loads(Path("data/manual_plays.json").read_text(encoding="utf-8"))
        plays = validate_plays(payload["plays"])
        self.assertEqual(payload["version"], 1)
        self.assertIsInstance(plays, list)
        self.assertFalse(any(p["game_id"] == "376282" for p in plays))

    def test_voided_ucsb_play_is_absent_from_committed_ledger(self):
        state = json.loads(Path("data/state.json").read_text(encoding="utf-8"))
        shopped = state.get("line_shopped_plays") or {}
        self.assertNotIn("totals-v1-376282-2026-12-31", shopped)
        self.assertFalse(any(str(p.get("game_id")) == "376282" for p in shopped.values()))
        self.assertEqual(state["totals_summary"]["wins"], 44)
        self.assertEqual(state["totals_summary"]["losses"], 24)
        self.assertEqual(state["summary"]["wins"], 10)
        self.assertEqual(state["summary"]["losses"], 6)
        self.assertEqual(state["combined_summary"]["wins"], 54)
        self.assertEqual(state["combined_summary"]["losses"], 30)


class ManualPlayLedgerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "manual_plays.json"
        self.path.write_text(json.dumps({"version": 1, "plays": [sample_entry()]}), encoding="utf-8")

    def empty_state(self):
        return {
            "plays": {},
            "totals_plays": {
                "1": {
                    "game_id": "1", "game_date": "2026-12-06", "home_team": "H", "away_team": "A",
                    "start_utc": "2026-12-06T18:00:00+00:00", "entry_total": 150.5, "bet_side": "Over",
                    "result": "W", "profit_units": 0.909091, "snapshots": [],
                }
            },
            "totals_v2_plays": {},
            "totals_v3_plays": {},
        }

    def test_apply_does_not_rewrite_input_file(self):
        before = self.path.read_text(encoding="utf-8")
        state = self.empty_state()
        apply_manual_plays(state, self.path)
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)
        play = state["line_shopped_plays"]["totals-v1-376282-2026-12-31"]
        self.assertEqual(play["entry_total"], 140)
        self.assertTrue(play["line_shopped"])
        self.assertIsNone(play["result"])

    def test_missing_frozen_entry_fails_closed(self):
        state = self.empty_state()
        apply_manual_plays(state, self.path)
        self.path.write_text(json.dumps({"version": 1, "plays": []}), encoding="utf-8")
        with self.assertRaises(ValueError):
            apply_manual_plays(state, self.path)


class ManualPlaySettlementTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2027, 1, 1, 6, tzinfo=timezone.utc)
        self.day = "2026-12-31"
        self.tip = "2027-01-01T02:00:00.000Z"
        self.game = dict(
            id=376282, homeTeam="California Baptist", awayTeam="UC Santa Barbara",
            startDate=self.tip, startTimeTbd=False, status="final",
            homePoints=72, awayPoints=68, homePeriodPoints=[36, 36], awayPeriodPoints=[32, 36],
        )

    def state_with_shopped(self, line=140):
        play = {
            "id": "shop-1", "game_id": "376282", "game_date": self.day,
            "home_team": "California Baptist", "away_team": "UC Santa Barbara",
            "start_utc": self.tip, "first_actionable_pt": "2026-12-31T00:55:00-08:00",
            "model": "Totals v1", "line_shopped": True, "bet_side": "Over",
            "entry_total": line, "entry_edge": 2.173, "result": None, "snapshots": [],
        }
        return {
            "plays": {},
            "totals_plays": {
                "1": {
                    "game_id": "1", "game_date": "2026-12-06", "home_team": "H", "away_team": "A",
                    "start_utc": "2026-12-06T18:00:00+00:00",
                    "first_actionable_pt": "2026-12-06T08:00:00-08:00",
                    "entry_total": 150.5, "bet_side": "Over", "result": "W",
                    "profit_units": 0.909091, "snapshots": [],
                }
            },
            "totals_v2_plays": {},
            "totals_v3_plays": {},
            "line_shopped_plays": {"shop-1": play},
            "last_updated_pt": "unchanged",
            "runs": [],
        }

    def test_shopped_line_push_when_total_equals_140(self):
        state = self.state_with_shopped(140)
        apply_public(state, {"376282": self.game}, self.now, {self.day})
        play = state["line_shopped_plays"]["shop-1"]
        self.assertEqual(play["actual_total"], 140)
        self.assertEqual(play["result"], "P")
        self.assertEqual(play["profit_units"], 0.0)
        self.assertEqual(play["entry_total"], 140)
        self.assertEqual(play["regulation_result"], "P")

    def test_shopped_over_wins_and_loses_around_the_line(self):
        win_game = {**self.game, "homePoints": 73, "homePeriodPoints": [36, 37]}
        state = self.state_with_shopped(140)
        apply_public(state, {"376282": win_game}, self.now, {self.day})
        self.assertEqual(state["line_shopped_plays"]["shop-1"]["result"], "W")
        loss_game = {**self.game, "homePoints": 71, "homePeriodPoints": [36, 35]}
        state = self.state_with_shopped(140)
        apply_public(state, {"376282": loss_game}, self.now, {self.day})
        self.assertEqual(state["line_shopped_plays"]["shop-1"]["result"], "L")

    def test_overtime_uses_full_game_total_and_keeps_regulation_audit(self):
        game = {
            **self.game, "homePoints": 78, "awayPoints": 70,
            "homePeriodPoints": [30, 32, 16], "awayPeriodPoints": [32, 30, 8],
        }
        state = self.state_with_shopped(140)
        apply_public(state, {"376282": game}, self.now, {self.day})
        play = state["line_shopped_plays"]["shop-1"]
        self.assertEqual(play["actual_total"], 148)
        self.assertEqual(play["result"], "W")
        self.assertEqual(play["regulation_total"], 124)
        self.assertEqual(play["regulation_result"], "L")
        self.assertTrue(play["went_overtime"])
        self.assertTrue(play["ot_assisted_win"])

    def test_record_breakdown_keeps_scanner_line_results_separate(self):
        state = self.state_with_shopped(140)
        apply_public(state, {"376282": self.game}, self.now, {self.day, "2026-12-06"})
        totals = summarize_totals(state)
        combined = summarize_combined(state)
        self.assertEqual(totals["wins"], 1)
        self.assertEqual(totals["pushes"], 1)
        self.assertEqual(totals["scanner_line"]["wins"], 1)
        self.assertEqual(totals["scanner_line"]["pushes"], 0)
        self.assertEqual(totals["line_shopped"]["pushes"], 1)
        self.assertEqual(totals["line_shopped"]["wins"], 0)
        self.assertEqual(combined["wins"], 1)
        self.assertEqual(combined["pushes"], 1)
        self.assertEqual(combined["scanner_line"]["wins"], 1)
        self.assertEqual(combined["line_shopped"]["pushes"], 1)
        self.assertEqual(state["totals_plays"]["1"]["result"], "W")
        self.assertEqual(state["totals_plays"]["1"]["entry_total"], 150.5)


if __name__ == "__main__":
    unittest.main()
