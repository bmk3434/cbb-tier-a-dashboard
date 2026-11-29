"""Retrospective city-to-city travel proxy audit; not actual team travel or verified arena coordinates."""
import base64
import csv
import hashlib
import io
import json
import math
import os
import re
import zipfile
from collections import Counter, defaultdict
from datetime import datetime,timedelta
from urllib.request import Request,build_opener
from zoneinfo import ZoneInfo
from cbb_private_export import DEST,request,NoRedirect
from cbb_historical_bulk import existing_batch,windows
from cbb_fatigue_alignment import INPUT,load_inputs,name,stats,fatigue
from cbb_situational_features import distance

URL="https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2025_Gazetteer/2025_Gaz_place_national.zip"
SUFFIX=re.compile(r" (?:city|town|village|borough|CDP|municipality|urban county|metro government)(?: \(balance\))?$",re.I)
SEASONS=(2023,2024,2025,2026)

def city_key(city,state):
    return (state.strip().upper(),name(city.strip()))

def places(data):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        files=[x for x in z.infolist() if x.filename.lower().endswith(".txt")]
        if len(files)!=1 or files[0].file_size>25_000_000:
            raise ValueError("unexpected Census archive")
        s=z.read(files[0]).decode("utf-8-sig")
    delimiter="|" if "|" in s.splitlines()[0] else "\t"
    reader=csv.DictReader(io.StringIO(s),delimiter=delimiter)
    if not {"USPS","NAME","INTPTLAT","INTPTLONG"}<={x.strip() for x in reader.fieldnames or []}:
        raise ValueError("unexpected Census columns")
    result=defaultdict(set)
    for row in reader:
        row={k.strip():v.strip() for k,v in row.items()}
        label=row["NAME"]
        key=city_key(SUFFIX.sub("",label),row["USPS"])
        lat,lon=float(row["INTPTLAT"]),float(row["INTPTLONG"])
        if -90<=lat<=90 and -180<=lon<=180:
            result[key].add((lat,lon))
    return {k:next(iter(v)) for k,v in result.items() if len(v)==1}

def resolver(rows,coordinates,timezone_at):
    """A stable venue ID must have one observed normalized city/state pair."""
    venue_keys=defaultdict(set)
    for row in rows:
        vid=row.get("venue_id","")
        if vid and row.get("city") and row.get("state"):
            venue_keys[vid].add(city_key(row["city"],row["state"]))
    lookup={}
    for vid,keys in venue_keys.items():
        if len(keys)!=1:
            continue
        key=next(iter(keys))
        if key not in coordinates:
            continue
        lat,lon=coordinates[key]
        tz=timezone_at(lng=lon,lat=lat)
        if tz:
            lookup[vid]=(key,lat,lon,ZoneInfo(tz))
    def resolve(row):
        value=lookup.get(row.get("venue_id",""))
        if value and value[0]==city_key(row.get("city",""),row.get("state","")):
            return value
        return None
    return resolve

def leg(events,tip,row,resolve,lag):
    f=fatigue(events,tip,lag)
    if f is None:
        return None
    prior=[x for x in events if x[0]<tip and x[1]["status"]=="final" and x[1]["start_time_tbd"]=="false" and tip-x[0]>=timedelta(hours=lag)]
    old,new=resolve(prior[-1][1]),resolve(row)
    if old is None or new is None:
        return None
    miles=distance(old[1:3],new[1:3])
    offset=(tip.astimezone(new[3]).utcoffset()-tip.astimezone(old[3]).utcoffset()).total_seconds()/3600
    return {"miles":miles,"offset":offset,"rest":f["rest"]}

def bucket(miles):
    if miles<100:return "under_100"
    if miles<500:return "100_to_499"
    if miles<1000:return "500_to_999"
    return "1000_plus"

def audit(schedules,inputs,resolve,lag):
    raw,totals,ats,oof=defaultdict(list),defaultdict(list),defaultdict(list),defaultdict(list)
    qc=Counter()
    seen=set()
    for season,rows in sorted(schedules.items()):
        hist=defaultdict(list)
        for row in sorted(rows,key=lambda x:(datetime.fromisoformat(x["start_utc"]),x["game_id"])):
            gid=row["game_id"]
            if gid in seen:raise ValueError("duplicate schedule ID")
            seen.add(gid)
            tip=datetime.fromisoformat(row["start_utc"])
            hid,aid=row["home_team_id"],row["away_team_id"]
            try:
                qc["schedule_games"]+=1
                if resolve(row):qc["city_resolved"]+=1
                if row["status"]!="final" or row["start_time_tbd"]!="false":continue
                h,a=leg(hist[hid],tip,row,resolve,lag),leg(hist[aid],tip,row,resolve,lag)
                if h is None or a is None:continue
                qc["both_legs_available"]+=1
                hs,aw=int(row["home_score"]),int(row["away_score"])
                venue="neutral_source" if row["neutral_site_source"]=="true" else "nonneutral_source" if row["neutral_site_source"]=="false" else "unknown_venue"
                tags=["all","max_leg/"+bucket(max(h["miles"],a["miles"]))]
                max_offset=max(abs(h["offset"]),abs(a["offset"]))
                tags.append("offset/"+("2plus" if max_offset>=2 else "1_to_under_2" if max_offset>=1 else "under_1"))
                if max(h["miles"],a["miles"])>=1000 and min(h["rest"],a["rest"])<=48:
                    tags.append("long_leg_and_either_short_rest")
                if any(x["miles"]>=1000 and x["rest"]<=48 for x in (h,a)):
                    tags.append("same_team_long_leg_short_rest")
                for tag in tags:
                    raw[f"{season}/{tag}"].append(hs+aw)
                m=inputs.get(gid)
                if m is None:continue
                if (int(m["Season"])!=season or name(m["Home_Team"])!=name(row["home_team"]) or name(m["Away_Team"])!=name(row["away_team"])):
                    qc["identity_review"]+=1;continue
                sp=m["Home_Spread"]
                if ((m["Home_Score"] is not None and m["Home_Score"]!=hs) or
                    (m["Away_Score"] is not None and m["Away_Score"]!=aw) or
                    (m["Actual_ATS_Margin"] is not None and (sp is None or abs(hs-aw+sp-m["Actual_ATS_Margin"])>1e-6))):
                    qc["score_review"]+=1;continue
                qc["market_aligned"]+=1
                for tag in tags:
                    for key in (f"all/{tag}",f"{season}/{tag}",f"all/{venue}/{tag}"):
                        if m["Market_Total"] is not None:totals[key].append(hs+aw-m["Market_Total"])
                if sp is not None:
                    for direction,team,opp in ((1,h,a),(-1,a,h)):
                        side_tags=[]
                        if team["miles"]-opp["miles"]>=500:side_tags.append("travel_disadvantage_500")
                        if team["miles"]>=1000 and opp["miles"]<500:side_tags.append("long_vs_short")
                        if team["offset"]>=2 and abs(opp["offset"])<1:side_tags.append("east_2plus_vs_no_shift")
                        if team["offset"]<=-2 and abs(opp["offset"])<1:side_tags.append("west_2plus_vs_no_shift")
                        for tag in side_tags:
                            for key in (f"all/{tag}",f"{season}/{tag}",f"all/{venue}/{tag}"):
                                ats[key].append((hs-aw+sp)*direction)
                                if m["Predicted_ATS_Margin"] is not None:
                                    oof[key].append((hs-aw+sp-m["Predicted_ATS_Margin"])*direction)
            finally:
                hist[hid].append((tip,row));hist[aid].append((tip,row))
    return {"lag_hours":lag,"qc":dict(qc),"raw_totals":{k:stats(v) for k,v in sorted(raw.items())},
            "market_total_residual":{k:stats(v) for k,v in sorted(totals.items())},
            "ats_margin_travel_disadvantaged_side":{k:stats(v) for k,v in sorted(ats.items())},
            "ats_v4_oof_residual":{k:stats(v) for k,v in sorted(oof.items())}}

def main():
    from timezonefinder import TimezoneFinder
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
    resolve=resolver(rows,coordinates,TimezoneFinder().timezone_at)
    obj=request(token,"GET",INPUT)
    if obj.get("encoding")!="base64":raise ValueError("input encoding")
    inputs=load_inputs(base64.b64decode(obj["content"]))
    result={"source":URL,"source_sha256":hashlib.sha256(data).hexdigest(),"input_sha":obj.get("sha"),
            "notes":"2025 Census place internal points, exact normalized city/state match and consistent venue ID. Not arena verification or actual team itinerary. Distance is last-game city to target city, not travel miles. Offsets are venue zone differences at target tip, not body clock. Historical lag assumptions and archived lines are unverified; no Totals v1 prediction input. Exploratory multiple comparisons.",
            "audits":[audit(schedules,inputs,resolve,lag) for lag in (6,12)]}
    payload=json.dumps(result,indent=2,sort_keys=True).encode()
    request(token,"PUT",f"/contents/travel_audits/{run}-{attempt}.json",{"branch":"main","message":"Archive city travel proxy audit","content":base64.b64encode(payload).decode()})
    for a in result["audits"]:print("TRAVEL_PROXY_QC "+json.dumps({"lag":a["lag_hours"],**a["qc"]},sort_keys=True))

if __name__=="__main__":main()
