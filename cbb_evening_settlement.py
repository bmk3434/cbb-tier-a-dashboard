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

COLLECTIONS=("plays","totals_plays","totals_v2_plays","totals_v3_plays")
SUMMARY=("summary","totals_summary","totals_v2_summary","totals_v3_summary")
SUMMARIZERS=(ds.summarize,ds.summarize_totals,ds.summarize_totals_v2,ds.summarize_totals_v3)

def verified_row(day,gid,home,away,tip,game,observed):
    """Require provider final status, exact game/team/tip identity, and pre-observation tip."""
    if game is None:return None,"missing"
    if str(game.get("id"))!=gid:return None,"identity_mismatch"
    if (norm(game.get("homeTeam")),norm(game.get("awayTeam")))!=(norm(home),norm(away)):
        return None,"identity_mismatch"
    try:
        start=parse_time(game["startDate"])
        if start!=parse_time(tip) or start.astimezone(PT).date().isoformat()!=day:
            return None,"schedule_mismatch"
        if start>=observed:return None,"not_started"
        if game.get("startTimeTbd") is not False:return None,"tip_unverified"
    except (ValueError,TypeError,KeyError):
        return None,"schedule_mismatch"
    row=score_row(day,gid,(home,away),game)
    if row["status"] not in ("final","cancelled"):return None,row["reason"] or row["status"]
    row["start_utc"]=start.isoformat()
    row["final_observed_utc"]=observed.isoformat() if row["status"]=="final" else ""
    return row,row["status"]

def grade(margin):
    result="W" if margin>0 else "L" if margin<0 else "P"
    return result,round(100/110,6) if result=="W" else -1.0 if result=="L" else 0.0

def apply_public(state,index,observed,days):
    """Only grade frozen entries; never change snapshots, entry lines, or scan freshness."""
    counts=Counter()
    stamp=observed.astimezone(PT).isoformat(timespec="seconds")
    for collection in COLLECTIONS:
        for gid,p in state[collection].items():
            if p.get("game_date") not in days:continue
            ats=collection=="plays"
            if p.get("qc_excluded"):continue
            line=p.get("entry_line" if ats else "entry_total")
            if line is None:continue
            try:
                line=float(line)
                if not math.isfinite(line):raise ValueError()
                first=p.get("first_actionable_pt")
                if not first or parse_time(first)>=parse_time(p["start_utc"]):raise ValueError()
                if p["bet_side"] not in (("Home","Away") if ats else ("Over","Under")):raise ValueError()
            except (KeyError,ValueError,TypeError):
                counts["invalid_entry"]+=1
                continue
            row,reason=verified_row(p["game_date"],str(gid),p["home_team"],p["away_team"],p["start_utc"],index.get(str(gid)),observed)
            if row is None:
                counts[reason]+=1
                continue
            if reason=="cancelled":
                # Not a graded push: public summaries count only W/L/P.
                if p.get("result") not in ("W","L","P"):
                    p["settlement_review"]="provider_cancelled"
                counts["cancelled"]+=1
                continue
            h,a=int(row["home_score"]),int(row["away_score"])
            was_final=p.get("result") in ("W","L","P")
            old_scores=(p.get("home_score"),p.get("away_score"))
            old_result=p.get("result")
            margin=((h-a if p["bet_side"]=="Home" else a-h)+line if ats else (h+a-line)*(1 if p["bet_side"]=="Over" else -1))
            result,profit=grade(margin)
            p.update(home_score=h,away_score=a,result=result,profit_units=profit,
                     settlement_source="CBBD /games explicit final")
            p.pop("settlement_review",None)
            p["ats_margin_selected_side" if ats else "total_margin_selected_side"]=round(margin,3)
            if not ats:
                p["actual_total"]=h+a
                if row["regulation_status"]=="verified_period_sums":
                    rh,ra=int(row["regulation_home"]),int(row["regulation_away"])
                    rr,rp=grade((rh+ra-line)*(1 if p["bet_side"]=="Over" else -1))
                    ot=row["went_overtime"]=="true"
                    new_reg=dict(regulation_home_score=rh,regulation_away_score=ra,regulation_total=rh+ra,
                                 regulation_result=rr,regulation_profit_units=rp,went_overtime=ot,
                                 ot_assisted_win=bool(ot and result=="W" and rr!="W"))
                    if any(p.get(k)!=v for k,v in new_reg.items()):
                        p.update(new_reg,regulation_audited_at_pt=stamp)
                        counts["regulation_updated"]+=1
                elif old_scores!=(h,a):
                    for k in ("regulation_home_score","regulation_away_score","regulation_total","regulation_result",
                              "regulation_profit_units","went_overtime","ot_assisted_win","regulation_audited_at_pt"):
                        p[k]=None
            if not was_final or old_scores!=(h,a) or old_result!=result:
                p["settled_at_pt"]=stamp
                counts[collection+"_new" if not was_final else collection+"_corrected"]+=1
            else:counts["verified_unchanged"]+=1
    for key,fn in zip(SUMMARY,SUMMARIZERS):state[key]=fn(state)
    state["combined_summary"]=ds.summarize_combined(state)
    state["last_settlement_pt"]=stamp
    state["settlement_status"]={"source":"CBBD /games explicit final","counts":dict(counts),"window":sorted(days)}
    return counts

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

def main():
    token=os.environ["CBB_RESEARCH_TOKEN"].strip()
    key=os.environ["CBBD_API_KEY"].strip()
    if not token or not key:raise ValueError("missing credentials")
    repo=request(token,"GET")
    if repo.get("full_name")!=DEST or repo.get("private") is not True or repo.get("default_branch")!="main":
        raise ValueError("private destination required")
    # Fail closed instead of using load_state's empty-ledger fallback.
    raw=ds.STATE_PATH.read_text(encoding="utf-8")
    if json.loads(raw)!=json.loads(ds.SITE_STATE_PATH.read_text(encoding="utf-8")):
        raise ValueError("public state copies disagree")
    state=json.loads(raw)
    if not state.get("last_updated_pt") or any(not isinstance(state.get(k),dict) for k in COLLECTIONS):
        raise ValueError("invalid committed state")
    today=datetime.now(PT).date()
    dates=[today-timedelta(days=i) for i in (2,1,0)]
    dates=[d for d in dates if d.year+(d.month>=7)==today.year+(today.month>=7)]
    days={d.isoformat() for d in dates}
    expected={d:expected_games(token,d.isoformat()) for d in dates}
    ledger,_=shadow.read_json(token,shadow.LEDGER,True)
    public_needed=any(p.get("game_date") in days and p.get("entry_line" if k=="plays" else "entry_total") is not None
                      for k in COLLECTIONS for p in state[k].values())
    shadow_needed=bool(ledger and any(p["day"] in days for p in ledger["entries"].values()))
    if not (any(expected.values()) or public_needed or shadow_needed):
        print("EVENING_SETTLEMENT=NO_GAMES no_provider_request")
        return
    # Exactly one bounded result request shared by all three ledgers.
    index=fetch_games(key,min(dates),max(dates))
    observed=datetime.now(timezone.utc)
    counts=apply_public(state,index,observed,days)
    for d,games in expected.items():
        if games:settle_day(token,d.isoformat(),games,index)
    report=update_shadow(token,index,observed,days)
    if report is not None:
        (ds.SITE_DATA/"totals-v4-shadow.json").write_text(json.dumps(report,indent=2,allow_nan=False)+"\n")
    serialized=json.dumps(state,indent=2,sort_keys=False,allow_nan=False)+"\n"
    ds.STATE_PATH.write_text(serialized,encoding="utf-8")
    ds.SITE_STATE_PATH.write_text(serialized,encoding="utf-8")
    print("EVENING_SETTLEMENT=OK "+json.dumps(dict(counts),sort_keys=True)+" provider_requests=1")

if __name__=="__main__":main()
