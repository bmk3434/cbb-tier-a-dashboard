"""Resumable historical schedule collection; bounded, manual, private only."""
import argparse
import base64
import csv
import io
import json
import os
import re
import time
from collections import Counter
from datetime import date, datetime, timedelta
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, build_opener
from cbb_historical_schedule import FIELDS, PT, day_range, normalize, csv_bytes, coverage
from cbb_private_export import DEST, request, NoRedirect

SEASONS=(2023,2024,2025,2026)


def windows(season):
    # Covers the ordinary NCAA regular season and postseason with early-season buffer.
    # Preserve the exact successful 2025 pilot window, so it can be reused.
    start,end=date(season-1,10,15),date(season,4,30)
    boundaries=[(start,end)]
    if season==2026:
        boundaries=[(start,date(2025,11,2)),(date(2025,11,3),date(2025,11,16)),
                    (date(2025,11,17),end)]
    for first,last in boundaries:
        while first<=last:
            stop=min(first+timedelta(days=13),last)
            yield first.isoformat(),stop.isoformat()
            first=stop+timedelta(days=1)


def directory(season,first,last):
    return "/contents/historical_schedules/"+str(season)+"/"+first+"_"+last


def validate_saved(data,season,first,last):
    reader=csv.DictReader(io.StringIO(data.decode("utf-8"),newline=""))
    if tuple(reader.fieldnames or ())!=FIELDS:
        raise ValueError("saved schema mismatch")
    rows=list(reader)
    _,lo,hi=day_range(first,last,datetime.now(PT).date())
    seen=set()
    for row in rows:
        if None in row or any(v is None for v in row.values()):
            raise ValueError("malformed saved row")
        gid=row["game_id"]
        tip=datetime.fromisoformat(row["start_utc"])
        if (not gid.isdigit() or int(gid)<=0 or gid in seen or
                row["season"]!=str(season) or tip.tzinfo is None or not lo<=tip<hi):
            raise ValueError("saved identity/date mismatch")
        if not all(row[k].isdigit() and int(row[k])>0 for k in ("home_team_id","away_team_id")) or row["home_team_id"]==row["away_team_id"]:
            raise ValueError("invalid saved team identity")
        if row["status"] not in ("final","scheduled","in_progress","postponed","cancelled","review"):
            raise ValueError("saved status invalid")
        if row["status"]=="final" and (not all(row[k].isdigit() for k in ("home_score","away_score")) or row["home_score"]==row["away_score"]):
            raise ValueError("invalid saved final")
        seen.add(gid)
    return rows


def existing_batch(token,season,first,last):
    path=directory(season,first,last)
    try:
        entries=request(token,"GET",path+"?ref=main")
    except HTTPError as e:
        if e.code==404:
            return None
        raise
    if not isinstance(entries,list) or not entries:
        raise ValueError("unexpected batch directory")
    files=[x for x in entries if x.get("type")=="file" and re.fullmatch(r"\d+-\d+\.csv",x.get("name",""))]
    if len(files)!=len(entries):
        raise ValueError("unexpected file in batch")
    datasets=[]
    for file in files:
        obj=request(token,"GET",path+"/"+file["name"]+"?ref=main")
        if obj.get("encoding")!="base64":
            raise ValueError("saved encoding")
        rows=validate_saved(base64.b64decode(obj["content"]),season,first,last)
        datasets.append(rows)
    # Multiple snapshots may differ in retrieval timestamp only.
    def comparable(rows):
        return sorted(tuple(r[k] for k in FIELDS if k!="retrieved_utc") for r in rows)
    if any(comparable(r)!=comparable(datasets[0]) for r in datasets[1:]):
        raise ValueError("conflicting saved batches require review")
    return datasets[0]


def fetch_batch(key,season,first,last):
    _,lo,hi=day_range(first,last,datetime.now(PT).date())
    params={"season":season,"startDateRange":lo.isoformat(),"endDateRange":(hi-timedelta(seconds=1)).isoformat()}
    req=Request("https://api.collegebasketballdata.com/games?"+urlencode(params),
                headers={"Authorization":"Bearer "+key,"User-Agent":"CBB-Historical-Research"})
    with build_opener(NoRedirect()).open(req,timeout=60) as response:
        data=json.load(response)
    # A literal empty list is recorded as an empty response, not proof of no games.
    if data==[]:
        return []
    return normalize(data,season,lo,hi,datetime.now(PT).isoformat())


def collect(token,key,selected,run,attempt,max_requests):
    attempted=saved=reused=empty=deferred=0
    global_ids=set()
    for season in selected:
        counts=Counter()
        season_rows=[]
        for first,last in windows(season):
            rows=existing_batch(token,season,first,last)
            if rows is None:
                if attempted>=max_requests:
                    deferred+=1
                    counts["deferred"]+=1
                    continue
                attempted+=1
                print("HISTORY_BULK_REQUEST season="+str(season)+" range="+first+"_"+last+" attempted="+str(attempted),flush=True)
                rows=fetch_batch(key,season,first,last)
                data=csv_bytes(rows)
                rows=validate_saved(data,season,first,last)
                fresh=True
            else:
                fresh=False
            ids={r["game_id"] for r in rows}
            if ids & global_ids:
                raise ValueError("duplicate game across date batches/seasons")
            if fresh:
                request(token,"PUT",directory(season,first,last)+"/"+run+"-"+attempt+".csv",
                        {"branch":"main","message":"Archive bounded historical schedule research batch",
                         "content":base64.b64encode(data).decode("ascii")})
                saved+=1
                counts["saved"]+=1
                time.sleep(.5)
            else:
                reused+=1
                counts["reused"]+=1
            if not rows:
                empty+=1
                counts["empty_response"]+=1
                print("HISTORY_BULK_EMPTY season="+str(season)+" range="+first+"_"+last,flush=True)
            global_ids.update(ids)
            season_rows.extend(rows)
        print("HISTORY_BULK_SEASON "+json.dumps({"season":season,**counts,**coverage(season_rows)},sort_keys=True),flush=True)
    print("HISTORY_BULK "+json.dumps({"attempted":attempted,"saved":saved,"reused":reused,"empty_response":empty,
          "deferred":deferred,"unique_games":len(global_ids),"all_windows_archived":deferred==0,
          "schedule_completeness_certified":False},sort_keys=True),flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--season",choices=["all",*map(str,SEASONS)],default="all")
    p.add_argument("--max-requests",type=int,default=60)
    a=p.parse_args()
    try:
        if not 0<=a.max_requests<=60:
            raise ValueError("request budget must be 0-60")
        token,key=os.environ["CBB_RESEARCH_TOKEN"].strip(),os.environ["CBBD_API_KEY"].strip()
        run,attempt=os.environ["GITHUB_RUN_ID"],os.environ["GITHUB_RUN_ATTEMPT"]
        if not token or not key or not all(re.fullmatch(r"\d+",v) for v in (run,attempt)):
            raise ValueError("credentials or workflow identity invalid")
        repo=request(token,"GET")
        if repo.get("full_name")!=DEST or repo.get("private") is not True or repo.get("default_branch")!="main":
            raise ValueError("private destination required")
        collect(token,key,SEASONS if a.season=="all" else (int(a.season),),run,attempt,a.max_requests)
        return 0
    except HTTPError as e:
        print("HISTORY_BULK_FAILED http_status="+str(e.code))
    except (OSError,ValueError,KeyError,TypeError):
        print("HISTORY_BULK_FAILED input_or_connection_error")
    return 1


if __name__=="__main__":
    raise SystemExit(main())
