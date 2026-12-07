"""Read-only market and paper performance diagnostics. No vendor requests or model changes."""
import csv,math,random,statistics
from collections import Counter,defaultdict
from datetime import datetime,timedelta,timezone
from pathlib import Path
from cbb_market_history import validate,provider_key
from cbb_public_settlement import FINAL_SOURCE
from cbb_ledger_integrity import stamp

def num(x):
    try:
        v=float(x)
        return v if math.isfinite(v) else None
    except (ValueError,TypeError,OverflowError):return None

def market_report(directory,day,now):
    root=Path(directory)
    raw=validate((root/("market_"+day+".csv")).read_bytes(),day)
    with (root/("all_scored_"+day+".csv")).open(newline="",encoding="utf-8") as f:scored=list(csv.DictReader(f))
    by=defaultdict(list)
    for row in raw:by[row["game_id"]].append(row)
    counts=Counter();books=Counter();ages=[]
    for s in scored:
        counts["scored"]+=1
        group=by.get(s["Game_ID"],[])
        if not group:counts["missing_capture"]+=1;continue
        if any((r["home_team"],r["away_team"],stamp(r["start_utc"]))!=(s["Home_Team"],s["Away_Team"],stamp(s["Start_UTC"])) for r in group):
            counts["identity_conflicts"]+=1;continue
        obs=stamp(group[0]["observed_at_utc"])
        if obs>now or obs>=stamp(s["Start_UTC"]):counts["invalid_observation"]+=1;continue
        age=(now-obs).total_seconds()/60;ages.append(age)
        if age>15:counts["response_age_over_15m"]+=1
        if now>=stamp(s["Start_UTC"]):counts["started_before_report"]+=1
        book=provider_key(s["Provider"])
        books[book]+=1
        pick=next((r for r in group if r["provider_key"]==book),None)
        if not pick:counts["selected_book_missing_or_conflict"]+=1
        else:
            a,b=num(pick["total"]),num(s["Market_Total"])
            if a!=b:counts["selected_total_mismatch"]+=1
        totals=[num(r["total"]) for r in group if num(r["total"]) is not None]
        if len(totals)>=2:
            counts["multi_total_games"]+=1
            if max(totals)-min(totals)>=1:counts["total_disagreement_ge_1"]+=1
        else:counts["single_or_no_total_book"]+=1
        # A single upstream aggregator is not independent redundancy.
        counts["provider_timestamp_unknown"]+=1
    issues=sum(counts[k] for k in ("missing_capture","identity_conflicts","invalid_observation","selected_book_missing_or_conflict","selected_total_mismatch","response_age_over_15m"))
    return {"status":"REVIEW" if issues else "OBSERVED_NOT_VENDOR_VERIFIED" if scored else "NO_SCORED_GAMES","date":day,
            "observed_at_utc":now.isoformat(),"counts":dict(counts),"selected_books":dict(books),
            "max_response_age_minutes":round(max(ages),2) if ages else None,"independent_feed_count":1,
            "note":"15-minute local response-age warning, not vendor quote freshness. No independent odds feed, spread-orientation confirmation or executable prices. No official flag changes."}

def paper_entries(state):
    rows=[]
    for key in ("plays","totals_plays"):
        ats=key=="plays"
        for gid,p in state.get(key,{}).items():
            if p.get("qc_excluded") or p.get("entry_line" if ats else "entry_total") is None:continue
            if p.get("settlement_source")!=FINAL_SOURCE or p.get("result") not in ("W","L","P"):continue
            rows.append({"gid":gid,"date":p["game_date"],"market":"ATS" if ats else "Totals","side":p["bet_side"],
                         "result":p["result"],"edge":num(p.get("entry_edge")),
                         "profit":1.0 if p["result"]=="W" else -1.1 if p["result"]=="L" else 0.0})
    return rows

def drawdown(values):
    peak=equity=worst=0.0;loss=streak=0
    for v in values:
        equity+=v;peak=max(peak,equity);worst=max(worst,peak-equity)
        streak=streak+1 if v<0 else 0;loss=max(loss,streak)
    return worst,loss

def quantile(values,q):
    return round(sorted(values)[math.ceil(q*len(values))-1],3)

def risk_report(rows):
    days=defaultdict(list);games=Counter()
    for p in rows:days[p["date"]].append(p);games[p["gid"]]+=1
    daily=[sum(x["profit"] for x in days[d]) for d in sorted(days)]
    observed,streak=drawdown(daily)
    out={"verified_entries":len(rows),"unique_games":len(games),"overlapping_games":sum(v>1 for v in games.values()),
         "active_days":len(daily),"observed_day_end_drawdown_u":round(observed,3),"consecutive_losing_active_days":streak,
         "observed_profit_u":round(sum(daily),3),"status":"INSUFFICIENT_DATA","simulation":None}
    if len(daily)>=10 and len(rows)>=30:
        rng=random.Random(20261206);dd=[];st=[];ends=[]
        # Resample intact active days, preserving same-game and within-day exposure.
        # Conditional historical stress experiment, not predictive probabilities.
        for _ in range(2000):
            path=[rng.choice(daily) for _ in range(30)]
            a,b=drawdown(path);dd.append(a);st.append(b);ends.append(sum(path))
        out.update(status="DESCRIPTIVE_STRESS_ONLY",simulation={"paths":2000,"active_days_per_path":30,
            "median_max_drawdown_u":quantile(dd,.5),"p90_max_drawdown_u":quantile(dd,.9),"p95_max_drawdown_u":quantile(dd,.95),
            "p95_losing_active_day_streak":quantile(st,.95),"negative_paths_fraction":sum(v<0 for v in ends)/len(ends)})
    out["note"]="Flat 1u to win, assumed -110. Verified official paper entries only; no actual wagers. Day-end drawdown omits intraday losses. Resampling active days assumes empirical distribution persists, omits cross-day dependence and tail events; not a forecast."
    return out

def window_summary(rows):
    c=Counter(p["result"] for p in rows)
    sides=Counter(p["side"] for p in rows)
    risk=1.1*len(rows)
    return {"n":len(rows),"wins":c["W"],"losses":c["L"],"pushes":c["P"],
            "win_rate":c["W"]/(c["W"]+c["L"]) if c["W"]+c["L"] else None,
            "roi":sum(p["profit"] for p in rows)/risk if risk else None,"sides":dict(sides),
            "mean_edge":statistics.mean([p["edge"] for p in rows if p["edge"] is not None]) if any(p["edge"] is not None for p in rows) else None}

def drift_report(rows,now):
    from cbb_research_settlement import PT
    end=now.astimezone(PT).date()-timedelta(days=1);start=end-timedelta(days=13);prev=start-timedelta(days=14)
    out={}
    for market in ("ATS","Totals"):
        rr=[p for p in rows if p["market"]==market]
        current=window_summary([p for p in rr if start.isoformat()<=p["date"]<=end.isoformat()])
        prior=window_summary([p for p in rr if prev.isoformat()<=p["date"]<start.isoformat()])
        all_=window_summary(rr);flags=[]
        if market=="Totals" and all_["n"]>=20 and max(all_["sides"].values(),default=0)/all_["n"]>=.85:flags.append("season_direction_concentration")
        if min(current["n"],prior["n"])>=30 and current["win_rate"] is not None and prior["win_rate"] is not None and current["win_rate"]<=prior["win_rate"]-.10:flags.append("win_rate_drop_10pp")
        out[market]={"recent":current,"previous":prior,"season":all_,"flags":flags,
                     "status":"REVIEW" if flags else "INSUFFICIENT_DATA" if min(current["n"],prior["n"])<30 else "NO_HEURISTIC_ALERT"}
    return {"recent_start":start.isoformat(),"recent_end":end.isoformat(),"previous_start":prev.isoformat(),"models":out,
            "note":"Two 14-day calendar windows ending yesterday PT; verified settled paper entries only. Heuristic alarms (30 per window, 10pp drop, 85% directional concentration with >=20 season entries), not statistical proof or automatic retuning."}

def paper_report(state,now=None):
    now=now or datetime.now(timezone.utc);rows=paper_entries(state)
    return {"updated_utc":now.isoformat(),"risk":risk_report(rows),"drift":drift_report(rows,now)}
