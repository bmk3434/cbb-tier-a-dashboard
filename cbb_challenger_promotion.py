"""Preregistered, research-only challenger review. Never promotes or places wagers."""
import math,random
from collections import defaultdict
from datetime import date,timedelta
POLICY="challenger-review-2026-12-06-v1"
START="2026-12-07"
END="2027-04-15"
MIN_FINALS=300
MIN_DAYS=45
MIN_QUALIFIED=100
MIN_COVERAGE=.8
# Two preregistered broad totals challengers, Bonferroni one-sided alpha .025.
# Single fixed review date; ongoing displays are descriptive only.
REGISTERED=("v2","v3")
def empty():
    return {"n":0,"base_sq":0.0,"challenger_sq":0.0,"base_abs":0.0,"challenger_abs":0.0,
            "base_entries":0,"challenger_entries":0,"base_profit":0.0,"challenger_profit":0.0}
def profit(edge,residual):
    if abs(edge)<2:return 0.0
    margin=residual*(1 if edge>0 else -1)
    return 1.0 if margin>0 else -1.1 if margin<0 else 0.0
def paired_day(ledger):
    out={k:empty() for k in REGISTERED}
    if not START<=ledger["day"]<=END:return out
    for p in ledger["entries"].values():
        if p.get("status")!="final" or p.get("total") is None or p.get("total_edge") is None:continue
        actual=p["home_score"]+p["away_score"]-p["total"]
        base=p["total_edge"]
        for k,m in out.items():
            edge=p.get("challenger_edges",{}).get(k)
            if edge is None:continue
            m["n"]+=1;m["base_sq"]+=(actual-base)**2;m["challenger_sq"]+=(actual-edge)**2
            m["base_abs"]+=abs(actual-base);m["challenger_abs"]+=abs(actual-edge)
            m["base_entries"]+=abs(base)>=2;m["challenger_entries"]+=abs(edge)>=2
            m["base_profit"]+=profit(base,actual);m["challenger_profit"]+=profit(edge,actual)
    return out
def bootstrap(blocks):
    # Resample contiguous seven-day calendar blocks (including zero days),
    # keeping within-day dependence and short-term clustering. Descriptive.
    rng=random.Random(20261206);n=len(blocks);values=[]
    for _ in range(4000):
        sample=[]
        while len(sample)<n:
            start=rng.randrange(n)
            sample.extend(blocks[(start+i)%n] for i in range(7))
        sample=sample[:n];count=sum(b["n"] for b in sample)
        if count:values.append(sum(b["base_sq"]-b["challenger_sq"] for b in sample)/count)
    if not values:return None
    values.sort();return round(values[max(0,math.ceil(.025*len(values))-1)],5)
def review(days,asof):
    eligible={d:v for d,v in days.items() if START<=d<=END}
    denom=sum(v.get("totals",{}).get("n",0) for v in eligible.values())
    out={}
    for k in REGISTERED:
        first=date.fromisoformat(START);last=min(date.fromisoformat(asof),date.fromisoformat(END))
        blocks=[eligible.get((first+timedelta(days=i)).isoformat(),{}).get("promotion_pairs",{}).get(k,empty()) for i in range(max(0,(last-first).days+1))]
        total=empty()
        for b in blocks:
            for f in total:total[f]+=b[f]
        n=total["n"];active=sum(b["n"]>0 for b in blocks);coverage=n/denom if denom else None
        min_ok=n>=MIN_FINALS and active>=MIN_DAYS and total["base_entries"]>=MIN_QUALIFIED and total["challenger_entries"]>=MIN_QUALIFIED and coverage is not None and coverage>=MIN_COVERAGE
        ci=bootstrap(blocks) if min_ok else None
        base_rmse=math.sqrt(total["base_sq"]/n) if n else None;challenger_rmse=math.sqrt(total["challenger_sq"]/n) if n else None
        gates={"minimum_matched_sample":min_ok,"fixed_review_window_closed":asof>END,
               "paired_rmse_improvement":bool(n and challenger_rmse<base_rmse),
               "paired_mae_not_worse":bool(n and total["challenger_abs"]<=total["base_abs"]),
               "block_lower_bound_positive":ci is not None and ci>0,
               "paper_profit_positive_and_not_worse":total["challenger_profit"]>0 and total["challenger_profit"]>=total["base_profit"],
               # Deliberately cannot be satisfied by this aggregate: independent audit needed.
               "independent_leakage_and_price_evidence":False,"explicit_human_approval":False}
        out[k]={"status":"RESEARCH_ONLY_BLOCKED","matched_finals":n,"active_days":active,"coverage":coverage,
                "baseline_qualified":total["base_entries"],"challenger_qualified":total["challenger_entries"],
                "baseline_rmse":base_rmse,"challenger_rmse":challenger_rmse,
                "paired_mse_gain_lower_bound":ci,"baseline_paper_profit_u":round(total["base_profit"],3),
                "challenger_paper_profit_u":round(total["challenger_profit"],3),"gates":gates}
    for k in ("situational_v4","availability_ats","availability_totals"):
        out[k]={"status":"RESEARCH_ONLY_BLOCKED","reason":"Requires separately preregistered, matched full forecast cohort and independent price/provenance evidence; existing selected-play or manual-impact samples insufficient."}
    return {"policy":POLICY,"start":START,"end":END,"asof":asof,"models":out,
            "requirements":{"matched_finals":MIN_FINALS,"active_days":MIN_DAYS,"qualified_each":MIN_QUALIFIED,"coverage":MIN_COVERAGE},
            "note":"No automatic promotion. Fixed review after April 15, 2027; interim values descriptive. 2 registered comparisons, 2.5% one-sided lower bound, 7-day block bootstrap. Assumed -110 flat-to-win paper outcomes are not executable prices. Independent audit and explicit approval required."}
