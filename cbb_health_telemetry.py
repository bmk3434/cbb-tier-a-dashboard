"""Sanitized successful-commit operations telemetry; failed runs retain Actions artifacts."""
import os
from datetime import datetime, timezone
from cbb_api_usage import events, summarize

def usage_snapshot(kind):
    if not os.getenv("CBB_API_EVENT_LOG"):
        return {"status":"NOT_INSTRUMENTED"}
    groups=summarize(events())
    # Use explicit allowlist; never publish quota headers, credentials or payloads.
    allowed=("attempts","responses","rate_limits","cache_hits","cache_misses","budget_blocks")
    return {"status":"OK","kind":kind,"observed_at_utc":datetime.now(timezone.utc).isoformat(),
            "workflow_run_id":os.getenv("GITHUB_RUN_ID"),"workflow_run_attempt":os.getenv("GITHUB_RUN_ATTEMPT"),
            "providers":{p:{k:g[k] for k in allowed} for p,g in groups.items()},
            "caps_configured":{p:bool(os.getenv("CBB_"+p+"_MAX_REQUESTS_PER_RUN","").strip()) for p in ("CBBD","KENPOM")},
            "scope":"Instrumented calls through this commit only; excludes other jobs and failed unsaved attempts. Counts are not billed credits."}

def model_integrity():
    return {"status":"PASS" if os.getenv("CBB_MODEL_PREFLIGHT_PASSED")=="true" else "UNKNOWN",
            "workflow_run_id":os.getenv("GITHUB_RUN_ID"),"workflow_run_attempt":os.getenv("GITHUB_RUN_ATTEMPT"),
            "commit_sha":os.getenv("CBB_MODEL_PREFLIGHT_SHA"),
            "scope":"Locked dependency/runtime and frozen-model preflight in prediction workflow; not a profitability assessment."}
