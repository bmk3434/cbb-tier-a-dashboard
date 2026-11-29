import base64
import unittest
from datetime import datetime, timezone, timedelta
from unittest.mock import patch
from urllib.error import HTTPError
from cbb_market_history import collect, batch_bytes, validate, summarize, movement, export, DEST

DAY="2026-11-28"
AT=datetime(2026,11,28,16,tzinfo=timezone.utc)
GAME=dict(gameId=1,startDate="2026-11-28T23:00:00Z",homeTeam="Home",awayTeam="Away",
          lines=[dict(provider="Draft Kings",spread=-4.5,overUnder=145.5,spreadOpen=-3,overUnderOpen=144,homeMoneyline=-180,awayMoneyline=150),
                 dict(provider="Bovada",spread=-5,overUnder=147,overUnderOpen=146),
                 dict(provider="Totals only",overUnder=146)])


class MarketTests(unittest.TestCase):
    def test_all_books_no_mutation_and_opening(self):
        from copy import deepcopy
        prior=deepcopy(GAME)
        rows,rejected,conflicts=collect([GAME],DAY,AT)
        self.assertEqual(GAME,prior)
        self.assertEqual((len(rows),rejected,conflicts),(3,0,0))
        self.assertEqual(validate(batch_bytes(rows),DAY),rows)
        summary=summarize(rows)[0]
        self.assertEqual((summary["lowest_total"],summary["highest_total"],summary["total_range"]),(145.5,147,1.5))
        self.assertEqual(summary["raw_spread_range"],.5)
        dk=next(r for r in rows if r["provider_key"]=="draftkings")
        self.assertEqual(dk["home_moneyline"],"-180")
        self.assertEqual(dk["quote_timestamp_status"],"provider_timestamp_unavailable")
        changed={**dk,"observed_at_utc":(AT+timedelta(hours=1)).isoformat(),"total":"146.5"}
        m=movement([changed,dk])
        self.assertEqual((m[0]["total_from_open"],m[1]["total_from_previous"]),(1.5,1))
        self.assertIsNone(m[0]["total_from_previous"])

    def test_conflicts_post_tip_and_invalid(self):
        dup={**GAME,"lines":[*GAME["lines"],{**GAME["lines"][0],"provider":"DraftKings","spread":-9}]}
        rows,_,conflicts=collect([dup],DAY,AT)
        self.assertEqual(conflicts,1)
        self.assertEqual(len(rows),2)
        self.assertFalse(collect([GAME],DAY,AT+timedelta(hours=7))[0])
        self.assertFalse(collect([{**GAME,"startDate":"2026-11-28T23:00:00"}],DAY,AT)[0])
        self.assertFalse(collect([{**GAME,"lines":[{"provider":"x","overUnder":float("nan"),"homeMoneyline":0}]}],DAY,AT)[0])
        late={**rows[0],"observed_at_utc":"2026-11-29T00:00:00+00:00"}
        with self.assertRaises(ValueError):
            validate(batch_bytes([late]),DAY)

    def test_private_only_immutable(self):
        data=batch_bytes(collect([GAME],DAY,AT)[0])
        repo=dict(full_name=DEST,private=True,default_branch="main")
        with patch("cbb_market_history.request",return_value={**repo,"private":False}) as req:
            with self.assertRaises(ValueError):
                export("x",DAY,"123","1",data)
            self.assertEqual(req.call_count,1)
        with patch("cbb_market_history.request",side_effect=[repo,{"encoding":"base64","content":base64.b64encode(data).decode()}]):
            self.assertEqual(export("x",DAY,"123","1",data),("already_saved",3))
        with patch("cbb_market_history.request",side_effect=[repo,HTTPError("https://api.github.com",404,"missing",{},None),{}]) as req:
            self.assertEqual(export("x",DAY,"123","1",data),("saved",3))
            self.assertEqual(req.call_args.args[2],"/contents/market_snapshots/"+DAY+"/123-1.csv")


if __name__=="__main__":
    unittest.main()
