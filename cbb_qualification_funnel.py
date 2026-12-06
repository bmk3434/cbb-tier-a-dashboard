"""Read-only diagnostic of frozen CBB qualification; never creates plays."""
import math
import json
import os
from collections import Counter
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

PT=ZoneInfo("America/Los_Angeles")
EARLY=("missing_start","already_started","non_d1_proxy","no_spread","fanmatch_unmatched","archive_unmatched")
MODELS={
    "ats_v4":("V4_Edge","Actionable",None),
    "totals_v1":("Totals_Edge","Totals_Actionable","Totals_Qualified"),
    "totals_v2_shadow":("Totals_V2_Edge","Totals_V2_Trackable_Shadow","Totals_V2_Qualified_Shadow"),
    "totals_v3_shadow":("Totals_V3_Edge","Totals_V3_Trackable_Shadow","Totals_V3_Qualified_Shadow")
}

def finite(value):
    try:
        v=float(value)
        return v if math.isfinite(v) else None
    except (TypeError,ValueError,OverflowError):
        return None

def audit_models(rows):
    reports={}
    for model,(edge_key,action_key,qualified_key) in MODELS.items():
        ats=model=="ats_v4"
        primary=Counter()
        overlapping=Counter()
        qc=Counter()
        near=0
        qualified=0
        actions=0
        inconsistencies=0
        for row in rows:
            edge=finite(row.get(edge_key))
            spread=finite(row.get("Bet_Spread"))
            provider_ok=row.get("Provider_Status")=="FROZEN_PRIORITY"
            venue_ok=bool(row.get("Venue_Verified"))
            status=row.get("QC_Status","")
            qc_ok=venue_ok and not any(token in status for token in ("REVIEW","REQUIRED","MISSING","CONFLICT"))
            market_ok=ats or finite(row.get("Market_Total")) is not None
            failures=[]
            if not market_ok: failures.append("missing_market_total")
            elif edge is None: failures.append("invalid_model_edge")
            else:
                if edge < (1.75 if ats else 2.0): failures.append("edge_below_threshold")
                if ats:
                    if spread is None: failures.append("invalid_selected_spread")
                    elif spread<=0: failures.append("not_underdog")
                    elif spread<4: failures.append("underdog_below_4")
            if not provider_ok: failures.append("provider_not_frozen")
            if not venue_ok: failures.append("venue_unverified")
            elif not qc_ok and provider_ok: failures.append("spread_or_other_qc_hold")
            if not qc_ok: qc[str(status or "UNKNOWN")]+=1
            for reason in failures: overlapping[reason]+=1
            actual=bool(row.get(action_key))
            q=bool(row.get(qualified_key)) if qualified_key else row.get("Tier") in {"A","A-PROVISIONAL"}
            qualified+=q
            actions+=actual
            # The actual frozen scanner flag is authoritative. Never infer action.
            if actual:
                primary["actionable_or_trackable"]+=1
                if failures: inconsistencies+=1
            else:
                primary[failures[0] if failures else "unexplained_hold"]+=1
                if not failures: inconsistencies+=1
                if provider_ok and qc_ok and market_ok and edge is not None:
                    if ats and spread is not None and spread>0:
                        gap=max(0,1.75-edge,4-spread)
                        if 0<gap<=1: near+=1
                    elif not ats and 1<=edge<2: near+=1
        reports[model]={"scored":len(rows),"qualified_before_qc":qualified,
                        "actionable_or_trackable":actions,"near_miss_within_one_point":near,
                        "primary_reason":dict(primary),"overlapping_reasons":dict(overlapping),
                        "qc_hold_status":dict(qc),"flag_disagreements":inconsistencies,
                        "shadow_only":model.endswith("_shadow")}
    return reports

def build_report(day, counts, rows, fanmatch_count, status="OK", stamp=None):
    early={key:int(counts.get(key,0)) for key in EARLY}
    received=int(counts.get("line_games",0))
    scored=len(rows)
    return {"schema":1,"scan_date":day,"scanner_timestamp_pt":stamp or datetime.now(PT).isoformat(timespec="seconds"),
            "workflow_run_id":os.getenv("GITHUB_RUN_ID"),"workflow_run_attempt":os.getenv("GITHUB_RUN_ATTEMPT"),
            "status":status,"line_games":received,"fanmatch_rows":fanmatch_count,
            "early_exclusions":early,"scored":scored,
            "unaccounted_rows":received-sum(early.values())-scored if status=="OK" else None,
            "venue_qc_held":int(counts.get("venue_qc_held",0)),
            "venue_source_disagreement":int(counts.get("venue_source_disagreement",0)),
            "models":audit_models(rows) if status=="OK" else {},
            "note":"Counts are per scan, not unique season games. Primary reasons are exclusive; overlapping reasons are not. Near misses are diagnostic only, require fresh line and frozen-model rescore. No model or entry changes."}

def write_report(directory,day,counts,rows,fanmatch_count,status="OK"):
    report=build_report(day,counts,rows,fanmatch_count,status)
    path=Path(directory)/("qualification_funnel_"+day+".json")
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps(report,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    os.replace(tmp,path)
    print("CBB_QUALIFICATION_FUNNEL="+json.dumps(report,sort_keys=True))
    return report

def read_report(directory,day):
    path=Path(directory)/("qualification_funnel_"+day+".json")
    if not path.exists(): return {"status":"MISSING_AUDIT","scan_date":day}
    try:
        report=json.loads(path.read_text(encoding="utf-8"))
        if report["schema"]!=1 or report["scan_date"]!=day: raise ValueError()
        for field,env in (("workflow_run_id","GITHUB_RUN_ID"),("workflow_run_attempt","GITHUB_RUN_ATTEMPT")):
            if os.getenv(env) and report.get(field)!=os.getenv(env): raise ValueError()
        return report
    except (OSError,ValueError,KeyError,TypeError):
        return {"status":"INVALID_OR_STALE_AUDIT","scan_date":day}

def summary(report):
    print("### CBB qualification funnel — "+report.get("scan_date","unknown"))
    print("Status: "+report.get("status","unknown"))
    if report.get("status")!="OK": return
    print(f"\nCBBD rows: {report['line_games']} | scored: {report['scored']} | unaccounted: {report['unaccounted_rows']}\n")
    print("| Model | Qualified before QC | Actionable/trackable | Near miss |")
    print("|---|---:|---:|---:|")
    for model,g in report["models"].items():
        print(f"| {model} | {g['qualified_before_qc']} | {g['actionable_or_trackable']} | {g['near_miss_within_one_point']} |")
    print("\nEarly exclusions: "+json.dumps(report["early_exclusions"],sort_keys=True))
    for model,g in report["models"].items():
        print("\n"+model+" primary outcomes: "+json.dumps(g["primary_reason"],sort_keys=True))

if __name__=="__main__":
    import sys
    summary(read_report("output",sys.argv[1]))
