import unittest
from datetime import datetime, timezone, timedelta
from cbb_fatigue_alignment import fatigue, groups, stats, audit


def game(gid,t,h,a,hs,aw,**extra):
    return dict(game_id=str(gid),start_utc=t.isoformat(),home_team_id=str(h),away_team_id=str(a),
                home_team="Team "+str(h),away_team="Team "+str(a),home_score=str(hs),away_score=str(aw),
                status="final",start_time_tbd="false",went_overtime="false",neutral_site_source="true",**extra)


class AlignmentTests(unittest.TestCase):
    def test_market_and_oof_orientation(self):
        tip=datetime(2025,1,20,20,tzinfo=timezone.utc)
        rows=[game(1,tip-timedelta(hours=24),1,3,70,60),
              game(2,tip-timedelta(hours=72),2,4,60,70),
              game(3,tip,1,2,65,75)]
        m={"Season":"2025","Game_ID":"3","Home_Team":"Team 1","Away_Team":"Team 2",
           "Home_Spread":2.0,"Market_Total":145.0,"Home_Score":65.0,"Away_Score":75.0,
           "Actual_ATS_Margin":-8.0,"Predicted_ATS_Margin":-2.0}
        out=audit({2025:rows},{"3":m})
        self.assertEqual(out["totals_actual_minus_archived_line"]["all/one_short_other_normal"]["mean"],-5)
        self.assertEqual(out["rest_advantage_ats_margin"]["all/rest_advantage_24h"]["mean"],8)
        self.assertEqual(out["rest_advantage_ats_v4_oof_residual"]["all/rest_advantage_24h"]["mean"],6)
        self.assertEqual(out["qc"]["rest_eligible"],1)
        out=audit({2025:rows},{"3":{**m,"Home_Team":"Team 2"}})
        self.assertEqual(out["qc"]["identity_review"],1)
        self.assertEqual(out["totals_actual_minus_archived_line"],{})
        out=audit({2025:rows},{"3":{**m,"Actual_ATS_Margin":8}})
        self.assertEqual(out["qc"]["score_or_orientation_review"],1)

    def test_unresolved_and_future(self):
        t=datetime(2025,1,20,20,tzinfo=timezone.utc)
        prev=t-timedelta(hours=25)
        row=game(1,prev,1,3,70,60)
        future=game(2,t+timedelta(hours=10),1,4,65,55)
        self.assertEqual(fatigue([(prev,row),(t+timedelta(hours=10),future)],t,6)["rest"],25)
        pending=game(3,t-timedelta(hours=4),1,4,0,0)
        pending["status"]="scheduled"
        self.assertIsNone(fatigue([(prev,row),(t-timedelta(hours=4),pending)],t,6))
        self.assertEqual(stats([-2,0,3])["negative"],1)
        self.assertEqual(stats([-2,0,3])["zero"],1)

if __name__=="__main__":
    unittest.main()
