import unittest
from datetime import datetime,timedelta,timezone
from unittest.mock import patch
from cbb_totals_v4_shadow import evaluate,enter,settle,aggregate,history_for_day,MODES

class ShadowTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,11,29,17,tzinfo=timezone.utc)
        self.tip=self.now+timedelta(hours=2)
        self.s={"Game_ID":"1","Game_Date":"2026-11-29","Home_Team":"H","Away_Team":"A","Start_UTC":self.tip.isoformat(),
                "Run_Timestamp_PT":(self.now-timedelta(minutes=20)).isoformat(),"Venue_Verified":"True","Provider_Status":"FROZEN_PRIORITY",
                "Totals_QC_Status":"OK_TOTAL","Neutral_Site":"False","Totals_Predicted_Edge":"1.5","Market_Total":"145.5","Totals_Model_Total":"147"}
        self.g={"game_id":"1","status":"scheduled","start_time_tbd":"false","start_utc":self.tip.isoformat(),"retrieved_utc":self.now.isoformat(),
                "home_team":"H","away_team":"A","home_team_id":"10","away_team_id":"11","neutral_site_source":"false"}
        self.weights=([1.2,.8,-1,0,-.6],[1.1,.8])
    def test_valid_and_qc(self):
        with patch("cbb_totals_v4_shadow.leg",return_value={}),patch("cbb_totals_v4_shadow.vectors",return_value={"totals":[1,1,0,0,0]}):
            e,reason=evaluate(self.s,self.g,{"10":[],"11":[]},None,{},self.weights,self.now)
            self.assertEqual(reason,"eligible")
            self.assertAlmostEqual(e["v4_combined"],3.5)
            self.assertAlmostEqual(e["v4_altitude"],3.4)
            self.assertEqual(evaluate({**self.s,"Totals_QC_Status":"REVIEW_PROVIDER"},self.g,{},None,{},self.weights,self.now)[1],"base_qc_hold")
            self.assertEqual(evaluate(self.s,{**self.g,"neutral_site_source":"true"},{},None,{},self.weights,self.now)[1],"venue_disagreement")
            self.assertEqual(evaluate(self.s,self.g,{},None,{},self.weights,self.tip)[1],"stale_or_started")
    def test_missing_and_intervening(self):
        with patch("cbb_totals_v4_shadow.leg",return_value=None):
            self.assertEqual(evaluate(self.s,self.g,{"10":[],"11":[]},None,{},self.weights,self.now)[1],"missing_situational_data")
        future=self.now+timedelta(minutes=30)
        p={**self.g,"start_utc":future.isoformat()}
        self.assertEqual(evaluate(self.s,self.g,{"10":[(future,p)],"11":[]},None,{},self.weights,self.now)[1],"intervening_game")
    def test_entry_and_final(self):
        ledger={"entries":{},"started_utc":self.now.isoformat()}
        e=dict(zip(MODES,[1.5,3.5,3.5,3.4]))
        enter(ledger,self.s,e,self.now)
        enter(ledger,{**self.s,"Market_Total":"146.5"},e,self.now)
        self.assertEqual(len(ledger["entries"]),3)
        self.assertEqual(ledger["entries"]["v4_combined:1"]["line"],145.5)
        with self.assertRaises(ValueError):enter(ledger,self.s,e,self.tip)
        finaltime=self.tip+timedelta(hours=3)
        final={**self.g,"status":"final","final_observed_utc":finaltime.isoformat(),"home_score":"80","away_score":"70","regulation_home":"72","regulation_away":"72"}
        settle(ledger,[final],finaltime)
        a=aggregate(ledger,finaltime)["models"]
        self.assertEqual(a["v4_combined"]["official"]["wins"],1)
        self.assertEqual(a["v4_combined"]["regulation"]["losses"],1)
        self.assertEqual(a["v4_edge3"]["entries"],1)
        correction={**final,"home_score":"74","regulation_home":"","regulation_away":"","final_observed_utc":(finaltime+timedelta(hours=1)).isoformat()}
        settle(ledger,[correction],finaltime+timedelta(hours=1))
        self.assertNotIn("reg_total",ledger["entries"]["v4_combined:1"])
        self.assertEqual(aggregate(ledger,finaltime)["models"]["v4_combined"]["official"]["losses"],1)
    def test_no_repeat_request_after_failure(self):
        with patch("cbb_totals_v4_shadow.read_contents",return_value=None),patch("cbb_totals_v4_shadow.read_json",return_value=({"attempted_utc":"x"},"sha")),patch("cbb_totals_v4_shadow.fetch_games") as fetch:
            with self.assertRaises(ValueError):history_for_day("token","key",self.now.date())
            fetch.assert_not_called()

if __name__=="__main__":unittest.main()
