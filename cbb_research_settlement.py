"""Daily private research settlement. Never modifies the public paper ledger."""
import argparse
import base64
import csv
import io
import os
import re
from datetime import date, datetime, time, timedelta, timezone
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, build_opener
from cbb_api_usage import measured_open
from zoneinfo import ZoneInfo
from cbb_private_export import DEST, request, NoRedirect

PT = ZoneInfo("America/Los_Angeles")
FIELDS = ("game_date", "game_id", "home_team", "away_team", "status",
          "home_score", "away_score", "regulation_home", "regulation_away",
          "went_overtime", "regulation_status", "source", "reason")
EMPTY = dict.fromkeys(FIELDS, "")
TERMINAL = {"final", "cancelled"}


def norm(s):
    return " ".join(str(s or "").casefold().split())


def points(x):
    return type(x) is int and x >= 0


def score_row(day, gid, teams, game):
    row = {**EMPTY, "game_date": day, "game_id": gid,
           "home_team": teams[0], "away_team": teams[1], "status": "missing",
           "source": "CBBD /games"}
    if game is None:
        return {**row, "reason": "game_not_returned"}
    if (norm(game.get("homeTeam")), norm(game.get("awayTeam"))) != tuple(map(norm, teams)):
        return {**row, "status": "review", "reason": "team_orientation_mismatch"}
    status = game.get("status")
    if status != "final":
        return {**row, "status": status if status in ("scheduled", "in_progress", "postponed", "cancelled") else "review",
                "reason": "not_final"}
    h, a = game.get("homePoints"), game.get("awayPoints")
    if not points(h) or not points(a) or h == a:
        return {**row, "status": "review", "reason": "invalid_final_score"}
    row.update(status="final", home_score=str(h), away_score=str(a),
               regulation_status="unavailable")
    hp, ap = game.get("homePeriodPoints"), game.get("awayPeriodPoints")
    if (isinstance(hp, list) and isinstance(ap, list) and len(hp) == len(ap)
            and len(hp) >= 2 and all(points(x) for x in hp+ap)
            and sum(hp) == h and sum(ap) == a):
        rh, ra = sum(hp[:2]), sum(ap[:2])
        ot = len(hp) > 2
        if (ot and rh == ra) or (not ot and rh != ra):
            row.update(regulation_home=str(rh), regulation_away=str(ra),
                       went_overtime=str(ot).lower(), regulation_status="verified_period_sums")
    return row


def read_contents(token, path, optional=False):
    try:
        return request(token, "GET", "/contents/" + path + "?ref=main")
    except HTTPError as exc:
        if optional and exc.code == 404:
            return None
        raise


def decode_file(obj):
    if obj.get("encoding") != "base64" or not obj.get("sha"):
        raise ValueError("invalid private file response")
    return base64.b64decode(obj["content"], validate=False)


def expected_games(token, day):
    listing = read_contents(token, "snapshots/" + day, optional=True)
    if listing is None:
        return {}
    if not isinstance(listing, list) or len(listing) >= 1000:
        raise ValueError("unexpected or truncated snapshot directory")
    games = {}
    for item in listing:
        name = item.get("name", "")
        if item.get("type") != "file" or not re.fullmatch(r"\d+-\d+\.csv", name):
            continue
        obj = read_contents(token, "snapshots/" + day + "/" + name)
        for row in csv.DictReader(io.StringIO(decode_file(obj).decode("utf-8-sig"))):
            gid = row["Game_ID"]
            teams = (row["Home_Team"], row["Away_Team"])
            if (row["Game_Date"] != day or not re.fullmatch(r"\d+", gid)
                    or not all(teams)):
                raise ValueError("invalid snapshot identity")
            if gid in games and games[gid] != teams:
                raise ValueError("conflicting snapshot team identity")
            games[gid] = teams
    return games


def fetch_games(key, first, last):
    start = datetime.combine(first, time.min, PT).astimezone(timezone.utc)
    end = datetime.combine(last+timedelta(days=1), time.min, PT).astimezone(timezone.utc)-timedelta(seconds=1)
    season = first.year + (first.month >= 7)
    if last.year + (last.month >= 7) != season:
        raise ValueError("date range crosses season boundary")
    url = "https://api.collegebasketballdata.com/games?" + urlencode(
        {"season":season, "startDateRange":start.isoformat(), "endDateRange":end.isoformat()})
    req = Request(url, headers={"Authorization":"Bearer "+key, "User-Agent":"CBB-Private-Research-Settlement"})
    import json
    with measured_open(build_opener(NoRedirect()).open, req, 60, 'CBBD', 'games') as response:
        data = json.load(response)
    if not isinstance(data, list) or len(data) >= 3000:
        raise ValueError("unexpected or truncated provider response")
    index = {}
    for g in data:
        gid = str(g["id"])
        if gid in index and index[gid] != g:
            raise ValueError("duplicate conflicting provider game")
        index[gid] = g
    return index


def csv_bytes(rows):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=FIELDS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8")


def merge_day(day, expected, index, prior):
    """Missing or nonfinal data cannot erase a previous valid final."""
    result = []
    for gid, teams in sorted(expected.items(), key=lambda p:int(p[0])):
        old = prior.get(gid)
        new = score_row(day, gid, teams, index.get(gid))
        if old and (old["game_date"] != day or
                    (old["home_team"], old["away_team"]) != teams):
            raise ValueError("prior result identity mismatch")
        if old and old["status"] == "final":
            if new["status"] != "final":
                new = old
            elif (old["home_score"], old["away_score"]) == (new["home_score"], new["away_score"]) and old["regulation_status"] == "verified_period_sums" and new["regulation_status"] != "verified_period_sums":
                new = old
        elif old and old["status"] == "cancelled" and new["status"] == "missing":
            new = old
        result.append(new)
    if set(prior)-set(expected):
        raise ValueError("previously recorded game missing from snapshots")
    return result


def settle_day(token, day, expected, index):
    path = "results/" + day + ".csv"
    old = read_contents(token, path, optional=True)
    old_bytes = decode_file(old) if old else None
    prior = {}
    if old_bytes is not None:
        for row in csv.DictReader(io.StringIO(old_bytes.decode())):
            if row["game_id"] in prior:
                raise ValueError("duplicate prior result")
            prior[row["game_id"]] = row
    rows = merge_day(day, expected, index, prior)
    data = csv_bytes(rows)
    if data != old_bytes:
        payload = {"message":"Update private research final scores", "branch":"main",
                   "content":base64.b64encode(data).decode("ascii")}
        if old:
            payload["sha"] = old["sha"]
        request(token, "PUT", "/contents/"+path, payload)
    final = sum(x["status"] == "final" for x in rows)
    cancelled = sum(x["status"] == "cancelled" for x in rows)
    reg = sum(x["regulation_status"] == "verified_period_sums" for x in rows)
    print(f"RESEARCH_SETTLEMENT date={day} games={len(rows)} final={final} regulation={reg} cancelled={cancelled} pending={len(rows)-final-cancelled}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", help="Optional one-day backfill (Pacific date, before today)")
    args = parser.parse_args()
    today = datetime.now(PT).date()
    days = [date.fromisoformat(args.date)] if args.date else [today-timedelta(days=i) for i in (3,2,1)]
    if any(d >= today for d in days):
        parser.error("only prior Pacific dates allowed")
    token = os.environ.get("CBB_RESEARCH_TOKEN","").strip()
    key = os.environ.get("CBBD_API_KEY","").strip()
    if not token or not key:
        print("RESEARCH_SETTLEMENT=NOT_CONFIGURED")
        return 1
    try:
        repo = request(token, "GET")
        if repo.get("full_name") != DEST or repo.get("private") is not True or repo.get("default_branch") != "main":
            raise ValueError("destination privacy check failed")
        expected = {d:expected_games(token,d.isoformat()) for d in days}
        needed = [d for d in days if expected[d]]
        if not needed:
            print("RESEARCH_SETTLEMENT=NO_SNAPSHOTS")
            return 0
        # One bounded provider call covers the entire correction window.
        index = fetch_games(key,min(needed),max(needed))
        for d in needed:
            settle_day(token,d.isoformat(),expected[d],index)
        return 0
    except HTTPError as exc:
        print("RESEARCH_SETTLEMENT=FAILED http_status="+str(exc.code))
    except (OSError,ValueError,TypeError,KeyError):
        print("RESEARCH_SETTLEMENT=FAILED input_or_connection_error")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
