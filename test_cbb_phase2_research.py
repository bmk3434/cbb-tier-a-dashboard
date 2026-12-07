import unittest
from cbb_leakage_audit import audit_rows
from cbb_actual_reconciliation import reconcile
from cbb_public_settlement import FINAL_SOURCE
class ResearchTests(unittest.TestCase):
    def test_leakage(self):
        a=dict(game_id="1",fold="1",role="train",tip_utc="2026-11-01T20:00:00Z",decision_utc="2026-11-01T19:00:00Z",market_observed_utc="2026-11-01T18:00:00Z",latest_feature_observed_utc="2026-11-01T18:00:00Z",final_observed_utc="2026-11-01T23:00:00Z",fit_utc="2026-11-02T00:00:00Z",source_manifest_sha256="a"*64)
        b={**a,"game_id":"2","role":"test","tip_utc":"2026-11-03T20:00:00Z","decision_utc":"2026-11-03T19:00:00Z","final_observed_utc":"2026-11-03T23:00:00Z"}
        self.assertEqual(audit_rows([a,b])["status"],"MANIFEST_CHECKS_PASSED")
        self.assertEqual(audit_rows([a,{**b,"latest_feature_observed_utc":b["final_observed_utc"]}])["issues"]["post_decision_input"],1)
        self.assertEqual(audit_rows([a,{**b,"game_id":"1"}])["issues"]["duplicate_game_within_fold"],1)
    def test_actual_line_odds_and_confirmed_separation(self):
        p=dict(game_date="2026-12-06",home_team="H",away_team="A",start_utc="2026-12-07T02:00:00Z",entry_total=145.5,bet_side="Over",settlement_source=FINAL_SOURCE,home_score=75,away_score=70)
        s={"totals_plays":{"1":p}}
        t=dict(ticket_id="a",game_id="1",game_date=p["game_date"],home_team="H",away_team="A",start_utc=p["start_utc"],placed_at="2026-12-07T01:00:00Z",sportsbook="Test",market="TOTAL",side="Over",line="144.5",american_odds="-115",risk_dollars="115.00",book_result="W")
        a=reconcile(s,[t,{**t,"ticket_id":"b","book_result":""}])
        self.assertEqual(a["confirmed_calculated_profit_dollars"],"100.00")
        self.assertEqual(a["details"][0]["actual_vs_model_points"],"1.0")
        self.assertEqual(a["details"][1]["status"],"CALCULATED_NOT_BOOK_CONFIRMED")
        self.assertEqual(reconcile(s,[{**t,"line":"145.5"}])["details"][0]["status"],"BOOK_MISMATCH")
        with self.assertRaises(ValueError):reconcile(s,[t,t])
if __name__=="__main__":unittest.main()
