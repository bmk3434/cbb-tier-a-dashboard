import unittest
import numpy as np
from cbb_situational_challenger_backtest import vectors,fit,adjustments,grade,compare,backtest

class ChallengerTests(unittest.TestCase):
    def test_signed_features_and_missing(self):
        h={"target_ft":5500,"prior_ft":100,"miles":1100,"offset":2,"rest":24}
        a={"target_ft":5500,"prior_ft":5500,"miles":0,"offset":0,"rest":72}
        f=vectors(h,a,"true")
        self.assertEqual(f["totals"],[1,0,1,1,1])
        self.assertEqual(f["ats"],[-1,-1,-1.1,-1])
        self.assertEqual(vectors(a,h,"true")["ats"],[1,1,1.1,1])
        self.assertIsNone(vectors(h,None,"true"))
        self.assertIsNone(vectors(h,a,"unknown"))
    def test_ridge_shrinkage_and_fallback(self):
        rows=[{"x":[float(i%2)],"y":4*(i%2)+1,"p":0.0} for i in range(200)]
        beta=fit(rows,(0,))
        self.assertAlmostEqual(beta[0],4/3)
        delta=adjustments([{"x":[100]},{"x":None},{"x":[-100]}],(0,),beta,"totals")
        np.testing.assert_allclose(delta,[3,0,-3])
    def test_frozen_qualification_and_regulation(self):
        rows=[{"y":2,"line":4,"reg":-1},{"y":-2,"line":-4,"reg":-2},{"y":0,"line":4,"reg":0},{"y":4,"line":-4,"reg":4}]
        ats,_,_=grade(rows,np.array([1.75,-2,2,2]),"ats")
        self.assertEqual((ats["wins"],ats["losses"],ats["pushes"]),(2,0,1))
        total,_,_=grade(rows,np.array([2,-2,2,2]),"totals")
        self.assertEqual((total["wins"],total["losses"],total["pushes"]),(3,0,1))
        self.assertEqual(total["regulation"]["losses"],1)
    def test_chronological_coefficients(self):
        rows=[]
        for year in (2024,2025,2026):
            for i in range(200):
                x=i%2
                rows.append({"season":year,"x":[x,0,0,0,0],"y":(4 if year==2024 else 8 if year==2025 else 100)*x,
                             "p":0.0,"line":145,"reg":0})
        out=backtest(rows,"totals")
        first=out["2025"]["altitude"]
        second=out["2026"]["altitude"]
        self.assertAlmostEqual(first["coefficients"]["venue_4000plus"],4/3)
        self.assertAlmostEqual(second["coefficients"]["venue_4000plus"],3)
        self.assertEqual(second["baseline"]["n"],200)
        self.assertEqual(second["challenger"]["n"],200)

if __name__=="__main__":unittest.main()
