"""Conservative point CLV proxies, coverage and optional local actual-ticket comparison."""
import csv
import math
import statistics
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from cbb_market_history import provider_key, validate, summarize as summarize_market

COLLECTIONS={"plays":"ATS v4","totals_plays":"Totals v1",
             "totals_v2_plays":"Totals v2 shadow","totals_v3_plays":"Totals v3 shadow"}
GOOD_QC={"OK_NON_NEUTRAL","OK_TOTAL","SHADOW_OK","EXPERIMENTAL_SHADOW_OK"}
NEAR_TIP_MINUTES=60

def stamp(value):
    try:
        t=datetime.fromisoformat(str(value).replace("Z","+00:00"))
        return t if t.tzinfo is not None else None
    except (ValueError,TypeError): return None

def number(value):
    try:
        n=float(value)
        return n if math.isfinite(n) else None
    except (ValueError,TypeError,OverflowError): return None

def point_delta(side,entry,later):
    if side in ("Home","Away","Under"): return round(entry-later,3)
    if side=="Over": return round(later-entry,3)
    raise ValueError("unknown bet side")

def assess(p,ats,now=None,actual=None):
    """Require a genuinely later same-book QC-passed quote before scheduled tip.
    Historical scoring timestamps can support a labeled legacy proxy only.
    Provider quote timestamps and executable spread/total juice are unavailable.
    """
    now=now or datetime.now(timezone.utc)
    tip=stamp(p.get("start_utc"))
    entry_at=stamp((actual or {}).get("placed_at") if actual else p.get("first_actionable_pt"))
    entry=number((actual or {}).get("line") if actual else p.get("entry_line" if ats else "entry_total"))
    book=provider_key(str((actual or {}).get("sportsbook") if actual else p.get("entry_provider") or ""))
    side=p.get("bet_side")
    result={"status":"missing_entry","points":None,"quote_age_minutes":None,
            "timestamp_source":None,"near_tip":False,"true_closing_line":False}
    if p.get("qc_excluded") or not tip or not entry_at or entry is None or not book or entry_at>=tip: return result
    if side not in (("Home","Away") if ats else ("Over","Under")): return result
    if ats and p.get("neutral_site"):
        result["status"]="neutral_override_not_market_quote"
        return result
    options=[]
    for s in p.get("snapshots",[]):
        if provider_key(str(s.get("provider") or ""))!=book: continue
        if s.get("qc_status_now") not in GOOD_QC: continue
        if ats and (s.get("venue_verified_now") is not True or s.get("kp_location_now")!="Home"): continue
        if s.get("provider_status_now") not in (None,"","FROZEN_PRIORITY"): continue
        observed=stamp(s.get("quote_observed_utc"))
        source="response_observation" if observed else "legacy_scan_timestamp"
        t=observed or stamp(s.get("timestamp_pt"))
        if not t or not entry_at<t<tip or t>now: continue
        # Do not infer the side from a later model pick.
        if ats:
            home=number(s.get("home_spread"))
            line=home if side=="Home" else -home if home is not None else None
        else: line=number(s.get("market_total"))
        if line is None: continue
        options.append((t,line,source))
    if not options:
        result["status"]="no_later_same_book_qc_quote"
        return result
    t,line,source=max(options,key=lambda x:x[0])
    age=(tip-t).total_seconds()/60
    result.update(status="same_book_pretip_proxy",points=point_delta(side,entry,line),
                  quote_age_minutes=round(age,2),timestamp_source=source,
                  near_tip=age<=NEAR_TIP_MINUTES,observed_at=t.isoformat(),
                  tip_has_passed=now>=tip)
    return result

def summarize(state,now=None):
    now=now or datetime.now(timezone.utc)
    models={}
    for key,name in COLLECTIONS.items():
        ats=key=="plays"
        plays=[p for p in state.get(key,{}).values() if p.get("entry_line" if ats else "entry_total") is not None and not p.get("qc_excluded")]
        counts=Counter()
        groups={k:{"plays":0,"wins":0,"losses":0,"pushes":0,"profit_units":0.0} for k in ("positive","flat","negative")}
        points=[]
        for p in plays:
            a=assess(p,ats,now)
            p["clv_audit"]=a
            counts[a["status"]]+=1
            if a["points"] is None: continue
            counts["later_same_book"]+=1
            if not a["near_tip"] or not a.get("tip_has_passed"): continue
            counts["near_tip_proxy"]+=1
            counts[a["timestamp_source"]]+=1
            # Performance groups use observed response times and explicit verified final grades only.
            if a["timestamp_source"]!="response_observation": continue
            points.append(a["points"])
            if p.get("settlement_source")!="CBBD /games explicit final" or p.get("result") not in {"W","L","P"}: continue
            label="positive" if a["points"]>0 else "negative" if a["points"]<0 else "flat"
            g=groups[label];g["plays"]+=1;g[{"W":"wins","L":"losses","P":"pushes"}[p["result"]]]+=1
            g["profit_units"]+=number(p.get("profit_units")) or 0.0
        for g in groups.values():
            g["profit_units"]=round(g["profit_units"],6)
            g["roi_flat_risk"]=round(g["profit_units"]/g["plays"],6) if g["plays"] else None
        models[key]={"name":name,"entries":len(plays),"coverage":dict(counts),
                     "observed_near_tip_mean_points":round(statistics.mean(points),3) if points else None,
                     "observed_near_tip_positive_pct":sum(p>0 for p in points)/len(points) if points else None,
                     "performance_by_clv_sign":groups}
    return {"status":"OK","models":models,"near_tip_minutes":NEAR_TIP_MINUTES,
            "note":"Last-observed same-book point proxy only; no true close, no price CLV, no entry changes. Performance uses response-observed near-tip quotes and explicit final grades."}

def coverage(path,day):
    if not Path(path).exists(): return {"status":"MISSING_MARKET_CAPTURE","date":day}
    rows=validate(Path(path).read_bytes(),day)
    counts=Counter(r["provider_key"] for r in rows)
    totals=Counter(r["provider_key"] for r in rows if r["total"]!="")
    spreads=Counter(r["provider_key"] for r in rows if r["home_spread"]!="")
    groups=summarize_market(rows)
    ranges=[g["total_range"] for g in groups if g["total_range"] is not None]
    return {"status":"OK","date":day,"observed_at_utc":rows[0]["observed_at_utc"] if rows else None,
            "games":len(groups),"provider_count":len(counts),
            "multi_book_games":sum(g["provider_count"]>=2 for g in groups),
            "multi_total_games":len(ranges),"total_disagreement_games":sum(x>0 for x in ranges),
            "median_total_range_points":statistics.median(ranges) if ranges else None,
            "providers":{k:{"games":v,"totals":totals[k],"raw_spreads":spreads[k]} for k,v in sorted(counts.items())},
            "note":"Aggregate research only; raw spreads are unverified; no executable prices or actual wagers."}

def compare_actual(state,ticket):
    """Private/local ticket only; never writes or changes model state."""
    key=ticket["collection"]
    if key not in ("plays","totals_plays"): raise ValueError("official model only")
    p=state[key][str(ticket["game_id"])]
    if ticket["side"]!=p.get("bet_side"): raise ValueError("ticket side does not match frozen entry")
    odds=number(ticket["american_odds"])
    if odds is None or abs(odds)<100 or not odds.is_integer(): raise ValueError("invalid American odds")
    line=number(ticket["line"])
    if line is None or (key!="plays" and line<=0): raise ValueError("invalid ticket line")
    if not str(ticket["sportsbook"]).strip(): raise ValueError("missing sportsbook")
    t=stamp(ticket["placed_at"]);tip=stamp(p.get("start_utc"))
    if not t or not tip or t>=tip: raise ValueError("ticket not verified pre-tip")
    a=assess(p,key=="plays",actual=ticket)
    entry=number(p.get("entry_line" if key=="plays" else "entry_total"))
    a["actual_vs_model_points"]=point_delta(p["bet_side"],line,entry) if entry is not None else None
    a["american_odds"]=odds
    a["price_clv"]=None
    a["actual_wager"]=True
    return a

if __name__=="__main__":
    import argparse,json
    parser=argparse.ArgumentParser(description="Compare local confirmed tickets; no network or writes")
    parser.add_argument("--state",required=True)
    parser.add_argument("--tickets",required=True,help="CSV: collection,game_id,side,sportsbook,line,american_odds,placed_at")
    args=parser.parse_args()
    state=json.loads(Path(args.state).read_text())
    with open(args.tickets,newline="",encoding="utf-8-sig") as f:
        print(json.dumps([compare_actual(state,t) for t in csv.DictReader(f)],indent=2))
