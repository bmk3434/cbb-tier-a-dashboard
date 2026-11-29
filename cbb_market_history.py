"""Research-only pre-tip market observations from the scanner's existing /lines response."""
import base64
import csv
import io
import math
import os
import re
import statistics
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from cbb_private_export import DEST, request, parse_time

MARKETS = {"home_spread":"spread", "total":"overUnder",
           "home_moneyline":"homeMoneyline", "away_moneyline":"awayMoneyline",
           "opening_home_spread":"spreadOpen", "opening_total":"overUnderOpen"}
FIELDS = ("game_date","game_id","observed_at_utc","start_utc","home_team","away_team",
          "provider","provider_key","quote_timestamp_status","spread_orientation_status", *MARKETS)


def num(value, kind):
    if isinstance(value, bool) or value is None:
        return ""
    try:
        v = float(value)
    except (TypeError, ValueError, OverflowError):
        return ""
    if not math.isfinite(v):
        return ""
    if kind.endswith("total") and v <= 0:
        return ""
    if kind.endswith("moneyline") and (abs(v) < 100 or not v.is_integer()):
        return ""
    return format(v, ".15g")


def provider_key(name):
    return re.sub(r"[^a-z0-9]", "", name.casefold())


def collect(games, day, observed):
    if date.fromisoformat(day).isoformat() != day or observed.tzinfo is None:
        raise ValueError("invalid observation date/time")
    observed = observed.astimezone(timezone.utc)
    rows = {}
    conflicts = set()
    rejected = 0
    for game in games:
        try:
            gid = str(game["gameId"])
            start = parse_time(game["startDate"]).astimezone(timezone.utc)
            home, away = game["homeTeam"], game["awayTeam"]
            if (not re.fullmatch(r"\d+",gid) or not isinstance(home,str) or not home.strip()
                    or not isinstance(away,str) or not away.strip() or start <= observed):
                raise ValueError("invalid or post-tip game")
        except (KeyError,TypeError,ValueError,AttributeError):
            rejected += 1
            continue
        for line in game.get("lines") or []:
            if not isinstance(line,dict):
                rejected += 1
                continue
            book = line.get("provider")
            if not isinstance(book,str) or not provider_key(book):
                rejected += 1
                continue
            key = (gid, provider_key(book))
            market = {f:num(line.get(source),f) for f,source in MARKETS.items()}
            if not any(market[f] != "" for f in ("home_spread","total","home_moneyline","away_moneyline")):
                rejected += 1
                continue
            row = dict(game_date=day,game_id=gid,observed_at_utc=observed.isoformat(),
                       start_utc=start.isoformat(),home_team=home,away_team=away,
                       provider=book,provider_key=key[1],
                       quote_timestamp_status="provider_timestamp_unavailable",
                       spread_orientation_status="raw_unverified",**market)
            if key in rows:
                if any(row[f]!=rows[key][f] for f in FIELDS if f!="provider"):
                    conflicts.add(key)
                else:
                    rejected += 1
            else:
                rows[key]=row
    for key in conflicts:
        del rows[key]
    return [rows[k] for k in sorted(rows)], rejected, len(conflicts)


def batch_bytes(rows):
    buf=io.StringIO(newline="")
    writer=csv.DictWriter(buf,fieldnames=FIELDS,lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue().encode("utf-8")


def capture(path, games, day, observed):
    rows,rejected,conflicts=collect(games,day,observed)
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    data=batch_bytes(rows)
    if len(data)>900_000:
        raise ValueError("batch too large")
    path.write_bytes(data)
    return {"rows":len(rows),"games":len({r["game_id"] for r in rows}),
            "providers":len({r["provider_key"] for r in rows}),
            "rejected":rejected,"conflicts":conflicts}


def validate(data, day):
    reader=csv.DictReader(io.StringIO(data.decode("utf-8")))
    if tuple(reader.fieldnames or [])!=FIELDS or len(data)>900_000:
        raise ValueError("unexpected batch schema or size")
    rows=list(reader)
    seen=set()
    times=set()
    for r in rows:
        k=(r["game_id"],r["provider_key"])
        if (r["game_date"]!=day or not re.fullmatch(r"\d+",r["game_id"])
                or not r["provider_key"] or r["provider_key"]!=provider_key(r["provider"])
                or not r["home_team"] or not r["away_team"]
                or r["quote_timestamp_status"]!="provider_timestamp_unavailable"
                or r["spread_orientation_status"]!="raw_unverified"
                or parse_time(r["observed_at_utc"])>=parse_time(r["start_utc"])
                or k in seen or None in r):
            raise ValueError("invalid market observation")
        if any(r[f]!="" and num(r[f],f)!=r[f] for f in MARKETS):
            raise ValueError("invalid market value")
        seen.add(k)
        times.add(r["observed_at_utc"])
    if len(times)>1:
        raise ValueError("multiple observation times in batch")
    return rows


def export(token, day, run, attempt, data):
    if date.fromisoformat(day).isoformat()!=day or not all(re.fullmatch(r"\d+",x) for x in (run,attempt)):
        raise ValueError("invalid batch identity")
    rows=validate(data,day)
    repo=request(token,"GET")
    if repo.get("full_name")!=DEST or repo.get("private") is not True or repo.get("default_branch")!="main":
        raise ValueError("private destination check failed")
    path="/contents/market_snapshots/"+day+"/"+run+"-"+attempt+".csv"
    try:
        old=request(token,"GET",path+"?ref=main")
    except HTTPError as e:
        if e.code!=404:
            raise
    else:
        if old.get("encoding")=="base64" and base64.b64decode(old["content"])==data:
            return "already_saved",len(rows)
        raise ValueError("immutable batch differs")
    request(token,"PUT",path,{"message":"Archive private pre-tip market observations",
                              "content":base64.b64encode(data).decode("ascii"),"branch":"main"})
    return "saved",len(rows)


def summarize(rows):
    """Descriptive, same-observation totals and raw spread dispersion, not bet prices."""
    groups=defaultdict(list)
    for r in rows:
        groups[(r["game_date"],r["game_id"],r["observed_at_utc"])].append(r)
    output=[]
    for (day,gid,at),group in sorted(groups.items()):
        if len({r["provider_key"] for r in group})!=len(group):
            raise ValueError("duplicate provider observation")
        if len({(r["home_team"],r["away_team"],r["start_utc"]) for r in group})!=1:
            raise ValueError("conflicting game identity")
        totals=[float(r["total"]) for r in group if r["total"]!=""]
        spreads=[float(r["home_spread"]) for r in group if r["home_spread"]!=""]
        # Raw spread values are not independently venue/orientation verified.
        output.append(dict(game_date=day,game_id=gid,observed_at_utc=at,
                           provider_count=len(group),total_provider_count=len(totals),
                           lowest_total=min(totals) if totals else None,
                           highest_total=max(totals) if totals else None,
                           median_total=statistics.median(totals) if totals else None,
                           total_range=max(totals)-min(totals) if len(totals)>1 else None,
                           raw_spread_range=max(spreads)-min(spreads) if len(spreads)>1 else None))
    return output


def movement(rows):
    """Opening-to-observed and successive observed deltas by book; never true CLV."""
    groups=defaultdict(list)
    for r in rows:
        groups[(r["game_date"],r["game_id"],r["provider_key"])].append(r)
    result=[]
    for key,group in sorted(groups.items()):
        if len({(r["home_team"],r["away_team"],r["start_utc"]) for r in group})!=1:
            raise ValueError("conflicting game identity")
        previous={}
        seen=set()
        for r in sorted(group,key=lambda x:parse_time(x["observed_at_utc"])):
            instant=parse_time(r["observed_at_utc"])
            if instant in seen:
                raise ValueError("duplicate market timestamp")
            seen.add(instant)
            d=dict(game_date=key[0],game_id=key[1],provider_key=key[2],observed_at_utc=r["observed_at_utc"])
            for field in ("home_spread","total"):
                now=float(r[field]) if r[field]!="" else None
                opening=float(r["opening_"+field]) if r["opening_"+field]!="" else None
                prior=previous.get(field)
                d[field+"_from_open"]=now-opening if now is not None and opening is not None else None
                d[field+"_from_previous"]=now-prior if now is not None and prior is not None else None
                previous[field]=now
            result.append(d)
    return result


def main():
    token=os.environ.get("CBB_RESEARCH_TOKEN","").strip()
    if not token:
        print("MARKET_EXPORT=NOT_CONFIGURED")
        return 1
    try:
        day=os.environ["CBB_TARGET_DATE"]
        data=(Path("output")/("market_"+day+".csv")).read_bytes()
        status,n=export(token,day,os.environ["GITHUB_RUN_ID"],os.environ["GITHUB_RUN_ATTEMPT"],data)
        print("MARKET_EXPORT="+status.upper()+" rows="+str(n))
        return 0
    except HTTPError as e:
        print("MARKET_EXPORT=FAILED http_status="+str(e.code))
    except (OSError,ValueError,TypeError,KeyError,AttributeError):
        print("MARKET_EXPORT=FAILED input_or_connection_error")
    return 1


if __name__=="__main__":
    raise SystemExit(main())
