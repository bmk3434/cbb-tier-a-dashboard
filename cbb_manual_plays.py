"""Hand-maintained line-shopped paper plays.

Official scanner entries stay in plays / totals_plays. This module reads
data/manual_plays.json, validates each pre-tip entry, and mirrors accepted
plays into state['line_shopped_plays'] so settlement can grade them. The
input file itself is never rewritten by scans or settlement.
"""
from __future__ import annotations

import json
import math
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

ROOT = Path(__file__).resolve().parent
INPUT_PATH = ROOT / "data" / "manual_plays.json"
COLLECTION = "line_shopped_plays"
MODELS = {"ATS v4", "Totals v1"}
ATS_EDGE_MIN = 1.75
ATS_DOG_MIN = 4.0
TOTALS_EDGE_MIN = 2.00
EDGE_TOLERANCE = 0.011
FROZEN_FIELDS = (
    "id", "model", "game_id", "game_date", "start_utc", "away_team", "home_team",
    "side", "line", "price", "book", "scanner_line", "scanner_edge", "shopped_edge",
    "recorded_at", "units", "stake_basis",
)


def _stamp(value: Any) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("timestamp required")
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("naive timestamp")
    return stamp


def _finite(value: Any) -> float:
    if type(value) not in (int, float) or isinstance(value, bool) or not math.isfinite(value):
        raise ValueError("finite number required")
    return float(value)


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(field + " required")
    return value.strip()


def load_input(path: Path = INPUT_PATH) -> Dict[str, Any]:
    path = Path(path)
    if not path.exists():
        return {"version": 1, "plays": []}
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("version") != 1 or not isinstance(payload.get("plays"), list):
        raise ValueError("invalid manual plays file")
    return payload


def line_improvement(model: str, side: str, scanner_line: float, shopped_line: float) -> float:
    if model == "Totals v1":
        if side == "Over":
            return scanner_line - shopped_line
        if side == "Under":
            return shopped_line - scanner_line
        raise ValueError("invalid totals side")
    if model == "ATS v4":
        return shopped_line - scanner_line
    raise ValueError("unknown model")


def validate_entry(entry: Dict[str, Any], official_state: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    if not isinstance(entry, dict):
        raise ValueError("manual play must be an object")
    play_id = _text(entry.get("id"), "id")
    model = _text(entry.get("model"), "model")
    if model not in MODELS:
        raise ValueError("unsupported model")
    game_id = _text(str(entry.get("game_id") or ""), "game_id")
    game_date = _text(entry.get("game_date"), "game_date")
    datetime.fromisoformat(game_date)
    start = _stamp(entry.get("start_utc"))
    recorded = _stamp(entry.get("recorded_at"))
    if recorded >= start:
        raise ValueError("manual play must be recorded before tip")
    away = _text(entry.get("away_team"), "away_team")
    home = _text(entry.get("home_team"), "home_team")
    side = _text(entry.get("side"), "side")
    line = _finite(entry.get("line"))
    price = _finite(entry.get("price"))
    book = _text(entry.get("book"), "book")
    scanner_line = _finite(entry.get("scanner_line"))
    scanner_edge = _finite(entry.get("scanner_edge"))
    shopped_edge = _finite(entry.get("shopped_edge"))
    units = _finite(entry.get("units", 1))
    if units != 1:
        raise ValueError("line-shopped plays use flat 1 unit to win")
    stake_basis = entry.get("stake_basis") or "flat_1u_to_win"
    if stake_basis != "flat_1u_to_win":
        raise ValueError("unsupported stake basis")
    improvement = line_improvement(model, side, scanner_line, line)
    if improvement <= 0:
        raise ValueError("shopped line must be better than the scanner line")
    expected_edge = scanner_edge + improvement
    if abs(shopped_edge - expected_edge) > EDGE_TOLERANCE:
        raise ValueError("shopped edge must move one-for-one with the line")
    if model == "Totals v1":
        if side not in ("Over", "Under"):
            raise ValueError("invalid totals side")
        if line <= 0 or scanner_line <= 0:
            raise ValueError("invalid totals line")
        if abs(shopped_edge) + 1e-9 < TOTALS_EDGE_MIN:
            raise ValueError("shopped totals edge below frozen threshold")
        if abs(scanner_edge) + 1e-9 >= TOTALS_EDGE_MIN:
            raise ValueError("scanner line already qualified; record an official play instead")
    else:
        if side not in ("Home", "Away"):
            raise ValueError("invalid ATS side")
        if shopped_edge + 1e-9 < ATS_EDGE_MIN:
            raise ValueError("shopped ATS edge below frozen threshold")
        if line + 1e-9 < ATS_DOG_MIN:
            raise ValueError("shopped ATS line is not a dog of +4.0 or more")
        scanner_qualified = scanner_edge + 1e-9 >= ATS_EDGE_MIN and scanner_line + 1e-9 >= ATS_DOG_MIN
        if scanner_qualified:
            raise ValueError("scanner line already qualified; record an official play instead")
    if official_state:
        official_key = "plays" if model == "ATS v4" else "totals_plays"
        official = (official_state.get(official_key) or {}).get(game_id) or {}
        line_field = "entry_line" if model == "ATS v4" else "entry_total"
        if official.get(line_field) is not None:
            raise ValueError("game already has an official scanner-line entry")
    return {
        "id": play_id,
        "model": model,
        "game_id": game_id,
        "game_date": game_date,
        "start_utc": entry.get("start_utc"),
        "away_team": away,
        "home_team": home,
        "side": side,
        "line": line,
        "price": price,
        "book": book,
        "scanner_line": scanner_line,
        "scanner_edge": scanner_edge,
        "shopped_edge": shopped_edge,
        "recorded_at": entry.get("recorded_at"),
        "units": 1,
        "stake_basis": "flat_1u_to_win",
    }


def validate_plays(plays: Iterable[Dict[str, Any]], official_state: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    seen_ids = set()
    seen_games = set()
    accepted = []
    for entry in plays:
        clean = validate_entry(entry, official_state)
        if clean["id"] in seen_ids:
            raise ValueError("duplicate manual play id")
        game_key = (clean["model"], clean["game_id"])
        if game_key in seen_games:
            raise ValueError("duplicate manual play for the same game and model")
        seen_ids.add(clean["id"])
        seen_games.add(game_key)
        accepted.append(clean)
    return accepted


def _ledger_play(entry: Dict[str, Any], existing: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    play = dict(existing or {})
    ats = entry["model"] == "ATS v4"
    play.update({
        "id": entry["id"],
        "game_id": entry["game_id"],
        "game_date": entry["game_date"],
        "start_utc": entry["start_utc"],
        "away_team": entry["away_team"],
        "home_team": entry["home_team"],
        "model": entry["model"],
        "line_shopped": True,
        "source": "manual_line_shop",
        "bet_side": entry["side"],
        "price": entry["price"],
        "book": entry["book"],
        "entry_provider": entry["book"],
        "scanner_line": entry["scanner_line"],
        "scanner_edge": entry["scanner_edge"],
        "entry_edge": entry["shopped_edge"],
        "first_edge": entry["shopped_edge"],
        "first_actionable_pt": entry["recorded_at"],
        "recorded_at": entry["recorded_at"],
        "units": 1,
        "stake_basis": "flat_1u_to_win",
        "qc_status": "OK_LINE_SHOP",
        "snapshots": play.get("snapshots") if isinstance(play.get("snapshots"), list) else [],
    })
    if ats:
        play["entry_line"] = entry["line"]
        play["bet_team"] = entry["home_team"] if entry["side"] == "Home" else entry["away_team"]
        play.pop("entry_total", None)
    else:
        play["entry_total"] = entry["line"]
        play.pop("entry_line", None)
        play.pop("bet_team", None)
    play.setdefault("result", None)
    play.setdefault("profit_units", None)
    return play


def apply_manual_plays(state: Dict[str, Any], path: Path = INPUT_PATH) -> Dict[str, Any]:
    """Mirror validated manual plays into state without writing the input file."""
    payload = load_input(path)
    accepted = validate_plays(payload.get("plays") or [], state)
    existing = state.get(COLLECTION) if isinstance(state.get(COLLECTION), dict) else {}
    accepted_ids = {entry["id"] for entry in accepted}
    for play_id, play in existing.items():
        if play_id not in accepted_ids and (
            play.get("entry_total") is not None or play.get("entry_line") is not None
        ):
            raise ValueError("frozen line-shopped entry missing from manual_plays.json: " + play_id)
    mirrored = {}
    for entry in accepted:
        previous = existing.get(entry["id"])
        if previous:
            for field, value in (
                ("game_id", entry["game_id"]),
                ("model", entry["model"]),
                ("bet_side", entry["side"]),
                ("start_utc", entry["start_utc"]),
                ("home_team", entry["home_team"]),
                ("away_team", entry["away_team"]),
                ("game_date", entry["game_date"]),
                ("scanner_line", entry["scanner_line"]),
                ("scanner_edge", entry["scanner_edge"]),
                ("entry_edge", entry["shopped_edge"]),
                ("book", entry["book"]),
                ("price", entry["price"]),
                ("recorded_at", entry["recorded_at"]),
            ):
                if previous.get(field) != value:
                    raise ValueError("frozen line-shopped entry changed: " + field)
            line_field = "entry_line" if entry["model"] == "ATS v4" else "entry_total"
            if previous.get(line_field) != entry["line"]:
                raise ValueError("frozen line-shopped entry changed: line")
        mirrored[entry["id"]] = _ledger_play(entry, previous)
    state[COLLECTION] = mirrored
    return state


def shopped_plays(state: Dict[str, Any], model: Optional[str] = None) -> List[Dict[str, Any]]:
    plays = list((state.get(COLLECTION) or {}).values())
    if model:
        plays = [p for p in plays if p.get("model") == model]
    return plays
