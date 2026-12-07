"""Versioned Pacific-date cache and non-mutating team box-score quality audit."""
import hashlib
import json
import math
from collections import Counter,defaultdict
from datetime import datetime,date,time,timedelta,timezone
from pathlib import Path
from zoneinfo import ZoneInfo
PT=ZoneInfo("America/Los_Angeles")
SCHEMA=2
FIELDS=("possessions","points.total","fieldGoals.made","fieldGoals.attempted","twoPointFieldGoals.made","twoPointFieldGoals.attempted","threePointFieldGoals.made","threePointFieldGoals.attempted","freeThrows.made","freeThrows.attempted","rebounds.offensive","rebounds.defensive","turnovers.total","assists","steals","blocks","points.inPaint","points.fastBreak","points.offTurnovers")
def stamp(x):
    t=datetime.fromisoformat(x.replace("Z","+00:00"))
    if t.tzinfo is None:raise ValueError("timezone missing")
    return t
def bounds(first,last):
    lo=datetime.combine(first,time.min,PT).astimezone(timezone.utc)
    hi=datetime.combine(last+timedelta(days=1),time.min,PT).astimezone(timezone.utc)-timedelta(seconds=1)
    return lo,hi
def canonical(rows):
    return json.dumps(rows,sort_keys=True,separators=(",",":"),allow_nan=False).encode()
def validate(rows,first,last,season):
    if not isinstance(rows,list):raise ValueError("not a list")
    seen={};games=set()
    for row in rows:
        if not isinstance(row,dict):raise ValueError("invalid row")
        gid,tid=row["gameId"],row["teamId"]
        if type(gid) is not int or type(tid) is not int or gid<=0 or tid<=0 or row["season"]!=season:raise ValueError("invalid identity")
        if not first<=stamp(row["startDate"]).astimezone(PT).date()<=last:raise ValueError("box score outside requested Pacific window")
        key=(gid,tid)
        if key in seen and seen[key]!=row:raise ValueError("conflicting duplicate team box score")
        seen[key]=row;games.add(gid)
    if len(games)>=3000:raise ValueError("provider game limit reached")
    return list(seen.values())
def envelope(rows,first,last,season,now):
    rows=validate(rows,first,last,season)
    return {"schema":SCHEMA,"first":first.isoformat(),"last":last.isoformat(),"season":season,
            "retrieved_utc":now.isoformat(),"sha256":hashlib.sha256(canonical(rows)).hexdigest(),"rows":rows}
def read(path,first,last,season,now):
    a=json.loads(Path(path).read_text())
    if (a["schema"],a["first"],a["last"],a["season"])!=(SCHEMA,first.isoformat(),last.isoformat(),season):raise ValueError("cache identity mismatch")
    seen=stamp(a["retrieved_utc"])
    if seen>now:raise ValueError("future cache")
    # Overnight capture must be refreshed after 06:00 PT once; empty chunks
    # also expire after six hours until the correction horizon has passed.
    cutoff=datetime.combine(last+timedelta(days=1),time(6),PT)
    if seen<cutoff<=now:raise ValueError("overnight provisional cache")
    if not a["rows"] and now-seen>timedelta(hours=6):raise ValueError("empty cache requires recheck")
    if hashlib.sha256(canonical(a["rows"])).hexdigest()!=a["sha256"]:raise ValueError("cache checksum mismatch")
    return validate(a["rows"],first,last,season)
def numeric(obj,path):
    for key in path.split("."):
        if not isinstance(obj,dict) or key not in obj:return None
        obj=obj[key]
    if isinstance(obj,bool) or not isinstance(obj,(int,float)) or not math.isfinite(obj) or obj<0:return None
    return obj
def audit(rows):
    missing=Counter();games=defaultdict(set);played=0;affected=0;zero_scores=0
    for row in rows:
        t=row.get("teamStats");o=row.get("opponentStats")
        a=numeric(t,"points.total");b=numeric(o,"points.total")
        if (a or 0)==0 and (b or 0)==0:
            zero_scores+=1;continue
        played+=1;games[row["gameId"]].add(row["teamId"])
        bad=False
        for label,stats in (("team",t),("opponent",o)):
            for f in FIELDS:
                if numeric(stats,f) is None:missing[label+"."+f]+=1;bad=True
        affected+=bad
    return {"schema":SCHEMA,"rows":len(rows),"played_rows":played,"no_score_rows":zero_scores,
            "games_with_played_rows":len(games),"one_sided_games":sum(len(v)==1 for v in games.values()),
            "rows_with_missing_or_invalid_fields":affected,"missing_fields":dict(missing),
            "status":"REVIEW" if affected or any(len(v)!=2 for v in games.values()) else "STRUCTURE_OK",
            "note":"Internal row checks, not independent schedule completeness. Missing-value feature semantics remain frozen pending matched parity audit."}
