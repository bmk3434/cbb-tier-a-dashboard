"""Copy the committed ledger files into the Pages publish tree.

The public site reads JSON from site/data/. The canonical copies live in data/
so the ledger is stored once in git. Publishing copies them at deploy time.
"""
from pathlib import Path
import json
import shutil

ROOT = Path(__file__).resolve().parent
FILES = ("state.json", "scan-runs.json", "scan-status.json", "optional-steps.json")

def _publish_manual_plays(root, dest):
    from cbb_manual_plays import apply_manual_plays
    import dashboard_sync as ds
    state_path = dest / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    apply_manual_plays(state, root / "data" / "manual_plays.json")
    state["summary"] = ds.summarize(state)
    state["totals_summary"] = ds.summarize_totals(state)
    state["combined_summary"] = ds.summarize_combined(state)
    state_path.write_text(json.dumps(state, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    src = root / "data" / "manual_plays.json"
    if src.exists():
        shutil.copy2(src, dest / "manual_plays.json")

def publish(root=ROOT):
    root = Path(root)
    dest = root / "site" / "data"
    dest.mkdir(parents=True, exist_ok=True)
    copied = []
    for name in FILES:
        src = root / "data" / name
        if not src.exists():
            if name == "optional-steps.json":
                continue
            raise FileNotFoundError(f"missing canonical ledger file: data/{name}")
        shutil.copy2(src, dest / name)
        copied.append(name)
    _publish_manual_plays(root, dest)
    copied.append("manual_plays.json")
    print("PUBLISHED_SITE_DATA " + ",".join(copied))
    return copied

if __name__ == "__main__":
    publish()
