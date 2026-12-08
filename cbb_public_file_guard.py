"""Targeted public-file leakage guard. Never print secret values."""
import re,subprocess
from pathlib import Path
FORBIDDEN={"cache","output","research_private","actual_wagers","availability_intake","availability_intake_archive","availability_inputs","availability_shadow","prospective_validation","api-usage","snapshots","market-history"}
PATTERNS=[re.compile(rb"gh[pousr]_[A-Za-z0-9]{30,}"),re.compile(rb"github_pat_[A-Za-z0-9_]{50,}"),re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),re.compile(rb'(?i)(?:CBBD_API_KEY|KENPOM_API_KEY|CBB_RESEARCH_TOKEN)\s*[:=]\s*["\x27][A-Za-z0-9_\-]{20,}["\x27]')]
def risky_path(name):
    p=Path(name);parts=set(p.parts)
    return bool(parts&FORBIDDEN or p.name==".env" or p.name.startswith(".env.") or p.suffix in {".pem",".key",".p12",".sqlite",".sqlite3"} or "tickets.csv"==p.name)
def scan(root="."):
    root=Path(root);files=subprocess.check_output(["git","-C",str(root),"ls-files","-z"]).decode().split("\x00")
    # Include every actual file in the publish tree, even if untracked.
    files=set(x for x in files if x)
    files.update(str(p.relative_to(root)) for p in (root/"site").rglob("*") if p.is_file() or p.is_symlink())
    hits=[]
    for name in sorted(files):
        p=root/name
        if risky_path(name) or p.is_symlink():hits.append((name,"forbidden path"));continue
        if not p.is_file():continue
        if p.stat().st_size>25_000_000:
            hits.append((name,"oversized uninspected file"));continue
        raw=p.read_bytes()
        if any(q.search(raw) for q in PATTERNS):hits.append((name,"credential-like pattern"))
    if hits:
        for path,reason in hits:print("PUBLIC_FILE_REVIEW",path,reason)
        raise ValueError("public-file security check failed")
    print("PUBLIC_FILE_CHECK=PASS files="+str(len(files)))
if __name__=="__main__":scan()
