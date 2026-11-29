"""Private prospective Totals v4 shadow ledger. Never changes live models or sends plays."""
import base64
import csv
import hashlib
import io
import json
import math
import os
import re
from collections import Counter,defaultdict
from datetime import datetime,date,timedelta,time,timezone
from pathlib import Path
from urllib.request import Request,build_opener
from cbb_private_export import DEST,request,NoRedirect,parse_time
from cbb_research_settlement import read_contents,decode_file,fetch_games,score_row,PT,norm
from cbb_historical_schedule import normalize,csv_bytes
from cbb_travel_audit import URL,places,resolver
from cbb_situational_challenger_backtest import leg,vectors,FEATURES
from cbb_fatigue_alignment import name

REFERENCE="challenger_audits/46244926798-1.json"
ELEVATION="elevation_audits/46243862142-1.json"
LEDGER="shadow_v4/2027/ledger.json"
MODES=("v1_matched","v4_combined","v4_edge3","v4_altitude")
VERSION="situational-v4-frozen-2026-11-29"
MAX_AGE=timedelta(hours=3)

def read_json(token,path,optional=False):
    obj=read_contents(token,path,optional)
    return (json.loads(decode_file(obj)),obj["sha"]) if obj else (None,None)

def write_json(token,path,data,sha=None):
    raw=json.dumps(data,sort_keys=True,separators=(",",":"),allow_nan=False).encode()
    if len(raw)>900000:raise ValueError("private ledger exceeds size cap")
    payload={"branch":"main","message":"Save private paper-only Totals v4 research",
             "content":base64.b64encode(raw).decode()}
    if sha:payload["sha"]=sha
    request(token,"PUT","/contents/"+path,payload)

def history_for_day(token,key,day):
    path=f"shadow_v4/2027/history/{day}.csv"
    obj=read_contents(token,path,optional=True)
    if obj:
        rows=list(csv.DictReader(io.StringIO(decode_file(obj).decode())))
        return rows,False
    # An immutable attempt marker prevents automatic repeated provider calls, including on failure.
    marker=f"shadow_v4/2027/requests/{day}.json"
    old,_=read_json(token,marker,True)
    if old:raise ValueError("daily schedule request already attempted; no automatic retry")
    write_json(token,marker,{"attempted_utc":datetime.now(timezone.utc).isoformat()})
    first=day-timedelta(days=13)
    idx=fetch_games(key,first,day)
    now=datetime.now(timezone.utc)
    lo=datetime.combine(first,time.min,PT).astimezone(timezone.utc)
    hi=datetime.combine(day+timedelta(days=1),time.min,PT).astimezone(timezone.utc)
    rows=normalize(list(idx.values()),2027,lo,hi,now.isoformat())
    for row in rows:
        if row["status"]=="final":
            if parse_time(row["start_utc"])>=now:raise ValueError("final before tip")
            row["final_observed_utc"]=now.isoformat()
    raw=csv_bytes(rows)
    request(token,"PUT","/contents/"+path,{"branch":"main","message":"Archive current-season schedule observations",
            "content":base64.b64encode(raw).decode()})
    return list(csv.DictReader(io.StringIO(raw.decode()))),True

def model_weights(ref):
    a=ref["audits"][0]["models"]["totals"]["2026"]
    combined=a["combined"]["coefficients"];alt=a["altitude"]["coefficients"]
    if set(combined)!=set(FEATURES["totals"]) or set(alt)!=set(FEATURES["totals"][:2]) or ref["caps"]["totals"]!=3:
        raise ValueError("unexpected frozen reference")
    return [float(combined[k]) for k in FEATURES["totals"]],[float(alt[k]) for k in FEATURES["totals"][:2]]

def evaluate(s,g,history,resolve,heights,weights,now):
    """Only observations actually available before tip can enter the ledger."""
    try:
        observed=parse_time(s["Run_Timestamp_PT"]);tip=parse_time(s["Start_UTC"])
        if not observed<=now<tip or now-observed>MAX_AGE:return None,"stale_or_started"
        if g is None or g["status"]!="scheduled" or g["start_time_tbd"]!="false" or parse_time(g["start_utc"])!=tip:return None,"schedule_mismatch"
        if parse_time(g["retrieved_utc"])>now:return None,"future_schedule"
        if name(g["home_team"])!=name(s["Home_Team"]) or name(g["away_team"])!=name(s["Away_Team"]):return None,"identity_mismatch"
        if s["Venue_Verified"].lower()!="true" or s["Provider_Status"]!="FROZEN_PRIORITY" or s["Totals_QC_Status"]!="OK_TOTAL":
            return None,"base_qc_hold"
        neutral=s["Neutral_Site"].lower()
        if neutral not in ("true","false") or neutral!=g["neutral_site_source"]:return None,"venue_disagreement"
        p=float(s["Totals_Predicted_Edge"]);line=float(s["Market_Total"]);total=float(s["Totals_Model_Total"])
        if not all(map(math.isfinite,(p,line,total))) or abs(line+p-total)>1e-5:return None,"invalid_baseline"
        hs=[]
        for tid in (g["home_team_id"],g["away_team_id"]):
            events=[]
            for t,row in history[tid]:
                if t>=tip:continue
                # Same-day finals are only usable if actually observed before this shadow decision.
                if parse_time(row["retrieved_utc"])>now:return None,"future_history"
                if row["status"]=="final" and (not row["final_observed_utc"] or parse_time(row["final_observed_utc"])>now):
                    return None,"unobserved_final"
                if t>=now and row["status"]!="cancelled":return None,"intervening_game"
                events.append((t,row))
            hs.append(leg(events,tip,g,resolve,heights,6))
        v=vectors(*hs,neutral)
        if v is None:return None,"missing_situational_data"
        x=v["totals"]
        cap=lambda z:max(-3,min(3,z))
        combined=p+cap(sum(a*b for a,b in zip(x,weights[0])))
        altitude=p+cap(sum(a*b for a,b in zip(x[:2],weights[1])))
        return {"v1_matched":p,"v4_combined":combined,"v4_edge3":combined,"v4_altitude":altitude},"eligible"
    except (KeyError,ValueError,TypeError,OverflowError):
        return None,"invalid_observation"

def enter(ledger,s,edges,now):
    tip=parse_time(s["Start_UTC"])
    if now>=tip:raise ValueError("post-tip entry")
    gid=s["Game_ID"]
    for mode,edge in edges.items():
        if abs(edge)<(3 if mode=="v4_edge3" else 2):continue
        key=mode+":"+gid
        if key in ledger["entries"]:continue
        ledger["entries"][key]={"mode":mode,"gid":gid,"day":s["Game_Date"],"tip":tip.isoformat(),
            "home":s["Home_Team"],"away":s["Away_Team"],"side":1 if edge>0 else -1,
            "line":float(s["Market_Total"]),"edge":edge,"entry_utc":now.isoformat(),
            "source_observed":s["Run_Timestamp_PT"],"status":"pending"}

def settle(ledger,rows,now):
    idx={r["game_id"]:r for r in rows}
    for p in ledger["entries"].values():
        r=idx.get(p["gid"])
        if not r or r["status"] not in ("final","cancelled"):continue
        if name(r["home_team"])!=name(p["home"]) or name(r["away_team"])!=name(p["away"]):continue
        # A rescheduled game is held, not graded at the old entry.
        if parse_time(r["start_utc"])!=parse_time(p["tip"]):
            if p["status"]=="pending":p["status"]="review"
            continue
        if r["status"]=="cancelled":
            if p["status"]=="pending":p["status"]="cancelled"
            continue
        observed=parse_time(r["final_observed_utc"])
        if not parse_time(p["tip"])<observed<=now:continue
        total=int(r["home_score"])+int(r["away_score"])
        if p.get("settled_utc") and observed<parse_time(p["settled_utc"]):continue
        if p.get("total")!=total:p.pop("reg_total",None)
        p.update(status="final",total=total,settled_utc=observed.isoformat())
        if r["regulation_home"]!="" and r["regulation_away"]!="":
            p["reg_total"]=int(r["regulation_home"])+int(r["regulation_away"])

def aggregate(ledger,now):
    def grade(entries,field):
        counts=Counter()
        for e in entries:
            if e["status"]!="final" or field not in e:continue
            diff=e["side"]*(e[field]-e["line"])
            counts["wins" if diff>0 else "losses" if diff<0 else "pushes"]+=1
        w,l,p=(counts[k] for k in ("wins","losses","pushes"))
        n=w+l+p
        profit=w/1.1-l
        return {"wins":w,"losses":l,"pushes":p,"profit":round(profit,4),"roi":profit/n if n else None}
    out={}
    for mode in MODES:
        es=[p for p in ledger["entries"].values() if p["mode"]==mode]
        out[mode]={"entries":len(es),"official":grade(es,"total"),"regulation":grade(es,"reg_total"),
                   "pending":sum(e["status"]=="pending" for e in es),"review":sum(e["status"]=="review" for e in es),
                   "cancelled":sum(e["status"]=="cancelled" for e in es),
                   "stale_pending":sum(e["status"]=="pending" and now-parse_time(e["tip"])>timedelta(days=3) for e in es)}
    return {"version":VERSION,"started_utc":ledger["started_utc"],"updated_utc":now.isoformat(),
            "last_scan":ledger.get("last_scan",{}),"models":out,
            "notes":"Paper only. First eligible pre-tip entry per game and configuration, no wagers. 3+ is an overlapping subset; never combine records. Matched v1 includes only games with complete features. Flat one unit risk at assumed -110. City elevation/travel proxies, no actual itinerary. Missing features excluded."}

def main():
    from timezonefinder import TimezoneFinder
    token=os.environ["CBB_RESEARCH_TOKEN"].strip();key=os.environ["CBBD_API_KEY"].strip()
    source=os.environ["SOURCE_RUN"];attempt=os.environ["SOURCE_ATTEMPT"]
    if not all(re.fullmatch(r"\d+",v) for v in (source,attempt)):raise ValueError("invalid scan identity")
    repo=request(token,"GET")
    if repo.get("full_name")!=DEST or repo.get("private") is not True or repo.get("default_branch")!="main":raise ValueError("private destination required")
    day=datetime.now(PT).date()
    obj=read_contents(token,f"snapshots/{day}/{source}-{attempt}.csv",optional=True)
    if not obj:
        print("SHADOW_V4=NO_CURRENT_SCAN_SNAPSHOT")
        return
    snapshots=list(csv.DictReader(io.StringIO(decode_file(obj).decode())))
    if not snapshots:
        print("SHADOW_V4=EMPTY_SCAN")
        return
    if any(s["Game_Date"]!=str(day) for s in snapshots):raise ValueError("snapshot date mismatch")
    if len({s["Game_ID"] for s in snapshots})!=len(snapshots):raise ValueError("duplicate scan IDs")
    ref,refsha=read_json(token,REFERENCE);e,esha=read_json(token,ELEVATION)
    weights=model_weights(ref)
    ledger,sha=read_json(token,LEDGER,True)
    if ledger is None:ledger={"version":VERSION,"started_utc":datetime.now(timezone.utc).isoformat(),"reference_sha":refsha,"elevation_sha":esha,"entries":{}}
    if ledger["version"]!=VERSION or ledger["reference_sha"]!=refsha or ledger["elevation_sha"]!=esha:raise ValueError("frozen source changed")
    rows,called=history_for_day(token,key,day)
    with build_opener(NoRedirect()).open(Request(URL,headers={"User-Agent":"CBB-Research"}),timeout=60) as response:
        data=response.read(5_000_001)
    if hashlib.sha256(data).hexdigest()!=e["gazetteer_sha256"]:raise ValueError("gazetteer hash mismatch")
    heights={(lat,lon):ft for lat,lon,ft in e["city_elevation_ft"]}
    resolve=resolver(rows,places(data),TimezoneFinder().timezone_at)
    idx={r["game_id"]:r for r in rows}
    history=defaultdict(list)
    for row in rows:
        for tid in (row["home_team_id"],row["away_team_id"]):
            history[tid].append((parse_time(row["start_utc"]),row))
    for events in history.values():events.sort(key=lambda x:(x[0],x[1]["game_id"]))
    qc=Counter()
    for s in snapshots:
        now=datetime.now(timezone.utc)
        edges,reason=evaluate(s,idx.get(s["Game_ID"]),history,resolve,heights,weights,now)
        qc[reason]+=1
        if edges is not None:enter(ledger,s,edges,now)
    now=datetime.now(timezone.utc)
    settle(ledger,rows,now)
    ledger["last_scan"]={"day":str(day),"source_run":source,"source_attempt":attempt,"scored_rows":len(snapshots),"coverage":dict(qc),"schedule_request_used":called}
    write_json(token,LEDGER,ledger,sha)
    Path("site/data/totals-v4-shadow.json").write_text(json.dumps(aggregate(ledger,now),indent=2,allow_nan=False)+"\n")
    print("SHADOW_V4=SAVED "+json.dumps({"scored":len(snapshots),"eligible":qc["eligible"],"schedule_request_used":called}))

if __name__=="__main__":main()
