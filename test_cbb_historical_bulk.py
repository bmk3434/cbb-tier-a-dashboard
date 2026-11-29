import contextlib
import io
import json
import unittest
from datetime import date,timedelta
from unittest.mock import patch
from cbb_historical_bulk import SEASONS,windows,validate_saved,collect
from cbb_historical_schedule import FIELDS,csv_bytes

class BulkTests(unittest.TestCase):
    def test_contiguous_dates_and_pilot_reuse(self):
        n=0
        for season in SEASONS:
            dates=list(windows(season))
            n+=len(dates)
            self.assertEqual(dates[0][0],f"{season-1}-10-15")
            self.assertEqual(dates[-1][1],f"{season}-04-30")
            for i,(first,last) in enumerate(dates):
                self.assertLess((date.fromisoformat(last)-date.fromisoformat(first)).days,14)
                if i:
                    self.assertEqual(date.fromisoformat(first),date.fromisoformat(dates[i-1][1])+timedelta(days=1))
        self.assertLessEqual(n,60)
        self.assertIn(("2025-11-03","2025-11-16"),list(windows(2026)))
    def row(self):
        r=dict.fromkeys(FIELDS,"")
        r.update(game_id="42",season="2026",start_utc="2025-11-03T22:00:00+00:00",home_team_id="1",
                 away_team_id="2",home_score="80",away_score="72",status="final")
        return r
    def test_saved_validation(self):
        args=(2026,"2025-11-03","2025-11-16")
        self.assertEqual(validate_saved(csv_bytes([self.row()]),*args),[self.row()])
        self.assertEqual(validate_saved(csv_bytes([]),*args),[])
        for rows in ([self.row(),self.row()],[{**self.row(),"home_score":"72"}],
                     [{**self.row(),"start_utc":"2025-11-18T22:00:00+00:00"}]):
            with self.assertRaises(ValueError):
                validate_saved(csv_bytes(rows),*args)
    @patch("cbb_historical_bulk.time.sleep")
    @patch("cbb_historical_bulk.request")
    @patch("cbb_historical_bulk.fetch_batch",return_value=[])
    @patch("cbb_historical_bulk.existing_batch")
    def test_resume_and_budget(self,existing,fetch,request,sleep):
        existing.side_effect=lambda token,s,f,l: [self.row()] if f=="2025-11-03" else None
        buf=io.StringIO()
        with contextlib.redirect_stdout(buf):
            collect("token","key",(2026,),"1","1",2)
        self.assertEqual(fetch.call_count,2)
        self.assertEqual(request.call_count,2)
        summary=json.loads(buf.getvalue().splitlines()[-1].split(" ",1)[1])
        self.assertEqual(summary["reused"],1)
        self.assertEqual(summary["unique_games"],1)
        self.assertEqual(summary["empty_response"],2)
        self.assertFalse(summary["all_windows_archived"])
    @patch("cbb_historical_bulk.fetch_batch")
    @patch("cbb_historical_bulk.existing_batch",return_value=None)
    def test_zero_budget_no_provider(self,existing,fetch):
        with contextlib.redirect_stdout(io.StringIO()):
            collect("token","key",(2026,),"1","1",0)
        fetch.assert_not_called()

if __name__=="__main__":
    unittest.main()
