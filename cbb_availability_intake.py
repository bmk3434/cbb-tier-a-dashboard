"""Reviewed official availability intake; no scraping or unlicensed feed requests."""
import base64,hashlib,json,re
from collections import Counter
from datetime import date,timedelta
from urllib.parse import urlparse
from cbb_private_export import parse_time,request
from cbb_research_settlement import PT,norm,read_contents,decode_file

# Official conference domains only. School sources need separately reviewed mappings.
HOSTS={"SEC":{"secsports.com","www.secsports.com"},"ACC":{"theacc.com","www.theacc.com"},
       "BIG12":{"big12sports.com","www.big12sports.com"},"BIGEAST":{"bigeast.com","www.bigeast.com"},
       "BIGTEN":{"bigten.org","www.bigten.org","nextgen.bigten.org"}}
STATUSES={"out","available","questionable","doubtful","probable","game_time_decision","minutes_restricted"}
MAX_AGE=timedelta(hours=6)
def official(url,league):
    u=urlparse(url)
    if u.scheme!="https" or u.hostname not in HOSTS.get(league,set()) or u.username or u.password or u.port not in (None,443):
        raise ValueError("unapproved official host")
    if not u.path or u.path=="/":raise ValueError("source report URL required")
def digest(v):
    return hashlib.sha256(json.dumps(v,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()
def convert_team(t,day,now,tip):
    official(t["source_url"],t["conference"])
    published=parse_time(t["published_at"]);observed=parse_time(t["observed_at"])
    if not published<=observed<=now<tip or now-observed>MAX_AGE or now-published>MAX_AGE:
        raise ValueError("stale/future report")
    if t["coverage"]!="complete" or t["reviewed"] is not True or not str(t["evidence_reference"]).strip():
        raise ValueError("unreviewed/incomplete report")
    if not isinstance(t["players"],list) or not t.get("team"):raise ValueError("invalid report")
    seen=set();changes=[];unresolved=0;unprofiled=0
    for p in t["players"]:
        pid=str(p["player_id"]).strip()
        if not pid or pid in seen or p["status"] not in STATUSES:raise ValueError("invalid player/status")
        seen.add(pid)
        if p["status"] in {"questionable","doubtful","probable","game_time_decision"}:
            unresolved+=1;continue
        disposition=p.get("rotation_disposition")
        if disposition=="already_in_baseline":
            if not str(p.get("rotation_evidence","")).strip():unprofiled+=1
            continue
        if disposition=="unchanged" and p["status"]=="available":
            if not str(p.get("rotation_evidence","")).strip():unprofiled+=1
            continue
        if disposition!="incremental_change" or not isinstance(p.get("profile"),dict):
            unprofiled+=1;continue
        q=dict(p["profile"])
        expected={"out":"out","available":"available_return","minutes_restricted":"minutes_restricted"}[p["status"]]
        if q.get("status")!=expected or str(q.get("player_id"))!=pid:raise ValueError("profile identity/status mismatch")
        if not str(p.get("rotation_evidence","")).strip():unprofiled+=1;continue
        q["rotation_evidence"]=p["rotation_evidence"];changes.append(q)
    return {"team":t["team"],"game_date":day,"coverage":"complete","source_type":"official_team_or_conference",
            "source_url":t["source_url"],"observed_at":t["observed_at"],"published_at":t["published_at"],
            "conference":t["conference"],"evidence_reference":t["evidence_reference"],
            "source_digest":digest(t),"baseline_rotation_reviewed":not (unresolved or unprofiled),"changes":changes},unresolved,unprofiled
def normalize(data,day,now):
    if data["date"]!=day or date.fromisoformat(day).isoformat()!=day or not isinstance(data["games"],list):raise ValueError("wrong intake date")
    reports={};seen=set();counts=Counter()
    for g in data["games"]:
        gid=g["game_id"]
        if not isinstance(gid,str) or not re.fullmatch(r"\d+",gid) or gid in seen:raise ValueError("duplicate or invalid game")
        seen.add(gid);counts["submitted_games"]+=1
        try:
            tip=parse_time(g["tip"])
            if tip.astimezone(PT).date().isoformat()!=day or now>=tip:raise ValueError("wrong slate or started")
            teams=g["teams"]
            if len(teams)!=2 or len({norm(t["team"]) for t in teams})!=2:raise ValueError("both teams required")
            out=[];unresolved=unprofiled=0
            for t in teams:
                a,u,m=convert_team(t,day,now,tip);out.append(a);unresolved+=u;unprofiled+=m
            counts["complete_status_games"]+=1
            if unresolved:counts["uncertain_status_games"]+=1
            if unprofiled:counts["missing_profile_games"]+=1
            if unresolved or unprofiled:continue
            reports[gid]={"game_id":gid,"tip":g["tip"],"teams":out,"intake_digest":digest(g)}
            counts["ready_for_impact_qc"]+=1
        except (KeyError,ValueError,TypeError,AttributeError,OverflowError):counts["rejected_or_stale_games"]+=1
    return reports,dict(counts)
def read_intake(token,day,now,run,attempt):
    obj=read_contents(token,"availability_intake/"+day+".json",True)
    if not obj:return {},{"status":"WAITING_FOR_REVIEWED_REPORTS"}
    if not all(re.fullmatch(r"\d+",v or "") for v in (run,attempt)):raise ValueError("missing scan identity")
    data=json.loads(decode_file(obj));reports,counts=normalize(data,day,now)
    # Preserve the exact input snapshot privately. No overwrite even if reports change.
    archive={"source_sha":obj["sha"],"captured_utc":now.isoformat(),"input":data}
    raw=json.dumps(archive,sort_keys=True,separators=(",",":"),allow_nan=False).encode()
    if len(raw)>900000:raise ValueError("intake too large")
    path="availability_intake_archive/"+day+"/"+run+"-"+attempt+".json"
    old=read_contents(token,path,True)
    if old:
        prior=json.loads(decode_file(old))
        if prior["source_sha"]!=obj["sha"] or prior["input"]!=data:raise ValueError("input changed for same run")
    else:
        request(token,"PUT","/contents/"+path,{"branch":"main","message":"Archive reviewed pregame availability input","content":base64.b64encode(raw).decode()})
    return reports,{"status":"REVIEWED_INPUT_PRESENT","counts":counts,"source_sha":obj["sha"]}
