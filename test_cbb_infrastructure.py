import copy,tempfile,unittest
from pathlib import Path
from cbb_input_sensitivity import partition,sensitivity,finish
from cbb_restore_drill import restore_to_scratch
from cbb_public_file_guard import risky_path,PATTERNS
class Infrastructure(unittest.TestCase):
    def test_missing_trace_and_sensitivity(self):
        row={"teamId":1,"gameId":2,"startDate":"2026-12-07T00:00:00Z","teamStats":{"points":{"total":70}},"opponentStats":{"points":{"total":65}}}
        clean,ids,r=partition([row])
        self.assertEqual(ids,{"1"});self.assertEqual(clean,[]);self.assertEqual(r["affected_last5_teams"],1)
        sensitivity(r,"ats",2,-1,True,False)
        self.assertEqual(finish(r)["ats"]["qualification_flips"],1)
    def test_restore_refuses_rollback(self):
        p=dict(game_id="1",game_date="2026-12-07",home_team="H",away_team="A",start_utc="2026-12-08T02:00:00Z",first_actionable_pt="2026-12-07T23:00:00Z",entry_total=140,bet_side="Over",snapshots=[])
        s=dict(version=4,runs=[],plays={},totals_plays={"1":p},totals_v2_plays={},totals_v3_plays={})
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(restore_to_scratch(s,s,d),s)
            bad=copy.deepcopy(s);bad["totals_plays"].clear()
            with self.assertRaises(ValueError):restore_to_scratch(bad,s,d)
    def test_public_guard(self):
        for p in ("site/actual_wagers/tickets.csv","cache/foo.json",".env.local","site/private.pem"):self.assertTrue(risky_path(p))
        self.assertFalse(risky_path("site/data/state.json"))
        self.assertTrue(any(p.search(("gh"+"p_"+"x"*36).encode()) for p in PATTERNS))
if __name__=="__main__":unittest.main()
