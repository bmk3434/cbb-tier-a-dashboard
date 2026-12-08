"""Private prospective first eligible prediction cohort, with paired final evaluation."""
import base64,csv,json,math,os
from collections import Counter
from datetime import datetime,timedelta,timezone,date
from pathlib import Path
from cbb_private_export import DEST,request
from cbb_research_settlement import read_contents,decode_file,PT
from cbb_public_settlement import verified_row
from cbb_ledger_integrity import stamp
from cbb_phase2_monitor import num
VERSION="first-eligible-pregame-2026-12-06-v1"
SIGMA=10.994887591904199
def checked(token):
    repo=request(token,"GET")
    if repo.get("full_name")!=DEST or repo.get("private") is not True or repo.get("default_branch")!="main":raise ValueError("private destination required")
def path(day):return "prospective_validation/"+day+".json"
def load(token,day):
    obj=read_contents(token,path(day),True)
    x=json.loads(decode_file(obj)) if obj else {"version":VERSION,"day":day,"entries":{}}
    if x["version"]!=VERSION or x["day"]!=day:raise ValueError("cohort identity mismatch")
    return x,obj["sha"] if obj else None
def save(token,ledger,sha):
    raw=json.dumps(ledger,sort_keys=True,separators=(",",":"),allow_nan=False).encode()
    if len(raw)>900000:raise ValueError("daily cohort size limit")
    payload={"branch":"main","message":"Save private prospective validation cohort","content":base64.b64encode(raw).decode()}
    if sha:payload["sha"]=sha
    request(token,"PUT","/contents/"+path(ledger["day"]),payload)
def eligible(s,now):
    try:
        tip=stamp(s["Start_UTC"]);obs=stamp(s["Quote_Observed_UTC"]);sc=stamp(s["Run_Timestamp_PT"])
        # Scanner timestamps are truncated to seconds, response times retain microseconds.
        if not obs<=now<tip or not obs-timedelta(seconds=1)<=sc<=now or now-obs>timedelta(minutes=15):return None
        if s["Provider_Status"]!="FROZEN_PRIORITY" or s["Venue_Verified"].lower()!="true" or s["QC_Status"]!="OK_NON_NEUTRAL" or s["KP_Location"]!="Home":return None
        spread,edge,total,te=[num(s[k]) for k in ("Home_Spread","V4_Predicted_ATS_Edge","Market_Total","Totals_Predicted_Edge")]
        if spread is None or edge is None:return None
        if total is None or total<=0 or te is None or s["Totals_QC_Status"]!="OK_TOTAL":total=te=None
        return {"gid":s["Game_ID"],"day":s["Game_Date"],"home":s["Home_Team"],"away":s["Away_Team"],"tip":tip.isoformat(),
                "observed_utc":obs.isoformat(),"recorded_utc":now.isoformat(),"run":os.getenv("GITHUB_RUN_ID"),"attempt":os.getenv("GITHUB_RUN_ATTEMPT"),"model_checkout":os.getenv("CBB_MODEL_PREFLIGHT_SHA"),"spread":spread,"ats_edge":edge,
                "home_cover_prob":.5*(1+math.erf(edge/SIGMA/math.sqrt(2))),"total":total,"total_edge":te,
                "challenger_edges":{k:num(s.get(f"Totals_{k.upper()}_Predicted_Edge")) if total is not None and s.get(f"Totals_{k.upper()}_QC_Status")==qc else None for k,qc in (("v2","SHADOW_OK"),("v3","EXPERIMENTAL_SHADOW_OK"))},"status":"pending"}
    except (KeyError,ValueError,AttributeError,TypeError):return None
def add_rows(ledger,rows,now):
    c=Counter()
    for s in rows:
        if s["Game_Date"]!=ledger["day"]:raise ValueError("wrong slate")
        p=eligible(s,now)
        if not p:c["ineligible"]+=1;continue
        if p["gid"] in ledger["entries"]:c["already_frozen"]+=1;continue
        ledger["entries"][p["gid"]]=p;c["new"]+=1
    return dict(c)
def settle(ledger,index,now):
    for p in ledger["entries"].values():
        row,reason=verified_row(p["day"],p["gid"],p["home"],p["away"],p["tip"],index.get(p["gid"]),now)
        if not row:continue
        if reason=="cancelled":
            if p["status"]=="pending":p["status"]="cancelled"
            continue
        if p.get("settled_utc") and stamp(p["settled_utc"])>now:continue
        h,a=int(row["home_score"]),int(row["away_score"])
        if (p.get("status"),p.get("home_score"),p.get("away_score"))!=("final",h,a):
            p.update(status="final",home_score=h,away_score=a,settled_utc=now.isoformat())
def summarize(ledger):
    es=list(ledger["entries"].values());out={"day":ledger["day"],"entries":len(es),"finals":0,"pending":0,"cancelled":0,
          "ats":{"n":0,"model_sq":0.0,"market_sq":0.0,"model_abs":0.0,"market_abs":0.0,"brier_sum":0.0,"prob_n":0,"pushes":0,"bins":{}},
          "totals":{"n":0,"model_sq":0.0,"market_sq":0.0,"model_abs":0.0,"market_abs":0.0}}
    for p in es:
        if p["status"]!="final":out[p["status"]]+=1;continue
        out["finals"]+=1;h,a=p["home_score"],p["away_score"]
        for k,y,e in (("ats",h-a+p["spread"],p["ats_edge"]),("totals",h+a-p["total"] if p["total"] is not None else None,p["total_edge"])):
            if y is None or e is None:continue
            m=out[k];m["n"]+=1;m["model_sq"]+=(y-e)**2;m["market_sq"]+=y*y;m["model_abs"]+=abs(y-e);m["market_abs"]+=abs(y)
            if k=="ats":
                if y==0:m["pushes"]+=1;continue
                prob=p["home_cover_prob"];actual=int(y>0);m["prob_n"]+=1;m["brier_sum"]+=(prob-actual)**2
                # Predicted side confidence, not a fitted recalibration.
                conf=max(prob,1-prob);won=int((prob>=.5)==bool(actual));bucket="50–55%" if conf<.55 else "55–60%" if conf<.60 else "60%+"
                b=m["bins"].setdefault(bucket,{"n":0,"wins":0,"sum_confidence":0.0});b["n"]+=1;b["wins"]+=won;b["sum_confidence"]+=conf
    from cbb_challenger_promotion import paired_day
    out['promotion_pairs']=paired_day(ledger)
    return out
def report(days):
    out={"version":VERSION,"status":"COLLECTING","days":len(days),"entries":sum(v["entries"] for v in days.values()),"finals":sum(v["finals"] for v in days.values()),"models":{}}
    for k in ("ats","totals"):
        ms=[v[k] for v in days.values()];n=sum(m["n"] for m in ms)
        def metric(field,root=False):
            if not n:return None
            a=sum(m[field] for m in ms)/n
            return round(math.sqrt(a) if root else a,5)
        m={"n":n,"model_rmse":metric("model_sq",True),"market_rmse":metric("market_sq",True),"model_mae":metric("model_abs"),"market_mae":metric("market_abs")}
        if k=="ats":
            pn=sum(x["prob_n"] for x in ms);bins={}
            for x in ms:
                for name,b in x["bins"].items():
                    v=bins.setdefault(name,{"n":0,"wins":0,"sum_confidence":0})
                    for f in v:v[f]+=b[f]
            m.update(prob_n=pn,brier=round(sum(x["brier_sum"] for x in ms)/pn,5) if pn else None,market_coinflip_brier=.25 if pn else None,
                     bins={name:{"n":b["n"],"observed_win_rate":b["wins"]/b["n"],"mean_confidence":b["sum_confidence"]/b["n"]} for name,b in bins.items()})
        out["models"][k]=m
    out["note"]="First eligible non-neutral pre-tip forecasts, not only qualified plays. Matched market residual-zero baseline. Frozen forward evaluation, not historical walk-forward refitting. ATS probability calibration excludes pushes; totals has no fitted probability model. Not betting ROI."
    return out
def scan(token,day,csvpath):
    checked(token);l,sha=load(token,day)
    with open(csvpath,newline="",encoding="utf-8") as f:rows=list(csv.DictReader(f))
    counts=add_rows(l,rows,datetime.now(timezone.utc));save(token,l,sha)
    return {"day":day,"run":os.getenv("GITHUB_RUN_ID"),"attempt":os.getenv("GITHUB_RUN_ATTEMPT"),"counts":counts,"summary":summarize(l)}
def update_finals(token,index,now,days):
    checked(token);out={}
    for day in sorted(days):
        l,sha=load(token,day)
        if sha is None:continue
        before=json.dumps(l,sort_keys=True);settle(l,index,now)
        if json.dumps(l,sort_keys=True)!=before:save(token,l,sha)
        out[day]=summarize(l)
    return out
def merge(state,updates):
    days=state.setdefault("prospective_validation_days",{})
    days.update(updates)
    previous=state.get("prospective_validation",{}).get("last_scan")
    state["prospective_validation"]=report(days)
    if previous:state["prospective_validation"]["last_scan"]=previous
    from cbb_challenger_promotion import review
    state["challenger_promotion"]=review(days,datetime.now(PT).date().isoformat())
if __name__=="__main__":
    day=os.environ["CBB_TARGET_DATE"];p=Path("output")/("prospective_"+day+".json");p.unlink(missing_ok=True)
    try:
        result=scan(os.environ["CBB_RESEARCH_TOKEN"],day,Path("output")/("all_scored_"+day+".csv"))
        p.write_text(json.dumps(result,allow_nan=False));print("PROSPECTIVE_VALIDATION=SAVED")
    except Exception as e:print("PROSPECTIVE_VALIDATION=UNAVAILABLE "+type(e).__name__);raise SystemExit(1)
