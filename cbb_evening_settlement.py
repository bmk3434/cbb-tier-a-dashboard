"""Evening final-score settlement only. No prediction, odds, KenPom, or bet-alert calls."""
import copy
import json
import math
import os
from collections import Counter
from datetime import datetime,timedelta,timezone,date
from pathlib import Path
from urllib.error import HTTPError
import dashboard_sync as ds
from cbb_private_export import DEST,request,parse_time
from cbb_research_settlement import PT,fetch_games,expected_games,settle_day,score_row,norm
import cbb_totals_v4_shadow as shadow

from cbb_public_settlement import COLLECTIONS, LINE_SHOPPED, apply_public, verified_row, grade
from cbb_manual_plays import apply_manual_plays

def shadow_rows(ledger,index,observed,days):
    rows={}
    for p in ledger["entries"].values():
        if p["day"] not in days:continue
        gid=p["gid"]
        row,_=verified_row(p["day"],gid,p["home"],p["away"],p["tip"],index.get(gid),observed)
        if row:rows[gid]=row
    return list(rows.values())

def update_shadow(token,index,observed,days):
    for attempt in range(3):
        ledger,sha=shadow.read_json(token,shadow.LEDGER,True)
        if ledger is None:return None
        if ledger["version"]!=shadow.VERSION:raise ValueError("shadow version mismatch")
        before=copy.deepcopy(ledger)
        shadow.settle(ledger,shadow_rows(ledger,index,observed,days),observed)
        try:
            if ledger!=before:shadow.write_json(token,shadow.LEDGER,ledger,sha)
        except HTTPError as e:
            if e.code not in (409,422) or attempt==2:raise
            continue
        report=shadow.aggregate(ledger,observed)
        report["last_settlement_utc"]=observed.isoformat()
        return report
    raise ValueError("shadow conflict")

def pending_days(ledger):
    return {p["day"] for p in (ledger or {}).get("entries",{}).values() if p.get("status") in ("pending","review")}

def choose_backfill(state, candidates, today, recent):
    """At most one older date per Pacific day; rotate least recently attempted."""
    audit=state.setdefault("research_backfill",{"attempts":{}})
    if audit.get("last_attempt_day")==today.isoformat():return None
    season=lambda d:d.year+(d.month>=7)
    eligible=[]
    for value in candidates:
        try:d=date.fromisoformat(value)
        except (TypeError,ValueError):continue
        if d<min(recent) and season(d)==season(today):eligible.append(d)
    if not eligible:return None
    return min(eligible,key=lambda d:(audit["attempts"].get(d.isoformat(),""),d))

def research_pending_days(state, recent, prospective, availability, shadow_ledger):
    older={day for day,s in state.get("prospective_validation_days",{}).items() if s.get("pending",0)>0}
    return older | pending_days(availability) | pending_days(shadow_ledger) | {
        day for day,ledger in prospective.items() if ledger and pending_days(ledger)
    }

def main():
    token=os.environ["CBB_RESEARCH_TOKEN"].strip()
    key=os.environ["CBBD_API_KEY"].strip()
    if not token or not key:raise ValueError("missing credentials")
    repo=request(token,"GET")
    if repo.get("full_name")!=DEST or repo.get("private") is not True or repo.get("default_branch")!="main":
        raise ValueError("private destination required")
    # Fail closed instead of using load_state's empty-ledger fallback.
    from cbb_ledger_integrity import load_ledger,preserve,write_ledger
    state=load_ledger(ds.ROOT)
    apply_manual_plays(state)
    prior_state=copy.deepcopy(state)
    if not state.get("last_updated_pt") or any(not isinstance(state.get(k),dict) for k in COLLECTIONS):
        raise ValueError("invalid committed state")
    if not isinstance(state.get(LINE_SHOPPED), dict):
        raise ValueError("invalid line-shopped ledger")
    today=datetime.now(PT).date()
    dates=[today-timedelta(days=i) for i in (2,1,0)]
    dates=[d for d in dates if d.year+(d.month>=7)==today.year+(today.month>=7)]
    days={d.isoformat() for d in dates}
    expected={d:expected_games(token,d.isoformat()) for d in dates}
    ledger,_=shadow.read_json(token,shadow.LEDGER,True)
    public_needed=any(
        p.get("game_date") in days and p.get("entry_line" if (k=="plays" or (k==LINE_SHOPPED and p.get("model")=="ATS v4")) else "entry_total") is not None
        for k in COLLECTIONS+(LINE_SHOPPED,) for p in (state.get(k) or {}).values())
    shadow_needed=bool(ledger and any(p["day"] in days for p in ledger["entries"].values()))
    # Inspect recent private ledgers directly, even if a public aggregate was never committed.
    from cbb_prospective_validation import load as load_prospective
    from cbb_availability_shadow import load_ledger as load_availability
    prospective={d:load_prospective(token,d)[0] for d in days}
    availability_ledger,_=load_availability(token)
    pending=research_pending_days(state,dates,prospective,availability_ledger,ledger)
    recent_needed=bool(any(expected.values()) or public_needed or shadow_needed or pending.intersection(days))
    older=choose_backfill(state,pending,today,dates)
    if not recent_needed and older is None:
        print("EVENING_SETTLEMENT=NO_GAMES no_provider_request")
        return
    index=fetch_games(key,min(dates),max(dates)) if recent_needed else {}
    provider_requests=int(recent_needed)
    if older is not None:
        old=older.isoformat()
        audit=state["research_backfill"]
        audit["last_attempt_day"]=today.isoformat()
        audit["attempts"][old]=today.isoformat()
        audit["last_date"]=old
        provider_requests+=1
        try:
            old_expected=expected_games(token,old)
            old_index=fetch_games(key,older,older)
            if set(index).intersection(old_index):raise ValueError("overlapping game IDs")
            index.update(old_index)
            days.add(old)
            expected[older]=old_expected
            audit["status"]="FETCHED_FOR_REVIEW"
        except Exception as exc:
            audit["status"]="UNAVAILABLE"
            audit["error_type"]=type(exc).__name__
    observed=datetime.now(timezone.utc)
    counts=apply_public(state,index,observed,days)
    state.setdefault("research_backfill",{"attempts":{}})["pending_date_count"]=len(pending)
    from cbb_clv_audit import summarize as summarize_clv
    state['clv_audit']=summarize_clv(state,observed)
    for d,games in expected.items():
        if games:settle_day(token,d.isoformat(),games,index)
    report=update_shadow(token,index,observed,days)
    if report is not None:
        (ds.SITE_DATA/"totals-v4-shadow.json").write_text(json.dumps(report,indent=2,allow_nan=False)+"\n")
    from cbb_health_telemetry import usage_snapshot
    state["evening_api_usage"]=usage_snapshot("evening_settlement")
    try:
        from cbb_availability_shadow import settle_private
        availability=settle_private(token,index,observed,days)
        if availability is not None:state["availability_shadow"]=availability
    except Exception as exc:
        print("AVAILABILITY_SETTLEMENT=UNAVAILABLE "+type(exc).__name__)
    try:
        from cbb_prospective_validation import update_finals, merge as merge_validation
        updates=update_finals(token,index,observed,days)
        if updates:merge_validation(state,updates)
    except Exception as exc:
        print("PROSPECTIVE_SETTLEMENT=UNAVAILABLE "+type(exc).__name__)
        state.setdefault("prospective_validation",{})["status"]="STALE_OR_UNAVAILABLE"
    from cbb_phase2_monitor import paper_report
    state["paper_risk_drift"]=paper_report(state,observed)
    preserve(prior_state,state)
    write_ledger(state, ds.ROOT)
    print("EVENING_SETTLEMENT=OK "+json.dumps(dict(counts),sort_keys=True)+" provider_requests="+str(provider_requests))

if __name__=="__main__":main()
