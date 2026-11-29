"""Offline, as-of situational research features. No API access or live model changes."""
import argparse
import csv
import math
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

PT=ZoneInfo("America/Los_Angeles")
MISSING={"",None}


def instant(value):
    dt=datetime.fromisoformat(str(value).replace("Z","+00:00"))
    if dt.tzinfo is None:
        raise ValueError("timezone required")
    return dt.astimezone(timezone.utc)


def truth(value):
    return str(value).lower() in ("true","1","yes")


def identity(value):
    value=str(value or "").strip()
    if not value:
        raise ValueError("missing identity")
    return value


def venue(row):
    if not truth(row.get("venue_verified")):
        return None
    try:
        lat,lon=float(row["latitude"]),float(row["longitude"])
        if not (-90<=lat<=90 and -180<=lon<=180):
            return None
        zone=ZoneInfo(row["timezone"])
        return (lat,lon,zone)
    except (KeyError,ValueError,TypeError):
        return None


def distance(a,b):
    lat1,lon1,lat2,lon2=map(math.radians,(*a[:2],*b[:2]))
    h=math.sin((lat2-lat1)/2)**2+math.cos(lat1)*math.cos(lat2)*math.sin((lon2-lon1)/2)**2
    return round(3958.7613*2*math.asin(math.sqrt(min(1,max(0,h)))),2)


class History:
    """Requires a complete team schedule/history extract, including non-D1 opponents."""
    def __init__(self,rows):
        self.by_team=defaultdict(list)
        seen=set()
        for row in rows:
            gid=identity(row["game_id"])
            if gid in seen:
                raise ValueError("duplicate game id")
            seen.add(gid)
            home,away=identity(row["home_team_id"]),identity(row["away_team_id"])
            if home==away:
                raise ValueError("same team twice")
            tip=instant(row["start_utc"])
            # Only explicit verified final scores with observed availability.
            final=None
            if row.get("status")=="final" and row.get("final_observed_utc"):
                final=instant(row["final_observed_utc"])
                if final<=tip:
                    raise ValueError("final observed before tip")
            for team in (home,away):
                self.by_team[team].append((tip,gid,final,row))
        for games in self.by_team.values():
            games.sort(key=lambda g:(g[0],g[1]))

    def team_features(self,team,target,cutoff):
        tip=instant(target["start_utc"])
        gid=identity(target["game_id"])
        # Do not silently treat an earlier unresolved game as not played.
        candidates=[g for g in self.by_team.get(team,[]) if g[0]<cutoff and g[1]!=gid]
        prior=[g for g in candidates if g[2] is not None and g[2]<=cutoff]
        unresolved=[g for g in candidates if g[2] is None or g[2]>cutoff]
        latest=prior[-1] if prior else None
        clear=latest is not None and not any(g[0]>=latest[0] for g in unresolved)
        def count(days):
            # Counts are unknown when a possibly played game is unresolved in the window.
            lower=tip-timedelta(days=days)
            if any(g[0]>=lower for g in unresolved):
                return None
            return sum(lower<=g[0]<tip for g in prior)
        f={"prior_verified_games":len(prior),"prior_unresolved_games":len(unresolved),
           "rest_hours":None,"rest_calendar_days":None,"back_to_back":None,
           "games_prior_3d":count(3),"games_prior_5d":count(5),"games_prior_7d":count(7),
           "three_in_five_including_target":None,"previous_ot":None,
           "venue_to_venue_miles":None,"venue_offset_change_hours":None,
           "tip_hour_prior_venue":None,"target_elevation_ft":None,"elevation_change_ft":None,
           "prior_road_streak":None}
        if f["games_prior_5d"] is not None:
            f["three_in_five_including_target"]=int(f["games_prior_5d"]>=2)
        if not clear:
            return f
        prev=latest[3]
        f["rest_hours"]=round((tip-latest[0]).total_seconds()/3600,3)
        # Calendar days measured in Pacific for reproducible slate definitions.
        f["rest_calendar_days"]=(tip.astimezone(PT).date()-latest[0].astimezone(PT).date()).days
        f["back_to_back"]=int(f["rest_calendar_days"]==1)
        if str(prev.get("went_overtime","")).lower() in ("true","false"):
            f["previous_ot"]=int(truth(prev["went_overtime"]))
        old,new=venue(prev),venue(target)
        if old and new:
            f["venue_to_venue_miles"]=distance(old,new)
            f["venue_offset_change_hours"]=(tip.astimezone(new[2]).utcoffset()-tip.astimezone(old[2]).utcoffset()).total_seconds()/3600
            local=tip.astimezone(old[2])
            f["tip_hour_prior_venue"]=round(local.hour+local.minute/60,3)
            try:
                e1,e2=float(prev["elevation_ft"]),float(target["elevation_ft"])
                if math.isfinite(e1) and math.isfinite(e2):
                    f["target_elevation_ft"]=e2
                    f["elevation_change_ft"]=e2-e1
            except (KeyError,TypeError,ValueError):
                pass
        streak=0
        for _,_,_,row in reversed(prior):
            if not truth(row.get("venue_verified")) or row.get("venue_type") not in ("home","neutral"):
                streak=None
                break
            if row["venue_type"]=="neutral" or str(row["home_team_id"])==team:
                break
            streak+=1
        if not unresolved:
            f["prior_road_streak"]=streak
        return f

    def features(self,target):
        cutoff=instant(target["observed_utc"])
        tip=instant(target["start_utc"])
        if cutoff>=tip:
            raise ValueError("post-tip target observation")
        home,away=identity(target["home_team_id"]),identity(target["away_team_id"])
        if home==away:
            raise ValueError("same team twice")
        h,a=self.team_features(home,target,cutoff),self.team_features(away,target,cutoff)
        out={"game_id":identity(target["game_id"]),"observed_utc":cutoff.isoformat(),
             "start_utc":tip.isoformat(),"home_team_id":home,"away_team_id":away}
        for side,features in (("home",h),("away",a)):
            out.update({side+"_"+k:v for k,v in features.items()})
        for k in ("rest_hours","games_prior_5d","venue_to_venue_miles","venue_offset_change_hours"):
            out[k+"_home_minus_away"]=h[k]-a[k] if h[k] is not None and a[k] is not None else None
        return out


def read_csv(path):
    with open(path,newline="",encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--history",required=True)
    p.add_argument("--targets",required=True)
    p.add_argument("--output",required=True,help="Local private research CSV")
    a=p.parse_args()
    h=History(read_csv(a.history))
    rows=[h.features(t) for t in read_csv(a.targets)]
    if not rows:
        raise ValueError("no targets")
    with open(a.output,"w",newline="",encoding="utf-8") as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print("SITUATIONAL_FEATURES rows="+str(len(rows)))


if __name__=="__main__":
    main()
