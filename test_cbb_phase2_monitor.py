import unittest,tempfile,csv
from datetime import datetime,timezone
from cbb_phase2_monitor import risk_report,drift_report,market_report
from cbb_market_history import capture
from pathlib import Path
from cbb_prospective_validation import eligible,add_rows,settle,summarize,report,VERSION
class MonitorTests(unittest.TestCase):
    def test_day_blocks_and_drift(self):
        rows=[dict(gid=str(i),date=f"2026-11-{i%15+1:02d}",market="Totals",side="Over",result="W" if i%2 else "L",edge=2,profit=1 if i%2 else -1.1) for i in range(45)]
        rows.append({**rows[0],"market":"ATS"})
        a=risk_report(rows)
        self.assertEqual(a["overlapping_games"],1)
        self.assertEqual(a["simulation"]["paths"],2000)
        self.assertEqual(a,risk_report(rows))
        self.assertIn("season_direction_concentration",drift_report(rows,datetime(2026,12,6,tzinfo=timezone.utc))["models"]["Totals"]["flags"])
    def test_market_age_and_single_upstream(self):
        now=datetime(2026,12,7,1,tzinfo=timezone.utc);day="2026-12-06"
        from datetime import timedelta
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            game=dict(gameId=1,startDate="2026-12-07T02:00:00Z",homeTeam="H",awayTeam="A",lines=[dict(provider="DraftKings",spread=-4,overUnder=140),dict(provider="Bovada",spread=-4,overUnder=141)])
            capture(root/("market_"+day+".csv"),[game],day,now-timedelta(minutes=16))
            row=dict(Game_ID="1",Home_Team="H",Away_Team="A",Start_UTC=game["startDate"],Provider="DraftKings",Market_Total="140")
            with (root/("all_scored_"+day+".csv")).open("w",newline="") as f:
                w=csv.DictWriter(f,fieldnames=row.keys());w.writeheader();w.writerow(row)
            a=market_report(root,day,now)
            self.assertEqual(a["status"],"REVIEW")
            self.assertEqual(a["counts"]["multi_total_games"],1)
            self.assertEqual(a["counts"]["response_age_over_15m"],1)
            self.assertEqual(a["independent_feed_count"],1)
    def test_first_eligible_paired_and_no_lookahead(self):
        now=datetime(2026,12,7,1,tzinfo=timezone.utc)
        s=dict(Game_ID="1",Game_Date="2026-12-06",Start_UTC="2026-12-07T02:00:00Z",Quote_Observed_UTC="2026-12-07T00:55:00.5Z",Run_Timestamp_PT="2026-12-07T00:55:00Z",Provider_Status="FROZEN_PRIORITY",Venue_Verified="true",QC_Status="OK_NON_NEUTRAL",KP_Location="Home",Home_Team="H",Away_Team="A",Home_Spread="-4",V4_Predicted_ATS_Edge="2",Market_Total="140",Totals_Predicted_Edge="3",Totals_QC_Status="OK_TOTAL")
        self.assertIsNotNone(eligible(s,now))
        self.assertIsNone(eligible(s,datetime(2026,12,7,2,tzinfo=timezone.utc)))
        l=dict(version=VERSION,day=s["Game_Date"],entries={})
        self.assertEqual(add_rows(l,[s],now)["new"],1)
        self.assertEqual(add_rows(l,[{**s,"V4_Predicted_ATS_Edge":"9"}],now)["already_frozen"],1)
        g=dict(id=1,homeTeam="H",awayTeam="A",startDate=s["Start_UTC"],startTimeTbd=False,status="final",homePoints=74,awayPoints=68)
        settle(l,{"1":g},datetime(2026,12,7,5,tzinfo=timezone.utc))
        a=report({l["day"]:summarize(l)})
        self.assertEqual(a["models"]["ats"]["model_rmse"],0)
        self.assertEqual(a["models"]["ats"]["market_rmse"],2)
        self.assertEqual(a["models"]["totals"]["n"],1)
if __name__=="__main__":unittest.main()
