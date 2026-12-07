"""Offline evidence gate for chronological model training and holdout audits."""
import argparse,csv,json,hashlib
from collections import Counter,defaultdict
from pathlib import Path
from cbb_ledger_integrity import stamp

def audit_rows(rows):
    # Manifest must be materialized from source observations, not reconstructed
    # from final game date alone. Each fold has one role per game.
    counts=Counter();issues=Counter();folds=defaultdict(lambda:{"train":[],"test":[]})
    seen=set()
    for r in rows:
        counts["rows"]+=1
        try:
            gid=r["game_id"];fold=r["fold"];role=r["role"]
            if not gid or not fold or role not in ("train","test"):raise ValueError()
            key=(fold,gid)
            if key in seen:issues["duplicate_game_within_fold"]+=1
            seen.add(key)
            tip=stamp(r["tip_utc"]);decision=stamp(r["decision_utc"])
            market=stamp(r["market_observed_utc"]);features=stamp(r["latest_feature_observed_utc"])
            final=stamp(r["final_observed_utc"])
            fit=stamp(r["fit_utc"])
            if not market<=decision<tip or features>decision:issues["post_decision_input"]+=1
            if final<=tip:issues["invalid_label_timing"]+=1
            if role=="train" and final>fit:issues["training_label_not_known_at_fit"]+=1
            if role=="test" and fit>decision:issues["model_fit_after_test_decision"]+=1
            if not r.get("source_manifest_sha256") or len(r["source_manifest_sha256"])!=64:issues["missing_source_hash"]+=1
            folds[fold][role].append((decision,final,fit))
            counts[role]+=1
        except (KeyError,ValueError,TypeError,AttributeError):issues["missing_or_invalid_provenance"]+=1
    for roles in folds.values():
        tr,te=roles["train"],roles["test"]
        if not tr or not te:issues["empty_fold_partition"]+=1;continue
        if max(x[1] for x in tr)>min(x[0] for x in te):issues["train_test_chronology_overlap"]+=1
        if len({x[2] for x in tr+te})!=1:issues["inconsistent_fold_fit"]+=1
    if not counts["rows"]:issues["empty_manifest"]+=1
    return {"status":"FAIL" if issues else "MANIFEST_CHECKS_PASSED","counts":dict(counts),"issues":dict(issues),"folds":len(folds),
            "note":"Checks supplied manifests; not proof source timestamps or model-selection claims are authentic. Independent raw-data and selection audit still required."}
def artifact_report(root):
    root=Path(root);a=json.loads((root/"cbb_spread_model_v4_spec.json").read_text());t=json.loads((root/"cbb_totals_model_v1_spec.json").read_text())
    return {"status":"DOCUMENTED_NOT_INDEPENDENTLY_REPRODUCED",
      "ats":{"development_rmse":a["development_oof"]["rmse"],"market_rmse":a["market_only_oof_rmse"],"holdout_policy":a["holdout_policy"]},
      "totals":{"development_seasons":t["development_seasons"],"holdout_season":t["holdout_season"],"development_oof":t["development_oof"],"holdout":t["holdout_2025_26"],"market_caveat":t["market_line_caveat"]},
      "spec_sha256":{p:hashlib.sha256((root/p).read_bytes()).hexdigest() for p in ("cbb_spread_model_v4_spec.json","cbb_totals_model_v1_spec.json")}}
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--manifest");p.add_argument("--root",default=".");a=p.parse_args()
    if a.manifest:
        with open(a.manifest,newline="",encoding="utf-8-sig") as f:r=audit_rows(csv.DictReader(f))
    else:r=artifact_report(a.root)
    print(json.dumps(r,indent=2,allow_nan=False))
    if r["status"]=="FAIL":raise SystemExit(1)
