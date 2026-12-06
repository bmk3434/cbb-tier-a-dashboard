import copy
import unittest
from datetime import datetime, timezone, date
from unittest.mock import patch
from cbb_public_settlement import FINAL_SOURCE, apply_public, settle_public_scan
from dashboard_sync import settle_unresolved

class PublicSettlementTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026,12,6,22,tzinfo=timezone.utc)
        self.day = "2026-12-06"
        self.tip = "2026-12-06T18:00:00+00:00"
        self.entry = dict(game_id="1",game_date=self.day,home_team="H",away_team="A",
                          start_utc=self.tip,first_actionable_pt="2026-12-06T08:00:00-08:00",
                          entry_total=140,bet_side="Over",result=None,snapshots=[])
        self.game = dict(id=1,homeTeam="H",awayTeam="A",startDate=self.tip,startTimeTbd=False,
                         status="final",homePoints=75,awayPoints=65,
                         homePeriodPoints=[35,40],awayPeriodPoints=[30,35])
    def state(self):
        return dict(plays={"1":{**self.entry,"entry_line":-10,"bet_side":"Home"}},
                    totals_plays={"1":copy.deepcopy(self.entry)},
                    totals_v2_plays={"1":{**self.entry,"entry_total":140.5,"bet_side":"Under"}},
                    totals_v3_plays={"1":{**self.entry,"entry_total":140.5}},
                    last_updated_pt="unchanged",runs=[])
    def test_shared_final_single_fetch_and_push_win_loss(self):
        s=self.state()
        with patch("cbb_public_settlement.fetch_games",return_value={"1":self.game}) as f:
            c=settle_public_scan(s,"dummy",self.now)
            f.assert_called_once_with("dummy",date(2026,12,6),date(2026,12,6))
            self.assertEqual([s[k]["1"]["result"] for k in ("plays","totals_plays","totals_v2_plays","totals_v3_plays")],["P","P","W","L"])
            self.assertEqual(c["regulation_updated"],3)
            self.assertEqual(s["last_updated_pt"],"unchanged")
            self.assertEqual(s["totals_v2_plays"]["1"]["settlement_source"],FINAL_SOURCE)
            settle_public_scan(s,"dummy",self.now)
            self.assertEqual(f.call_count,1)
    def test_nonfinal_never_graded(self):
        for status in ("scheduled","in_progress","postponed","cancelled",None):
            s=self.state()
            with patch("cbb_public_settlement.fetch_games",return_value={"1":{**self.game,"status":status}}):
                settle_public_scan(s,"dummy",self.now)
            self.assertTrue(all(s[k]["1"]["result"] is None for k in ("plays","totals_plays","totals_v2_plays","totals_v3_plays")))
    def test_daytime_calls_shared_engine(self):
        s=self.state()
        with patch("cbb_public_settlement.settle_public_scan") as f:
            from collections import Counter
            f.return_value=Counter({"plays_new":1,"totals_plays_new":2,"regulation_updated":3})
            self.assertEqual(settle_unresolved(s,"dummy"),(1,2,0,0))
            f.assert_called_once_with(s,"dummy")
            self.assertEqual(s["last_scan_regulation_audits"],3)
    def test_legacy_correction_and_historical_throttle(self):
        s=self.state()
        p=s["totals_plays"]["1"]
        oldtip="2026-11-15T18:00:00+00:00"
        p.update(game_date="2026-11-15",start_utc=oldtip,first_actionable_pt="2026-11-15T08:00:00-08:00",result="W",home_score=80,away_score=65)
        with patch("cbb_public_settlement.fetch_games",side_effect=[{"1":self.game},{}]) as f:
            # Different game IDs in recent and historical data would be normal;
            # this missing older result is intentionally left flagged for review.
            settle_public_scan(s,"dummy",self.now)
            self.assertEqual(f.call_count,2)
        self.assertEqual(p["result"],"W")
        self.assertNotEqual(p.get("settlement_source"),FINAL_SOURCE)
        self.assertEqual(s["settlement_status"]["legacy_unverified_entries"],1)
        with patch("cbb_public_settlement.fetch_games") as f:
            settle_public_scan(s,"dummy",self.now)
            f.assert_not_called()
    def test_verified_final_can_be_corrected_but_not_erased(self):
        s=self.state()
        apply_public(s,{"1":self.game},self.now,{self.day})
        apply_public(s,{},self.now,{self.day})
        self.assertEqual(s["plays"]["1"]["result"],"P")
        c=apply_public(s,{"1":{**self.game,"homePoints":76,"homePeriodPoints":[35,41]}},self.now,{self.day})
        self.assertEqual(s["plays"]["1"]["result"],"W")
        self.assertEqual(c["plays_corrected"],1)

if __name__=="__main__": unittest.main()
