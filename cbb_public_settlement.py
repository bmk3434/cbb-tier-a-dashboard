"""Shared final-score grading for daytime and evening CBB paper ledgers."""
import math
from collections import Counter
from datetime import datetime, date, timedelta, timezone
from cbb_private_export import parse_time
from cbb_research_settlement import PT, fetch_games, score_row, norm

FINAL_SOURCE = "CBBD /games explicit final"

COLLECTIONS=("plays","totals_plays","totals_v2_plays","totals_v3_plays")
LINE_SHOPPED="line_shopped_plays"
SETTLE_COLLECTIONS=COLLECTIONS+(LINE_SHOPPED,)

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
    for collection in SETTLE_COLLECTIONS:
        bucket=state.get(collection) or {}
        if not isinstance(bucket, dict):continue
        for gid,p in bucket.items():
            if p.get("game_date") not in days:continue
            ats=collection=="plays" or (collection==LINE_SHOPPED and p.get("model")=="ATS v4")
            game_id=str(p.get("game_id") or gid)
            if p.get("qc_excluded"):continue
            if p.get("schedule_hold") or game_id in state.get("schedule_quarantine",{}):
                counts["schedule_review"]+=1
                continue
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
            row,reason=verified_row(p["game_date"],game_id,p["home_team"],p["away_team"],p["start_utc"],index.get(game_id),observed)
            if row is None:
                if p.get("settlement_source") != FINAL_SOURCE:
                    p["settlement_review"]=reason
                counts[reason]+=1
                continue
            if reason=="cancelled":
                # Not a graded push: public summaries count only W/L/P.
                if p.get("settlement_source") != FINAL_SOURCE:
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
                     settlement_source=FINAL_SOURCE)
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
    # Import at call time: dashboard_sync also calls this module.
    import dashboard_sync as ds
    for key,fn in zip(("summary","totals_summary","totals_v2_summary","totals_v3_summary"),
                      (ds.summarize,ds.summarize_totals,ds.summarize_totals_v2,ds.summarize_totals_v3)):
        state[key]=fn(state)
    state["combined_summary"]=ds.summarize_combined(state)
    state["last_settlement_pt"]=stamp
    state["settlement_status"]={"source":FINAL_SOURCE,"counts":dict(counts),"window":sorted(days),
                                "legacy_unverified_entries":sum(p.get("result") in ("W","L","P") and
                                    p.get("settlement_source") != FINAL_SOURCE and not p.get("qc_excluded")
                                    for k in SETTLE_COLLECTIONS for p in (state.get(k) or {}).values())}
    return counts


def settle_public_scan(state, key, observed=None):
    """Fetch final-status games only when entries need verification.

    Recent unresolved entries share one three-day request. Older unresolved or
    legacy grades are audited in bounded seven-day batches, at most one extra
    request per scan, and at most once per date per Pacific day. Never use lines
    or play-by-play to infer a final score.
    """
    supplied_clock = observed is not None
    observed = observed or datetime.now(timezone.utc)
    today = observed.astimezone(PT).date()
    recent = {today-timedelta(days=i) for i in range(3)}
    attempted = state.setdefault("settlement_historical_attempts", {})
    due = set()
    for collection in SETTLE_COLLECTIONS:
        for p in (state.get(collection) or {}).values():
            ats=collection=="plays" or (collection==LINE_SHOPPED and p.get("model")=="ATS v4")
            if p.get("qc_excluded") or p.get("entry_line" if ats else "entry_total") is None:
                continue
            if p.get("settlement_source")==FINAL_SOURCE and p.get("result") in ("W","L","P"):
                continue
            try:
                day = date.fromisoformat(p["game_date"])
                if day > today or parse_time(p["start_utc"]) >= observed:
                    continue
            except (KeyError, TypeError, ValueError):
                continue
            if day.year+(day.month>=7) != today.year+(today.month>=7):
                continue
            due.add(day)
    windows = []
    recent_due = due & recent
    if recent_due:
        windows.append((min(recent_due), max(recent_due), False))
    older = sorted(d for d in due-recent if attempted.get(d.isoformat()) != today.isoformat())
    if older:
        first = min(older, key=lambda d:(attempted.get(d.isoformat(), ""), d))
        last = min(first+timedelta(days=6), today-timedelta(days=3))
        windows.append((first,last,True))
    if not windows:
        return Counter()
    index, days, audited = {}, set(), set()
    for first,last,historical in windows:
        batch = fetch_games(key, first, last)
        for gid,game in batch.items():
            if gid in index and index[gid]!=game:
                raise ValueError("conflicting final-score batch")
            index[gid]=game
        span = {(first+timedelta(days=i)).isoformat() for i in range((last-first).days+1)}
        days.update(span)
        if historical:
            audited.update(span)
    # Capture time after the requests, never before the final was observed.
    stamp = observed if supplied_clock else datetime.now(timezone.utc)
    counts = apply_public(state,index,stamp,days)
    for day in audited:
        attempted[day]=today.isoformat()
    state["settlement_status"]["provider_requests"]=len(windows)
    return counts
