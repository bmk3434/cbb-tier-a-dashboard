"""Audit real scanner API usage; offline replay never calls providers or publishes."""
import base64
import copy
import csv
import hashlib
import io
import json
import os
import re
import sys
import tempfile
from collections import defaultdict
from contextlib import ExitStack, redirect_stdout
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from time import perf_counter
from unittest.mock import patch
from urllib.error import HTTPError

from cbb_private_export import DEST, request
from cbb_research_cache import read_or_fetch_archive


def digest(rows):
    return hashlib.sha256(json.dumps(rows,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()


def replay(scanner, original, history, clock, calls, day, args):
    """Warm an ephemeral private archive from the actual live response, then replay."""
    archive_key=("archive",day)
    archive=calls[archive_key]
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        out=root/"output"
        out.mkdir()
        cached=root/"archive"
        ratings=date.fromisoformat(day)
        read_or_fetch_archive(cached,ratings,lambda:copy.deepcopy(archive))
        t=perf_counter()
        def forbidden(*a,**kw):
            raise RuntimeError("offline replay attempted network or cache miss")
        reused,hit=read_or_fetch_archive(cached,ratings,forbidden)
        read_ms=round((perf_counter()-t)*1000,3)
        if not hit or digest(reused)!=digest(archive):
            raise ValueError("archive roundtrip mismatch")
        recorded=iter(clock)
        class ReplayClock(datetime):
            @classmethod
            def now(cls,tz=None):
                value=next(recorded)
                return value.astimezone(tz) if tz else value.astimezone().replace(tzinfo=None)
        def kp(endpoint,params,key):
            if endpoint=="archive":
                return forbidden()
            return copy.deepcopy(calls[(endpoint,params["d"])])
        def cbbd(endpoint,params,key):
            if endpoint!="/lines":
                return forbidden()
            return copy.deepcopy(calls[("lines","")])
        start=perf_counter()
        with ExitStack() as stack:
            for attr,val in (("OUTPUT_DIR",out),("datetime",ReplayClock),("kenpom_get",kp),
                             ("cbbd_get",cbbd),("http_json",forbidden),
                             ("fetch_teamstats_history",lambda *a,**kw:copy.deepcopy(history)),
                             ("create_override_template_if_missing",lambda:None)):
                stack.enter_context(patch.object(scanner,attr,val))
            stack.enter_context(patch("sys.argv",args+["--pregame-archive-cache",str(cached)]))
            stack.enter_context(redirect_stdout(io.StringIO()))
            result=scanner.main()
        elapsed=round((perf_counter()-start)*1000,3)
        if result!=0 or next(recorded,None) is not None:
            raise ValueError("replay did not follow original clock sequence")
        files=[p for p in original.glob("*.csv") if p.name!="line_snapshots.csv"]
        if not any(p.name.startswith("all_scored_") for p in files):
            raise ValueError("no scored output")
        matches=all((out/p.name).is_file() and p.read_bytes()==(out/p.name).read_bytes() for p in files)
        return dict(parity=matches,compared_files=len(files),warm_cache_read_ms=read_ms,
                    offline_replay_ms=elapsed,simulated_archive_requests_avoided=1 if matches else 0)


def run(scanner,args):
    original=scanner.OUTPUT_DIR
    audit_path=original/"api_audit.json"
    audit_path.unlink(missing_ok=True)
    calls={}
    history=[]
    clock=[]
    counts=defaultdict(lambda:{"attempts":0,"successes":0,"elapsed_ms":0.0})
    original_http=scanner.http_json
    original_kp=scanner.kenpom_get
    original_cbbd=scanner.cbbd_get
    original_hist=scanner.fetch_teamstats_history
    class RecordClock(datetime):
        @classmethod
        def now(cls,tz=None):
            instant=datetime.now(timezone.utc)
            clock.append(instant)
            return instant.astimezone(tz) if tz else instant.astimezone().replace(tzinfo=None)
    def http(url,params,key,*a,**kw):
        label=("kenpom:"+str(params.get("endpoint"))) if url==scanner.KENPOM_BASE else ("cbbd:"+url.removeprefix(scanner.CBBD_BASE)) if url.startswith(scanner.CBBD_BASE+"/") else "other"
        if label not in ("kenpom:archive","kenpom:fanmatch","cbbd:/lines","cbbd:/games/teams"):
            label="other"
        count=counts[label]
        count["attempts"]+=1
        start=perf_counter()
        try:
            result=original_http(url,params,key,*a,**kw)
            count["successes"]+=1
            return result
        finally:
            count["elapsed_ms"]+=round((perf_counter()-start)*1000,3)
    def kp(endpoint,params,key):
        result=original_kp(endpoint,params,key)
        calls[(endpoint,params["d"])]=copy.deepcopy(result)
        return result
    def cbbd(endpoint,params,key):
        result=original_cbbd(endpoint,params,key)
        if endpoint=="/lines":
            calls[("lines","")]=copy.deepcopy(result)
        return result
    def hist(*a,**kw):
        result=original_hist(*a,**kw)
        history[:] = copy.deepcopy(result)
        return result
    start=perf_counter()
    with ExitStack() as stack:
        for attr,val in (("datetime",RecordClock),("http_json",http),("kenpom_get",kp),("cbbd_get",cbbd),("fetch_teamstats_history",hist)):
            stack.enter_context(patch.object(scanner,attr,val))
        stack.enter_context(patch("sys.argv",args))
        status=scanner.main()
    elapsed=round((perf_counter()-start)*1000,3)
    try:
        day=args[args.index("--date")+1]
        ratings=(date.fromisoformat(day)-timedelta(days=1)).isoformat()
        report=dict(game_date=day,ratings_date=ratings,recorded_utc=datetime.now(timezone.utc).isoformat(),
                    scanner_ms=elapsed,api=dict(counts),parity=None,
                    archive_sha256=None,archive_rows=0,scored_rows=0)
        archive=calls.get(("archive",ratings))
        if status==0 and archive and (original/("all_scored_"+day+".csv")).is_file():
            report.update(archive_sha256=digest(archive),archive_rows=len(archive))
            with (original/("all_scored_"+day+".csv")).open(newline="",encoding="utf-8") as f:
                report["scored_rows"]=sum(1 for _ in csv.DictReader(f))
            if report["scored_rows"]:
                try:
                    report.update(replay(scanner,original,history,clock,calls,ratings,args))
                except Exception:
                    report["parity"]=False
                    report["replay_status"]="failed"
            else:
                report["replay_status"]="no_scored_games"
        else:
            report["replay_status"]="not_applicable"
        audit_path.write_text(json.dumps(report,sort_keys=True,allow_nan=False),encoding="utf-8")
        print("API_AUDIT parity="+str(report["parity"])+" requests="+str(sum(x["attempts"] for x in counts.values())))
    except Exception:
        audit_path.unlink(missing_ok=True)
        print("API_AUDIT=FAILED; production scan unchanged.")
    return status


def export(token,day,run_id,attempt,data):
    if date.fromisoformat(day).isoformat()!=day or not all(re.fullmatch(r"\d+",v) for v in (run_id,attempt)):
        raise ValueError("invalid identity")
    report=json.loads(data)
    if report.get("game_date")!=day or len(data)>20000:
        raise ValueError("invalid audit")
    # Allowlisted metadata only; no raw payloads.
    allowed={"game_date","ratings_date","recorded_utc","scanner_ms","api","parity",
             "archive_sha256","archive_rows","scored_rows","compared_files","warm_cache_read_ms",
             "offline_replay_ms","simulated_archive_requests_avoided","replay_status"}
    if set(report)-allowed:
        raise ValueError("unexpected report fields")
    if report.get("archive_sha256") is not None and not re.fullmatch(r"[0-9a-f]{64}",report["archive_sha256"]):
        raise ValueError("invalid digest")
    for label,metrics in report["api"].items():
        if label not in ("kenpom:archive","kenpom:fanmatch","cbbd:/lines","cbbd:/games/teams","other") or set(metrics)!={"attempts","successes","elapsed_ms"} or any(type(x) not in (int,float) for x in metrics.values()):
            raise ValueError("invalid metrics")
    repo=request(token,"GET")
    if repo.get("full_name")!=DEST or repo.get("private") is not True or repo.get("default_branch")!="main":
        raise ValueError("private destination required")
    path="/contents/api_audits/"+day+"/"+run_id+"-"+attempt+".json"
    try:
        old=request(token,"GET",path+"?ref=main")
    except HTTPError as exc:
        if exc.code!=404:
            raise
    else:
        if old.get("encoding")=="base64" and base64.b64decode(old["content"])==data:
            return "already_saved"
        raise ValueError("audit differs")
    request(token,"PUT",path,{"branch":"main","message":"Archive private scanner API audit",
                              "content":base64.b64encode(data).decode("ascii")})
    return "saved"


if __name__=="__main__":
    if sys.argv[1:]==["--export"]:
        try:
            token=os.environ["CBB_RESEARCH_TOKEN"]
            day=os.environ["CBB_TARGET_DATE"]
            result=export(token,day,os.environ["GITHUB_RUN_ID"],os.environ["GITHUB_RUN_ATTEMPT"],Path("output/api_audit.json").read_bytes())
            print("API_AUDIT_EXPORT="+result.upper())
        except Exception:
            print("API_AUDIT_EXPORT=FAILED")
            raise SystemExit(1)
    else:
        import cbb_tierA_scanner as scanner
        raise SystemExit(run(scanner,sys.argv))
