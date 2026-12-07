import copy,json,tempfile,unittest
from pathlib import Path
from datetime import date,datetime,timezone
from cbb_history_integrity import bounds,envelope,read,audit
from cbb_ledger_integrity import load_pair,preserve,validate
class Integrity(unittest.TestCase):
    def test_pacific_and_checksum(self):
        day=date(2026,12,5);now=datetime(2026,12,6,15,tzinfo=timezone.utc)
        lo,hi=bounds(day,day)
        self.assertEqual(lo.isoformat(),"2026-12-05T08:00:00+00:00")
        self.assertEqual(hi.isoformat(),"2026-12-06T07:59:59+00:00")
        row=dict(gameId=1,teamId=2,season=2027,startDate="2026-12-06T03:00:00Z",teamStats={"points":{"total":70}},opponentStats={"points":{"total":68}})
        a=envelope([row,row],day,day,2027,now);self.assertEqual(len(a["rows"]),1)
        self.assertEqual(audit(a["rows"])["rows_with_missing_or_invalid_fields"],1)
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"x";p.write_text(json.dumps(a));self.assertEqual(read(p,day,day,2027,now),[row])
            a["rows"][0]["teamId"]=3;p.write_text(json.dumps(a))
            with self.assertRaises(ValueError):read(p,day,day,2027,now)
        with self.assertRaises(ValueError):envelope([row,{**row,"teamStats":{}}],day,day,2027,now)
    def test_overnight_refresh(self):
        day=date(2026,12,5);early=datetime(2026,12,6,9,tzinfo=timezone.utc);late=datetime(2026,12,6,15,tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"x";p.write_text(json.dumps(envelope([],day,day,2027,early)))
            with self.assertRaises(ValueError):read(p,day,day,2027,late)
    def test_ledger_fails_closed_and_preserves(self):
        p=dict(game_id="1",game_date="2026-12-06",home_team="H",away_team="A",start_utc="2026-12-07T02:00:00Z",first_actionable_pt="2026-12-07T01:00:00Z",entry_line=5.5,bet_team="A",bet_side="Away",snapshots=[])
        s=dict(version=4,runs=[],plays={"1":p},totals_plays={},totals_v2_plays={},totals_v3_plays={})
        validate(s)
        with tempfile.TemporaryDirectory() as d:
            a,b=Path(d)/"a",Path(d)/"b";a.write_text(json.dumps(s));b.write_text(json.dumps(s));self.assertEqual(load_pair(a,b),s)
            b.write_text("{")
            with self.assertRaises(ValueError):load_pair(a,b)
        q=copy.deepcopy(s);q["plays"]["1"]["entry_line"]=6
        with self.assertRaises(ValueError):preserve(s,q)
        q=copy.deepcopy(s);q["plays"]["1"]["bet_team"]="H"
        with self.assertRaises(ValueError):validate(q)
    def test_committed_state_pair(self):
        root=Path(__file__).resolve().parent
        state=load_pair(root/"data/state.json",root/"site/data/state.json")
        self.assertGreater(len(state["runs"]),0)
        preserve(state,copy.deepcopy(state))
if __name__=="__main__":unittest.main()
