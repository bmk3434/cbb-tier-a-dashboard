"""Retrospective fatigue audit versus archived lines and genuine ATS v4 OOF predictions."""
import base64
import csv
import io
import json
import math
import os
import re
import unicodedata
import zipfile
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from cbb_historical_bulk import existing_batch, windows
from cbb_private_export import DEST, request

SEASONS=(2024,2025,2026)
INPUT="/contents/cbb_alignment_inputs.zip?ref=main"


def name(x):
    return "".join(c for c in unicodedata.normalize("NFKD",x).casefold() if c.isalnum())


def num(x):
    if x is None or x=="":
        return None
    f=float(x)
    if not math.isfinite(f):
        raise ValueError("nonfinite number")
    return f


def load_inputs(data):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if z.namelist()!=["alignment.csv"] or z.getinfo("alignment.csv").file_size>5_000_000:
            raise ValueError("invalid input archive")
        reader=csv.DictReader(io.StringIO(z.read("alignment.csv").decode("utf-8")))
        required={"Season","Game_ID","Home_Team","Away_Team","Home_Spread","Market_Total",
                  "Home_Score","Away_Score","Actual_ATS_Margin","Predicted_ATS_Margin"}
        if set(reader.fieldnames or ())!=required:
            raise ValueError("input schema mismatch")
        rows={}
        for row in reader:
            gid=row["Game_ID"]
            if not gid.isdigit() or gid in rows or int(row["Season"]) not in SEASONS:
                raise ValueError("invalid market game identity")
            for k in required-{"Season","Game_ID","Home_Team","Away_Team"}:
                row[k]=num(row[k])
            if (row["Predicted_ATS_Margin"] is not None and
                    (int(row["Season"])==2026 or row["Actual_ATS_Margin"] is None)):
                raise ValueError("unexpected ATS prediction provenance")
            rows[gid]=row
        if not rows:
            raise ValueError("empty input")
        return rows


def fatigue(events,tip,lag):
    before=[x for x in events if x[0]<tip]
    finals=[x for x in before if x[1]["status"]=="final" and x[1]["start_time_tbd"]=="false"
            and tip-x[0]>=timedelta(hours=lag)]
    if not finals:
        return None
    prev=finals[-1]
    if any(x[1]["status"]!="cancelled" and
           (x[1]["status"]!="final" or x[1]["start_time_tbd"]!="false" or tip-x[0]<timedelta(hours=lag))
           and (x[0]>=prev[0] or tip-x[0]<=timedelta(days=5)) for x in before):
        return None
    return {"rest":(tip-prev[0]).total_seconds()/3600,
            "three":sum(tip-x[0]<=timedelta(days=5) for x in finals)>=2,
            "ot":prev[1]["went_overtime"]}


def groups(h,a):
    short=lambda f:f["rest"]<=30
    normal=lambda f:48<=f["rest"]<=96
    out=["all"]
    if normal(h) and normal(a): out.append("both_normal")
    if short(h) and short(a): out.append("both_short")
    if short(h) and normal(a) or short(a) and normal(h): out.append("one_short_other_normal")
    if h["three"] and a["three"]: out.append("both_three_in_five")
    if not h["three"] and not a["three"]: out.append("neither_three_in_five")
    if "true" in (h["ot"],a["ot"]): out.append("any_prior_ot")
    if h["ot"]==a["ot"]=="false": out.append("neither_prior_ot")
    return out


def stats(values):
    if not values:
        return {"n":0}
    n=len(values)
    return {"n":n,"mean":round(sum(values)/n,4),
            "mae":round(sum(abs(x) for x in values)/n,4),
            "rmse":round(math.sqrt(sum(x*x for x in values)/n),4),
            "positive":sum(x>0 for x in values),"negative":sum(x<0 for x in values),"zero":sum(x==0 for x in values)}


def audit(schedules,inputs,lag=6):
    totals=defaultdict(list)
    ats=defaultdict(list)
    restats=defaultdict(list)
    qc=Counter()
    seen=set()
    for season,rows in sorted(schedules.items()):
        history=defaultdict(list)
        for row in sorted(rows,key=lambda x:(datetime.fromisoformat(x["start_utc"]),x["game_id"])):
            gid=row["game_id"]
            if gid in seen:
                raise ValueError("duplicate schedule game")
            seen.add(gid)
            tip=datetime.fromisoformat(row["start_utc"])
            h_id,a_id=row["home_team_id"],row["away_team_id"]
            try:
                m=inputs.get(gid)
                if m is None:
                    continue
                qc["id_matched"]+=1
                if int(m["Season"])!=season or name(m["Home_Team"])!=name(row["home_team"]) or name(m["Away_Team"])!=name(row["away_team"]):
                    qc["identity_review"]+=1
                    continue
                if row["status"]!="final" or row["start_time_tbd"]!="false":
                    qc["nonfinal_or_tbd"]+=1
                    continue
                hs,aw=int(row["home_score"]),int(row["away_score"])
                spread=m["Home_Spread"]
                if ((m["Home_Score"] is not None and m["Home_Score"]!=hs) or
                    (m["Away_Score"] is not None and m["Away_Score"]!=aw) or
                    (m["Actual_ATS_Margin"] is not None and
                     (spread is None or abs(hs-aw+spread-m["Actual_ATS_Margin"])>1e-6))):
                    qc["score_or_orientation_review"]+=1
                    continue
                qc["verified_identity_and_final"]+=1
                h,a=fatigue(history[h_id],tip,lag),fatigue(history[a_id],tip,lag)
                if h is None or a is None:
                    qc["missing_or_unresolved_rest"]+=1
                    continue
                qc["rest_eligible"]+=1
                venue="neutral_source" if row["neutral_site_source"]=="true" else "nonneutral_source" if row["neutral_site_source"]=="false" else "unknown_venue"
                for tag in groups(h,a):
                    for key in (f"all/{tag}",f"{season}/{tag}",f"all/{venue}/{tag}"):
                        if m["Market_Total"] is not None:
                            totals[key].append(hs+aw-m["Market_Total"])
                if spread is not None and abs(h["rest"]-a["rest"])>=24:
                    direction=1 if h["rest"]>a["rest"] else -1
                    actual=(hs-aw+spread)*direction
                    for key in ("all/rest_advantage_24h",f"{season}/rest_advantage_24h",f"all/{venue}/rest_advantage_24h"):
                        ats[key].append(actual)
                        if m["Predicted_ATS_Margin"] is not None:
                            restats[key].append((hs-aw+spread-m["Predicted_ATS_Margin"])*direction)
            finally:
                history[h_id].append((tip,row))
                history[a_id].append((tip,row))
    qc["market_input_rows"]=len(inputs)
    qc["market_ids_missing_from_schedule"]=len(set(inputs)-seen)
    return {"availability_proxy_hours":lag,"qc":dict(qc),
            "totals_actual_minus_archived_line":{k:stats(v) for k,v in sorted(totals.items())},
            "rest_advantage_ats_margin":{k:stats(v) for k,v in sorted(ats.items())},
            "rest_advantage_ats_v4_oof_residual":{k:stats(v) for k,v in sorted(restats.items())}}


def main():
    token=os.environ["CBB_RESEARCH_TOKEN"].strip()
    run,attempt=os.environ["GITHUB_RUN_ID"],os.environ["GITHUB_RUN_ATTEMPT"]
    if not re.fullmatch(r"\d+",run) or not re.fullmatch(r"\d+",attempt):
        raise ValueError("invalid run identity")
    repo=request(token,"GET")
    if repo.get("full_name")!=DEST or repo.get("private") is not True or repo.get("default_branch")!="main":
        raise ValueError("private destination required")
    obj=request(token,"GET",INPUT)
    if obj.get("encoding")!="base64":
        raise ValueError("input encoding")
    inputs=load_inputs(base64.b64decode(obj["content"]))
    schedules={}
    for season in SEASONS:
        rows=[]
        for first,last in windows(season):
            part=existing_batch(token,season,first,last)
            if part is None:
                raise ValueError("missing historical schedule batch")
            rows.extend(part)
        schedules[season]=rows
    result={"input_sha":obj.get("sha"),"notes":"Retrospective proxies, no true pre-tip result availability or archived quote timestamps. No Totals v1 predictions. ATS v4 residual uses genuine development OOF only. Neutral tags not independently verified. No pricing/profit claim.",
            "audits":[audit(schedules,inputs,lag) for lag in (6,12)]}
    payload=json.dumps(result,indent=2,sort_keys=True).encode()
    request(token,"PUT",f"/contents/fatigue_audits/{run}-{attempt}.json",
            {"branch":"main","message":"Save retrospective fatigue alignment audit",
             "content":base64.b64encode(payload).decode()})
    print("FATIGUE_ALIGNMENT_SAVED")
    for a in result["audits"]:
        print("FATIGUE_ALIGNMENT_QC "+json.dumps({"lag":a["availability_proxy_hours"],**a["qc"]},sort_keys=True))


if __name__=="__main__":
    main()
