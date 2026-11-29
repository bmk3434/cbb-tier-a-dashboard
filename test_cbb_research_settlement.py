import base64
import csv
import io
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch
from cbb_research_settlement import (
    score_row, merge_day, settle_day, expected_games, fetch_games, csv_bytes, main, PT
)

DAY = "2026-11-28"
TEAMS = ("Home", "Away")
GAME = dict(id=1, homeTeam="Home", awayTeam="Away", status="final",
            homePoints=80, awayPoints=75,
            homePeriodPoints=[40,40], awayPeriodPoints=[35,40])


class SettlementTests(unittest.TestCase):
    def test_final_and_regulation(self):
        row = score_row(DAY,"1",TEAMS,GAME)
        self.assertEqual((row["status"],row["home_score"],row["away_score"]),("final","80","75"))
        self.assertEqual((row["regulation_home"],row["regulation_away"],row["went_overtime"]),("80","75","false"))

    def test_overtime_and_bad_periods(self):
        ot = {**GAME,"homePeriodPoints":[35,35,10],"awayPeriodPoints":[32,38,5]}
        row = score_row(DAY,"1",TEAMS,ot)
        self.assertEqual((row["regulation_home"],row["regulation_away"],row["went_overtime"]),("70","70","true"))
        for hp in ([30,40],None,[40,40,0],[40,"40"]):
            row = score_row(DAY,"1",TEAMS,{**GAME,"homePeriodPoints":hp})
            self.assertEqual(row["status"],"final")
            self.assertEqual(row["regulation_status"],"unavailable")
            self.assertEqual(row["regulation_home"],"")

    def test_live_cancelled_missing_orientation_invalid(self):
        for g,status in [(None,"missing"),({**GAME,"status":"in_progress"},"in_progress"),
                         ({**GAME,"status":"postponed"},"postponed"),({**GAME,"status":"cancelled"},"cancelled"),
                         ({**GAME,"homeTeam":"Away","awayTeam":"Home"},"review"),
                         ({**GAME,"homePoints":75},"review"),({**GAME,"awayPoints":None},"review")]:
            row = score_row(DAY,"1",TEAMS,g)
            self.assertEqual(row["status"],status)
            self.assertEqual(row["home_score"],"")

    def test_preserve_verified_and_accept_corrected_final(self):
        old = score_row(DAY,"1",TEAMS,GAME)
        for g in (None,{**GAME,"status":"in_progress"},{**GAME,"homePeriodPoints":None}):
            self.assertEqual(merge_day(DAY,{"1":TEAMS},{"1":g},{"1":old}),[old])
        corrected = {**GAME,"homePoints":81,"homePeriodPoints":[40,41]}
        rows = merge_day(DAY,{"1":TEAMS},{"1":corrected},{"1":old})
        self.assertEqual(rows[0]["home_score"],"81")
        with self.assertRaises(ValueError):
            merge_day(DAY,{}, {}, {"1":old})

    def test_snapshot_dedup_and_csv_includes_passes(self):
        raw = b"Game_Date,Game_ID,Home_Team,Away_Team,Actionable\n2026-11-28,1,Home,Away,False\n"
        obj = {"encoding":"base64","sha":"x","content":base64.b64encode(raw).decode()}
        listing = [{"type":"file","name":"1-1.csv"},{"type":"file","name":"1-2.csv"}]
        with patch("cbb_research_settlement.read_contents",side_effect=[listing,obj,obj]):
            self.assertEqual(expected_games("token",DAY),{"1":TEAMS})
        rows=merge_day(DAY,{"1":TEAMS,"2":("Other","Opponent")},{"1":GAME},{})
        self.assertEqual(len(rows),2)
        self.assertEqual(rows[1]["status"],"missing")

    def test_private_write_idempotent_and_sha_guard(self):
        prior = score_row(DAY,"1",TEAMS,GAME)
        obj = {"encoding":"base64","sha":"old","content":base64.b64encode(csv_bytes([prior])).decode()}
        with patch("cbb_research_settlement.read_contents",return_value=obj), patch("cbb_research_settlement.request") as req:
            settle_day("token",DAY,{"1":TEAMS},{"1":GAME})
            req.assert_not_called()
            settle_day("token",DAY,{"1":TEAMS},{"1":{**GAME,"homePoints":81,"homePeriodPoints":[40,41]}})
            self.assertEqual(req.call_args.args[1],"PUT")
            self.assertEqual(req.call_args.args[2],"/contents/results/"+DAY+".csv")
            self.assertEqual(req.call_args.args[3]["sha"],"old")

    def test_refuse_public_destination(self):
        with patch.dict("os.environ",{"CBB_RESEARCH_TOKEN":"test","CBBD_API_KEY":"test"}), patch("sys.argv",["settlement","--date",(datetime.now(PT).date()-timedelta(days=1)).isoformat()]), patch("cbb_research_settlement.request",return_value={"full_name":"bmk3434/cbb-research-data","private":False,"default_branch":"main"}), patch("cbb_research_settlement.fetch_games") as fetch:
            self.assertEqual(main(),1)
            fetch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
