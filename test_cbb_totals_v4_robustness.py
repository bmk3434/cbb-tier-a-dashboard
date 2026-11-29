import unittest
import numpy as np
from cbb_totals_v4_robustness import card,transition,residualize,team_controls,paired_day_bootstrap,parity

class RobustnessTests(unittest.TestCase):
    def rows(self):
        return [{"y":2,"reg":1,"day":"2025-01-01"},{"y":-.5,"reg":-.5,"day":"2025-01-02"},
                {"y":0,"reg":None,"day":"2025-01-02"},{"y":-3,"reg":-3,"day":"2025-01-03"}]
    def test_adverse_lines_and_prices(self):
        out=card(self.rows(),np.array([2.5,-2.1,2.,-3.]))
        self.assertEqual(out["official"]["wins"],3)
        self.assertEqual(out["official"]["pushes"],1)
        self.assertEqual(out["regulation"]["n"],3)
        stress=out["line_stress"]["0.5"]
        self.assertEqual(stress["fixed_card"]["official"]["wins"],2)
        self.assertEqual(stress["fixed_card"]["official"]["pushes"],1)
        self.assertEqual(stress["fixed_card"]["official"]["losses"],1)
        self.assertEqual(stress["requalify_fixed_predicted_total"]["official"]["n"],2)
        self.assertLess(out["price_stress"]["120"]["roi"],out["price_stress"]["110"]["roi"])
        self.assertEqual(out["edge_bands"]["2_to_2.5"]["official"]["n"],2)
    def test_transition(self):
        p=np.array([2.5,-2.1,0.,-3.]);q=np.array([2.5,0.,2.,3.])
        out=transition(self.rows(),p,q)
        self.assertEqual(out["retained_same_side"]["official"]["wins"],1)
        self.assertEqual(out["added"]["official"]["pushes"],1)
        self.assertEqual(out["removed"]["official"]["wins"],1)
        self.assertEqual(out["flipped_original"]["official"]["wins"],1)
        self.assertEqual(out["flipped_challenger"]["official"]["losses"],1)
    def test_team_controls(self):
        h=np.tile(np.repeat([0,1,2,3],4),20)
        a=np.tile([0,1,2,3],80)
        x=np.tile([0,1,1,0,1,0,0,1,1,1,0,0,0,0,1,1],20)
        z=np.tile([0,0,1,0,1,0,0,0,0,1,0,0,0,0,0,1],20)
        y=3*x+2*z+5*h-4*a
        r,_,ok=residualize(np.column_stack([x,z,y]),[h,a])
        self.assertTrue(ok)
        np.testing.assert_allclose(np.linalg.lstsq(r[:,:2],r[:,2],rcond=None)[0],[3,2],atol=1e-8)
        rows=[{"x":[int(i>=2),int(i==3),0,0,0],"y":float(i),"p":0.,"gid":str(j)} for j,i in enumerate(h)]
        meta={str(j):{"home":str(i),"away":str(a[j]),"month":"2025-01","neutral":"false"} for j,i in enumerate(h)}
        out=team_controls(rows,meta)
        self.assertEqual(out["rank"],0)
        self.assertIsNone(out["team_role_month_neutral_fixed_effect_coefficients"])
    def test_bootstrap_identical(self):
        p=np.array([2.5,-2.1,2.,-3.])
        out=paired_day_bootstrap(self.rows(),p,p,100)
        self.assertEqual(out["incremental_profit_95pct_block_interval"],[0,0])
        self.assertEqual(out["mse_improvement_95pct_block_interval"],[0,0])
    def test_parity_rejects_mismatch(self):
        p=np.array([2.5,-2.1,2.,-3.])
        with self.assertRaises(ValueError):parity(self.rows(),p,{"n":100})
if __name__=="__main__":unittest.main()
