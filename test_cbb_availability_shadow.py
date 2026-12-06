import unittest
from datetime import datetime,timezone
from cbb_availability_shadow import evaluate,aggregate,VERSION,settle

class AvailabilityTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,12,7,1,tzinfo=timezone.utc)
        self.s=dict(Game_ID="1",Game_Date="2026-12-06",Home_Team="A",Away_Team="B",Start_UTC="2026-12-07T02:00:00Z",
                    Quote_Observed_UTC="2026-12-07T00:50:00Z",Run_Timestamp_PT="2026-12-07T00:51:00Z",
                    Venue_Verified="true",Provider_Status="FROZEN_PRIORITY",Totals_QC_Status="OK_TOTAL",QC_Status="OK_NON_NEUTRAL",
                    V4_Predicted_ATS_Edge="1",Totals_Predicted_Edge="2",Home_Spread="-4",Market_Total="140",Totals_Model_Total="142")
        self.p=dict(player_id="p",status="out",profile_source_url="https://example.com/stats",profile_asof="2026-12-05T20:00:00Z",
                    minutes_basis="prior games",impact_basis="pregame estimate",baseline_minutes=32,expected_minutes=0,
                    offense_points_above_replacement_per40=10,defense_points_prevented_above_replacement_per40=5)
        def team(n,c):return dict(team=n,game_date=self.s["Game_Date"],coverage="complete",source_type="official_team_or_conference",
            source_url="https://example.com/report",observed_at="2026-12-07T00:45:00Z",baseline_rotation_reviewed=True,changes=c)
        self.r=dict(game_id="1",tip=self.s["Start_UTC"],teams=[team("A",[self.p]),team("B",[])])
    def test_direction_and_cap(self):
        p,reason=evaluate(self.s,self.r,self.now)
        self.assertEqual(reason,"eligible")
        self.assertEqual(p["ats_shadow"],-2)
        self.assertEqual(p["total_shadow"],0)
    def test_missing_not_healthy_and_posttip(self):
        self.assertEqual(evaluate(self.s,None,self.now)[1],"missing_availability")
        self.assertEqual(evaluate(self.s,self.r,datetime(2026,12,7,2,tzinfo=timezone.utc))[1],"stale_or_started")
    def test_uncertain_and_future_profile(self):
        self.p["status"]="questionable"
        self.assertIsNone(evaluate(self.s,self.r,self.now)[0])
        self.p["status"]="out";self.p["profile_asof"]="2026-12-07T00:00:00Z"
        self.assertIsNone(evaluate(self.s,self.r,self.now)[0])
    def test_complete_both_teams_and_rotation(self):
        self.r["teams"][1]["coverage"]="partial"
        self.assertIsNone(evaluate(self.s,self.r,self.now)[0])
        self.r["teams"][1]["coverage"]="complete";self.r["teams"][0]["baseline_rotation_reviewed"]=False
        self.assertIsNone(evaluate(self.s,self.r,self.now)[0])
    def test_paired_finals_only(self):
        p,_=evaluate(self.s,self.r,self.now)
        l={"version":VERSION,"entries":{"1":p}}
        self.assertIsNone(aggregate(l,self.now)["metrics"]["ats"]["baseline_mae"])
        after=datetime(2026,12,7,5,tzinfo=timezone.utc)
        g=dict(id=1,homeTeam="A",awayTeam="B",startDate=self.s["Start_UTC"],startTimeTbd=False,status="final",homePoints=70,awayPoints=68)
        settle(l,{"1":g},after,{"2026-12-06"})
        a=aggregate(l,after)
        self.assertEqual(a["metrics"]["ats"]["matched_finals"],1)
        self.assertEqual(a["metrics"]["ats"]["challenger_mae"],0)
        self.assertEqual(a["metrics"]["ats"]["baseline_mae"],3)
if __name__=="__main__":unittest.main()
