"""One-request historical schedule pilot; private research only."""
import argparse
import base64
import csv
import io
import json
import os
import re
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
from urllib.parse import urlencode
from urllib.request import Request, build_opener
from urllib.error import HTTPError
from zoneinfo import ZoneInfo
from cbb_private_export import DEST, request, NoRedirect

PT=ZoneInfo("America/Los_Angeles")
FIELDS=("game_id","season","start_utc","start_time_tbd","home_team_id","away_team_id",
        "home_team","away_team","home_conference","away_conference","status","home_score","away_score",
        "regulation_home","regulation_away","went_overtime","venue_id","venue","city","state",
        "neutral_site_source","venue_verified","final_observed_utc","retrieved_utc")
STATES={"scheduled","in_progress","final","postponed","cancelled"}


def day_range(first,last,today):
    first,last=date.fromisoformat(first),date.fromisoformat(last)
    if first>last or last>=today or (last-first).days>=14:
        raise ValueError("range must be 1-14 completed Pacific dates")
    season=first.year+(first.month>=7)
    if last.year+(last.month>=7)!=season:
        raise ValueError("range crosses season")
    lo=datetime.combine(first,time.min,PT).astimezone(timezone.utc)
    hi=datetime.combine(last+timedelta(days=1),time.min,PT).astimezone(timezone.utc)
    return season,lo,hi


def integer(x):
    return type(x) is int and x>=0


def normalize(data,season,lo,hi,retrieved):
    if not isinstance(data,list) or len(data)>=3000 or not data:
        raise ValueError("empty, truncated or unexpected response")
    rows=[]
    seen=set()
    for g in data:
        gid,hid,aid=g.get("id"),g.get("homeTeamId"),g.get("awayTeamId")
        if not all(integer(x) and x>0 for x in (gid,hid,aid)) or gid in seen or hid==aid:
            raise ValueError("invalid or duplicate game identity")
        seen.add(gid)
        tip=datetime.fromisoformat(g["startDate"].replace("Z","+00:00"))
        if tip.tzinfo is None or not lo<=tip<hi or g.get("season")!=season:
            raise ValueError("game outside requested range")
        status=g.get("status")
        if status not in STATES:
            raise ValueError("unknown status")
        h,a=g.get("homePoints"),g.get("awayPoints")
        valid_final=status=="final" and integer(h) and integer(a) and h!=a
        if status=="final" and not valid_final:
            status="review"
        row=dict.fromkeys(FIELDS,"")
        row.update(game_id=gid,season=season,start_utc=tip.astimezone(timezone.utc).isoformat(),
                   start_time_tbd=str(g.get("startTimeTbd")).lower(),home_team_id=hid,away_team_id=aid,
                   home_team=g.get("homeTeam"),away_team=g.get("awayTeam"),
                   home_conference=g.get("homeConference"),away_conference=g.get("awayConference"),
                   status=status,venue_id=g.get("venueId"),venue=g.get("venue"),city=g.get("city"),
                   state=g.get("state"),neutral_site_source=str(g.get("neutralSite")).lower(),
                   venue_verified="false",retrieved_utc=retrieved)
        if not row["home_team"] or not row["away_team"]:
            raise ValueError("missing team names")
        if valid_final:
            row.update(home_score=h,away_score=a)
            hp,ap=g.get("homePeriodPoints"),g.get("awayPeriodPoints")
            if (isinstance(hp,list) and isinstance(ap,list) and len(hp)==len(ap)>=2
                    and all(integer(x) for x in hp+ap) and sum(hp)==h and sum(ap)==a):
                rh,ra=sum(hp[:2]),sum(ap[:2])
                ot=len(hp)>2
                if (ot and rh==ra) or (not ot and rh!=ra):
                    row.update(regulation_home=rh,regulation_away=ra,went_overtime=str(ot).lower())
        # Historical response has no point-in-time result availability.
        # Leave final_observed_utc blank, even for a valid final.
        rows.append(row)
    return sorted(rows,key=lambda r:(r["start_utc"],r["game_id"]))


def csv_bytes(rows):
    buf=io.StringIO(newline="")
    w=csv.DictWriter(buf,fieldnames=FIELDS,lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    data=buf.getvalue().encode()
    if len(data)>900000:
        raise ValueError("private batch exceeds safe size")
    return data


def coverage(rows):
    return {"games":len(rows),"teams":len({r[k] for r in rows for k in ("home_team_id","away_team_id")}),
            "status":dict(Counter(r["status"] for r in rows)),
            "venue_id_present":sum(bool(r["venue_id"]) for r in rows),
            "non_d1_conference_missing":sum(not r["home_conference"] or not r["away_conference"] for r in rows),
            "period_scores_verified":sum(r["went_overtime"]!="" for r in rows),
            "start_time_tbd":sum(r["start_time_tbd"]!="false" for r in rows),
            "historical_availability_verified":0}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--first",required=True)
    p.add_argument("--last",required=True)
    args=p.parse_args()
    try:
        season,lo,hi=day_range(args.first,args.last,datetime.now(PT).date())
        token=os.environ["CBB_RESEARCH_TOKEN"].strip()
        key=os.environ["CBBD_API_KEY"].strip()
        if not token or not key:
            raise ValueError("missing credentials")
        run,attempt=os.environ["GITHUB_RUN_ID"],os.environ["GITHUB_RUN_ATTEMPT"]
        if not all(re.fullmatch(r"\d+",v) for v in (run,attempt)):
            raise ValueError("invalid workflow identity")
        repo=request(token,"GET")
        if repo.get("full_name")!=DEST or repo.get("private") is not True or repo.get("default_branch")!="main":
            raise ValueError("private destination required")
        path="/contents/historical_schedules/"+str(season)+"/"+args.first+"_"+args.last+"/"+run+"-"+attempt+".csv"
        try:
            request(token,"GET",path+"?ref=main")
        except HTTPError as e:
            if e.code!=404:
                raise
        else:
            print("HISTORY_PILOT=ALREADY_SAVED no_provider_request")
            return 0
        params={"season":season,"startDateRange":lo.isoformat(),"endDateRange":(hi-timedelta(seconds=1)).isoformat()}
        req=Request("https://api.collegebasketballdata.com/games?"+urlencode(params),
                    headers={"Authorization":"Bearer "+key,"User-Agent":"CBB-Historical-Research"})
        with build_opener(NoRedirect()).open(req,timeout=60) as response:
            data=json.load(response)
        rows=normalize(data,season,lo,hi,datetime.now(timezone.utc).isoformat())
        request(token,"PUT",path,{"branch":"main","message":"Archive bounded historical schedule research batch",
                                  "content":base64.b64encode(csv_bytes(rows)).decode("ascii")})
        print("HISTORY_PILOT=SAVED "+json.dumps(coverage(rows),sort_keys=True))
        return 0
    except HTTPError as e:
        print("HISTORY_PILOT=FAILED http_status="+str(e.code))
    except (OSError,ValueError,KeyError,TypeError):
        print("HISTORY_PILOT=FAILED input_or_connection_error")
    return 1


if __name__=="__main__":
    raise SystemExit(main())
