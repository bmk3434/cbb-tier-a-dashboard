import datetime as dt, json, tempfile, unittest, sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from runner import Tracker, Stop
from scoring import latest_board
UTC=dt.timezone.utc
NOW=dt.datetime(2026,12,19,12,10,tzinfo=UTC)
F={'fixture_id':'test-fixture','player1':'Test One','player2':'Test Two','participant1Id':1,'participant2Id':2,'starts_at':'2026-12-19T12:45:00Z','frozen_at':'2026-12-18T10:00:00Z','p_ml_1':.7,'p_ml_2':.3,'p_180_1':.52,'p_180_tie':.14,'p_180_2':.34}
def board(now=NOW):
    def mk(values):
        return {'outcomes':{str(k):{'players':{'0':{'active':True,'price':p,'changedAt':(now-dt.timedelta(minutes=10)).isoformat()}}} for k,p in values.items()}}
    return {'fixtureId':'test-fixture','participant1Id':1,'participant2Id':2,'tournamentId':616,'startTime':F['starts_at'],'statusId':0,'bookmakerOdds':{'pinnacle':{'markets':{'191':mk({191:1.7,192:2.4}),'193':mk({193:2.0,194:5.0,195:2.5})}}}}
class TrackerTest(unittest.TestCase):
    def setup_tracker(self,when=NOW):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);p=Path(self.tmp.name)
        (p/'forecasts.json').write_text(json.dumps([F]))
        (p/'ledger.json').write_text(json.dumps({'schema':1,'mode':'paper_only','scan_records':{},'api_usage':{},'settlements':{},'last_scan':None,'halt':None}))
        self.time=when;self.calls=[]
        def tr(path,params):
            self.calls.append((path,params))
            if path=='odds':return board(self.time)
            if path=='fixture':return {**board(),'statusId':2,'trueStartTime':'2026-12-19T12:45:00Z','trueEndTime':'2026-12-19T13:20:00Z'}
            return {'fixtureId':F['fixture_id'],'markets':{'191':{'outcomes':{'191':{'players':{'0':{'result':'WIN'}}}}}}}
        return Tracker(p,now=lambda:self.time,transport=tr)
    def test_valid_and_dedup_and_settlement(self):
        t=self.setup_tracker();self.assertEqual(t.run('all'),0);row=t.state['scan_records'][F['fixture_id']]
        self.assertEqual(len(row['picks']),1);self.assertEqual(row['picks'][0]['selection'],'Test One')
        self.assertEqual(t.run('all'),0);self.assertEqual(len(self.calls),1)
        self.time=NOW+dt.timedelta(hours=3);self.assertEqual(t.run('all'),0)
        s=t.dashboard()['summary']['combined'];self.assertEqual(s['wins'],1);self.assertEqual(s['net'],1)
        self.assertEqual(len(self.calls),3);self.assertEqual(t.run('all'),0);self.assertEqual(len(self.calls),3)
    def test_no_post_start_and_no_early_calls(self):
        t=self.setup_tracker(NOW-dt.timedelta(hours=1));self.assertEqual(t.run('all'),0);self.assertFalse(self.calls)
        self.time=NOW+dt.timedelta(minutes=31);self.assertEqual(t.run('all'),0)
        self.assertEqual(t.state['scan_records'][F['fixture_id']]['status'],'missed_window');self.assertFalse(self.calls)
    def test_live_and_stale_fail_closed(self):
        b=board();b['statusId']=1;self.assertEqual(latest_board(F,b,NOW)['fixture_status'],'not_confirmed_pregame')
        b=board(NOW-dt.timedelta(hours=3));d=latest_board(F,b,NOW)
        self.assertTrue(all(x['status']=='no_fresh_complete_quote' for x in d['markets'].values()))
        b=board();b['participant2Id']=3;self.assertEqual(latest_board(F,b,NOW)['fixture_status'],'identity_mismatch')
    def test_activation_probe_not_a_paper_scan(self):
        t=self.setup_tracker()
        t.transport=lambda path,params: board(self.time)
        self.assertEqual(t.run('verify'),0)
        self.assertEqual(t.state['verification']['status'],'ok')
        self.assertEqual(t.state['verification']['requests'],1)
        self.assertIsNone(t.state['last_scan'])
        self.assertFalse(t.state['scan_records'])
        self.assertEqual(t.dashboard()['summary']['combined']['entries'],0)
    def test_request_budget(self):
        t=self.setup_tracker();t.state['api_usage']['2026-12-01']=60
        self.assertEqual(t.run('scan'),1);self.assertFalse(self.calls)
    def test_forecast_private_not_in_dashboard(self):
        t=self.setup_tracker();t.run('scan');data=t.dashboard();s=json.dumps(data)
        self.assertNotIn('participant1Id',s);self.assertNotIn('bookmakerOdds',s);self.assertNotIn('p_180_tie',s)
if __name__=='__main__':unittest.main()
