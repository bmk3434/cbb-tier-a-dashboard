"""Offline recovery drill: never reset main or replace a live ledger."""
import hashlib,json,subprocess,tempfile
from pathlib import Path
from cbb_ledger_integrity import load_ledger,strict_json,validate,preserve,write_pair,KEYS,attach_runs
def fingerprint(s):
    return hashlib.sha256(json.dumps(s,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()
def restore_to_scratch(backup, reference, directory):
    validate(backup);validate(reference);preserve(reference,backup)
    # No rollback of any ledger record, settlement, snapshot, or metadata in this drill.
    if fingerprint(backup)!=fingerprint(reference):raise ValueError("backup differs from trusted reference; manual review required")
    d=Path(directory);a=d/"data.json";b=d/"site.json"
    write_pair(a,b,backup)
    restored=load_pair_scratch(a,b)
    if fingerprint(restored)!=fingerprint(reference):raise ValueError("restoration verification failed")
    return restored
def load_pair_scratch(a,b):
    from cbb_ledger_integrity import load_pair
    return load_pair(a,b)
def committed_state(root, sha):
    state=validate(strict_json(subprocess.check_output(["git","-C",str(root),"show",sha+":data/state.json"])))
    raw=subprocess.check_output(["git","-C",str(root),"show",sha+":data/scan-runs.json"])
    payload=strict_json(raw.decode())
    runs=payload.get("runs") if isinstance(payload,dict) else payload
    if not isinstance(runs,list):
        raise ValueError("invalid committed scan-runs")
    return attach_runs(state, runs)
def drill(root="."):
    root=Path(root)
    live=load_ledger(root)
    sha=subprocess.check_output(["git","-C",str(root),"rev-parse","HEAD"]).decode().strip()
    committed=committed_state(root, sha)
    if fingerprint(committed)!=fingerprint(live):
        raise ValueError("working ledger differs from committed snapshot")
    with tempfile.TemporaryDirectory() as tmp:
        d=Path(tmp)
        (d/"data.json").write_text("{")
        (d/"site.json").write_text("{}")
        try:load_pair_scratch(d/"data.json",d/"site.json")
        except (ValueError,KeyError,TypeError):pass
        else:raise ValueError("corrupt backup accepted")
        restored=restore_to_scratch(committed,live,d)
    return {"status":"PASS","commit":sha,"state_sha256":fingerprint(restored),"entries":{k:sum(p.get("entry_line" if k=="plays" else "entry_total") is not None for p in restored[k].values()) for k in KEYS},"note":"Canonical ledger restored in scratch from exact committed snapshot. No live writes; no independent offsite backup or rollback approval."}
if __name__=="__main__":print(json.dumps(drill(),sort_keys=True))
