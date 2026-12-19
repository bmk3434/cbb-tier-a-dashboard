"""Frozen V5/V6 paper scoring rules, tracker v2."""
import datetime as dt,json,math,urllib.request,urllib.parse,urllib.error
from pathlib import Path
UTC=dt.timezone.utc
BASE="https://api.oddspapi.io/v4"
BOOKS=["pinnacle","bet365","fanduel"]
MARKETS={'moneyline':('191',['191','192'],['p_ml_1','p_ml_2']),'most180s':('193',['193','194','195'],['p_180_1','p_180_tie','p_180_2'])}
def ts(s):
    try:
        x=dt.datetime.fromisoformat(s.replace('Z','+00:00'));return x if x.tzinfo else None
    except (TypeError,ValueError,AttributeError):return None
def save(p,x):
    p.parent.mkdir(parents=True,exist_ok=True);t=p.with_suffix('.tmp');t.write_text(json.dumps(x,ensure_ascii=False,indent=2));t.replace(p)
def stamp():return dt.datetime.now(UTC)
def latest_board(f,body,captured):
    """Return market decisions; fail closed for inconsistent IDs/status/timing or stale quote."""
    expected=ts(f['starts_at']);fresh=ts(body.get('startTime'))
    if body.get('fixtureId')!=f['fixture_id'] or str(body.get('tournamentId'))!='616' or any(str(body.get(k))!=str(f[k]) for k in ('participant1Id','participant2Id')):
        return {'fixture_status':'identity_mismatch','markets':{}}
    # OddsPapi /odds actual payloads omit statusName. Documented statusId=0
    # means not started; nonzero/missing/conflicting status fails closed.
    status=body.get('statusId')
    label=str(body.get('statusName') or '').strip().lower()
    if isinstance(status,bool) or status not in (0,'0') or (label and label not in ('upcoming','pre-game','pregame','not started','not yet started')) or body.get('trueStartTime') or body.get('trueEndTime'):
        return {'fixture_status':'not_confirmed_pregame','markets':{}}
    # Permit minor same-day scheduling updates, but remain strictly 5-60
    # minutes ahead of BOTH original and updated times. No identity changes.
    mins=(expected-captured).total_seconds()/60
    if not fresh or fresh.date()!=expected.date() or abs((fresh-expected).total_seconds())>900 or not 5<mins<=60 or not 5<(fresh-captured).total_seconds()/60<=60 or ts(f['frozen_at'])>=captured:
        return {'fixture_status':'outside_safe_window_or_schedule_changed','markets':{}}
    decisions={}
    for name,(mid,oids,pkeys) in MARKETS.items():
        probs=[float(f[k]) for k in pkeys];chosen=None
        for book in BOOKS:
            b=body.get('bookmakerOdds',{}).get(book,{})
            if not b or b.get('suspended') is True or b.get('bookmakerIsActive') is False:continue
            market=b.get('markets',{}).get(mid,{})
            if market.get('marketActive') is False or set(market.get('outcomes',{}))!=set(oids):continue
            vals=[]
            for oid in oids:
                a=market['outcomes'][oid].get('players',{}).get('0',{})
                v=a.get('price');updated=ts(a.get('changedAt')) or ts(a.get('bookmakerChangedAt'))
                if a.get('active') is not True or not updated or not isinstance(v,(int,float)) or not math.isfinite(v) or v<=1.01:break
                age=(captured-updated).total_seconds()/60
                if not 0<=age<=60:break
                vals.append({'outcome_id':oid,'decimal':v,'changed_at':updated.isoformat(),'prob':probs[len(vals)],'age_min':age})
            if len(vals)==len(oids) and .98<=sum(1/x['decimal'] for x in vals)<=1.40:
                for v in vals:v['edge']=v['prob']-1/v['decimal']
                best=max(vals,key=lambda v:v['edge']);qual=best['edge']>.05
                labels=[f['player1'],f['player2']] if name=='moneyline' else [f['player1'],'Tie',f['player2']]
                chosen={'status':'paper_selection' if qual else 'no_edge','book':book,'quotes':vals,'selection':labels[oids.index(best['outcome_id'])] if qual else None,'selected_outcome_id':best['outcome_id'] if qual else None,'edge':best['edge'],'decimal_odds':best['decimal'] if qual else None,'paper_risk_units':1/(best['decimal']-1) if qual else 0,'paper_win_units':1 if qual else 0}
                break
        decisions[name]=chosen or {'status':'no_fresh_complete_quote'}
    return {'fixture_status':'captured','markets':decisions}
def get(f,key):
    q=urllib.parse.urlencode(dict(apiKey=key,fixtureId=f['fixture_id'],bookmakers=','.join(BOOKS)))
    try:
        with urllib.request.urlopen(urllib.request.Request(BASE+'/odds?'+q,headers={'Accept':'application/json','User-Agent':'DartsPaperResearch/1.0'}),timeout=60) as r:return json.load(r)
    except urllib.error.HTTPError as e:
        if e.code==404:return {'fixtureId':f['fixture_id'],'no_odds':True}
        raise RuntimeError(f'HTTP {e.code}; stopped to protect quota.') from None
    except (OSError,ValueError) as e:raise RuntimeError(f'{type(e).__name__}; stopped, no key printed.') from None
