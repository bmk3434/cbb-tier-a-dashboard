import copy
import unittest
from datetime import datetime,timezone,timedelta
from cbb_evening_settlement import apply_public,verified_row,shadow_rows,choose_backfill,research_pending_days

class EveningTests(unittest.TestCase):
    def setUp(self):
        self.tip="2026-12-02T01:00:00+00:00"
        self.now=datetime(2026,12,2,5,tzinfo=timezone.utc)
        self.day="2026-12-01"
        self.p=dict(game_id="1",game_date=self.day,home_team="H",away_team="A",start_utc=self.tip,
                    first_actionable_pt="2026-12-01T08:00:00-08:00",entry_total=138.5,bet_side="Over",
                    snapshots=[{"market_total":136.5}],entry_edge=2.04,result=None)
        self.g=dict(id=1,homeTeam="H",awayTeam="A",startDate=self.tip,startTimeTbd=False,
                    status="final",homePoints=75,awayPoints=65,homePeriodPoints=[35,40],awayPeriodPoints=[30,35])
    def state(self):
        return dict(plays={},totals_plays={"1":copy.deepcopy(self.p)},totals_v2_plays={},totals_v3_plays={},
                    last_updated_pt="2026-12-01T08:00:00-08:00",runs=[{"date":self.day}],status="OK")
    def test_final_keeps_market_provenance(self):
        s=self.state();apply_public(s,{"1":self.g},self.now,{self.day})
        p=s["totals_plays"]["1"]
        self.assertEqual(p["result"],"W")
        self.assertEqual(p["regulation_result"],"W")
        self.assertEqual(p["entry_total"],138.5)
        self.assertEqual(p["snapshots"],self.p["snapshots"])
        self.assertEqual(s["last_updated_pt"],"2026-12-01T08:00:00-08:00")
        self.assertEqual(s["runs"],[{"date":self.day}])
        self.assertEqual(s["combined_summary"]["wins"],1)
        self.assertEqual(s["last_settlement_pt"],self.now.astimezone(__import__("cbb_research_settlement").PT).isoformat(timespec="seconds"))
    def test_nonfinal_wrong_identity_reschedule_and_tbd(self):
        for change in ({"status":"in_progress"},{"homeTeam":"A","awayTeam":"H"},{"startDate":"2026-12-02T02:00:00+00:00"},{"startTimeTbd":True},{"homePoints":65}):
            s=self.state();apply_public(s,{"1":{**self.g,**change}},self.now,{self.day})
            self.assertIsNone(s["totals_plays"]["1"]["result"])
    def test_correct_final_and_preserve_on_missing(self):
        s=self.state();apply_public(s,{"1":self.g},self.now,{self.day})
        apply_public(s,{},self.now,{self.day})
        self.assertEqual(s["totals_plays"]["1"]["result"],"W")
        corrected={**self.g,"homePoints":71,"homePeriodPoints":[]}
        apply_public(s,{"1":corrected},self.now+timedelta(hours=1),{self.day})
        self.assertEqual(s["totals_plays"]["1"]["result"],"L")
        self.assertIsNone(s["totals_plays"]["1"]["regulation_result"])
    def test_ats_and_ot(self):
        s=self.state();s["plays"]["1"]={**self.p,"entry_line":5.5,"bet_side":"Away"}
        g={**self.g,"homePoints":75,"awayPoints":70,"homePeriodPoints":[30,35,10],"awayPeriodPoints":[35,30,5]}
        apply_public(s,{"1":g},self.now,{self.day})
        self.assertEqual(s["plays"]["1"]["result"],"W")
        self.assertEqual(s["totals_plays"]["1"]["result"],"W")
        self.assertEqual(s["totals_plays"]["1"]["regulation_result"],"L")
        self.assertTrue(s["totals_plays"]["1"]["ot_assisted_win"])
    def test_shadow_uses_final_and_preserves_tip(self):
        l={"entries":{"v4:1":{"gid":"1","day":self.day,"home":"H","away":"A","tip":self.tip}}}
        rows=shadow_rows(l,{"1":self.g},self.now,{self.day})
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["final_observed_utc"],self.now.isoformat())
        self.assertEqual(shadow_rows(l,{"1":{**self.g,"status":"in_progress"}},self.now,{self.day}),[])

    def test_quarantined_game_does_not_block_unrelated_final(self):
        s=self.state()
        s["totals_plays"]["1"]["schedule_hold"]=True
        s["totals_plays"]["2"]={**self.p,"game_id":"2"}
        counts=apply_public(s,{"1":self.g,"2":{**self.g,"id":2}},self.now,{self.day})
        self.assertEqual(counts["schedule_review"],1)
        self.assertIsNone(s["totals_plays"]["1"]["result"])
        self.assertEqual(s["totals_plays"]["2"]["result"],"W")
    def test_research_only_work_and_bounded_backfill(self):
        from datetime import date
        today=date(2026,12,7);recent=[today-timedelta(days=i) for i in (2,1,0)]
        state={"prospective_validation_days":{"2026-12-01":{"pending":3},"2026-12-02":{"pending":2}}}
        p={"2026-12-07":{"entries":{"1":{"day":"2026-12-07","status":"pending"}}}}
        a={"entries":{"2":{"day":"2026-12-04","status":"review"}}}
        days=research_pending_days(state,recent,p,a,None)
        self.assertEqual(days,{"2026-12-01","2026-12-02","2026-12-04","2026-12-07"})
        self.assertEqual(choose_backfill(state,days,today,recent),date(2026,12,1))
        state["research_backfill"].update(last_attempt_day=today.isoformat(),attempts={"2026-12-01":today.isoformat()})
        self.assertIsNone(choose_backfill(state,days,today,recent))
        tomorrow=today+timedelta(days=1)
        self.assertEqual(choose_backfill(state,days,tomorrow,[tomorrow-timedelta(days=i) for i in (2,1,0)]),date(2026,12,2))
if __name__=="__main__":unittest.main()
