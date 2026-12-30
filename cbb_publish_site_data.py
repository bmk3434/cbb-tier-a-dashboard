"""Copy the committed ledger files into the Pages publish tree.

The public site reads JSON from site/data/. The canonical copies live in data/
so the ledger is stored once in git. Publishing copies them at deploy time.
"""
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parent
FILES = ("state.json", "scan-runs.json", "scan-status.json", "optional-steps.json")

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
    print("PUBLISHED_SITE_DATA " + ",".join(copied))
    return copied

if __name__ == "__main__":
    publish()
