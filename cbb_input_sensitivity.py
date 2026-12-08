"""Research-only sensitivity to dropping incomplete historical rows."""
import math
from collections import Counter,defaultdict
from cbb_history_integrity import FIELDS,numeric

def partition(rows):
    clean=[]; affected=defaultdict(list); played=defaultdict(list)
    for row in rows:
        t,o=row.get("teamStats"),row.get("opponentStats")
        # Match the existing scanner's played-row convention for numeric rows.
        def score(x):
            try:return float((x or {}).get("points",{}).get("total") or 0)
            except (TypeError,ValueError,AttributeError):return 0
        tid=str(row["teamId"])
        if score(t)==0 and score(o)==0:
            clean.append(row);continue
        played[tid].append(row)
        if any(numeric(stats,f) is None for stats in (t,o) for f in FIELDS):
            affected[tid].append(row)
        else:clean.append(row)
    last5=sum(any(id(x) in {id(y) for y in affected.get(tid,[])} for x in sorted(rs,key=lambda x:x.get("startDate") or "")[-5:]) for tid,rs in played.items())
    return clean,set(affected),{"affected_teams":len(affected),"affected_last5_teams":last5,"removed_played_rows":sum(map(len,affected.values()))}

def sensitivity(report,model,base,alternate,base_qual,alt_qual):
    if not all(math.isfinite(x) for x in (base,alternate)):raise ValueError("nonfinite sensitivity")
    m=report.setdefault(model,{"n":0,"sum_abs_delta":0.0,"max_abs_delta":0.0,"side_flips":0,"qualification_flips":0})
    d=abs(base-alternate)
    m["n"]+=1;m["sum_abs_delta"]+=d;m["max_abs_delta"]=max(m["max_abs_delta"],d)
    m["side_flips"]+=int((base>=0)!=(alternate>=0))
    m["qualification_flips"]+=int(base_qual!=alt_qual)
def finish(report):
    for k in ("ats","totals"):
        if k in report:
            m=report[k];m["mean_abs_delta"]=m.pop("sum_abs_delta")/m["n"]
    return report
