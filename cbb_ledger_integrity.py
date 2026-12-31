"""Fail-closed CBB state validation and frozen entry preservation."""
import json,math,os
from datetime import datetime
from pathlib import Path
KEYS=("plays","totals_plays","totals_v2_plays","totals_v3_plays")
RUNS_KEPT_IN_STATE=1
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
    shopped=s.get("line_shopped_plays")
    if shopped is None:
        return s
    if not isinstance(shopped, dict):
        raise ValueError("invalid line-shopped ledger")
    for play_id,p in shopped.items():
        if not isinstance(p, dict) or str(p.get("id"))!=play_id or not p.get("line_shopped"):
            raise ValueError("invalid line-shopped identity")
        if not all(p.get(k) for k in ("game_id","game_date","home_team","away_team","start_utc","model")):
            raise ValueError("invalid line-shopped game identity")
        ats=p.get("model")=="ATS v4"
        line=p.get("entry_line" if ats else "entry_total")
        if line is None:
            raise ValueError("line-shopped play missing entry line")
        if not finite(line) or (not ats and line<=0) or stamp(p["first_actionable_pt"])>=stamp(p["start_utc"]):
            raise ValueError("invalid line-shopped entry line/time")
        if p.get("bet_side") not in (("Home","Away") if ats else ("Over","Under")):
            raise ValueError("invalid line-shopped side")
        if ats and p.get("bet_team")!=p["home_team" if p["bet_side"]=="Home" else "away_team"]:
            raise ValueError("line-shopped ATS selected team mismatch")
    return s
def sidecar_paths(state_path):
    path=Path(state_path)
    if path.name!="state.json":
        return None
    return path.with_name("scan-runs.json"), path.with_name("scan-status.json")
def slim_state(s):
    out=dict(s)
    runs=list(s.get("runs") or [])
    out["runs"]=runs[-RUNS_KEPT_IN_STATE:]
    return out
def scan_status_from_state(s):
    last=(s.get("runs") or [None])[-1] or {}
    return {
        "status": s.get("status"),
        "last_updated_pt": s.get("last_updated_pt"),
        "date": last.get("date"),
        "timestamp_pt": last.get("timestamp_pt") or s.get("last_updated_pt"),
        "workflow_run_id": last.get("workflow_run_id"),
        "workflow_run_attempt": last.get("workflow_run_attempt"),
        "workflow_trigger": last.get("workflow_trigger"),
        "scan_slot_pt": last.get("scan_slot_pt"),
    }
def read_runs_sidecar(path):
    payload=strict_json(Path(path).read_text())
    runs=payload.get("runs") if isinstance(payload,dict) else payload
    if not isinstance(runs,list):
        raise ValueError("invalid scan-runs file")
    return runs
def attach_runs(state, runs):
    if state.get("runs") and runs and state["runs"][-1]!=runs[-1]:
        raise ValueError("scan-runs disagree with committed state")
    attached=dict(state)
    attached["runs"]=runs
    return attached
def write_json(path, obj):
    dest=Path(path)
    raw=json.dumps(obj,indent=2,allow_nan=False)+"\n"
    tmp=dest.with_suffix(dest.suffix+".tmp")
    tmp.write_text(raw,encoding="utf-8")
    os.replace(tmp,dest)
def load_ledger(root="."):
    root=Path(root)
    state=validate(strict_json((root/"data/state.json").read_text()))
    runs=read_runs_sidecar(root/"data/scan-runs.json")
    status_path=root/"data/scan-status.json"
    if not status_path.exists():
        raise ValueError("scan-status missing")
    strict_json(status_path.read_text())
    return attach_runs(state, runs)
def write_ledger(s, root="."):
    validate(s)
    root=Path(root)
    data=root/"data"
    data.mkdir(exist_ok=True)
    write_json(data/"state.json", slim_state(s))
    write_json(data/"scan-runs.json", {"version":1,"runs":s["runs"]})
    write_json(data/"scan-status.json", scan_status_from_state(s))
def load_pair(a,b):
    x=validate(strict_json(Path(a).read_text()))
    y=validate(strict_json(Path(b).read_text()))
    if x!=y:raise ValueError("state copies differ")
    side_a,side_b=sidecar_paths(a),sidecar_paths(b)
    if side_a and side_b:
        runs_a,status_a=side_a
        runs_b,status_b=side_b
        present=[p.exists() for p in (runs_a,runs_b,status_a,status_b)]
        if any(present) and not all(p.exists() for p in (runs_a,runs_b)):
            raise ValueError("scan-runs copies missing")
        if runs_a.exists() and runs_b.exists():
            left,right=read_runs_sidecar(runs_a),read_runs_sidecar(runs_b)
            if left!=right:raise ValueError("scan-runs copies differ")
            x=attach_runs(x,left)
            y=attach_runs(y,right)
            if x!=y:raise ValueError("state copies differ")
        if status_a.exists() and status_b.exists():
            if strict_json(status_a.read_text())!=strict_json(status_b.read_text()):
                raise ValueError("scan-status copies differ")
        elif status_a.exists() or status_b.exists():
            raise ValueError("scan-status copies missing")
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
    old_shopped=old.get("line_shopped_plays") or {}
    new_shopped=new.get("line_shopped_plays") or {}
    if old_shopped and not isinstance(new_shopped, dict):
        raise ValueError("line-shopped ledger disappeared")
    for play_id,p in old_shopped.items():
        if p.get("entry_line") is None and p.get("entry_total") is None:
            continue
        if play_id not in new_shopped:
            raise ValueError("frozen line-shopped entry disappeared")
        q=new_shopped[play_id]
        ats=p.get("model")=="ATS v4"
        line="entry_line" if ats else "entry_total"
        for field in (line,"bet_side","bet_team","first_actionable_pt","entry_provider","entry_edge","game_date","start_utc","home_team","away_team","game_id","model","scanner_line","scanner_edge","book","price","recorded_at"):
            if p.get(field)!=q.get(field):
                raise ValueError("frozen line-shopped entry changed: "+field)
def write_pair(a,b,s):
    validate(s)
    live=sidecar_paths(a) and sidecar_paths(b)
    payload=slim_state(s) if live else s
    raw=json.dumps(payload,indent=2,allow_nan=False)+"\n"
    for dest in (Path(a),Path(b)):
        tmp=dest.with_suffix(".json.tmp");tmp.write_text(raw,encoding="utf-8");os.replace(tmp,dest)
    if live:
        runs_doc={"version":1,"runs":s["runs"]}
        status=scan_status_from_state(s)
        for state_path in (Path(a),Path(b)):
            runs_path,status_path=sidecar_paths(state_path)
            write_json(runs_path, runs_doc)
            write_json(status_path, status)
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
