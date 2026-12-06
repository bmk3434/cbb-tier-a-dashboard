"""Paper-only prospective availability experiment. No provider fetches or official entries."""
import base64
import csv
import hashlib
import json
import math
import os
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse
from cbb_private_export import DEST,request,parse_time
from cbb_research_settlement import read_contents,decode_file,PT,norm
from cbb_public_settlement import verified_row

VERSION="availability-v1-hypothesis-2026-12-06"
LEDGER="availability_shadow/2027/ledger.json"
MAX_AGE=timedelta(hours=6)
MARKET_AGE=timedelta(minutes=30)
CAP=3.0
# Fixed sensitivity hypothesis, not fitted or validated: apply 50% of
# incremental minutes-weighted above-replacement estimates to team scores.
SHRINK=0.5

def finite(x,lo,hi):
    if isinstance(x,bool): raise ValueError("invalid numeric input")
    v=float(x)
    if not math.isfinite(v) or not lo<=v<=hi: raise ValueError("out of range")
    return v

def source(url):
    u=urlparse(url)
    if u.scheme!="https" or not u.hostname or u.username or u.password:
        raise ValueError("source URL required")

def validate_team(report,team,day,now):
    if norm(report["team"])!=norm(team) or report["game_date"]!=day:
        raise ValueError("report identity mismatch")
    if report["coverage"]!="complete" or report["source_type"]!="official_team_or_conference":
        raise ValueError("incomplete official coverage")
    source(report["source_url"])
    t=parse_time(report["observed_at"])
    if not now-MAX_AGE<=t<=now: raise ValueError("stale or future report")
    # Explicitly attest that changes are incremental relative to the
    # historical rotation represented by the baseline, not season-long absences.
    if report["baseline_rotation_reviewed"] is not True: raise ValueError("rotation baseline not reviewed")
    offense=defense=0.0
    seen=set()
    for p in report["changes"]:
        pid=str(p["player_id"]).strip()
        if not pid or pid in seen: raise ValueError("duplicate player")
        seen.add(pid)
        if p["status"] not in ("out","available_return","minutes_restricted"):
            raise ValueError("uncertain status")
        source(p["profile_source_url"])
        profile=parse_time(p["profile_asof"])
        if profile.astimezone(PT).date().isoformat()>=day or profile>t: raise ValueError("future profile")
        if not p.get("minutes_basis") or not p.get("impact_basis"): raise ValueError("unsubstantiated estimate")
        before=finite(p["baseline_minutes"],0,40);after=finite(p["expected_minutes"],0,40)
        if p["status"]=="out" and after!=0: raise ValueError("out with minutes")
        if p["status"]=="available_return" and after<=before: raise ValueError("invalid return")
        if p["status"]=="minutes_restricted" and after>=before: raise ValueError("invalid restriction")
        delta=(after-before)/40
        offense+=delta*finite(p["offense_points_above_replacement_per40"],-20,20)
        defense+=delta*finite(p["defense_points_prevented_above_replacement_per40"],-20,20)
    return offense,defense,len(seen)

def evaluate(s,report,now):
    try:
        tip=parse_time(s["Start_UTC"]);obs=parse_time(s["Quote_Observed_UTC"]);scored=parse_time(s["Run_Timestamp_PT"])
        if not obs<=scored<=now<tip or now-obs>MARKET_AGE:return None,"stale_or_started"
        if s["Venue_Verified"].lower()!="true" or s["Provider_Status"]!="FROZEN_PRIORITY" or s["Totals_QC_Status"]!="OK_TOTAL" or s["QC_Status"] not in ("OK_NON_NEUTRAL","NEUTRAL_VERIFIED_OVERRIDE"):
            return None,"base_qc_hold"
        if report is None:return None,"missing_availability"
        day=s["Game_Date"]
        if report["game_id"]!=s["Game_ID"] or parse_time(report["tip"])!=tip:return None,"identity_mismatch"
        if len(report["teams"])!=2:return None,"incomplete_availability"
        teams={norm(t["team"]):t for t in report["teams"]}
        if len(teams)!=2:return None,"identity_mismatch"
        ho,hd,hc=validate_team(teams[norm(s["Home_Team"])],s["Home_Team"],day,now)
        ao,ad,ac=validate_team(teams[norm(s["Away_Team"])],s["Away_Team"],day,now)
        if hc+ac==0:return None,"no_incremental_change"
        # Positive defense impact suppresses opponent scoring. Positive
        # minutes changes can represent returning players.
        home=SHRINK*(ho-ad);away=SHRINK*(ao-hd)
        clip=lambda v:max(-CAP,min(CAP,v))
        ats=finite(s["V4_Predicted_ATS_Edge"],-100,100)
        totals=finite(s["Totals_Predicted_Edge"],-100,100)
        spread=finite(s["Home_Spread"],-100,100);line=finite(s["Market_Total"],1,300)
        if abs(line+totals-finite(s["Totals_Model_Total"],1,300))>1e-5:return None,"invalid_baseline"
        return {"gid":s["Game_ID"],"day":day,"tip":tip.isoformat(),"home":s["Home_Team"],"away":s["Away_Team"],
                "home_spread":spread,"total_line":line,"ats_base":ats,"ats_shadow":ats+clip(home-away),
                "total_base":totals,"total_shadow":totals+clip(home+away),
                "changes":hc+ac,"entry_utc":now.isoformat(),"quote_observed_utc":obs.isoformat(),
                "report_sha256":hashlib.sha256(json.dumps(report,sort_keys=True).encode()).hexdigest(),
                "status":"pending"},"eligible"
    except (KeyError,ValueError,TypeError,AttributeError,OverflowError):
        return None,"invalid_or_incomplete_availability"

def settle(ledger,index,now,days):
    for p in ledger["entries"].values():
        if p["day"] not in days: continue
        row,reason=verified_row(p["day"],p["gid"],p["home"],p["away"],p["tip"],index.get(p["gid"]),now)
        if not row: continue
        if reason=="cancelled":
            if p["status"]=="pending":p["status"]="cancelled"
            continue
        if p.get("settled_at") and parse_time(p["settled_at"])>now:continue
        p.update(status="final",home_score=int(row["home_score"]),away_score=int(row["away_score"]),settled_at=now.isoformat())

def aggregate(ledger,now):
    entries=list(ledger["entries"].values())
    # Paired errors on identical games/quotes, not a selection-biased comparison.
    final=[p for p in entries if p["status"]=="final"]
    metrics={}
    for family,actual in (("ats",lambda p:p["home_score"]-p["away_score"]+p["home_spread"]),
                          ("total",lambda p:p["home_score"]+p["away_score"]-p["total_line"])):
        errors={m:[abs(actual(p)-p[family+"_"+m]) for p in final] for m in ("base","shadow")}
        metrics[family]={"matched_finals":len(final),
            "baseline_mae":round(sum(errors["base"])/len(final),4) if final else None,
            "challenger_mae":round(sum(errors["shadow"])/len(final),4) if final else None}
    return {"version":VERSION,"updated_utc":now.isoformat(),"status":"TRACKING" if entries else "WAITING_FOR_VERIFIED_INPUTS",
            "last_scan":ledger.get("last_scan",{}),"entries":len(entries),"finals":len(final),
            "pending":sum(p["status"]=="pending" for p in entries),"cancelled":sum(p["status"]=="cancelled" for p in entries),
            "metrics":metrics,"note":"Paper-only uncalibrated sensitivity test. Matched prediction error, not betting returns. No missing-status assumptions or official model changes."}

def checked_repo(token):
    repo=request(token,"GET")
    if repo.get("full_name")!=DEST or repo.get("private") is not True or repo.get("default_branch")!="main":
        raise ValueError("private destination required")

def load_ledger(token):
    obj=read_contents(token,LEDGER,True)
    ledger=json.loads(decode_file(obj)) if obj else {"version":VERSION,"entries":{}}
    if ledger["version"]!=VERSION:raise ValueError("version mismatch")
    return ledger,obj["sha"] if obj else None

def save_ledger(token,ledger,sha):
    raw=json.dumps(ledger,sort_keys=True,separators=(",",":"),allow_nan=False).encode()
    if len(raw)>900000:raise ValueError("ledger size cap")
    payload={"branch":"main","message":"Save paper-only availability research","content":base64.b64encode(raw).decode()}
    if sha:payload["sha"]=sha
    request(token,"PUT","/contents/"+LEDGER,payload)

def run_scan(token,day,path):
    checked_repo(token)
    ledger,sha=load_ledger(token)
    obj=read_contents(token,"availability_inputs/"+day+".json",True)
    reports={}
    if obj:
        data=json.loads(decode_file(obj))
        if data["date"]!=day:raise ValueError("input date mismatch")
        for item in data["games"]:
            gid=item["game_id"]
            if gid in reports:raise ValueError("duplicate game input")
            reports[gid]=item
    with open(path,newline="",encoding="utf-8") as f:rows=list(csv.DictReader(f))
    counts=Counter()
    for s in rows:
        if s["Game_Date"]!=day:raise ValueError("scan date mismatch")
        p,reason=evaluate(s,reports.get(s["Game_ID"]),datetime.now(timezone.utc))
        counts[reason]+=1
        if p and p["gid"] not in ledger["entries"]:
            # Freeze exact reviewed input alongside forecasts in the private ledger.
            p["input_evidence"]=reports[p["gid"]]
            ledger["entries"][p["gid"]]=p
    now=datetime.now(timezone.utc)
    ledger["last_scan"]={"date":day,"run":os.getenv("GITHUB_RUN_ID"),"attempt":os.getenv("GITHUB_RUN_ATTEMPT"),
                         "scored":len(rows),"coverage":dict(counts),"input_present":bool(obj)}
    save_ledger(token,ledger,sha)
    return aggregate(ledger,now)

def settle_private(token,index,now,days):
    checked_repo(token)
    ledger,sha=load_ledger(token)
    if sha is None:return None
    settle(ledger,index,now,days)
    save_ledger(token,ledger,sha)
    return aggregate(ledger,now)

def read_public(directory,day):
    p=Path(directory)/("availability_shadow_"+day+".json")
    try:
        a=json.loads(p.read_text())
        s=a["last_scan"]
        if a["version"]!=VERSION or s["date"]!=day or s["run"]!=os.getenv("GITHUB_RUN_ID") or s["attempt"]!=os.getenv("GITHUB_RUN_ATTEMPT"):raise ValueError()
        return a
    except (OSError,ValueError,KeyError,TypeError):
        return {"status":"UNAVAILABLE","note":"No current verified availability audit; not a healthy roster assertion."}

if __name__=="__main__":
    day=os.environ["CBB_TARGET_DATE"]
    path=Path("output")/("availability_shadow_"+day+".json")
    path.unlink(missing_ok=True)
    try:
        a=run_scan(os.environ["CBB_RESEARCH_TOKEN"],day,Path("output")/("all_scored_"+day+".csv"))
        path.write_text(json.dumps(a,indent=2,allow_nan=False)+"\n")
        print("AVAILABILITY_SHADOW="+json.dumps(a,sort_keys=True))
    except Exception as exc:
        print("AVAILABILITY_SHADOW=UNAVAILABLE "+type(exc).__name__)
        raise SystemExit(1)
