#!/usr/bin/env python3
"""Persist scanner candidates, line snapshots, settle completed plays, and publish site data.

This script is intended to run immediately after cbb_tierA_scanner.py in GitHub Actions.
It never needs the KenPom key. The CBBD key is used only to settle past games.
"""
from __future__ import annotations

import csv
import json
import math
import os
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "output"
DATA = ROOT / "data"
SITE_DATA = ROOT / "site" / "data"
STATE_PATH = DATA / "state.json"
SITE_STATE_PATH = SITE_DATA / "state.json"
INVALID_PLAYS_PATH = ROOT / "invalid_plays.csv"
VENUE_QC_EXCEPTIONS_PATH = ROOT / "venue_qc_exceptions.json"
LOCAL_TZ = ZoneInfo("America/Los_Angeles")
CBBD_BASE = "https://api.collegebasketballdata.com"
SEASON = 2027

DATA.mkdir(exist_ok=True)
SITE_DATA.mkdir(parents=True, exist_ok=True)


def now_pt() -> datetime:
    return datetime.now(LOCAL_TZ)


def safe_float(v: Any) -> Optional[float]:
    if v in (None, ""):
        return None
    try:
        return float(v)
    except Exception:
        return None


def as_bool(v: Any) -> bool:
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in {"1", "true", "yes"}


def load_state() -> Dict[str, Any]:
    from cbb_ledger_integrity import load_ledger
    return load_ledger(ROOT)


def read_csv(path: Path) -> List[Dict[str, str]]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def load_invalid_play_ids() -> set[str]:
    """Return ATS game IDs that must never enter the official forward-test record."""
    rows = read_csv(INVALID_PLAYS_PATH)
    return {str(r.get("Game_ID") or "").strip() for r in rows if str(r.get("Game_ID") or "").strip()}


def mark_venue_qc_exceptions(state: Dict[str, Any]) -> int:
    """Retain flagged legacy plays, but exclude them from clean model statistics."""
    if not VENUE_QC_EXCEPTIONS_PATH.exists():
        return 0
    exceptions = json.loads(VENUE_QC_EXCEPTIONS_PATH.read_text(encoding="utf-8"))
    count = 0
    for gid, details in exceptions.items():
        play = state.get("plays", {}).get(str(gid))
        if not play:
            continue
        play["qc_excluded"] = True
        play["qc_exception_reason"] = str(details.get("reason") or "Venue QC exception")
        play["qc_exception_source"] = str(details.get("source") or "")
        count += 1
    return count


def candidate_row_is_post_tip(row: Dict[str, Any]) -> bool:
    """Reject scanner rows first observed at or after scheduled tipoff."""
    scan_ts = parse_iso(str(row.get("Run_Timestamp_PT") or ""))
    start_ts = parse_iso(str(row.get("Start_UTC") or ""))
    if scan_ts is None or start_ts is None:
        return True
    return scan_ts.astimezone(timezone.utc) >= start_ts.astimezone(timezone.utc)


def prune_post_tip_state(state: Dict[str, Any]) -> int:
    """Remove legacy forward-test entries whose first observation occurred at/after tipoff."""
    removed = 0
    for key in ["plays", "totals_plays", "totals_v2_plays", "totals_v3_plays"]:
        bucket = state.get(key, {})
        bad = []
        for gid, play in bucket.items():
            first = parse_iso(str(play.get("first_seen_pt") or ""))
            start = parse_iso(str(play.get("start_utc") or ""))
            if first is not None and start is not None and first.astimezone(timezone.utc) >= start.astimezone(timezone.utc):
                bad.append(gid)
        for gid in bad:
            bucket.pop(gid, None)
            removed += 1
    return removed


def team_spread_from_home_spread(play: Dict[str, Any], home_spread: float) -> float:
    if play["bet_side"] == "Home":
        return float(home_spread)
    return -float(home_spread)


def append_snapshot(play: Dict[str, Any], row: Dict[str, Any]) -> None:
    ts = row.get("Run_Timestamp_PT") or now_pt().isoformat(timespec="seconds")
    snaps = play.setdefault("snapshots", [])
    if any(s.get("timestamp_pt") == ts for s in snaps):
        return
    hs = safe_float(row.get("Home_Spread"))
    if hs is None:
        return
    team_line = team_spread_from_home_spread(play, hs)
    snap = {
        "timestamp_pt": ts,
        "quote_observed_utc": row.get("Quote_Observed_UTC") or None,
        "provider_status_now": row.get("Provider_Status") or None,
        "team_spread": team_line,
        "home_spread": hs,
        "provider": row.get("Provider") or "",
        "model_bet_now": row.get("Model_Bet") or "",
        "edge_now": safe_float(row.get("V4_Edge")),
        "tier_now": row.get("Tier") or "",
        "actionable_now": as_bool(row.get("Actionable")),
        "qc_status_now": row.get("QC_Status") or "",
        "kp_location_now": row.get("KP_Location") or "",
        "venue_verified_now": as_bool(row.get("Venue_Verified")),
    }
    snaps.append(snap)
    snaps.sort(key=lambda s: s["timestamp_pt"])
    play["latest_line"] = team_line
    play["latest_provider"] = snap["provider"]
    play["latest_edge"] = snap["edge_now"]
    play["latest_snapshot_pt"] = ts


def create_or_update_candidates(state: Dict[str, Any], target_date: str, invalid_ids: set[str]) -> int:
    cand_path = OUTPUT / f"tierA_candidates_{target_date}.csv"
    candidates = read_csv(cand_path)
    plays = state["plays"]
    created = 0
    for r in candidates:
        gid = str(r.get("Game_ID") or "").strip()
        if not gid:
            continue
        from cbb_ledger_integrity import quarantine_conflict
        if quarantine_conflict(state,gid,r,now_pt().isoformat(timespec="seconds")):
            continue
        if candidate_row_is_post_tip(r):
            continue
        if gid in invalid_ids:
            continue
        if gid not in plays:
            actionable = as_bool(r.get("Actionable"))
            bet_line = safe_float(r.get("Bet_Spread"))
            play = {
                "game_id": gid,
                "game_date": r.get("Game_Date") or target_date,
                "start_utc": r.get("Start_UTC") or "",
                "away_team": r.get("Away_Team") or "",
                "home_team": r.get("Home_Team") or "",
                "neutral_site": as_bool(r.get("Neutral_Site")),
                "kp_location": r.get("KP_Location") or "",
                "venue_verified": as_bool(r.get("Venue_Verified")),
                "bet_team": r.get("Model_Bet") or "",
                "bet_side": r.get("Bet_Side") or "",
                "first_seen_pt": r.get("Run_Timestamp_PT") or now_pt().isoformat(timespec="seconds"),
                "first_scanner_line": bet_line,
                "first_edge": safe_float(r.get("V4_Edge")),
                "first_confidence": safe_float(r.get("V4_Confidence")),
                "profile_tag": r.get("Profile_Tag") or "",
                "tier": r.get("Tier") or "",
                "qc_status": r.get("QC_Status") or "",
                "qc_source": r.get("QC_Source") or "",
                "first_actionable_pt": (r.get("Run_Timestamp_PT") or now_pt().isoformat(timespec="seconds")) if actionable else None,
                "entry_line": bet_line if actionable else None,
                "entry_edge": safe_float(r.get("V4_Edge")) if actionable else None,
                "entry_provider": r.get("Provider") if actionable else None,
                "result": None,
                "profit_units": None,
                "home_score": None,
                "away_score": None,
                "settled_at_pt": None,
                "closing_proxy_line": None,
                "clv_proxy_points": None,
                "snapshots": [],
            }
            plays[gid] = play
            created += 1
        play = plays[gid]
        from cbb_ledger_integrity import match_row
        match_row(play, r)
        actionable = as_bool(r.get("Actionable"))
        play["tier"] = r.get("Tier") or play.get("tier") or ""
        play["qc_status"] = r.get("QC_Status") or play.get("qc_status") or ""
        play["qc_source"] = r.get("QC_Source") or play.get("qc_source") or ""
        play["neutral_site"] = as_bool(r.get("Neutral_Site"))
        play["kp_location"] = r.get("KP_Location") or ""
        play["venue_verified"] = as_bool(r.get("Venue_Verified"))
        if actionable and play.get("entry_line") is None:
            play["bet_team"] = r.get("Model_Bet") or ""
            play["bet_side"] = r.get("Bet_Side") or ""
            play["first_actionable_pt"] = r.get("Run_Timestamp_PT") or now_pt().isoformat(timespec="seconds")
            play["entry_line"] = safe_float(r.get("Bet_Spread"))
            play["entry_edge"] = safe_float(r.get("V4_Edge"))
            play["entry_provider"] = r.get("Provider") or ""
        append_snapshot(play, r)
    return created


def merge_current_snapshots(state: Dict[str, Any], target_date: Optional[str] = None) -> None:
    path = OUTPUT / (f"all_scored_{target_date}.csv" if target_date else "line_snapshots.csv")
    rows = read_csv(path)
    if not rows:
        return
    by_id = {str(r.get("Game_ID") or ""): r for r in rows}
    for gid, play in state["plays"].items():
        r = by_id.get(gid)
        if r:
            from cbb_ledger_integrity import quarantine_conflict
            if quarantine_conflict(state,gid,r,now_pt().isoformat(timespec="seconds")):continue
            append_snapshot(play, r)



def append_totals_snapshot(play: Dict[str, Any], row: Dict[str, Any]) -> None:
    ts = row.get("Run_Timestamp_PT") or now_pt().isoformat(timespec="seconds")
    snaps = play.setdefault("snapshots", [])
    if any(s.get("timestamp_pt") == ts for s in snaps):
        return
    total = safe_float(row.get("Market_Total"))
    if total is None:
        return
    snap = {
        "timestamp_pt": ts,
        "quote_observed_utc": row.get("Quote_Observed_UTC") or None,
        "provider_status_now": row.get("Provider_Status") or None,
        "market_total": total,
        "provider": row.get("Provider") or "",
        "model_bet_now": row.get("Totals_Bet") or "",
        "model_total_now": safe_float(row.get("Totals_Model_Total")),
        "edge_now": safe_float(row.get("Totals_Edge")),
        "qualified_now": as_bool(row.get("Totals_Qualified")),
        "actionable_now": as_bool(row.get("Totals_Actionable")),
        "qc_status_now": row.get("Totals_QC_Status") or "",
    }
    snaps.append(snap)
    snaps.sort(key=lambda x: x["timestamp_pt"])
    play["latest_total"] = total
    play["latest_model_total"] = snap["model_total_now"]
    play["latest_edge"] = snap["edge_now"]
    play["latest_provider"] = snap["provider"]
    play["latest_snapshot_pt"] = ts


def create_or_update_totals_candidates(state: Dict[str, Any], target_date: str) -> int:
    cand_path = OUTPUT / f"totals_candidates_{target_date}.csv"
    candidates = read_csv(cand_path)
    plays = state["totals_plays"]
    created = 0
    for r in candidates:
        gid = str(r.get("Game_ID") or "").strip()
        if not gid:
            continue
        from cbb_ledger_integrity import quarantine_conflict
        if quarantine_conflict(state,gid,r,now_pt().isoformat(timespec="seconds")):
            continue
        if candidate_row_is_post_tip(r):
            continue
        actionable = as_bool(r.get("Totals_Actionable"))
        total_line = safe_float(r.get("Market_Total"))
        if gid not in plays:
            play = {
                "game_id": gid,
                "game_date": r.get("Game_Date") or target_date,
                "start_utc": r.get("Start_UTC") or "",
                "away_team": r.get("Away_Team") or "",
                "home_team": r.get("Home_Team") or "",
                "neutral_site": as_bool(r.get("Neutral_Site")),
                "bet_side": r.get("Totals_Bet") or "",
                "first_seen_pt": r.get("Run_Timestamp_PT") or now_pt().isoformat(timespec="seconds"),
                "first_scanner_total": total_line,
                "first_model_total": safe_float(r.get("Totals_Model_Total")),
                "first_edge": safe_float(r.get("Totals_Edge")),
                "qc_status": r.get("Totals_QC_Status") or "",
                "first_actionable_pt": (r.get("Run_Timestamp_PT") or now_pt().isoformat(timespec="seconds")) if actionable else None,
                "entry_total": total_line if actionable else None,
                "entry_edge": safe_float(r.get("Totals_Edge")) if actionable else None,
                "entry_model_total": safe_float(r.get("Totals_Model_Total")) if actionable else None,
                "entry_provider": r.get("Provider") if actionable else None,
                "result": None,
                "profit_units": None,
                "home_score": None,
                "away_score": None,
                "actual_total": None,
                "total_margin_selected_side": None,
                "regulation_home_score": None,
                "regulation_away_score": None,
                "regulation_total": None,
                "regulation_result": None,
                "regulation_profit_units": None,
                "went_overtime": None,
                "ot_assisted_win": None,
                "regulation_audited_at_pt": None,
                "settled_at_pt": None,
                "closing_proxy_total": None,
                "clv_proxy_points": None,
                "snapshots": [],
            }
            plays[gid] = play
            created += 1
        play = plays[gid]
        from cbb_ledger_integrity import match_row
        match_row(play, r)
        play["qc_status"] = r.get("Totals_QC_Status") or play.get("qc_status") or ""
        if actionable and play.get("entry_total") is None:
            play["first_actionable_pt"] = r.get("Run_Timestamp_PT") or now_pt().isoformat(timespec="seconds")
            play["bet_side"] = r.get("Totals_Bet") or play.get("bet_side") or ""
            play["entry_total"] = total_line
            play["entry_edge"] = safe_float(r.get("Totals_Edge"))
            play["entry_model_total"] = safe_float(r.get("Totals_Model_Total"))
            play["entry_provider"] = r.get("Provider") or ""
        append_totals_snapshot(play, r)
    return created


def merge_current_totals_snapshots(state: Dict[str, Any], target_date: Optional[str] = None) -> None:
    path = OUTPUT / (f"all_scored_{target_date}.csv" if target_date else "line_snapshots.csv")
    rows = read_csv(path)
    if not rows:
        return
    by_id = {str(r.get("Game_ID") or ""): r for r in rows}
    for gid, play in state["totals_plays"].items():
        r = by_id.get(gid)
        if r:
            from cbb_ledger_integrity import quarantine_conflict
            if quarantine_conflict(state,gid,r,now_pt().isoformat(timespec="seconds")):continue
            append_totals_snapshot(play, r)


def append_totals_v2_snapshot(play: Dict[str, Any], row: Dict[str, Any]) -> None:
    ts = row.get("Run_Timestamp_PT") or now_pt().isoformat(timespec="seconds")
    snaps = play.setdefault("snapshots", [])
    if any(s.get("timestamp_pt") == ts for s in snaps):
        return
    total = safe_float(row.get("Market_Total"))
    if total is None:
        return
    snap = {
        "timestamp_pt": ts,
        "quote_observed_utc": row.get("Quote_Observed_UTC") or None,
        "provider_status_now": row.get("Provider_Status") or None,
        "market_total": total,
        "provider": row.get("Provider") or "",
        "model_bet_now": row.get("Totals_V2_Bet") or "",
        "model_total_now": safe_float(row.get("Totals_V2_Model_Total")),
        "edge_now": safe_float(row.get("Totals_V2_Edge")),
        "qualified_now": as_bool(row.get("Totals_V2_Qualified_Shadow")),
        "trackable_now": as_bool(row.get("Totals_V2_Trackable_Shadow")),
        "qc_status_now": row.get("Totals_V2_QC_Status") or "",
    }
    snaps.append(snap)
    snaps.sort(key=lambda x: x["timestamp_pt"])
    play["latest_total"] = total
    play["latest_model_total"] = snap["model_total_now"]
    play["latest_edge"] = snap["edge_now"]
    play["latest_provider"] = snap["provider"]
    play["latest_snapshot_pt"] = ts


def create_or_update_totals_v2_candidates(state: Dict[str, Any], target_date: str) -> int:
    cand_path = OUTPUT / f"totals_v2_shadow_candidates_{target_date}.csv"
    candidates = read_csv(cand_path)
    plays = state["totals_v2_plays"]
    created = 0
    for r in candidates:
        gid = str(r.get("Game_ID") or "").strip()
        if not gid:
            continue
        from cbb_ledger_integrity import quarantine_conflict
        if quarantine_conflict(state,gid,r,now_pt().isoformat(timespec="seconds")):
            continue
        if candidate_row_is_post_tip(r):
            continue
        trackable = as_bool(r.get("Totals_V2_Trackable_Shadow"))
        total_line = safe_float(r.get("Market_Total"))
        if gid not in plays:
            play = {
                "game_id": gid,
                "game_date": r.get("Game_Date") or target_date,
                "start_utc": r.get("Start_UTC") or "",
                "away_team": r.get("Away_Team") or "",
                "home_team": r.get("Home_Team") or "",
                "neutral_site": as_bool(r.get("Neutral_Site")),
                "bet_side": r.get("Totals_V2_Bet") or "",
                "shadow_only": True,
                "first_seen_pt": r.get("Run_Timestamp_PT") or now_pt().isoformat(timespec="seconds"),
                "first_scanner_total": total_line,
                "first_model_total": safe_float(r.get("Totals_V2_Model_Total")),
                "first_edge": safe_float(r.get("Totals_V2_Edge")),
                "qc_status": r.get("Totals_V2_QC_Status") or "",
                "first_actionable_pt": (r.get("Run_Timestamp_PT") or now_pt().isoformat(timespec="seconds")) if trackable else None,
                "entry_total": total_line if trackable else None,
                "entry_edge": safe_float(r.get("Totals_V2_Edge")) if trackable else None,
                "entry_model_total": safe_float(r.get("Totals_V2_Model_Total")) if trackable else None,
                "entry_provider": r.get("Provider") if trackable else None,
                "result": None,
                "profit_units": None,
                "home_score": None,
                "away_score": None,
                "actual_total": None,
                "total_margin_selected_side": None,
                "regulation_home_score": None,
                "regulation_away_score": None,
                "regulation_total": None,
                "regulation_result": None,
                "regulation_profit_units": None,
                "went_overtime": None,
                "ot_assisted_win": None,
                "regulation_audited_at_pt": None,
                "settled_at_pt": None,
                "closing_proxy_total": None,
                "clv_proxy_points": None,
                "snapshots": [],
            }
            plays[gid] = play
            created += 1
        play = plays[gid]
        from cbb_ledger_integrity import match_row
        match_row(play, r)
        play["qc_status"] = r.get("Totals_V2_QC_Status") or play.get("qc_status") or ""
        if trackable and play.get("entry_total") is None:
            play["first_actionable_pt"] = r.get("Run_Timestamp_PT") or now_pt().isoformat(timespec="seconds")
            play["bet_side"] = r.get("Totals_V2_Bet") or play.get("bet_side") or ""
            play["entry_total"] = total_line
            play["entry_edge"] = safe_float(r.get("Totals_V2_Edge"))
            play["entry_model_total"] = safe_float(r.get("Totals_V2_Model_Total"))
            play["entry_provider"] = r.get("Provider") or ""
        append_totals_v2_snapshot(play, r)
    return created


def merge_current_totals_v2_snapshots(state: Dict[str, Any], target_date: Optional[str] = None) -> None:
    path = OUTPUT / (f"all_scored_{target_date}.csv" if target_date else "line_snapshots.csv")
    rows = read_csv(path)
    if not rows:
        return
    by_id = {str(r.get("Game_ID") or ""): r for r in rows}
    for gid, play in state["totals_v2_plays"].items():
        r = by_id.get(gid)
        if r:
            from cbb_ledger_integrity import quarantine_conflict
            if quarantine_conflict(state,gid,r,now_pt().isoformat(timespec="seconds")):continue
            append_totals_v2_snapshot(play, r)


def append_totals_v3_snapshot(play: Dict[str, Any], row: Dict[str, Any]) -> None:
    ts = row.get("Run_Timestamp_PT") or now_pt().isoformat(timespec="seconds")
    snaps = play.setdefault("snapshots", [])
    if any(s.get("timestamp_pt") == ts for s in snaps):
        return
    total = safe_float(row.get("Market_Total"))
    if total is None:
        return
    snap = {
        "timestamp_pt": ts,
        "quote_observed_utc": row.get("Quote_Observed_UTC") or None,
        "provider_status_now": row.get("Provider_Status") or None,
        "market_total": total,
        "provider": row.get("Provider") or "",
        "model_bet_now": row.get("Totals_V3_Bet") or "",
        "model_total_now": safe_float(row.get("Totals_V3_Model_Total")),
        "edge_now": safe_float(row.get("Totals_V3_Edge")),
        "qualified_now": as_bool(row.get("Totals_V3_Qualified_Shadow")),
        "trackable_now": as_bool(row.get("Totals_V3_Trackable_Shadow")),
        "qc_status_now": row.get("Totals_V3_QC_Status") or "",
    }
    snaps.append(snap)
    snaps.sort(key=lambda x: x["timestamp_pt"])
    play["latest_total"] = total
    play["latest_model_total"] = snap["model_total_now"]
    play["latest_edge"] = snap["edge_now"]
    play["latest_provider"] = snap["provider"]
    play["latest_snapshot_pt"] = ts


def create_or_update_totals_v3_candidates(state: Dict[str, Any], target_date: str) -> int:
    cand_path = OUTPUT / f"totals_v3_shadow_candidates_{target_date}.csv"
    candidates = read_csv(cand_path)
    plays = state["totals_v3_plays"]
    created = 0
    for r in candidates:
        gid = str(r.get("Game_ID") or "").strip()
        if not gid:
            continue
        from cbb_ledger_integrity import quarantine_conflict
        if quarantine_conflict(state,gid,r,now_pt().isoformat(timespec="seconds")):
            continue
        if candidate_row_is_post_tip(r):
            continue
        trackable = as_bool(r.get("Totals_V3_Trackable_Shadow"))
        total_line = safe_float(r.get("Market_Total"))
        if gid not in plays:
            play = {
                "game_id": gid,
                "game_date": r.get("Game_Date") or target_date,
                "start_utc": r.get("Start_UTC") or "",
                "away_team": r.get("Away_Team") or "",
                "home_team": r.get("Home_Team") or "",
                "neutral_site": as_bool(r.get("Neutral_Site")),
                "bet_side": r.get("Totals_V3_Bet") or "",
                "shadow_only": True,
                "experimental_over_thesis": True,
                "first_seen_pt": r.get("Run_Timestamp_PT") or now_pt().isoformat(timespec="seconds"),
                "first_scanner_total": total_line,
                "first_model_total": safe_float(r.get("Totals_V3_Model_Total")),
                "first_edge": safe_float(r.get("Totals_V3_Edge")),
                "qc_status": r.get("Totals_V3_QC_Status") or "",
                "first_actionable_pt": (r.get("Run_Timestamp_PT") or now_pt().isoformat(timespec="seconds")) if trackable else None,
                "entry_total": total_line if trackable else None,
                "entry_edge": safe_float(r.get("Totals_V3_Edge")) if trackable else None,
                "entry_model_total": safe_float(r.get("Totals_V3_Model_Total")) if trackable else None,
                "entry_provider": r.get("Provider") if trackable else None,
                "result": None,
                "profit_units": None,
                "home_score": None,
                "away_score": None,
                "actual_total": None,
                "total_margin_selected_side": None,
                "regulation_home_score": None,
                "regulation_away_score": None,
                "regulation_total": None,
                "regulation_result": None,
                "regulation_profit_units": None,
                "went_overtime": None,
                "ot_assisted_win": None,
                "regulation_audited_at_pt": None,
                "settled_at_pt": None,
                "closing_proxy_total": None,
                "clv_proxy_points": None,
                "snapshots": [],
            }
            plays[gid] = play
            created += 1
        play = plays[gid]
        from cbb_ledger_integrity import match_row
        match_row(play, r)
        play["qc_status"] = r.get("Totals_V3_QC_Status") or play.get("qc_status") or ""
        if trackable and play.get("entry_total") is None:
            play["first_actionable_pt"] = r.get("Run_Timestamp_PT") or now_pt().isoformat(timespec="seconds")
            play["bet_side"] = r.get("Totals_V3_Bet") or play.get("bet_side") or ""
            play["entry_total"] = total_line
            play["entry_edge"] = safe_float(r.get("Totals_V3_Edge"))
            play["entry_model_total"] = safe_float(r.get("Totals_V3_Model_Total"))
            play["entry_provider"] = r.get("Provider") or ""
        append_totals_v3_snapshot(play, r)
    return created


def merge_current_totals_v3_snapshots(state: Dict[str, Any], target_date: Optional[str] = None) -> None:
    path = OUTPUT / (f"all_scored_{target_date}.csv" if target_date else "line_snapshots.csv")
    rows = read_csv(path)
    if not rows:
        return
    by_id = {str(r.get("Game_ID") or ""): r for r in rows}
    for gid, play in state["totals_v3_plays"].items():
        r = by_id.get(gid)
        if r:
            from cbb_ledger_integrity import quarantine_conflict
            if quarantine_conflict(state,gid,r,now_pt().isoformat(timespec="seconds")):continue
            append_totals_v3_snapshot(play, r)

def parse_iso(s: str) -> Optional[datetime]:
    if not s:
        return None
    try:
        if s.endswith("Z"):
            return datetime.fromisoformat(s.replace("Z", "+00:00"))
        d = datetime.fromisoformat(s)
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d
    except Exception:
        return None


def update_closing_proxy(play: Dict[str, Any]) -> None:
    entry = safe_float(play.get("entry_line"))
    start = parse_iso(play.get("start_utc") or "")
    if entry is None or start is None:
        return
    eligible = []
    for s in play.get("snapshots", []):
        ts = parse_iso(s.get("timestamp_pt") or "")
        line = safe_float(s.get("team_spread"))
        if ts is not None and line is not None and ts.astimezone(timezone.utc) <= start.astimezone(timezone.utc):
            eligible.append((ts, line))
    if not eligible:
        return
    eligible.sort(key=lambda x: x[0])
    close = eligible[-1][1]
    play["closing_proxy_line"] = close
    play["clv_proxy_points"] = round(entry - close, 3)



def update_totals_closing_proxy(play: Dict[str, Any]) -> None:
    entry = safe_float(play.get("entry_total"))
    start = parse_iso(play.get("start_utc") or "")
    if entry is None or start is None:
        return
    eligible = []
    for snap in play.get("snapshots", []):
        ts = parse_iso(snap.get("timestamp_pt") or "")
        total = safe_float(snap.get("market_total"))
        if ts is not None and total is not None and ts.astimezone(timezone.utc) <= start.astimezone(timezone.utc):
            eligible.append((ts, total))
    if not eligible:
        return
    eligible.sort(key=lambda x: x[0])
    close = eligible[-1][1]
    play["closing_proxy_total"] = close
    if play.get("bet_side") == "Over":
        play["clv_proxy_points"] = round(close - entry, 3)
    elif play.get("bet_side") == "Under":
        play["clv_proxy_points"] = round(entry - close, 3)

def http_json(url: str, params: Dict[str, Any], key: str) -> Any:
    full = url + "?" + urlencode(params)
    req = Request(full, headers={"Authorization": f"Bearer {key}", "User-Agent": "CBB-TierA-Dashboard/1.0"})
    try:
        with urlopen(req, timeout=60) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"CBBD HTTP {e.code}: {body[:300]}") from e
    except URLError as e:
        raise RuntimeError(f"CBBD network error: {e}") from e


def date_bounds(d: date) -> tuple[str, str]:
    start = datetime(d.year, d.month, d.day, tzinfo=LOCAL_TZ)
    end = start + timedelta(days=1) - timedelta(seconds=1)
    return (start.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
            end.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"))


def settle_unresolved(state: Dict[str, Any], key: str) -> tuple[int, int, int, int]:
    """Use the same verified final-score engine as the evening settlement."""
    from cbb_public_settlement import COLLECTIONS, settle_public_scan
    counts = settle_public_scan(state, key)
    state["last_scan_regulation_audits"] = counts["regulation_updated"]
    print("Shared final settlement: " + json.dumps(dict(counts), sort_keys=True))
    return tuple(counts[k+"_new"] for k in COLLECTIONS)

def build_line_shopping_watchlist(target_date: str) -> Dict[str, Any]:
    """Watch-only research from the current scanner's already scored pretip games.

    Never enters the ATS/Totals forward-test ledgers. A favorable sportsbook
    number is NOT assumed to add 1:1 to the frozen model prediction: both
    frozen models use market inputs and must be rescored at any offered line.
    """
    path = OUTPUT / f"all_scored_{target_date}.csv"
    watch: Dict[str, Any] = {
        "scan_date": target_date,
        "status": "MISSING_SCANNER_OUTPUT",
        "scanner_timestamp_pt": None,
        "near_miss_ats": [],
        "near_miss_totals": [],
        "qualified_line_shop_totals": [],
        "counts": {"near_miss_ats": 0, "near_miss_totals": 0, "qualified_line_shop_totals": 0},
        "disclaimer": "WATCH ONLY. Indicative better lines, not playable-to prices. A real offered line requires fresh source/price, a frozen-model rescore, and independent QC. No automatic HIGH/MEDIUM promotion.",
    }
    if not path.exists():
        return watch

    watch["status"] = "OK"
    rows = read_csv(path)
    for row in rows:
        if row.get("Game_Date") != target_date or candidate_row_is_post_tip(row):
            continue
        if not as_bool(row.get("Venue_Verified")):
            continue
        if row.get("Provider_Status") != "FROZEN_PRIORITY":
            continue
        if row.get("KP_Location") in ("", None, "MISSING"):
            continue
        if not row.get("Game_ID") or not row.get("Start_UTC"):
            continue
        ts = row.get("Run_Timestamp_PT") or ""
        if not watch["scanner_timestamp_pt"] or ts > watch["scanner_timestamp_pt"]:
            watch["scanner_timestamp_pt"] = ts

        base = {
            "game_id": str(row["Game_ID"]),
            "game_date": target_date,
            "start_utc": row["Start_UTC"],
            "away_team": row.get("Away_Team") or "",
            "home_team": row.get("Home_Team") or "",
            "neutral_site": as_bool(row.get("Neutral_Site")),
            "kp_location": row.get("KP_Location") or "",
            "venue_verified": True,
            "provider": row.get("Provider") or "",
            "snapshot_pt": ts,
            "actual_price_verified": False,
            "watch_only": True,
            "rescore_required": True,
        }

        ats_edge = safe_float(row.get("V4_Edge"))
        team_spread = safe_float(row.get("Bet_Spread"))
        if (row.get("QC_Status") in {"OK_NON_NEUTRAL", "NEUTRAL_VERIFIED_OVERRIDE"}
                and ats_edge is not None and math.isfinite(ats_edge)
                and team_spread is not None and math.isfinite(team_spread)
                and team_spread > 0):
            edge_gap = max(0.0, 1.75 - ats_edge)
            spread_gap = max(0.0, 4.0 - team_spread)
            gap = max(edge_gap, spread_gap)
            if 0.0 < gap <= 1.0:
                watch["near_miss_ats"].append({
                    **base,
                    "model": "ATS v4",
                    "side": row.get("Model_Bet") or "",
                    "scanner_line": team_spread,
                    "frozen_edge": round(ats_edge, 3),
                    "edge_gap_pts": round(edge_gap, 3),
                    "underdog_gap_pts": round(spread_gap, 3),
                    "one_point_better_example": round(team_spread + 1.0, 1),
                    "qc_status": row["QC_Status"],
                })

        totals_edge = safe_float(row.get("Totals_Edge"))
        total = safe_float(row.get("Market_Total"))
        side = row.get("Totals_Bet")
        if (row.get("Totals_QC_Status") == "OK_TOTAL"
                and totals_edge is not None and math.isfinite(totals_edge)
                and total is not None and math.isfinite(total)
                and side in {"Over", "Under"}):
            sign = -1.0 if side == "Over" else 1.0
            total_watch = {
                **base,
                "model": "Totals v1",
                "side": side,
                "scanner_line": total,
                "frozen_edge": round(totals_edge, 3),
                "half_point_better_example": round(total + 0.5 * sign, 1),
                "one_point_better_example": round(total + sign, 1),
                "qc_status": row["Totals_QC_Status"],
            }
            if 1.0 <= totals_edge < 2.0:
                watch["near_miss_totals"].append({
                    **total_watch,
                    "edge_gap_pts": round(2.0 - totals_edge, 3),
                })
            elif 2.0 <= totals_edge < 2.5:
                # Descriptive, not a new grading rule; stays in the official
                # qualified ledger only if that ledger's frozen checks pass.
                watch["qualified_line_shop_totals"].append({
                    **total_watch,
                    "edge_gap_pts": 0.0,
                })

    for key in ("near_miss_ats", "near_miss_totals", "qualified_line_shop_totals"):
        watch[key].sort(key=lambda r: (r["edge_gap_pts"], r["start_utc"], r["game_id"]))
    watch["counts"] = {key: len(watch[key]) for key in
                       ("near_miss_ats", "near_miss_totals", "qualified_line_shop_totals")}
    return watch


def summarize(state: Dict[str, Any]) -> Dict[str, Any]:
    plays = list(state["plays"].values())
    all_entered = [p for p in plays if p.get("entry_line") is not None]
    entered = [p for p in all_entered if not p.get("qc_excluded")]
    done = [p for p in entered if p.get("result") in {"W", "L", "P"}]
    w = sum(p.get("result") == "W" for p in done)
    l = sum(p.get("result") == "L" for p in done)
    pushes = sum(p.get("result") == "P" for p in done)
    profit = sum(float(p.get("profit_units") or 0) for p in done)
    roi = profit / len(done) if done else None
    win_pct = w / (w + l) if w + l else None
    clvs = [safe_float(p.get("clv_proxy_points")) for p in entered]
    clvs = [x for x in clvs if x is not None]
    avg_clv = sum(clvs)/len(clvs) if clvs else None
    pos_clv = sum(x > 0 for x in clvs)/len(clvs) if clvs else None
    today = now_pt().date().isoformat()
    today_plays = [p for p in plays if p.get("game_date") == today]
    return {
        "tracked_candidates": len(plays),
        "qc_excluded_entries": len(all_entered) - len(entered),
        "entered_plays": len(entered),
        "completed_plays": len(done),
        "wins": w,
        "losses": l,
        "pushes": pushes,
        "win_pct": win_pct,
        "profit_units": round(profit, 4),
        "roi": roi,
        "avg_clv_proxy": avg_clv,
        "positive_clv_proxy_pct": pos_clv,
        "today_candidates": len(today_plays),
        "today_actionable": sum(p.get("entry_line") is not None and not p.get("schedule_hold") for p in today_plays),
        "today_review": sum(p.get("entry_line") is None for p in today_plays),
    }



def _record_slice(entered: List[Dict[str, Any]]) -> Dict[str, Any]:
    done = [p for p in entered if p.get("result") in {"W", "L", "P"}]
    w = sum(p.get("result") == "W" for p in done)
    l = sum(p.get("result") == "L" for p in done)
    pushes = sum(p.get("result") == "P" for p in done)
    profit = sum(float(p.get("profit_units") or 0) for p in done)
    return {
        "entered_plays": len(entered),
        "completed_plays": len(done),
        "wins": w,
        "losses": l,
        "pushes": pushes,
        "win_pct": w / (w + l) if w + l else None,
        "profit_units": round(profit, 4),
        "roi": profit / len(done) if done else None,
    }


def summarize_totals(state: Dict[str, Any]) -> Dict[str, Any]:
    scanner_plays = list(state["totals_plays"].values())
    shopped_plays = [p for p in (state.get("line_shopped_plays") or {}).values() if p.get("model") == "Totals v1"]
    plays = scanner_plays + shopped_plays
    scanner_entered = [p for p in scanner_plays if p.get("entry_total") is not None]
    shopped_entered = [p for p in shopped_plays if p.get("entry_total") is not None]
    entered = scanner_entered + shopped_entered
    done = [p for p in entered if p.get("result") in {"W", "L", "P"}]
    w = sum(p.get("result") == "W" for p in done)
    l = sum(p.get("result") == "L" for p in done)
    pushes = sum(p.get("result") == "P" for p in done)
    profit = sum(float(p.get("profit_units") or 0) for p in done)
    roi = profit / len(done) if done else None
    win_pct = w / (w + l) if w + l else None

    reg_done = [p for p in entered if p.get("regulation_result") in {"W", "L", "P"}]
    rw = sum(p.get("regulation_result") == "W" for p in reg_done)
    rl = sum(p.get("regulation_result") == "L" for p in reg_done)
    rp = sum(p.get("regulation_result") == "P" for p in reg_done)
    reg_profit = sum(float(p.get("regulation_profit_units") or 0) for p in reg_done)
    reg_roi = reg_profit / len(reg_done) if reg_done else None
    reg_win_pct = rw / (rw + rl) if rw + rl else None
    ot_games = sum(bool(p.get("went_overtime")) for p in reg_done)
    ot_assisted = sum(bool(p.get("ot_assisted_win")) for p in reg_done)

    clvs = [safe_float(p.get("clv_proxy_points")) for p in scanner_entered]
    clvs = [x for x in clvs if x is not None]
    avg_clv = sum(clvs) / len(clvs) if clvs else None
    pos_clv = sum(x > 0 for x in clvs) / len(clvs) if clvs else None
    today = now_pt().date().isoformat()
    today_plays = [p for p in plays if p.get("game_date") == today]
    return {
        "tracked_candidates": len(plays),
        "entered_plays": len(entered),
        "completed_plays": len(done),
        "wins": w,
        "losses": l,
        "pushes": pushes,
        "win_pct": win_pct,
        "profit_units": round(profit, 4),
        "roi": roi,
        "regulation_audited_plays": len(reg_done),
        "regulation_wins": rw,
        "regulation_losses": rl,
        "regulation_pushes": rp,
        "regulation_win_pct": reg_win_pct,
        "regulation_profit_units": round(reg_profit, 4),
        "regulation_roi": reg_roi,
        "overtime_games": ot_games,
        "ot_assisted_wins": ot_assisted,
        "avg_clv_proxy": avg_clv,
        "positive_clv_proxy_pct": pos_clv,
        "today_candidates": len(today_plays),
        "today_actionable": sum(p.get("entry_total") is not None and not p.get("schedule_hold") for p in today_plays),
        "scanner_line": _record_slice(scanner_entered),
        "line_shopped": _record_slice(shopped_entered),
    }


def summarize_totals_v2(state: Dict[str, Any]) -> Dict[str, Any]:
    plays = list(state["totals_v2_plays"].values())
    entered = [p for p in plays if p.get("entry_total") is not None]
    done = [p for p in entered if p.get("result") in {"W", "L", "P"}]
    w = sum(p.get("result") == "W" for p in done)
    l = sum(p.get("result") == "L" for p in done)
    pushes = sum(p.get("result") == "P" for p in done)
    profit = sum(float(p.get("profit_units") or 0) for p in done)
    roi = profit / len(done) if done else None
    win_pct = w / (w + l) if w + l else None

    reg_done = [p for p in entered if p.get("regulation_result") in {"W", "L", "P"}]
    rw = sum(p.get("regulation_result") == "W" for p in reg_done)
    rl = sum(p.get("regulation_result") == "L" for p in reg_done)
    rp = sum(p.get("regulation_result") == "P" for p in reg_done)
    reg_profit = sum(float(p.get("regulation_profit_units") or 0) for p in reg_done)
    reg_roi = reg_profit / len(reg_done) if reg_done else None
    reg_win_pct = rw / (rw + rl) if rw + rl else None

    clvs = [safe_float(p.get("clv_proxy_points")) for p in entered]
    clvs = [x for x in clvs if x is not None]
    avg_clv = sum(clvs) / len(clvs) if clvs else None
    today = now_pt().date().isoformat()
    today_plays = [p for p in plays if p.get("game_date") == today]
    return {
        "shadow_only": True,
        "tracked_candidates": len(plays),
        "entered_plays": len(entered),
        "completed_plays": len(done),
        "wins": w,
        "losses": l,
        "pushes": pushes,
        "win_pct": win_pct,
        "profit_units": round(profit, 4),
        "roi": roi,
        "regulation_wins": rw,
        "regulation_losses": rl,
        "regulation_pushes": rp,
        "regulation_win_pct": reg_win_pct,
        "regulation_roi": reg_roi,
        "overtime_games": sum(bool(p.get("went_overtime")) for p in reg_done),
        "ot_assisted_wins": sum(bool(p.get("ot_assisted_win")) for p in reg_done),
        "avg_clv_proxy": avg_clv,
        "today_candidates": len(today_plays),
        "today_trackable": sum(p.get("entry_total") is not None for p in today_plays),
    }


def summarize_totals_v3(state: Dict[str, Any]) -> Dict[str, Any]:
    plays = list(state["totals_v3_plays"].values())
    entered = [p for p in plays if p.get("entry_total") is not None]
    done = [p for p in entered if p.get("result") in {"W", "L", "P"}]
    w = sum(p.get("result") == "W" for p in done)
    l = sum(p.get("result") == "L" for p in done)
    pushes = sum(p.get("result") == "P" for p in done)
    profit = sum(float(p.get("profit_units") or 0) for p in done)
    roi = profit / len(done) if done else None
    win_pct = w / (w + l) if w + l else None

    reg_done = [p for p in entered if p.get("regulation_result") in {"W", "L", "P"}]
    rw = sum(p.get("regulation_result") == "W" for p in reg_done)
    rl = sum(p.get("regulation_result") == "L" for p in reg_done)
    rp = sum(p.get("regulation_result") == "P" for p in reg_done)
    reg_profit = sum(float(p.get("regulation_profit_units") or 0) for p in reg_done)
    reg_roi = reg_profit / len(reg_done) if reg_done else None
    reg_win_pct = rw / (rw + rl) if rw + rl else None

    clvs = [safe_float(p.get("clv_proxy_points")) for p in entered]
    clvs = [x for x in clvs if x is not None]
    avg_clv = sum(clvs) / len(clvs) if clvs else None
    today = now_pt().date().isoformat()
    today_plays = [p for p in plays if p.get("game_date") == today]
    return {
        "shadow_only": True,
        "experimental_over_thesis": True,
        "tracked_candidates": len(plays),
        "entered_plays": len(entered),
        "completed_plays": len(done),
        "wins": w,
        "losses": l,
        "pushes": pushes,
        "win_pct": win_pct,
        "profit_units": round(profit, 4),
        "roi": roi,
        "regulation_wins": rw,
        "regulation_losses": rl,
        "regulation_pushes": rp,
        "regulation_win_pct": reg_win_pct,
        "regulation_roi": reg_roi,
        "overtime_games": sum(bool(p.get("went_overtime")) for p in reg_done),
        "ot_assisted_wins": sum(bool(p.get("ot_assisted_win")) for p in reg_done),
        "avg_clv_proxy": avg_clv,
        "today_candidates": len(today_plays),
        "today_trackable": sum(p.get("entry_total") is not None for p in today_plays),
    }


def summarize_combined(state: Dict[str, Any]) -> Dict[str, Any]:
    ats_entered = [p for p in state["plays"].values() if p.get("entry_line") is not None and not p.get("qc_excluded")]
    totals_entered = [p for p in state["totals_plays"].values() if p.get("entry_total") is not None]
    shopped = list((state.get("line_shopped_plays") or {}).values())
    shopped_ats = [p for p in shopped if p.get("model") == "ATS v4" and p.get("entry_line") is not None]
    shopped_totals = [p for p in shopped if p.get("model") == "Totals v1" and p.get("entry_total") is not None]
    scanner_entered = ats_entered + totals_entered
    shopped_entered = shopped_ats + shopped_totals
    entered = scanner_entered + shopped_entered
    done = [p for p in entered if p.get("result") in {"W", "L", "P"}]

    w = sum(p.get("result") == "W" for p in done)
    l = sum(p.get("result") == "L" for p in done)
    pushes = sum(p.get("result") == "P" for p in done)
    profit = sum(float(p.get("profit_units") or 0) for p in done)
    roi = profit / len(done) if done else None
    win_pct = w / (w + l) if w + l else None

    clvs = [safe_float(p.get("clv_proxy_points")) for p in scanner_entered]
    clvs = [x for x in clvs if x is not None]
    avg_clv = sum(clvs) / len(clvs) if clvs else None
    pos_clv = sum(x > 0 for x in clvs) / len(clvs) if clvs else None

    today = now_pt().date().isoformat()
    ats_today = [p for p in ats_entered + shopped_ats if p.get("game_date") == today and not p.get("schedule_hold")]
    totals_today = [p for p in totals_entered + shopped_totals if p.get("game_date") == today and not p.get("schedule_hold")]

    return {
        "entered_plays": len(entered),
        "completed_plays": len(done),
        "wins": w,
        "losses": l,
        "pushes": pushes,
        "win_pct": win_pct,
        "profit_units": round(profit, 4),
        "roi": roi,
        "avg_clv_proxy": avg_clv,
        "positive_clv_proxy_pct": pos_clv,
        "today_actionable": len(ats_today) + len(totals_today),
        "ats_entered": len(ats_entered) + len(shopped_ats),
        "totals_entered": len(totals_entered) + len(shopped_totals),
        "scanner_line": _record_slice(scanner_entered),
        "line_shopped": _record_slice(shopped_entered),
    }

def main() -> int:
    target = now_pt().date().isoformat()
    if len(sys.argv) > 1 and sys.argv[1]:
        target = sys.argv[1]

    import copy
    from cbb_ledger_integrity import preserve, write_ledger
    state = load_state()
    from cbb_manual_plays import apply_manual_plays
    apply_manual_plays(state)
    prior_state = copy.deepcopy(state)
    from cbb_ledger_integrity import quarantine_conflict
    # Evaluate the full current scored slate before touching any candidate ledger.
    for row in read_csv(OUTPUT / f"all_scored_{target}.csv"):
        gid=str(row.get("Game_ID") or "").strip()
        if gid:quarantine_conflict(state,gid,row,now_pt().isoformat(timespec="seconds"))
    pruned_post_tip = prune_post_tip_state(state)
    if pruned_post_tip:
        print(f"Forward-test QC: removed {pruned_post_tip} legacy post-tip candidate entries.")
    invalid_ids = load_invalid_play_ids()
    for gid in invalid_ids:
        state["plays"].pop(gid, None)
    created = create_or_update_candidates(state, target, invalid_ids)
    totals_created = create_or_update_totals_candidates(state, target)
    totals_v2_created = create_or_update_totals_v2_candidates(state, target)
    totals_v3_created = create_or_update_totals_v3_candidates(state, target)
    merge_current_snapshots(state, target)
    qc_exceptions = mark_venue_qc_exceptions(state)
    if qc_exceptions:
        print(f"Venue QC exceptions excluded from clean ATS record: {qc_exceptions}")
    merge_current_totals_snapshots(state, target)
    merge_current_totals_v2_snapshots(state, target)
    merge_current_totals_v3_snapshots(state, target)

    for p in state["plays"].values():
        update_closing_proxy(p)
    for p in state["totals_plays"].values():
        update_totals_closing_proxy(p)
    for p in state["totals_v2_plays"].values():
        update_totals_closing_proxy(p)
    for p in state["totals_v3_plays"].values():
        update_totals_closing_proxy(p)

    settled = 0
    totals_settled = 0
    totals_v2_settled = 0
    totals_v3_settled = 0
    regulation_audited = 0
    key = os.environ.get("CBBD_API_KEY", "").strip()
    if key:
        settled, totals_settled, totals_v2_settled, totals_v3_settled = settle_unresolved(state, key)
        regulation_audited = state.get("last_scan_regulation_audits", 0)
    else:
        print("WARNING: CBBD_API_KEY not set; result settlement skipped.")

    for p in state["plays"].values():
        update_closing_proxy(p)
    for p in state["totals_plays"].values():
        update_totals_closing_proxy(p)
    for p in state["totals_v2_plays"].values():
        update_totals_closing_proxy(p)
    for p in state["totals_v3_plays"].values():
        update_totals_closing_proxy(p)

    stamp = now_pt().isoformat(timespec="seconds")
    state["last_updated_pt"] = stamp
    state["status"] = "OK"
    state["summary"] = summarize(state)
    state["totals_summary"] = summarize_totals(state)
    state["totals_v2_summary"] = summarize_totals_v2(state)
    state["totals_v3_summary"] = summarize_totals_v3(state)
    state["combined_summary"] = summarize_combined(state)
    from cbb_clv_audit import summarize as summarize_clv, coverage as market_coverage
    state["clv_audit"] = summarize_clv(state)
    try:
        state["market_coverage"] = market_coverage(OUTPUT / f"market_{target}.csv", target)
    except (OSError, ValueError, KeyError, TypeError):
        state["market_coverage"] = {"status":"INVALID_MARKET_CAPTURE","date":target}
    state["line_shopping_watchlist"] = build_line_shopping_watchlist(target)
    watch=state["line_shopping_watchlist"]
    watch.setdefault("counts", {})
    for k in ("near_miss_ats","near_miss_totals","qualified_line_shop_totals"):
        watch[k]=[p for p in watch.get(k) or [] if p["game_id"] not in state.get("schedule_quarantine",{})]
        watch["counts"][k]=len(watch[k])
    state["schedule_quarantine_status"]={"held_games":len(state.get("schedule_quarantine",{})),"status":"REVIEW" if state.get("schedule_quarantine") else "CLEAR"}
    from cbb_qualification_funnel import read_report
    state["qualification_funnel"] = read_report(OUTPUT, target)
    try:
        hist = json.loads((OUTPUT / f"history_integrity_{target}.json").read_text())
        if (hist["date"],hist["run"],hist["attempt"])!=(target,os.getenv("GITHUB_RUN_ID"),os.getenv("GITHUB_RUN_ATTEMPT")):raise ValueError("stale history audit")
        state["history_integrity"] = hist
    except (OSError,ValueError,KeyError,TypeError):
        state["history_integrity"] = {"status":"UNAVAILABLE"}
    from cbb_availability_shadow import read_public as read_availability
    availability = read_availability(OUTPUT, target)
    if availability["status"] == "UNAVAILABLE" and state.get("availability_shadow",{}).get("version"):
        availability = {**state["availability_shadow"], "status":"STALE_OR_UNAVAILABLE"}
    state["availability_shadow"] = availability
    from cbb_health_telemetry import usage_snapshot, model_integrity
    state["prediction_api_usage"] = usage_snapshot("prediction")
    state["model_integrity"] = model_integrity()
    state["runs"].append({
        "timestamp_pt": stamp,
        "date": target,
        "scan_slot_pt": os.environ.get("CBB_SCAN_SLOT") or None,
        "workflow_run_id": os.environ.get("GITHUB_RUN_ID"),
        "workflow_run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
        "workflow_trigger": os.environ.get("GITHUB_EVENT_NAME"),
        "qualification_funnel": state["qualification_funnel"],
        "api_usage": state["prediction_api_usage"],
        "new_candidates": created,
        "near_miss_ats": len(state["line_shopping_watchlist"]["near_miss_ats"]),
        "near_miss_totals": len(state["line_shopping_watchlist"]["near_miss_totals"]),
        "newly_settled": settled,
        "new_totals_candidates": totals_created,
        "newly_settled_totals": totals_settled,
        "new_totals_v2_shadow_candidates": totals_v2_created,
        "newly_settled_totals_v2_shadow": totals_v2_settled,
        "new_totals_v3_shadow_candidates": totals_v3_created,
        "newly_settled_totals_v3_shadow": totals_v3_settled,
        "new_regulation_audits": regulation_audited,
    })
    state["runs"] = state["runs"][-250:]

    from cbb_phase2_monitor import market_report, paper_report
    from cbb_prospective_validation import merge as merge_validation
    try:
        state["market_quality"] = market_report(OUTPUT,target,datetime.now(timezone.utc))
    except (OSError,ValueError,KeyError,TypeError):
        state["market_quality"] = {"status":"UNAVAILABLE","date":target}
    try:
        cohort=json.loads((OUTPUT / f"prospective_{target}.json").read_text())
        if (cohort["day"],cohort["run"],cohort["attempt"])!=(target,os.getenv("GITHUB_RUN_ID"),os.getenv("GITHUB_RUN_ATTEMPT")):raise ValueError("stale cohort")
        merge_validation(state,{target:cohort["summary"]})
        state["prospective_validation"]["last_scan"]= {"day":target,"run":cohort["run"],"counts":cohort["counts"]}
    except (OSError,ValueError,KeyError,TypeError):
        state.setdefault("prospective_validation",{})["status"]="STALE_OR_UNAVAILABLE"
    from cbb_challenger_promotion import review as review_challengers
    state["challenger_promotion"]=review_challengers(state.get("prospective_validation_days",{}),now_pt().date().isoformat())
    state["paper_risk_drift"]=paper_report(state)
    preserve(prior_state, state)
    write_ledger(state, ROOT)
    print(f"Dashboard sync: ATS {created} new / {settled} settled; Totals v1 {totals_created} new / {totals_settled} settled; Totals v2 shadow {totals_v2_created} new / {totals_v2_settled} settled; Totals v3 shadow {totals_v3_created} new / {totals_v3_settled} settled; regulation audits {regulation_audited}.")
    print(f"ATS tracked: {state['summary']['tracked_candidates']} | Totals v1 tracked: {state['totals_summary']['tracked_candidates']} | Totals v2 shadow tracked: {state['totals_v2_summary']['tracked_candidates']} | Totals v3 shadow tracked: {state['totals_v3_summary']['tracked_candidates']} | Combined entered: {state['combined_summary']['entered_plays']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
