"""Frozen Totals v4 robustness audit. Research only; no live changes or weight tuning."""
import hashlib
import json
import os
import re
from collections import Counter, defaultdict
from datetime import datetime
from urllib.request import Request,build_opener
import base64
import numpy as np
from cbb_situational_challenger_backtest import (
    BASELINE,ELEVATION,SEASONS,FEATURES,FAMILIES,ALPHA,CAP,blob,supplement,assemble,
    fit,adjustments,grade)
from cbb_private_export import DEST,request,NoRedirect
from cbb_historical_bulk import existing_batch,windows
from cbb_fatigue_alignment import INPUT,load_inputs
from cbb_travel_audit import URL,places,resolver

REFERENCE="/contents/challenger_audits/46244926798-1.json?ref=main"
VARIANTS={"altitude":FAMILIES["totals"]["altitude"],"combined":tuple(range(len(FEATURES["totals"])))}
SLIPS=(0,.5,1,1.5)
PRICES=(105,110,115,120)
BANDS=((2,2.5),(2.5,3),(3,4),(4,float("inf")))

def arrays(rows):
    return np.asarray([r["y"] for r in rows]),np.asarray([np.nan if r["reg"] is None else r["reg"] for r in rows])

def record(actual,side,mask,juice=110,slip=0):
    valid=mask & np.isfinite(actual)
    values=(actual*side-slip)[valid]
    w,l,p=(int(np.sum(values>1e-9)),int(np.sum(values< -1e-9)),int(np.sum(abs(values)<=1e-9)))
    n=w+l+p
    profit=w*100/juice-l
    return {"n":n,"wins":w,"losses":l,"pushes":p,"profit_risk_units":profit,
            "roi":profit/n if n else None,"win_rate_ex_pushes":w/(w+l) if w+l else None}

def card(rows,p):
    y,reg=arrays(rows);side=np.sign(p);qual=abs(p)>=2
    result={"official":record(y,side,qual),"regulation":record(reg,side,qual),
            "by_side":{},"edge_bands":{},"line_stress":{},"price_stress":{}}
    for label,s in (("over",1),("under",-1)):
        mask=qual&(side==s)
        result["by_side"][label]={"official":record(y,side,mask),"regulation":record(reg,side,mask)}
    for low,high in BANDS:
        mask=qual&(abs(p)>=low)&(abs(p)<high)
        label=f"{low:g}_to_{high:g}"
        result["edge_bands"][label]={"official":record(y,side,mask),"regulation":record(reg,side,mask)}
    for slip in SLIPS:
        keep=qual&(abs(p)-slip>=2)
        result["line_stress"][str(slip)]={
            "fixed_card":{"official":record(y,side,qual,slip=slip),"regulation":record(reg,side,qual,slip=slip)},
            "requalify_fixed_predicted_total":{"official":record(y,side,keep,slip=slip),"regulation":record(reg,side,keep,slip=slip)}}
    for juice in PRICES:
        result["price_stress"][str(juice)]=record(y,side,qual,juice=juice)
    return result

def transition(rows,p,q):
    y,reg=arrays(rows)
    bs,cs=np.sign(p),np.sign(q);bq, cq=abs(p)>=2,abs(q)>=2
    groups={"retained_same_side":(bq&cq&(bs==cs),cs),
            "added":(~bq&cq,cs),"removed":(bq&~cq,bs),
            "flipped_original":(bq&cq&(bs!=cs),bs),"flipped_challenger":(bq&cq&(bs!=cs),cs)}
    return {k:{"official":record(y,s,m),"regulation":record(reg,s,m),
               "over":record(y,s,m&(s>0)),"under":record(y,s,m&(s<0))}
            for k,(m,s) in groups.items()}

def residualize(matrix,groups,tol=1e-9,max_iter=1000):
    """Alternating projections of nuisance fixed effects, no outcome prediction."""
    m=np.array(matrix,dtype=float,copy=True)
    encoded=[]
    for g in groups:
        _,idx=np.unique(np.asarray(g,dtype=str),return_inverse=True)
        encoded.append((idx,np.bincount(idx)))
    for iteration in range(1,max_iter+1):
        before=m.copy()
        for idx,n in encoded:
            for col in range(m.shape[1]):
                m[:,col]-=(np.bincount(idx,weights=m[:,col])/n)[idx]
        if np.max(np.abs(m-before))<tol:
            return m,iteration,True
    return m,max_iter,False

def team_controls(rows,meta):
    """Within each evaluation season, descriptive residual regression only.
    Control distinct home and away team effects, calendar month and neutral indicator.
    Do not use fitted diagnostic slopes in the challenger."""
    rows=[r for r in rows if r["x"] is not None]
    if len(rows)<100:return {"n":len(rows),"status":"insufficient"}
    x=np.array([r["x"][:2] for r in rows],float)
    y=np.array([r["y"]-r["p"] for r in rows],float)
    m=[meta[r["gid"]] for r in rows]
    raw=np.column_stack((x,y))
    groups=[[v[k] for v in m] for k in ("home","away","month","neutral")]
    res,it,ok=residualize(raw,groups)
    xc=x-x.mean(axis=0)
    base_rank=int(np.linalg.matrix_rank(xc))
    rank=int(np.linalg.matrix_rank(res[:,:2],tol=1e-7))
    unadjusted=np.linalg.lstsq(xc,y-y.mean(),rcond=None)[0] if base_rank==2 else None
    coef=np.linalg.lstsq(res[:,:2],res[:,2],rcond=1e-7)[0] if ok and rank==2 else None
    support=np.sum(res[:,:2]**2,axis=0)
    raw_support=np.sum(xc**2,axis=0)
    return {"n":len(rows),"home_teams":len(set(groups[0])),"away_teams":len(set(groups[1])),
            "high_venue_games":int(x[:,0].sum()),"very_high_venue_games":int(x[:,1].sum()),
            "converged":ok,"iterations":it,"rank":rank,"uncontrolled_coefficients":None if unadjusted is None else unadjusted.tolist(),
            "team_role_month_neutral_fixed_effect_coefficients":None if coef is None else coef.tolist(),
            "remaining_variation_fraction":np.divide(support,raw_support,out=np.zeros_like(support),where=raw_support>0).tolist(),
            "interpretation":"Descriptive same-season regression, not independent predictive test. Separate home/away team effects can absorb nearly all venue elevation variation. Low remaining variation means coefficients are poorly identified."}

def concentration(rows,p,q,meta):
    y,reg=arrays(rows);bs,cs=np.sign(p),np.sign(q);bq,cq=abs(p)>=2,abs(q)>=2
    high=np.array([r["x"] is not None and r["x"][0]==1 for r in rows])
    added=cq&~bq
    out={}
    for kind in ("home","venue"):
        labels=np.array([meta[r["gid"]][kind] for r in rows],str)
        counts=Counter(labels[high&added])
        leaders=[]
        for label,n in sorted(counts.items(),key=lambda z:(-z[1],z[0]))[:10]:
            mask=labels==label
            idx=int(np.flatnonzero(mask)[0])
            info=meta[rows[idx]["gid"]]
            b=record(y,bs,bq&~mask);c=record(y,cs,cq&~mask)
            leaders.append({"id":label,"name":info["home_name" if kind=="home" else "venue_name"],
                            "high_altitude_added":record(y,cs,added&high&mask),
                            "baseline_excluding":b,"challenger_excluding":c,
                            "incremental_profit_excluding":c["profit_risk_units"]-b["profit_risk_units"]})
        out[kind]={"high_altitude_added_games":int(np.sum(high&added)),"distinct_groups":len(counts),"top_by_count":leaders}
    return out

def paired_day_bootstrap(rows,p,q,n_draw=1000):
    # Date-block bootstrap of paired prediction error and realized flat-risk P/L;
    # descriptive uncertainty only, not a test of a pre-registered hypothesis.
    y,_=arrays(rows)
    def pl(v):
        s=np.sign(v);m=abs(v)>=2
        return np.where(m,np.where(s*y>0,100/110,np.where(s*y<0,-1,0)),0)
    d=((y-p)**2-(y-q)**2)
    profit=pl(q)-pl(p)
    _,idx=np.unique([r["day"] for r in rows],return_inverse=True)
    n=np.bincount(idx);s=np.bincount(idx,weights=d);pr=np.bincount(idx,weights=profit)
    rng=np.random.default_rng(20261129)
    inds=rng.integers(0,len(n),size=(n_draw,len(n)))
    ms=s[inds].sum(axis=1)/n[inds].sum(axis=1)
    ps=pr[inds].sum(axis=1)
    return {"date_blocks":len(n),"draws":n_draw,"mse_improvement":float(d.mean()),
            "mse_improvement_95pct_block_interval":np.quantile(ms,[.025,.975]).tolist(),
            "incremental_profit":float(profit.sum()),
            "incremental_profit_95pct_block_interval":np.quantile(ps,[.025,.975]).tolist()}

def parity(rows,p,expected):
    actual,_,_=grade(rows,p,"totals")
    for k in ("n","qualified","wins","losses","pushes"):
        if actual[k]!=expected[k]:raise ValueError("reference grade mismatch: "+k)
    for k in ("rmse","mae"):
        if abs(actual[k]-expected[k])>1e-8:raise ValueError("reference error mismatch: "+k)

def run_audit(rows,meta,reference):
    out={}
    for year in (2025,2026):
        train=[r for r in rows if r["season"]<year]
        test=[r for r in rows if r["season"]==year]
        p=np.array([r["p"] for r in test],float)
        ref=reference[str(year)]
        parity(test,p,ref["combined"]["baseline"])
        out[str(year)]={"baseline":card(test,p),"team_controls":team_controls(test,meta),"variants":{}}
        for variant,indices in VARIANTS.items():
            original=ref[variant]
            beta=np.array([original["coefficients"][FEATURES["totals"][i]] for i in indices])
            if not np.allclose(beta,fit(train,indices),rtol=1e-8,atol=1e-10):
                raise ValueError("reference coefficients differ")
            q=p+adjustments(test,indices,beta,"totals")
            parity(test,q,original["challenger"])
            out[str(year)]["variants"][variant]={
                "coefficients":original["coefficients"],"card":card(test,q),
                "transitions":transition(test,p,q),"concentration":concentration(test,p,q,meta),
                "paired_date_bootstrap":paired_day_bootstrap(test,p,q)}
    return out

def main():
    from timezonefinder import TimezoneFinder
    token=os.environ["CBB_RESEARCH_TOKEN"].strip()
    run,attempt=os.environ["GITHUB_RUN_ID"],os.environ["GITHUB_RUN_ATTEMPT"]
    if not re.fullmatch(r"\d+",run) or not re.fullmatch(r"\d+",attempt):raise ValueError("invalid run")
    repo=request(token,"GET")
    if repo.get("full_name")!=DEST or repo.get("private") is not True or repo.get("default_branch")!="main":raise ValueError("private destination required")
    ro=request(token,"GET",REFERENCE);ref=json.loads(blob(ro))
    eo=request(token,"GET",ELEVATION);e=json.loads(blob(eo))
    mo=request(token,"GET",INPUT);bo=request(token,"GET",BASELINE)
    if ref["source_shas"]!={"alignment":mo.get("sha"),"baselines":bo.get("sha"),"elevation":eo.get("sha")}:
        raise ValueError("reference source hashes differ")
    if ref["alpha"]!=ALPHA or ref["caps"]!=CAP or ref["features"]!=FEATURES:raise ValueError("reference model settings differ")
    heights={(lat,lon):ft for lat,lon,ft in e["city_elevation_ft"]}
    with build_opener(NoRedirect()).open(Request(URL,headers={"User-Agent":"CBB-Research"}),timeout=60) as response:
        data=response.read(5_000_001)
    if hashlib.sha256(data).hexdigest()!=e["gazetteer_sha256"]:raise ValueError("gazetteer hash mismatch")
    schedules={}
    for season in (2023,*SEASONS):
        rows=[]
        for first,last in windows(season):
            part=existing_batch(token,season,first,last)
            if part is None:raise ValueError("missing schedule batch")
            rows.extend(part)
        schedules[season]=rows
    allrows=[r for rs in schedules.values() for r in rs]
    resolve=resolver(allrows,places(data),TimezoneFinder().timezone_at)
    inputs=load_inputs(blob(mo));pred=supplement(blob(bo),inputs)
    meta={r["game_id"]:{"home":r["home_team_id"],"away":r["away_team_id"],"home_name":r["home_team"],
          "venue":r["venue_id"] or "unknown","venue_name":r["venue"],"neutral":r["neutral_site_source"],
          "month":datetime.fromisoformat(r["start_utc"]).strftime("%Y-%m")} for r in allrows}
    result={"reference_sha":ro.get("sha"),"source_shas":ref["source_shas"],"reference_parity_verified":True,
            "notes":"Fixed prior backtest coefficients, no new selection or optimization. Both evaluation seasons already explored. Edge bands are not calibrated confidence levels. Adverse line stress holds predicted total fixed; not a full rescore of market-dependent model. Constant assumed juice; no archived actual execution pricing. Team fixed effects use same-season outcomes solely for descriptive identification. Date-block intervals are exploratory and do not account for all team dependence or selection. Geography and historical availability proxies unchanged. No live changes.","audits":[]}
    for old in ref["audits"]:
        lag=old["lag"]
        rows,qc=assemble({s:schedules[s] for s in SEASONS},inputs,pred,resolve,heights,lag)
        if qc!=old["qc"]:raise ValueError("reference QC mismatch")
        result["audits"].append({"lag":lag,"qc":qc,"years":run_audit(rows["totals"],meta,old["models"]["totals"])})
    payload=json.dumps(result,indent=2,sort_keys=True,allow_nan=False).encode()
    if len(payload)>900000:raise ValueError("audit too large")
    request(token,"PUT",f"/contents/challenger_audits/robustness-{run}-{attempt}.json",{"branch":"main","message":"Archive frozen totals challenger robustness results","content":base64.b64encode(payload).decode()})
    print("TOTALS_ROBUSTNESS=SAVED reference_parity=verified")

if __name__=="__main__":main()
