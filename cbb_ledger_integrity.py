"""Fail-closed CBB state validation and frozen entry preservation."""
import json,math,os
from datetime import datetime
from pathlib import Path
KEYS=("plays","totals_plays","totals_v2_plays","totals_v3_plays")
def stamp(x):
    t=datetime.fromisoformat(x.replace("Z","+00:00"))
    if t.tzinfo is None:raise ValueError("naive timestamp")
    return t
def finite(x):
    return type(x) in (int,float) and math.isfinite(x)
def strict_json(raw):
    def reject(x):raise ValueError("nonfinite JSON")
    def pairs(items):
        result={}
        for k,v in items:
            if k in result:raise ValueError("duplicate JSON key")
            result[k]=v
        return result
    return json.loads(raw,parse_constant=reject,object_pairs_hook=pairs)
def validate(s):
    if not isinstance(s,dict) or not isinstance(s.get("runs"),list) or type(s.get("version")) is not int or s["version"]<4:raise ValueError("invalid state schema")
    for key in KEYS:
        if not isinstance(s.get(key),dict):raise ValueError("missing ledger "+key)
        for gid,p in s[key].items():
            if not isinstance(p,dict) or str(p.get("game_id"))!=gid or not all(p.get(k) for k in ("game_date","home_team","away_team","start_utc")) or not isinstance(p.get("snapshots"),list):raise ValueError("invalid game identity")
            line=p.get("entry_line" if key=="plays" else "entry_total")
            if line is None:continue
            if not finite(line) or (key!="plays" and line<=0) or stamp(p["first_actionable_pt"])>=stamp(p["start_utc"]):raise ValueError("invalid entry line/time")
            if p.get("bet_side") not in (("Home","Away") if key=="plays" else ("Over","Under")):raise ValueError("invalid entry side")
            if key=="plays" and p.get("bet_team")!=p["home_team" if p["bet_side"]=="Home" else "away_team"]:raise ValueError("ATS selected team mismatch")
    return s
def load_pair(a,b):
    x=validate(strict_json(Path(a).read_text()))
    y=validate(strict_json(Path(b).read_text()))
    if x!=y:raise ValueError("state copies differ")
    return x
def preserve(old,new):
    for key in KEYS:
        line="entry_line" if key=="plays" else "entry_total"
        for gid,p in old[key].items():
            if p.get(line) is None:continue
            if gid not in new[key]:raise ValueError("frozen entry disappeared")
            q=new[key][gid]
            for field in (line,"bet_side","bet_team","first_actionable_pt","entry_provider","entry_edge","entry_model_total","game_date","start_utc","home_team","away_team"):
                if p.get(field)!=q.get(field):raise ValueError("frozen entry changed: "+field)
def write_pair(a,b,s):
    validate(s)
    raw=json.dumps(s,indent=2,allow_nan=False)+"\n"
    for dest in (Path(a),Path(b)):
        tmp=dest.with_suffix(".json.tmp");tmp.write_text(raw,encoding="utf-8");os.replace(tmp,dest)
def match_row(p,r):
    for a,b in (("game_id","Game_ID"),("game_date","Game_Date"),("home_team","Home_Team"),("away_team","Away_Team")):
        if str(p.get(a))!=str(r.get(b)):raise ValueError("candidate identity changed")
    if stamp(p["start_utc"])!=stamp(r["Start_UTC"]):raise ValueError("candidate scheduled tip changed")

def quarantine_conflict(state, gid, row, observed_at):
    """Hold a conflicting game across all ledgers; leave frozen entries untouched."""
    existing=[state.get(k,{}).get(gid) for k in KEYS]
    existing=[p for p in existing if p is not None]
    holds=state.setdefault("schedule_quarantine",{})
    if gid in holds:return True
    for p in existing:
        try:match_row(p,row)
        except (ValueError,KeyError,TypeError,AttributeError):
            holds[gid]={"status":"REVIEW_REQUIRED","observed_at":observed_at,
                "original":{"date":p.get("game_date"),"start_utc":p.get("start_utc"),"home":p.get("home_team"),"away":p.get("away_team")},
                "observed":{"date":row.get("Game_Date"),"start_utc":row.get("Start_UTC"),"home":row.get("Home_Team"),"away":row.get("Away_Team")}}
            for q in existing:q["schedule_hold"]=True
            return True
    return False
