#!/usr/bin/env python3
"""Bounded cloud paper tracker, no wager submission endpoints."""
import argparse, datetime as dt, json, os, sys, time, urllib.parse, urllib.request, urllib.error
from pathlib import Path
from scoring import latest_board, MARKETS, BOOKS, BASE, stamp, ts, save
ROOT=Path(__file__).resolve().parent
MAX_DAILY=24
MAX_MONTHLY=60
MAX_RUN=8
class Stop(Exception): pass

class Tracker:
    def __init__(self, root=ROOT, now=stamp, transport=None):
        self.root=Path(root); self.now=now; self.transport=transport or self.request
        self.state=json.loads((self.root/'ledger.json').read_text())
        rows=json.loads((self.root/'forecasts.json').read_text())
        self.forecasts={x['fixture_id']:x for x in rows}
        assert len(rows)==len(self.forecasts)
        for f in rows:
            assert ts(f['frozen_at']) < ts(f['starts_at'])
            assert all(0<=f[k]<=1 for k in ('p_ml_1','p_ml_2','p_180_1','p_180_tie','p_180_2'))
            assert abs(f['p_ml_1']+f['p_ml_2']-1)<1e-6
            assert abs(f['p_180_1']+f['p_180_tie']+f['p_180_2']-1)<1e-6
        self.calls=0
    def persist(self): save(self.root/'ledger.json', self.state)
    def request(self,path,params):
        key=os.environ.get('ODDSPAPI_API_KEY','').strip()
        if not key: raise Stop('missing OddsPapi repository secret')
        q=urllib.parse.urlencode({'apiKey':key,**params})
        try:
            with urllib.request.urlopen(urllib.request.Request(BASE+'/'+path+'?'+q,headers={'Accept':'application/json','User-Agent':'DartsCloudPaper/1.0'}),timeout=35) as r:
                ans=json.load(r)
                if not isinstance(ans,dict) or 'error' in ans: raise Stop('unexpected API payload')
                return ans
        except urllib.error.HTTPError as e:
            if e.code==404: return {}
            if e.code in {401,402,403,429}: self.state['halt']='API authentication, quota, or rate-limit response '+str(e.code)
            raise Stop('HTTP '+str(e.code)) from None
        except (OSError,ValueError) as e: raise Stop(type(e).__name__) from None
    def call(self,path,**params):
        if self.state.get('halt'): raise Stop(self.state['halt'])
        d=self.now().date().isoformat(); usage=self.state['api_usage']
        if self.calls>=MAX_RUN or usage.get(d,0)>=MAX_DAILY or sum(v for k,v in usage.items() if k.startswith(d[:7]))>=MAX_MONTHLY:
            raise Stop('cloud request budget reached')
        # Count requests before making them, including failures.
        usage[d]=usage.get(d,0)+1; self.calls+=1; self.persist()
        if self.calls>1 and self.transport==self.request: time.sleep(6)
        return self.transport(path,params)
    @staticmethod
    def identity(f,b):
        return b.get('fixtureId')==f['fixture_id'] and str(b.get('tournamentId'))=='616' and all(str(b.get(k))==str(f[k]) for k in ('participant1Id','participant2Id'))
    def verify(self):
        # Authentication probe, NOT an observation of an eligible pre-match price.
        # A push only activates once; manual verification can repeat if requested.
        if os.environ.get('DARTS_VERIFY_IF_NEEDED')=='true' and self.state.get('verification',{}).get('status')=='ok':
            return
        future=sorted((f for f in self.forecasts.values() if ts(f['starts_at'])>self.now()+dt.timedelta(minutes=5)),key=lambda f:f['starts_at'])
        if not future:raise Stop('no future frozen fixture to verify')
        if self.state.get('halt') in ('API authentication, quota, or rate-limit response 401','API authentication, quota, or rate-limit response 403'):
            # Explicit verification is the only path that may clear a corrected auth failure.
            if os.environ.get('DARTS_VERIFY_IF_NEEDED')!='true':self.state['halt']=None
        data=self.call('fixture',fixtureId=future[0]['fixture_id'])
        if not self.identity(future[0],data):raise Stop('fixture authentication probe identity not verified')
        if data.get('statusId') not in (0,'0'):raise Stop('fixture authentication probe requires a confirmed upcoming fixture')
        self.state['verification']={'time':self.now().isoformat(),'status':'ok','message':None,'requests':self.calls}
        self.persist()
    def scan(self):
        for fid,f in sorted(self.forecasts.items(),key=lambda p:p[1]['starts_at']):
            if fid in self.state['scan_records']: continue
            n=self.now(); delta=(ts(f['starts_at'])-n).total_seconds()/60
            if delta<=5:
                self.state['scan_records'][fid]={'status':'missed_window','picks':[],'markets':{},'captured_at':None}
                self.persist(); continue
            if delta>35: continue
            b=self.call('odds',fixtureId=fid,bookmakers=','.join(BOOKS)); captured=self.now()
            result=latest_board(f,b,captured) if b else {'fixture_status':'no_odds','markets':{}}
            picks=[]
            for market,d in result['markets'].items():
                if d['status']=='paper_selection':
                    picks.append({'market':market,'selection':d['selection'],'outcome_id':d['selected_outcome_id'],'book':d['book'],'probability':next(x['prob'] for x in d['quotes'] if x['outcome_id']==d['selected_outcome_id']),'decimal_odds':d['decimal_odds'],'edge':d['edge'],'risk_units':d['paper_risk_units'],'win_units':1})
            self.state['scan_records'][fid]={'captured_at':captured.isoformat(),'status':result['fixture_status'],'markets':{k:v['status'] for k,v in result['markets'].items()},'picks':picks,'source':'cloud_v1','board_start':b.get('startTime')}
            self.persist()
    def settle(self):
        for fid,row in sorted(self.state['scan_records'].items()):
            if not row.get('picks') or fid not in self.forecasts: continue
            f=self.forecasts[fid]; completed=self.state['settlements'].setdefault(fid,{})
            if all(x['market'] in completed for x in row['picks']): continue
            n=self.now()
            if n<ts(f['starts_at'])+dt.timedelta(hours=2): continue
            last=ts(row.get('last_settlement_attempt'))
            if last and n-last<dt.timedelta(hours=8): continue
            row['last_settlement_attempt']=n.isoformat(); self.persist()
            fixture=self.call('fixture',fixtureId=fid)
            if not self.identity(f,fixture): continue
            status=fixture.get('statusId'); actual=ts(fixture.get('trueStartTime')); end=ts(fixture.get('trueEndTime')); captured=ts(row['captured_at'])
            if status not in (2,'2',3,'3'): continue
            if status in (2,'2') and (not actual or not end or not captured or actual<=captured+dt.timedelta(minutes=5) or end<=actual or end>n): 
                row['settlement_review']='actual start/end not verified or insufficient pregame lead';continue
            data=self.call('settlements',fixtureId=fid)
            if data.get('fixtureId')!=fid:continue
            for p in row['picks']:
                m=p['market']
                if m in completed:continue
                mid,_,_=MARKETS[m]
                outcome=data.get('markets',{}).get(mid,{}).get('outcomes',{}).get(p['outcome_id'],{}).get('players',{}).get('0',{}).get('result')
                if status in (3,'3') and outcome!='CANCELLED':continue
                # These three-way/two-way markets should never have a half-win/loss.
                if outcome not in ('WIN','LOSE','PUSH','CANCELLED'):continue
                net=1.0 if outcome=='WIN' else -p['risk_units'] if outcome=='LOSE' else 0.0
                completed[m]={'result':outcome,'net_units':net,'settled_at':self.now().isoformat(),'actual_start':fixture.get('trueStartTime'),'source':'OddsPapi market settlement'}
            self.persist()
    def dashboard(self):
        records=self.state['scan_records']; settlements=self.state['settlements']
        picks=[]
        for fid,row in records.items():
            f=self.forecasts.get(fid)
            if not f:continue
            for p in row.get('picks',[]):
                settle=settlements.get(fid,{}).get(p['market'],{})
                picks.append({'match':f['player1']+' vs '+f['player2'],'start':f['starts_at'],'captured_at':row['captured_at'],**p,'result':settle.get('result','PENDING'),'net_units':settle.get('net_units')})
        def summary(rows):
            risk=sum(x['risk_units'] for x in rows if x['result'] in ('WIN','LOSE','PUSH'))
            net=sum(x['net_units'] or 0 for x in rows)
            return {'entries':len(rows),'wins':sum(x['result']=='WIN' for x in rows),'losses':sum(x['result']=='LOSE' for x in rows),'void_push':sum(x['result'] in ('PUSH','CANCELLED') for x in rows),'pending':sum(x['result']=='PENDING' for x in rows),'risk':risk,'net':net,'roi':net/risk if risk else None}
        future=[f for fid,f in self.forecasts.items() if fid not in records and (ts(f['starts_at'])-self.now()).total_seconds()>300]
        data={'paper_only':True, 'version':'cloud_v1','last_scan':self.state['last_scan'],'verification':self.state.get('verification'),'halt':self.state['halt'],'summary':{k:summary([p for p in picks if k=='combined' or p['market']==k]) for k in ('combined','moneyline','most180s')},'picks':picks,'fixtures_total':len(self.forecasts),'captured_count':sum(r['status']=='captured' for r in records.values()),'missed_count':sum(r['status']=='missed_window' for r in records.values()),'next_start':min((f['starts_at'] for f in future),default=None),'forecasts_remaining':len(future),'requests_cloud_month':sum(v for k,v in self.state['api_usage'].items() if k.startswith(self.now().date().isoformat()[:7])),'monthly_cloud_cap':MAX_MONTHLY}
        save(self.root/'dashboard.json',data)
        lines=['# World Darts Championship — Paper tracker','','**Research only. No bets placed.**','',
        'Last cloud run: '+str(data['last_scan'] or 'Not yet activated'),'',
        '| Model | W–L | Pending | Net units | ROI |','|---|---:|---:|---:|---:|']
        for k,l in [('combined','Combined'),('moneyline','V5 Moneyline'),('most180s','V6 Most 180s')]:
            s=data['summary'][k]; roi='—' if s['roi'] is None else f"{s['roi']:+.1%}"
            lines.append(f"| {l} | {s['wins']}–{s['losses']} | {s['pending']} | {s['net']:+.2f}u | {roi} |")
        lines += ['',f"Confirmed frozen fixtures: {data['fixtures_total']} • Remaining: {len(future)} • Missed: {data['missed_count']}",f"Next frozen fixture: {data['next_start'] or 'None — refresh needed'}",f"Cloud API calls this month: {data['requests_cloud_month']}/{MAX_MONTHLY}",'', '[Run scan (GitHub Actions)](../../actions/workflows/darts-paper.yml)','','## Paper entries','','| Match | Market | Selection | Price | Risk | Result | Net |','|---|---|---|---:|---:|---|---:|']
        for p in picks:
            net='—' if p['net_units'] is None else f"{p['net_units']:+.2f}u"
            lines.append(f"| {p['match']} | {p['market']} | {p['selection']} | {p['decimal_odds']:.2f} | {p['risk_units']:.2f}u | {p['result']} | {net} |")
        if not picks:lines.append('| No official paper selections yet | — | — | — | — | — | — |')
        lines+=['','Only pre-match quotes captured in the frozen window count. Dec 18 legacy diagnostic excluded. A missed window is never backfilled.','']
        (self.root/'PAPER_RECORD.md').write_text('\n'.join(lines))
        return data
    def run(self,mode):
        err=None
        try:
            if not os.environ.get('ODDSPAPI_API_KEY') and self.transport==self.request: raise Stop('missing OddsPapi repository secret')
            if mode=='verify': self.verify()
            if mode in ('all','scan'): self.scan()
            if mode in ('all','settle'): self.settle()
        except Stop as e:err=str(e)
        except Exception as e:err='unexpected scanner error: '+type(e).__name__
        finally:
            if mode=='verify':
                if err:self.state['verification']={'time':self.now().isoformat(),'status':'held','message':err,'requests':self.calls}
            else:self.state['last_scan']={'time':self.now().isoformat(),'mode':mode,'status':'held' if err else 'ok','message':err,'requests':self.calls}
            self.persist(); self.dashboard()
        return 1 if err else 0

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--mode',choices=['all','scan','settle','report','verify'],default='all')
    a=p.parse_args(); t=Tracker()
    if a.mode=='report':t.dashboard();return 0
    return t.run(a.mode)

if __name__=='__main__':sys.exit(main())
