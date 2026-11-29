"""Research-only residual challengers; never used by live scanner."""
import base64
import csv
import hashlib
import io
import json
import math
import os
import re
import zipfile
from collections import Counter,defaultdict
from datetime import datetime,timedelta
from urllib.request import Request,build_opener
import numpy as np
from cbb_private_export import DEST,request,NoRedirect
from cbb_historical_bulk import existing_batch,windows
from cbb_fatigue_alignment import INPUT,load_inputs,name,num,fatigue
from cbb_travel_audit import URL,places,resolver
from cbb_elevation_audit import rising
from cbb_situational_features import distance

BASELINE="/contents/cbb_challenger_baselines.zip?ref=main"
ELEVATION="/contents/elevation_audits/46243862142-1.json?ref=main"
SEASONS=(2024,2025,2026)
ALPHA=100.0
FAMILIES={
    "totals":{"altitude":(0,1),"neutral_fatigue":(2,),"long_travel_short_rest":(3,),"time_zone_2plus":(4,)},
    "ats":{"one_sided_ascent":(0,),"eastward_shift":(1,),"relative_distance":(2,),"rapid_ascent":(3,)}
}
FEATURES={"totals":["venue_4000plus","venue_6000plus","neutral_one_short_other_normal","long_travel_short_rest","max_offset_2plus"],
          "ats":["away_minus_home_one_sided_ascent","away_minus_home_eastward_shift","away_minus_home_miles_per_1000","away_minus_home_rapid_ascent"]}
CAP={"totals":3.0,"ats":2.0}

def blob(obj):
    if obj.get("encoding")!="base64":raise ValueError("unexpected encoding")
    return base64.b64decode(obj["content"])

def supplement(data,inputs):
    """Exact join to existing aligned market identity, no substitution for missing model scores."""
    outputs={"totals":{},"ats":{}}
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if set(z.namelist())!={"totals.csv","ats_holdout.csv"} or len(z.namelist())!=2:
            raise ValueError("unexpected baseline archive")
        for kind,fn in (("totals","totals.csv"),("ats","ats_holdout.csv")):
            if z.getinfo(fn).file_size>5_000_000:raise ValueError("input too large")
            rows=csv.DictReader(io.StringIO(z.read(fn).decode("utf-8")))
            seen=set()
            for row in rows:
                gid=row["Game_ID"]
                if gid in seen:raise ValueError("duplicate baseline ID")
                seen.add(gid)
                m=inputs.get(gid)
                if m is None or row["Season"]!=m["Season"] or name(row["Home_Team"])!=name(m["Home_Team"]) or name(row["Away_Team"])!=name(m["Away_Team"]):
                    raise ValueError("baseline identity mismatch")
                if kind=="totals":
                    if num(row["Market_Total"])!=m["Market_Total"]:raise ValueError("total mismatch")
                    for k in ("Home_Score","Away_Score"):
                        v=num(row[k])
                        if v is None or (m[k] is not None and m[k]!=v):raise ValueError("score mismatch")
                        m[k]=v
                    p=num(row["Totals_Baseline"])
                else:
                    if row["Season"]!="2026" or num(row["Home_Spread"])!=m["Home_Spread"]:raise ValueError("spread mismatch")
                    actual=num(row["Actual_ATS_Margin_a"])
                    if m["Home_Score"] is None or m["Away_Score"] is None or actual is None or abs(m["Home_Score"]-m["Away_Score"]+m["Home_Spread"]-actual)>1e-6:
                        raise ValueError("ATS score mismatch")
                    p=num(row["V4_Predicted_ATS_Margin"])
                if p is not None:outputs[kind][gid]=p
    for gid,m in inputs.items():
        if m["Predicted_ATS_Margin"] is not None:
            if gid in outputs["ats"]:raise ValueError("duplicate ATS provenance")
            outputs["ats"][gid]=m["Predicted_ATS_Margin"]
    return outputs

def leg(events,tip,row,resolve,heights,lag):
    f=fatigue(events,tip,lag)
    if f is None:return None
    prior=[x for x in events if x[0]<tip and x[1]["status"]=="final" and x[1]["start_time_tbd"]=="false" and tip-x[0]>=timedelta(hours=lag)]
    old,new=resolve(prior[-1][1]),resolve(row)
    if old is None or new is None:return None
    oldft,newft=heights.get(old[1:3]),heights.get(new[1:3])
    if oldft is None or newft is None:return None
    offset=(tip.astimezone(new[3]).utcoffset()-tip.astimezone(old[3]).utcoffset()).total_seconds()/3600
    return {"miles":distance(old[1:3],new[1:3]),"offset":offset,"rest":f["rest"],"prior_ft":oldft,"target_ft":newft}

def vectors(h,a,neutral):
    if h is None or a is None or neutral not in ("true","false"):return None
    ft=h["target_ft"]
    if ft!=a["target_ft"]:raise ValueError("inconsistent elevation")
    short=lambda f:f["rest"]<=30
    normal=lambda f:48<=f["rest"]<=96
    mixed=(short(h) and normal(a)) or (short(a) and normal(h))
    long_short=any(x["miles"]>=1000 and x["rest"]<=48 for x in (h,a))
    hr,ar=rising(h,ft),rising(a,ft)
    eh=h["offset"]>=2 and abs(a["offset"])<1
    ea=a["offset"]>=2 and abs(h["offset"])<1
    rh=hr and a["prior_ft"]>=4000 and h["rest"]<=72
    ra=ar and h["prior_ft"]>=4000 and a["rest"]<=72
    return {"totals":[int(ft>=4000),int(ft>=6000),int(neutral=="true" and mixed),int(long_short),int(max(abs(h["offset"]),abs(a["offset"]))>=2)],
            "ats":[int(ar and not hr)-int(hr and not ar),int(ea)-int(eh),
                   float(np.clip((a["miles"]-h["miles"])/1000,-3,3)),int(ra)-int(rh)]}

def assemble(schedules,inputs,pred,resolve,heights,lag):
    result={"totals":[],"ats":[]}
    qc=Counter()
    seen=set()
    for season,rows in sorted(schedules.items()):
        hist=defaultdict(list)
        for row in sorted(rows,key=lambda x:(datetime.fromisoformat(x["start_utc"]),x["game_id"])):
            gid=row["game_id"]
            if gid in seen:raise ValueError("duplicate schedule")
            seen.add(gid)
            tip=datetime.fromisoformat(row["start_utc"])
            hid,aid=row["home_team_id"],row["away_team_id"]
            try:
                m=inputs.get(gid)
                if m is None:continue
                if int(m["Season"])!=season or name(m["Home_Team"])!=name(row["home_team"]) or name(m["Away_Team"])!=name(row["away_team"]):
                    qc["identity_review"]+=1;continue
                if row["status"]!="final" or row["start_time_tbd"]!="false":continue
                hs,aw=int(row["home_score"]),int(row["away_score"])
                sp,mt=m["Home_Spread"],m["Market_Total"]
                if ((m["Home_Score"] is not None and m["Home_Score"]!=hs) or
                    (m["Away_Score"] is not None and m["Away_Score"]!=aw) or
                    (m["Actual_ATS_Margin"] is not None and (sp is None or abs(hs-aw+sp-m["Actual_ATS_Margin"])>1e-6))):
                    qc["score_review"]+=1;continue
                h,a=leg(hist[hid],tip,row,resolve,heights,lag),leg(hist[aid],tip,row,resolve,heights,lag)
                v=vectors(h,a,row["neutral_site_source"])
                for kind,line,actual in (("totals",mt,hs+aw),("ats",sp,hs-aw)):
                    p=pred[kind].get(gid)
                    if p is None or line is None:continue
                    y=actual-line if kind=="totals" else actual+line
                    reg=None
                    if kind=="totals" and row.get("regulation_home") and row.get("regulation_away"):
                        reg=int(row["regulation_home"])+int(row["regulation_away"])-line
                    result[kind].append({"season":season,"gid":gid,"day":tip.date().isoformat(),"x":None if v is None else v[kind],"y":y,"p":p,"line":line,"reg":reg})
                    qc[kind+"_baseline"]+=1
                    if v is not None:qc[kind+"_complete"]+=1
            finally:
                hist[hid].append((tip,row));hist[aid].append((tip,row))
    return result,dict(qc)

def fit(rows,indices):
    use=[r for r in rows if r["x"] is not None]
    if len(use)<100:raise ValueError("insufficient development rows")
    x=np.asarray([r["x"] for r in use],float)[:,indices]
    y=np.asarray([r["y"]-r["p"] for r in use],float)
    # Center only to estimate nuisance intercept; never apply intercept to baseline.
    xc=x-x.mean(axis=0);yc=y-y.mean()
    beta=np.linalg.solve(xc.T@xc+ALPHA*np.eye(len(indices)),xc.T@yc)
    return beta

def adjustments(rows,indices,beta,kind):
    return np.asarray([0.0 if r["x"] is None else np.clip(np.dot(np.asarray(r["x"])[list(indices)],beta),-CAP[kind],CAP[kind]) for r in rows])

def grade(rows,p,kind):
    actual=np.asarray([r["y"] for r in rows],float)
    side=np.sign(p)
    if kind=="totals":qual=np.abs(p)>=2
    else:
        spread=np.asarray([r["line"] for r in rows],float)
        # Same frozen 1.75 point edge and selected underdog >= +4.
        qual=(np.abs(p)>=1.75)&(((side>0)&(spread>=4))|((side<0)&(spread<=-4)))
    w=int(np.sum(qual&(side*actual>0)));l=int(np.sum(qual&(side*actual<0)));push=int(np.sum(qual&(actual==0)))
    n=w+l+push
    result={"n":len(rows),"rmse":float(np.sqrt(np.mean((actual-p)**2))),"mae":float(np.mean(np.abs(actual-p))),
            "qualified":n,"wins":w,"losses":l,"pushes":push,"roi_assumed_minus110":(w/1.1-l)/n if n else None}
    if kind=="totals":
        known=np.asarray([r["reg"] is not None for r in rows])
        reg=np.asarray([0 if r["reg"] is None else r["reg"] for r in rows])
        result["regulation"]={"known_qualified":int(np.sum(known&qual)),"wins":int(np.sum(known&qual&(reg*side>0))),
                              "losses":int(np.sum(known&qual&(reg*side<0))),"pushes":int(np.sum(known&qual&(reg==0)))}
    return result,qual,side

def compare(train,test,kind,indices):
    beta=fit(train,indices)
    p=np.asarray([r["p"] for r in test]);delta=adjustments(test,indices,beta,kind)
    base,bq,bs=grade(test,p,kind);alt,aq,as_=grade(test,p+delta,kind)
    # Same rows for each comparison; missing features fall back exactly to baseline.
    complete=np.asarray([r["x"] is not None for r in test])
    subset=[r for r,c in zip(test,complete) if c]
    cb,_,_=grade(subset,p[complete],kind);ca,_,_=grade(subset,(p+delta)[complete],kind)
    return {"coefficients":{FEATURES[kind][i]:float(v) for i,v in zip(indices,beta)},
            "train_complete":sum(r["x"] is not None for r in train),
            "baseline":base,"challenger":alt,"complete_baseline":cb,"complete_challenger":ca,
            "changed_predictions":int(np.sum(abs(delta)>1e-10)),
            "qualified_added":int(np.sum(aq&~bq)),"qualified_removed":int(np.sum(bq&~aq)),
            "qualified_side_changed":int(np.sum(aq&bq&(bs!=as_)))}

def backtest(rows,kind):
    families={**FAMILIES[kind],"combined":tuple(range(len(FEATURES[kind])))}
    out={}
    for year in (2025,2026):
        train=[r for r in rows if r["season"]<year]
        test=[r for r in rows if r["season"]==year]
        if not train or not test:raise ValueError("missing season")
        out[str(year)]={k:compare(train,test,kind,v) for k,v in families.items()}
    return out

def main():
    from timezonefinder import TimezoneFinder
    token=os.environ["CBB_RESEARCH_TOKEN"].strip()
    run,attempt=os.environ["GITHUB_RUN_ID"],os.environ["GITHUB_RUN_ATTEMPT"]
    if not re.fullmatch(r"\d+",run) or not re.fullmatch(r"\d+",attempt):raise ValueError("invalid run")
    repo=request(token,"GET")
    if repo.get("full_name")!=DEST or repo.get("private") is not True or repo.get("default_branch")!="main":raise ValueError("private destination required")
    eo=request(token,"GET",ELEVATION);e=json.loads(blob(eo))
    heights={(lat,lon):ft for lat,lon,ft in e["city_elevation_ft"]}
    with build_opener(NoRedirect()).open(Request(URL,headers={"User-Agent":"CBB-Research"}),timeout=60) as response:
        data=response.read(5_000_001)
    if hashlib.sha256(data).hexdigest()!=e["gazetteer_sha256"]:raise ValueError("gazetteer differs from elevation archive")
    coordinates=places(data)
    # Resolve across all four seasons, matching the existing geographic audit.
    schedules={}
    for season in (2023,*SEASONS):
        rows=[]
        for first,last in windows(season):
            part=existing_batch(token,season,first,last)
            if part is None:raise ValueError("missing schedule batch")
            rows.extend(part)
        schedules[season]=rows
    resolve=resolver([r for rows in schedules.values() for r in rows],coordinates,TimezoneFinder().timezone_at)
    mo=request(token,"GET",INPUT);bo=request(token,"GET",BASELINE)
    inputs=load_inputs(blob(mo));pred=supplement(blob(bo),inputs)
    result={"source_shas":{"alignment":mo.get("sha"),"baselines":bo.get("sha"),"elevation":eo.get("sha")},
            "method":"Fixed ridge alpha 100 on situational residuals; no applied intercept; cap totals 3 and ATS 2 points. Individual families plus combined, no threshold or weight tuning on evaluation seasons. 2025 fits 2024 only; 2026 fits 2024-25. Totals reconstructed monthly OOF dev and frozen-model reconstructed 2026; ATS authentic OOF dev and original 2026. Missing features leave base unchanged. Prior exploratory audits examined 2026, so neither test is independent hypothesis confirmation. Historical quote/result times, actual travel, venue classifications and exact elevations unverified. Assumed -110, no actual juice. No live deployment.",
            "alpha":ALPHA,"caps":CAP,"features":FEATURES,"audits":[]}
    for lag in (6,12):
        rows,qc=assemble({s:schedules[s] for s in SEASONS},inputs,pred,resolve,heights,lag)
        result["audits"].append({"lag":lag,"qc":qc,"models":{kind:backtest(rows[kind],kind) for kind in ("totals","ats")}})
        print("CHALLENGER_QC "+json.dumps({"lag":lag,**qc},sort_keys=True))
    payload=json.dumps(result,indent=2,sort_keys=True,allow_nan=False).encode()
    request(token,"PUT",f"/contents/challenger_audits/{run}-{attempt}.json",{"branch":"main","message":"Archive situational challenger retrospective tests","content":base64.b64encode(payload).decode()})
    print("CHALLENGER_AUDIT=SAVED")

if __name__=="__main__":main()
