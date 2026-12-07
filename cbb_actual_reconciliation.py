"""Private actual straight-wager reconciliation. Never place wagers or alter model state."""
import argparse,csv,io,json,os,re,base64
from collections import Counter
from decimal import Decimal,InvalidOperation,ROUND_HALF_UP
from pathlib import Path
from cbb_ledger_integrity import stamp
from cbb_public_settlement import FINAL_SOURCE
from cbb_private_export import DEST,request
from cbb_research_settlement import read_contents,decode_file,norm
CENT=Decimal("0.01")
FIELDS=("ticket_id","game_id","game_date","home_team","away_team","start_utc","placed_at","sportsbook","market","side","line","american_odds","risk_dollars","book_result")
def dec(s):
    d=Decimal(str(s))
    if not d.is_finite():raise ValueError("invalid decimal")
    return d
def money(d):return str(d.quantize(CENT,rounding=ROUND_HALF_UP))
def reconcile(state,rows):
    ids=set();output=[];counts=Counter();risk=Decimal(0);profit=Decimal(0)
    for t in rows:
        if not all(k in t for k in FIELDS):raise ValueError("ticket schema")
        tid=t["ticket_id"].strip()
        if not tid or tid in ids:raise ValueError("duplicate or empty ticket ID")
        ids.add(tid)
        try:
            gid=t["game_id"];market=t["market"];side=t["side"];line=dec(t["line"]);odds=dec(t["american_odds"]);stake=dec(t["risk_dollars"])
            if not re.fullmatch(r"\d+",gid) or market not in ("ATS","TOTAL") or side not in (("Home","Away") if market=="ATS" else ("Over","Under")):raise ValueError()
            if abs(odds)<100 or odds!=odds.to_integral_value() or stake<=0 or stake!=stake.quantize(CENT) or not t["sportsbook"].strip():raise ValueError()
            if market=="TOTAL" and line<=0:raise ValueError()
            tip=stamp(t["start_utc"]);placed=stamp(t["placed_at"])
            if placed>=tip:raise ValueError()
            key="plays" if market=="ATS" else "totals_plays"
            p=state.get(key,{}).get(gid)
            def same(p):
                return bool(p and p.get("game_date")==t["game_date"] and norm(p.get("home_team"))==norm(t["home_team"]) and norm(p.get("away_team"))==norm(t["away_team"]) and stamp(p["start_utc"])==tip)
            entry=p.get("entry_line" if market=="ATS" else "entry_total") if same(p) else None
            matched=entry is not None and p.get("bet_side")==side and not p.get("qc_excluded")
            item={"ticket_id":tid,"market":market,"matched_model":matched,"status":"PENDING_VERIFIED_FINAL",
                  "result":None,"calculated_profit_dollars":None,"book_result":t["book_result"].strip().upper(),"risk_dollars":money(stake)}
            if matched:
                delta=(line-dec(entry)) if side!="Over" else dec(entry)-line
                item["actual_vs_model_points"]=str(delta)
            finals=[]
            for k in ("plays","totals_plays","totals_v2_plays","totals_v3_plays"):
                candidate=state.get(k,{}).get(gid)
                if same(candidate) and candidate.get("settlement_source")==FINAL_SOURCE and type(candidate.get("home_score")) is int and type(candidate.get("away_score")) is int:
                    finals.append((candidate["home_score"],candidate["away_score"]))
            if item["book_result"] in ("VOID","CASHOUT","OTHER"):
                item["status"]="MANUAL_BOOK_REVIEW"
            elif len(set(finals))>1:item["status"]="CONFLICTING_FINALS"
            elif finals:
                h,a=finals[0]
                margin=(Decimal(h-a if side=="Home" else a-h)+line) if market=="ATS" else (Decimal(h+a)-line)*(1 if side=="Over" else -1)
                result="W" if margin>0 else "L" if margin<0 else "P"
                pl=stake*(odds/100 if odds>0 else 100/(-odds)) if result=="W" else -stake if result=="L" else Decimal(0)
                pl=pl.quantize(CENT,rounding=ROUND_HALF_UP)
                item.update(result=result,calculated_profit_dollars=money(pl),status="BOOK_CONFIRMED" if item["book_result"]==result else "BOOK_MISMATCH" if item["book_result"] else "CALCULATED_NOT_BOOK_CONFIRMED")
                if item["status"]=="BOOK_CONFIRMED":counts[result]+=1;risk+=stake;profit+=pl
            counts[item["status"]]+=1
            output.append(item)
        except (ValueError,KeyError,TypeError,AttributeError,InvalidOperation,ArithmeticError):
            counts["INVALID_TICKET"]+=1;output.append({"ticket_id":tid,"status":"INVALID_TICKET"})
    return {"tickets":len(rows),"counts":dict(counts),"confirmed_risk_dollars":money(risk),"confirmed_calculated_profit_dollars":money(profit),
            "confirmed_roi":float(profit/risk) if risk else None,"details":output,
            "note":"Only standard pregame straight wagers with verified finals and matching entered sportsbook result included in confirmed calculated record. Not verified account balance or actual cash settlement; voids/cashouts/manual discrepancies held. No model record changes."}
def private(state):
    token=os.environ["CBB_RESEARCH_TOKEN"]
    repo=request(token,"GET")
    if repo.get("full_name")!=DEST or repo.get("private") is not True or repo.get("default_branch")!="main":raise ValueError("private destination required")
    obj=read_contents(token,"actual_wagers/tickets.csv",True)
    if not obj:print("ACTUAL_RECONCILIATION=WAITING_FOR_TICKETS");return
    rows=list(csv.DictReader(io.StringIO(decode_file(obj).decode("utf-8-sig"))))
    report=reconcile(state,rows)
    report["ticket_source_sha"]=obj["sha"]
    raw=json.dumps(report,indent=2,allow_nan=False).encode()
    if len(raw)>900000:raise ValueError("report too large")
    path="actual_wagers/reconciliation.json";prior=read_contents(token,path,True)
    if prior and decode_file(prior)==raw:print("ACTUAL_RECONCILIATION=UNCHANGED");return
    payload={"branch":"main","message":"Refresh private actual wager reconciliation","content":base64.b64encode(raw).decode()}
    if prior:payload["sha"]=prior["sha"]
    request(token,"PUT","/contents/"+path,payload)
    print("ACTUAL_RECONCILIATION=SAVED_PRIVATE")
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--state",default="data/state.json");p.add_argument("--tickets");p.add_argument("--private",action="store_true");a=p.parse_args()
    state=json.loads(Path(a.state).read_text())
    if a.private:
        try:private(state)
        except Exception as e:print("ACTUAL_RECONCILIATION=UNAVAILABLE "+type(e).__name__);raise SystemExit(1)
    elif a.tickets:
        with open(a.tickets,newline="",encoding="utf-8-sig") as f:print(json.dumps(reconcile(state,list(csv.DictReader(f))),indent=2))
    else:p.error("choose --tickets or --private")
