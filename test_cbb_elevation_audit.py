import unittest
from datetime import datetime,timedelta,timezone
from cbb_elevation_audit import elevations,altitude_band,rising,audit,last_elevation
from test_cbb_travel_audit import game

class ElevationTests(unittest.TestCase):
    def test_batch_and_missing(self):
        points=[(i/100,0) for i in range(51)]
        batches=[]
        def fetch(b):
            batches.append(len(b))
            return [304.8 if p!=(0,0) else None for p in b]
        out=elevations(points+points,fetch)
        self.assertEqual(batches,[50,1])
        self.assertEqual(len(out),50)
        self.assertAlmostEqual(out[(.01,0)],1000)
        with self.assertRaises(ValueError):elevations([(0,0)],lambda b:[])
        with self.assertRaises(ValueError):elevations([(0,0)],lambda b:[float("nan")])
    def test_thresholds(self):
        self.assertEqual(altitude_band(4000),"4000_to_under_6000")
        self.assertTrue(rising({"prior_ft":1500},4000))
        self.assertFalse(rising({"prior_ft":2000},6000))
        self.assertFalse(rising({"prior_ft":1999},4000))
    def test_orientation_and_prior(self):
        tip=datetime(2025,1,20,20,tzinfo=timezone.utc)
        a=game(1,tip-timedelta(hours=48),1,3,"Low","CA",10)
        b=game(2,tip-timedelta(hours=72),2,4,"High","CO",11)
        g=game(3,tip,1,2,"High","CO",11,65,75)
        resolve=lambda r:{"10":100,"11":5500}.get(r["venue_id"])
        m={"Season":"2025","Game_ID":"3","Home_Team":"Team 1","Away_Team":"Team 2",
           "Home_Spread":2.0,"Market_Total":145.0,"Home_Score":65.0,"Away_Score":75.0,
           "Actual_ATS_Margin":-8.0,"Predicted_ATS_Margin":-2.0}
        out=audit({2025:[a,b,g]},{"3":m},resolve,6)
        self.assertEqual(out["market_total_residual"]["all/rapid_ascent_72h"]["mean"],-5)
        self.assertEqual(out["ats_margin_ascending_team"]["all/ascent_vs_prior_high"]["mean"],-8)
        self.assertEqual(out["ats_v4_oof_residual"]["all/rapid_ascent_vs_prior_high"]["mean"],-6)
        self.assertEqual(last_elevation([(tip-timedelta(hours=48),a)],tip,resolve,6)["prior_ft"],100)
        self.assertIsNone(last_elevation([(tip-timedelta(hours=48),a)],tip,lambda r:None,6))

if __name__=="__main__":unittest.main()
