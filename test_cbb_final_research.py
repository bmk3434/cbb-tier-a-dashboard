import unittest
from datetime import datetime,timezone
from cbb_availability_intake import normalize
from cbb_challenger_promotion import paired_day,review,START
class FinalResearch(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,12,8,1,tzinfo=timezone.utc)
        self.day="2026-12-07"
        self.profile=dict(player_id="123",status="out",baseline_minutes=25,expected_minutes=0,profile_asof="2026-12-06T22:00:00Z",
                          profile_source_url="https://api.collegebasketballdata.com/data-availability",minutes_basis="prior five games",
                          impact_basis="independently reviewed estimate",offense_points_above_replacement_per40=3,defense_points_prevented_above_replacement_per40=2)
        self.player=dict(player_id="123",status="out",rotation_disposition="incremental_change",rotation_evidence="prior rotation review",profile=self.profile)
        self.team=dict(team="A",conference="SEC",source_url="https://www.secsports.com/reports",published_at="2026-12-08T00:00:00Z",
                       observed_at="2026-12-08T00:10:00Z",coverage="complete",reviewed=True,evidence_reference="reviewed report",players=[self.player])
        self.data=dict(date=self.day,games=[dict(game_id="1",tip="2026-12-08T02:00:00Z",teams=[self.team,{**self.team,"team":"B","players":[]}])])
    def test_normalized_report_and_no_profile(self):
        r,c=normalize(self.data,self.day,self.now)
        self.assertEqual(c["ready_for_impact_qc"],1)
        self.assertEqual(r["1"]["teams"][0]["changes"][0]["status"],"out")
        del self.player["profile"]
        r,c=normalize(self.data,self.day,self.now)
        self.assertEqual(r,{})
        self.assertEqual(c["missing_profile_games"],1)
    def test_uncertainty_and_bad_source(self):
        self.player["status"]="questionable"
        r,c=normalize(self.data,self.day,self.now)
        self.assertFalse(r)
        self.assertEqual(c["uncertain_status_games"],1)
        self.team["source_url"]="https://secsports.com.example.com/reports"
        r,c=normalize(self.data,self.day,self.now)
        self.assertFalse(r)
        self.assertEqual(c["rejected_or_stale_games"],1)
    def test_paired_evaluation_never_promotes(self):
        p=dict(status="final",total=140,total_edge=2,home_score=75,away_score=70,challenger_edges={"v2":4,"v3":-3})
        l=dict(day=START,entries={"1":p})
        pair=paired_day(l)
        self.assertEqual(pair["v2"]["base_sq"],9)
        self.assertEqual(pair["v2"]["challenger_sq"],1)
        self.assertEqual(pair["v2"]["challenger_profit"],1)
        self.assertEqual(pair["v3"]["challenger_profit"],-1.1)
        a=review({START:dict(totals={"n":1},promotion_pairs=pair)},"2027-04-16")
        self.assertFalse(a["models"]["v2"]["gates"]["minimum_matched_sample"])
        self.assertFalse(a["models"]["v2"]["gates"]["explicit_human_approval"])
        self.assertEqual(a["models"]["v2"]["status"],"RESEARCH_ONLY_BLOCKED")
        self.assertEqual(paired_day({**l,"day":"2026-12-06"})["v2"]["n"],0)
if __name__=="__main__":unittest.main()
