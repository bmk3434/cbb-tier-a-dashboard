import os
import tempfile
import unittest
from unittest.mock import patch
from cbb_qualification_funnel import audit_models,build_report,write_report,read_report

class FunnelTests(unittest.TestCase):
    def row(self,**changes):
        return dict({"V4_Edge":2.0,"Bet_Spread":4.0,"Actionable":True,"Tier":"A",
                     "Provider_Status":"FROZEN_PRIORITY","Venue_Verified":True,"QC_Status":"OK_NON_NEUTRAL",
                     "Market_Total":145,"Totals_Edge":2.0,"Totals_Qualified":True,"Totals_Actionable":True,
                     "Totals_V2_Edge":1.5,"Totals_V2_Qualified_Shadow":False,"Totals_V2_Trackable_Shadow":False,
                     "Totals_V3_Edge":2.5,"Totals_V3_Qualified_Shadow":True,"Totals_V3_Trackable_Shadow":True},**changes)
    def test_counts_reconcile_and_shadow_stays_shadow(self):
        rows=[self.row(),self.row(Actionable=False,Tier="",V4_Edge=1.2,Bet_Spread=3.5)]
        r=build_report("2026-12-06",{"line_games":5,"already_started":2,"no_spread":1},rows,5)
        self.assertEqual(r["unaccounted_rows"],0)
        for g in r["models"].values(): self.assertEqual(sum(g["primary_reason"].values()),2)
        a=r["models"]["ats_v4"]
        self.assertEqual(a["actionable_or_trackable"],1)
        self.assertEqual(a["near_miss_within_one_point"],1)
        self.assertEqual(a["overlapping_reasons"]["underdog_below_4"],1)
        self.assertTrue(r["models"]["totals_v3_shadow"]["shadow_only"])
    def test_qc_and_provider_holds_never_near_miss(self):
        rows=[self.row(V4_Edge=1.2,Actionable=False,Tier="",Venue_Verified=False,QC_Status="HOLD"),
              self.row(V4_Edge=2,Actionable=False,Tier="A-PROVISIONAL",Provider_Status="OTHER",QC_Status="OK_NON_NEUTRAL; REVIEW_PROVIDER")]
        g=audit_models(rows)["ats_v4"]
        self.assertEqual(g["near_miss_within_one_point"],0)
        self.assertEqual(g["primary_reason"],{"edge_below_threshold":1,"provider_not_frozen":1})
        self.assertEqual(g["overlapping_reasons"]["venue_unverified"],1)
    def test_missing_total_and_nonfinite_edge(self):
        r=self.row(Market_Total=None,Totals_Edge=float("nan"),Totals_Actionable=False,Totals_Qualified=False)
        self.assertEqual(audit_models([r])["totals_v1"]["primary_reason"],{"missing_market_total":1})
    def test_actual_flag_authoritative_disagreement_visible(self):
        a=audit_models([self.row(Actionable=True,V4_Edge=0)])["ats_v4"]
        self.assertEqual(a["actionable_or_trackable"],1)
        self.assertEqual(a["flag_disagreements"],1)
    def test_status_no_games_and_stale_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ,{"GITHUB_RUN_ID":"123","GITHUB_RUN_ATTEMPT":"1"}):
                r=write_report(tmp,"2026-12-06",{},[],0,"NO_GAMES")
                self.assertEqual(r["models"],{})
                self.assertEqual(read_report(tmp,"2026-12-06")["status"],"NO_GAMES")
            with patch.dict(os.environ,{"GITHUB_RUN_ID":"124"}):
                self.assertEqual(read_report(tmp,"2026-12-06")["status"],"INVALID_OR_STALE_AUDIT")
if __name__=="__main__": unittest.main()
