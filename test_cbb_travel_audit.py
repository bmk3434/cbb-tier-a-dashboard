import unittest
import io
import zipfile
from datetime import datetime,timedelta,timezone
from cbb_travel_audit import places,resolver,leg,bucket,audit

def game(gid,t,h,a,city,state,vid,hs=70,aw=60):
    return dict(game_id=str(gid),start_utc=t.isoformat(),home_team_id=str(h),away_team_id=str(a),
                home_team="Team "+str(h),away_team="Team "+str(a),home_score=str(hs),away_score=str(aw),
                status="final",start_time_tbd="false",went_overtime="false",neutral_site_source="true",
                venue_id=str(vid),city=city,state=state)

class TravelTests(unittest.TestCase):
    def test_gazetteer_and_ambiguous_city(self):
        b=io.BytesIO()
        with zipfile.ZipFile(b,"w") as z:
            z.writestr("test.txt","USPS|NAME|INTPTLAT|INTPTLONG   \nNY|New York city|40.7|-74\nNV|Las Vegas city|36.2|-115.1\nNV|Duplicate town|36|-115\nNV|Duplicate CDP|37|-116\n")
        p=places(b.getvalue())
        self.assertEqual(p[("NY","newyork")],(40.7,-74))
        self.assertNotIn(("NV","duplicate"),p)

    def test_distance_offset_market_orientation(self):
        tip=datetime(2025,1,20,20,tzinfo=timezone.utc)
        a=game(1,tip-timedelta(hours=24),1,3,"Las Vegas","NV",10)
        b=game(2,tip-timedelta(hours=72),2,4,"New York","NY",11)
        target=game(3,tip,1,2,"New York","NY",11,65,75)
        rows=[a,b,target]
        coords={("NV","lasvegas"):(36.2,-115.1),("NY","newyork"):(40.7,-74)}
        tz=lambda lng,lat:"America/Los_Angeles" if lng<-100 else "America/New_York"
        resolve=resolver(rows,coords,tz)
        f=leg([(tip-timedelta(hours=24),a)],tip,target,resolve,6)
        self.assertGreater(f["miles"],2000)
        self.assertEqual(f["offset"],3)
        self.assertEqual(bucket(f["miles"]),"1000_plus")
        m={"Season":"2025","Game_ID":"3","Home_Team":"Team 1","Away_Team":"Team 2",
           "Home_Spread":2.0,"Market_Total":145.0,"Home_Score":65.0,"Away_Score":75.0,
           "Actual_ATS_Margin":-8.0,"Predicted_ATS_Margin":-2.0}
        out=audit({2025:rows},{"3":m},resolve,6)
        self.assertEqual(out["market_total_residual"]["all/max_leg/1000_plus"]["mean"],-5)
        self.assertEqual(out["ats_margin_travel_disadvantaged_side"]["all/east_2plus_vs_no_shift"]["mean"],-8)
        self.assertEqual(out["ats_v4_oof_residual"]["all/long_vs_short"]["mean"],-6)
        self.assertIsNone(resolver(rows+[{**target,"city":"Las Vegas","state":"NV"}],coords,tz)(target))
        self.assertIsNone(leg([(tip-timedelta(hours=24),a)],tip,target,resolve,30))

if __name__=="__main__":unittest.main()
