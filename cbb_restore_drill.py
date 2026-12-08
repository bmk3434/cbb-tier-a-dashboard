"""Offline recovery drill: never reset main or replace a live ledger."""
import hashlib,json,subprocess,tempfile
from pathlib import Path
from cbb_ledger_integrity import load_pair,strict_json,validate,preserve,write_pair,KEYS
def fingerprint(s):
    return hashlib.sha256(json.dumps(s,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()
def restore_to_scratch(backup, reference, directory):
    validate(backup);validate(reference);preserve(reference,backup)
    # No rollback of any ledger record, settlement, snapshot, or metadata in this drill.
    if fingerprint(backup)!=fingerprint(reference):raise ValueError("backup differs from trusted reference; manual review required")
    d=Path(directory);a=d/"data.json";b=d/"site.json"
    write_pair(a,b,backup)
    restored=load_pair(a,b)
    if fingerprint(restored)!=fingerprint(reference):raise ValueError("restoration verification failed")
    return restored
def drill(root="."):
    root=Path(root)
    live=load_pair(root/"data/state.json",root/"site/data/state.json")
    def git(*args):return subprocess.check_output(["git","-C",str(root),*args])
    sha=git("rev-parse","HEAD").decode().strip()
    a=validate(strict_json(git("show",sha+":data/state.json")))
    b=validate(strict_json(git("show",sha+":site/data/state.json")))
    if a!=b:raise ValueError("committed copies differ")
    with tempfile.TemporaryDirectory() as tmp:
        d=Path(tmp)
        (d/"data.json").write_text("{")
        (d/"site.json").write_text("{}")
        try:load_pair(d/"data.json",d/"site.json")
        except (ValueError,KeyError,TypeError):pass
        else:raise ValueError("corrupt backup accepted")
        restored=restore_to_scratch(a,live,d)
    return {"status":"PASS","commit":sha,"state_sha256":fingerprint(restored),"entries":{k:sum(p.get("entry_line" if k=="plays" else "entry_total") is not None for p in restored[k].values()) for k in KEYS},"note":"Both copies restored in scratch from exact committed snapshot. No live writes; no independent offsite backup or rollback approval."}
if __name__=="__main__":print(json.dumps(drill(),sort_keys=True))
