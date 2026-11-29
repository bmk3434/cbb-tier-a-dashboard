"""Private historical elevation proxy research. No sports API or production model changes."""
import base64
import hashlib
import json
import math
import os
import re
import time
from collections import Counter, defaultdict
from datetime import datetime,timedelta
from urllib.parse import urlencode
from urllib.request import Request,build_opener
from cbb_private_export import DEST,request,NoRedirect
from cbb_historical_bulk import existing_batch,windows
from cbb_fatigue_alignment import INPUT,load_inputs,name,stats,fatigue
from cbb_travel_audit import URL,SEASONS,places,resolver

ELEVATION_URL="https://api.open-meteo.com/v1/elevation"
ATTRIBUTION="Elevation data: Copernicus DEM GLO-90 via Open-Meteo (https://open-meteo.com/en/docs/elevation-api). City locations: US Census 2025 Gazetteer."
BATCH=50
MAX_BATCHES=30

def elevations(points,fetch):
    points=sorted(set(points))
    if len(points)>BATCH*MAX_BATCHES:
        raise ValueError("public geographic request cap exceeded")
    out={}
    for i in range(0,len(points),BATCH):
        batch=points[i:i+BATCH]
        values=fetch(batch)
        if not isinstance(values,list) or len(values)!=len(batch):
            raise ValueError("elevation response length mismatch")
        for p,v in zip(batch,values):
            if v is None:continue
            if isinstance(v,bool) or not isinstance(v,(float,int)) or not math.isfinite(v) or not -500<=v<=9000:
                raise ValueError("invalid elevation")
            out[p]=v/0.3048
    return out

def fetch_elevation(batch):
    params={"latitude":",".join(str(p[0]) for p in batch),
            "longitude":",".join(str(p[1]) for p in batch)}
    with build_opener(NoRedirect()).open(Request(ELEVATION_URL+"?"+urlencode(params),headers={"User-Agent":"CBB-Personal-Research"}),timeout=45) as response:
        obj=json.load(response)
    time.sleep(1)
    return obj["elevation"]

def last_elevation(events,tip,resolve_height,lag):
    f=fatigue(events,tip,lag)
    if f is None:return None
    eligible=[x for x in events if x[0]<tip and x[1]["status"]=="final" and x[1]["start_time_tbd"]=="false" and tip-x[0]>=timedelta(hours=lag)]
    prev=resolve_height(eligible[-1][1])
    if prev is None:return None
    return {"prior_ft":prev,"rest_hours":f["rest"]}

def altitude_band(ft):
    if ft<2000:return "under_2000"
    if ft<4000:return "2000_to_under_4000"
    if ft<6000:return "4000_to_under_6000"
    return "6000_plus"

def rising(team,target):
    return target>=4000 and team["prior_ft"]<2000 and target-team["prior_ft"]>=2500

def audit(schedules,inputs,resolve_height,lag):
    qc=Counter()
    totals,ats,oof=defaultdict(list),defaultdict(list),defaultdict(list)
    seen=set()
    for season,rows in sorted(schedules.items()):
        history=defaultdict(list)
        for row in sorted(rows,key=lambda x:(datetime.fromisoformat(x["start_utc"]),x["game_id"])):
            gid=row["game_id"]
            if gid in seen:raise ValueError("duplicate schedule ID")
            seen.add(gid)
            tip=datetime.fromisoformat(row["start_utc"])
            hid,aid=row["home_team_id"],row["away_team_id"]
            try:
                qc["schedule_games"]+=1
                target=resolve_height(row)
                if target is not None:qc["target_height_available"]+=1
                if row["status"]!="final" or row["start_time_tbd"]!="false" or target is None:continue
                h=last_elevation(history[hid],tip,resolve_height,lag)
                a=last_elevation(history[aid],tip,resolve_height,lag)
                if h is not None and a is not None:qc["both_prior_heights_available"]+=1
                m=inputs.get(gid)
                if m is None:continue
                if int(m["Season"])!=season or name(m["Home_Team"])!=name(row["home_team"]) or name(m["Away_Team"])!=name(row["away_team"]):
                    qc["identity_review"]+=1;continue
                hs,aw=int(row["home_score"]),int(row["away_score"])
                sp=m["Home_Spread"]
                if ((m["Home_Score"] is not None and m["Home_Score"]!=hs) or
                    (m["Away_Score"] is not None and m["Away_Score"]!=aw) or
                    (m["Actual_ATS_Margin"] is not None and (sp is None or abs(hs-aw+sp-m["Actual_ATS_Margin"])>1e-6))):
                    qc["score_review"]+=1;continue
                qc["market_target_aligned"]+=1
                venue="neutral_source" if row["neutral_site_source"]=="true" else "nonneutral_source" if row["neutral_site_source"]=="false" else "unknown_venue"
                tags=["all_target_known","target/"+altitude_band(target)]
                if h is not None and a is not None:
                    qc["market_both_prior_aligned"]+=1
                    hr,ar=rising(h,target),rising(a,target)
                    if target>=4000:
                        tags.append("high_venue_both_prior_known")
                        tags.append("high_venue/"+("both_rise" if hr and ar else "one_rises" if hr or ar else "neither_rises"))
                        if any(rising(x,target) and x["rest_hours"]<=72 for x in (h,a)):
                            tags.append("rapid_ascent_72h")
                    if sp is not None:
                        for direction,team,opp in ((1,h,a),(-1,a,h)):
                            if not rising(team,target):continue
                            st=[]
                            if not rising(opp,target):st.append("one_sided_ascent")
                            if opp["prior_ft"]>=4000:
                                st.append("ascent_vs_prior_high")
                                if team["rest_hours"]<=72:st.append("rapid_ascent_vs_prior_high")
                            for tag in st:
                                for key in (f"all/{tag}",f"{season}/{tag}",f"all/{venue}/{tag}"):
                                    ats[key].append((hs-aw+sp)*direction)
                                    if m["Predicted_ATS_Margin"] is not None:
                                        oof[key].append((hs-aw+sp-m["Predicted_ATS_Margin"])*direction)
                for tag in tags:
                    for key in (f"all/{tag}",f"{season}/{tag}",f"all/{venue}/{tag}"):
                        if m["Market_Total"] is not None:totals[key].append(hs+aw-m["Market_Total"])
            finally:
                history[hid].append((tip,row));history[aid].append((tip,row))
    return {"lag_hours":lag,"qc":dict(qc),
            "market_total_residual":{k:stats(v) for k,v in sorted(totals.items())},
            "ats_margin_ascending_team":{k:stats(v) for k,v in sorted(ats.items())},
            "ats_v4_oof_residual":{k:stats(v) for k,v in sorted(oof.items())}}

def main():
    token=os.environ["CBB_RESEARCH_TOKEN"].strip()
    run,attempt=os.environ["GITHUB_RUN_ID"],os.environ["GITHUB_RUN_ATTEMPT"]
    if not re.fullmatch(r"\d+",run) or not re.fullmatch(r"\d+",attempt):raise ValueError("invalid run")
    repo=request(token,"GET")
    if repo.get("full_name")!=DEST or repo.get("private") is not True or repo.get("default_branch")!="main":raise ValueError("private destination required")
    with build_opener(NoRedirect()).open(Request(URL,headers={"User-Agent":"CBB-Research"}),timeout=60) as response:
        data=response.read(5_000_001)
    if len(data)>5_000_000:raise ValueError("gazetteer too large")
    coordinates=places(data)
    if len(coordinates)<10000:raise ValueError("insufficient Census place rows")
    schedules={}
    for season in SEASONS:
        rows=[]
        for first,last in windows(season):
            part=existing_batch(token,season,first,last)
            if part is None:raise ValueError("missing schedule batch")
            rows.extend(part)
        schedules[season]=rows
    rows=[r for rs in schedules.values() for r in rs]
    # No timezone dependency is required for this altitude-only audit.
    resolve=resolver(rows,coordinates,lambda **_: "UTC")
    points={v[1:3] for row in rows if (v:=resolve(row)) is not None}
    if not points:raise ValueError("no geographic matches")
    heights=elevations(points,fetch_elevation)
    if len(heights)<.9*len(points):raise ValueError("insufficient elevation response coverage")
    def resolve_height(row):
        v=resolve(row)
        return heights.get(v[1:3]) if v else None
    obj=request(token,"GET",INPUT)
    if obj.get("encoding")!="base64":raise ValueError("input encoding")
    inputs=load_inputs(base64.b64decode(obj["content"]))
    result={"gazetteer_source":URL,"gazetteer_sha256":hashlib.sha256(data).hexdigest(),"elevation_source":ELEVATION_URL,
            "attribution":ATTRIBUTION,"input_sha":obj.get("sha"),"city_points_requested":len(points),
            "city_points_resolved":len(heights),"elevation_batches":math.ceil(len(points)/BATCH),
            "city_elevation_ft":[[lat,lon,ft] for (lat,lon),ft in sorted(heights.items())],
            "notes":"City terrain proxies, not exact venue elevations, itineraries, home altitude or acclimatization. Prior game location only; rest measured tip-to-tip. Source venue flag unverified. Historical availability and quote timestamps not verified. Thresholds fixed for exploratory audit; no Totals v1 predictions used. No sports API calls.",
            "audits":[audit(schedules,inputs,resolve_height,lag) for lag in (6,12)]}
    payload=json.dumps(result,indent=2,sort_keys=True).encode()
    if len(payload)>900000:raise ValueError("audit too large")
    request(token,"PUT",f"/contents/elevation_audits/{run}-{attempt}.json",{"branch":"main","message":"Archive historical city elevation proxy audit","content":base64.b64encode(payload).decode()})
    print("ELEVATION_SOURCE_QC "+json.dumps({"points":len(points),"resolved":len(heights),"batches":result["elevation_batches"]}))
    for a in result["audits"]:print("ELEVATION_PROXY_QC "+json.dumps({"lag":a["lag_hours"],**a["qc"]},sort_keys=True))

if __name__=="__main__":main()
