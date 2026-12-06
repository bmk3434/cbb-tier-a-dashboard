import unittest
from datetime import datetime, timezone
from cbb_clv_audit import assess, summarize, compare_actual, point_delta

class CLVTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,12,6,23,tzinfo=timezone.utc)
        self.p=dict(start_utc="2026-12-06T22:00:00Z",first_actionable_pt="2026-12-06T18:00:00Z",
            entry_provider="Draft Kings",entry_line=5.5,entry_total=140,bet_side="Away",neutral_site=False,
            result="W",profit_units=0.909091,settlement_source="CBBD /games explicit final",snapshots=[])
    def snap(self,**kw):
        return dict({"timestamp_pt":"2026-12-06T21:45:00Z","quote_observed_utc":"2026-12-06T21:44:00Z",
            "provider":"DraftKings","qc_status_now":"OK_NON_NEUTRAL","venue_verified_now":True,
            "kp_location_now":"Home","provider_status_now":"FROZEN_PRIORITY","home_spread":-4,
            "team_spread":-99,"market_total":142},**kw)
    def test_strict_same_book_side_and_tip(self):
        self.p["snapshots"]=[self.snap(provider="Other"),self.snap(quote_observed_utc="2026-12-06T22:00:00Z"),
                             self.snap(quote_observed_utc="2026-12-06T17:00:00Z"),self.snap()]
        a=assess(self.p,True,self.now)
        self.assertEqual(a["points"],1.5);self.assertEqual(a["quote_age_minutes"],16)
        self.assertTrue(a["near_tip"]);self.assertFalse(a["true_closing_line"])
    def test_missing_later_is_not_zero_and_neutral_excluded(self):
        self.p["snapshots"]=[self.snap(quote_observed_utc=self.p["first_actionable_pt"])]
        self.assertIsNone(assess(self.p,True,self.now)["points"])
        self.p["neutral_site"]=True
        self.assertEqual(assess(self.p,True,self.now)["status"],"neutral_override_not_market_quote")
    def test_total_direction_and_price_unavailable(self):
        self.p.update(bet_side="Over",snapshots=[self.snap(qc_status_now="OK_TOTAL")])
        self.assertEqual(assess(self.p,False,self.now)["points"],2)
        self.p["bet_side"]="Under"
        self.assertEqual(assess(self.p,False,self.now)["points"],-2)
        self.p["bet_side"]="Over"
        a=compare_actual({"totals_plays":{"1":self.p}},dict(collection="totals_plays",game_id="1",side="Over",sportsbook="Draft Kings",line="139",american_odds="-115",placed_at="2026-12-06T19:00:00Z"))
        self.assertEqual(a["actual_vs_model_points"],1);self.assertIsNone(a["price_clv"])
    def test_legacy_and_verified_final_performance_separate(self):
        self.p["snapshots"]=[self.snap(quote_observed_utc=None)]
        s={"plays":{"1":self.p}}
        a=summarize(s,self.now)["models"]["plays"]
        self.assertEqual(a["coverage"]["legacy_scan_timestamp"],1)
        self.assertIsNone(a["observed_near_tip_mean_points"])
        self.p["snapshots"]=[self.snap()]
        a=summarize(s,self.now)["models"]["plays"]
        self.assertEqual(a["performance_by_clv_sign"]["positive"]["wins"],1)
        self.p["settlement_source"]="legacy"
        self.assertEqual(summarize(s,self.now)["models"]["plays"]["performance_by_clv_sign"]["positive"]["plays"],0)
    def test_old_qc_and_stale_near_tip(self):
        self.p["snapshots"]=[self.snap(qc_status_now="REVIEW"),self.snap(quote_observed_utc="2026-12-06T19:00:00Z")]
        a=assess(self.p,True,self.now)
        self.assertFalse(a["near_tip"]);self.assertEqual(a["quote_age_minutes"],180)

if __name__=="__main__": unittest.main()
