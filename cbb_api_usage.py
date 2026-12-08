"""Credential-free request telemetry and optional attempt-level request limits."""
import base64
import json
import os
import re
import time
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError

PROVIDERS = {"CBBD", "KENPOM"}
ENDPOINTS = {"lines", "games", "games/teams", "fanmatch", "archive", "other"}
QUOTA_HEADERS = {"x-ratelimit-limit", "x-ratelimit-remaining", "x-ratelimit-reset",
                 "ratelimit-limit", "ratelimit-remaining", "ratelimit-reset",
                 "x-requests-remaining", "x-requests-used", "x-requests-last",
                 "retry-after"}

def events():
    path = os.getenv("CBB_API_EVENT_LOG")
    if not path or not Path(path).exists():
        return []
    return [json.loads(line) for line in Path(path).read_text().splitlines() if line]

def record(provider, endpoint, event, **fields):
    path = os.getenv("CBB_API_EVENT_LOG")
    if not path:
        return
    if provider not in PROVIDERS:
        raise ValueError("unknown provider")
    endpoint = endpoint if endpoint in ENDPOINTS else "other"
    row = dict(provider=provider, endpoint=endpoint, event=event,
               utc=datetime.now(timezone.utc).isoformat(), **fields)
    with open(path, "a", encoding="utf-8") as out:
        out.write(json.dumps(row, allow_nan=False)+"\n")
        out.flush()

def cache_event(provider, endpoint, hit):
    record(provider, endpoint, "cache_hit" if hit else "cache_miss")

def quota(headers):
    result = {}
    for name in QUOTA_HEADERS:
        value = (headers or {}).get(name)
        # Never log arbitrary header contents, credentials, request URLs or bodies.
        if value is not None and re.fullmatch(r"[0-9]{1,18}", str(value)):
            result[name] = int(value)
    return result

@contextmanager
def measured_open(opener, request, timeout, provider, endpoint):
    if provider not in PROVIDERS:
        raise ValueError("unknown provider")
    cap = os.getenv("CBB_"+provider+"_MAX_REQUESTS_PER_RUN", "").strip()
    if cap:
        if not cap.isdecimal() or not os.getenv("CBB_API_EVENT_LOG"):
            raise ValueError("invalid API request cap or telemetry not configured")
        used = sum(x["event"]=="attempt" and x["provider"]==provider for x in events())
        if used >= int(cap):
            record(provider, endpoint, "budget_block")
            raise RuntimeError(provider+" per-attempt request budget exhausted")
    # A reported zero remaining request quota is a conservative stop for this attempt.
    remaining={"x-ratelimit-remaining","ratelimit-remaining","x-requests-remaining"}
    if any(x["provider"]==provider and any(k in remaining and v==0 for k,v in x.get("quota",{}).items()) for x in events()):
        record(provider,endpoint,"budget_block")
        raise RuntimeError(provider+" reported zero remaining requests")
    # Once a provider throttles this attempt, do not hammer it again.
    if any(x["provider"]==provider and x.get("status")==429 for x in events()):
        record(provider, endpoint, "rate_limit_block")
        raise RuntimeError(provider+" rate limited earlier in this workflow attempt")
    record(provider, endpoint, "attempt")
    start = time.monotonic()
    status, headers = None, {}
    try:
        with opener(request, timeout=timeout) as response:
            status, headers = getattr(response,"status",200), quota(response.headers)
            yield response
    except HTTPError as exc:
        status, headers = exc.code, quota(exc.headers)
        raise
    finally:
        record(provider, endpoint, "response", status=status,
               elapsed_ms=round((time.monotonic()-start)*1000), quota=headers)

def summarize(rows, private=False):
    groups = {}
    for row in rows:
        p, ep = row["provider"], row["endpoint"]
        g = groups.setdefault(p, {"attempts":0,"responses":0,"rate_limits":0,"cache_hits":0,
                                  "cache_misses":0,"budget_blocks":0,"endpoints":{}})
        c = g["endpoints"].setdefault(ep, Counter())
        event = row["event"]
        c[event]+=1
        if event=="attempt": g["attempts"]+=1
        elif event=="response":
            g["responses"]+=1
            c["http_"+str(row.get("status"))]+=1
            if row.get("status")==429: g["rate_limits"]+=1
            if private and row.get("quota"):
                g["last_reported_quota"] = {"utc":row["utc"],"headers":row["quota"]}
        elif event=="cache_hit": g["cache_hits"]+=1
        elif event=="cache_miss": g["cache_misses"]+=1
        elif event=="budget_block": g["budget_blocks"]+=1
    return groups

def report():
    rows=events()
    out=Path(os.environ["RUNNER_TEMP"])/"cbb-api-usage.json"
    public={"schema":1,"run":os.getenv("GITHUB_RUN_ID"),"attempt":os.getenv("GITHUB_RUN_ATTEMPT"),
            "workflow":os.getenv("GITHUB_WORKFLOW"),"date_utc":datetime.now(timezone.utc).date().isoformat(),
            "providers":summarize(rows)}
    out.write_text(json.dumps(public,indent=2)+"\n")
    with open(os.environ["GITHUB_STEP_SUMMARY"],"a") as f:
        f.write("\n### CBB API request accounting (not provider credit billing)\n")
        for provider,g in public["providers"].items():
            f.write(f"- {provider}: {g['attempts']} attempted, {g['responses']} responses, "
                    f"{g['cache_hits']} cache hits, {g['cache_misses']} misses, "
                    f"{g['rate_limits']} HTTP 429, {g['budget_blocks']} budget blocks.\n")
        if not rows: f.write("- No instrumented provider calls recorded.\n")
    print("CBB_API_USAGE="+json.dumps(public,sort_keys=True))

def archive():
    from cbb_private_export import DEST, request
    token=os.getenv("CBB_RESEARCH_TOKEN","").strip()
    if not token:
        raise ValueError("private telemetry token not configured")
    repo=request(token,"GET")
    if repo.get("full_name")!=DEST or repo.get("private") is not True or repo.get("default_branch")!="main":
        raise ValueError("private telemetry destination check failed")
    public=json.loads((Path(os.environ["RUNNER_TEMP"])/"cbb-api-usage.json").read_text())
    run,attempt=public["run"],public["attempt"]
    if not all(isinstance(x,str) and re.fullmatch(r"[0-9]+",x) for x in (run,attempt)):
        raise ValueError("invalid run identity")
    report={**public,"providers":summarize(events(),private=True)}
    data=(json.dumps(report,sort_keys=True,indent=2)+"\n").encode()
    path="/contents/api-usage/"+public["date_utc"]+"/"+run+"-"+attempt+".json"
    try:
        old=request(token,"GET",path+"?ref=main")
    except HTTPError as exc:
        if exc.code!=404: raise
    else:
        if old.get("encoding")=="base64" and base64.b64decode(old["content"])==data: return
        raise ValueError("existing API usage report differs")
    request(token,"PUT",path,{"message":"Archive CBB API usage counts","branch":"main",
                             "content":base64.b64encode(data).decode("ascii")})
    print("CBB_API_USAGE_ARCHIVE=OK")

if __name__=="__main__":
    import sys
    if sys.argv[1:]==["report"]: report()
    elif sys.argv[1:]==["archive"]:
        try: archive()
        except Exception as exc:
            print("CBB_API_USAGE_ARCHIVE=FAILED "+type(exc).__name__)
            raise SystemExit(1)
    else: raise SystemExit("expected report or archive")
