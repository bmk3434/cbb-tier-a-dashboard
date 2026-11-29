import unittest
from datetime import date
from cbb_historical_schedule import day_range, normalize, coverage, csv_bytes

class HistoryPilotTests(unittest.TestCase):
    def test_validated_dates_and_limit(self):
        s,lo,hi=day_range("2025-11-03","2025-11-16",date(2026,11,28))
        self.assertEqual(s,2026)
        self.assertEqual((hi-lo).days,14)
        for first,last in [("2025-11-01","2025-11-16"),("2026-11-27","2026-11-28"),("2025-06-30","2025-07-01")]:
            with self.assertRaises(ValueError):
                day_range(first,last,date(2026,11,28))
    def test_final_and_non_d1_kept_without_fake_availability(self):
        s,lo,hi=day_range("2025-11-03","2025-11-16",date(2026,11,28))
        g=dict(id=1,homeTeamId=2,awayTeamId=3,season=s,startDate="2025-11-04T00:00:00Z",
               homeTeam="A",awayTeam="B",homeConference="X",awayConference=None,startTimeTbd=False,
               status="final",homePoints=80,awayPoints=75,homePeriodPoints=[35,35,10],
               awayPeriodPoints=[30,40,5],venueId=4,neutralSite=True)
        rows=normalize([g],s,lo,hi,"2026-11-28T22:00:00Z")
        self.assertEqual(rows[0]["went_overtime"],"true")
        self.assertEqual(rows[0]["regulation_home"],70)
        self.assertEqual(rows[0]["final_observed_utc"],"")
        self.assertEqual(rows[0]["venue_verified"],"false")
        self.assertEqual(coverage(rows)["non_d1_conference_missing"],1)
        self.assertTrue(csv_bytes(rows).startswith(b"game_id,"))
        for data in ([g,g],[],[g]*3000,[{**g,"startDate":"2025-11-20T00:00:00Z"}]):
            with self.assertRaises(ValueError):
                normalize(data,s,lo,hi,"2026-11-28T22:00:00Z")
        bad=normalize([{**g,"homePoints":75}],s,lo,hi,"2026-11-28T22:00:00Z")[0]
        self.assertEqual(bad["status"],"review")
        self.assertEqual(bad["home_score"],"")
if __name__=="__main__":
    unittest.main()
