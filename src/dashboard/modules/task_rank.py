"""Original Tactical Task Rank & Daily Streak Engine for Velpane.

Pure Python stdlib, atomic JSON persistence under `paths.data_dir / task_rank.json`.
Rewards daily task completions, backlog clears, long-term project finishes, and
1-Day Roast Challenge wins with RP (Rank Points) multiplied by your daily streak.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from ..config import AppPaths, read_json_safe, write_json_atomic

RP_PER_DIVISION = 100
DIVISIONS_PER_TIER = 3
MAX_HISTORY_DAYS = 365

# Original tactical-competitive rank ladder (lowest -> apex)
RANK_TIERS: tuple[tuple[str, str, str], ...] = (
    ("Drifter", "#94A3B8", "#475569"),    # Ash slate
    ("Initiate", "#60A5FA", "#2563EB"),   # Steel blue
    ("Vanguard", "#2DD4BF", "#0D9488"),   # Cyber teal
    ("Striker", "#F59E0B", "#D97706"),    # Electric amber
    ("Sentinel", "#10B981", "#059669"),   # Neon emerald
    ("Phantom", "#818CF8", "#4F46E5"),    # Deep cobalt-violet
    ("Warlord", "#F43F5E", "#BE123C"),    # Crimson blaze
    ("Sovereign", "#D946EF", "#A21CAF"),  # Royal magenta-gold
)
APEX_TIER: tuple[str, str, str] = ("Apex", "#FDE68A", "#F59E0B")  # Prismatic white-gold
APEX_THRESHOLD_RP = len(RANK_TIERS) * DIVISIONS_PER_TIER * RP_PER_DIVISION  # 2400 RP

_ROMAN = ("I", "II", "III")

BASE_RP_BY_BUCKET: dict[str, int] = {
    "today": 20,
    "tomorrow": 20,
    "backlog": 30,
    "projects": 60,
}


@dataclass(frozen=True)
class RankInfo:
    tier: str
    division: str
    label: str
    color_hex: str
    accent_hex: str
    rp: int
    division_rp: int
    division_cap: int
    progress: float
    is_apex: bool
    tier_index: int


def task_rank_file(paths: AppPaths) -> Path:
    return paths.data_dir / "task_rank.json"


def compute_rank_info(rp: int) -> RankInfo:
    """Map total RP (>= 0) to the tactical rank tier, division, colors, and progress."""
    safe_rp = max(0, int(rp))
    if safe_rp >= APEX_THRESHOLD_RP:
        apex_extra = safe_rp - APEX_THRESHOLD_RP
        return RankInfo(
            tier=APEX_TIER[0],
            division="",
            label=APEX_TIER[0],
            color_hex=APEX_TIER[1],
            accent_hex=APEX_TIER[2],
            rp=safe_rp,
            division_rp=apex_extra,
            division_cap=RP_PER_DIVISION,
            progress=1.0,
            is_apex=True,
            tier_index=len(RANK_TIERS),
        )

    total_div = safe_rp // RP_PER_DIVISION
    tier_idx = min(len(RANK_TIERS) - 1, total_div // DIVISIONS_PER_TIER)
    div_idx = total_div % DIVISIONS_PER_TIER
    div_rp = safe_rp % RP_PER_DIVISION
    name, primary, secondary = RANK_TIERS[tier_idx]
    roman = _ROMAN[div_idx]
    return RankInfo(
        tier=name,
        division=roman,
        label=f"{name} {roman}",
        color_hex=primary,
        accent_hex=secondary,
        rp=safe_rp,
        division_rp=div_rp,
        division_cap=RP_PER_DIVISION,
        progress=round(div_rp / float(RP_PER_DIVISION), 3),
        is_apex=False,
        tier_index=tier_idx,
    )


def compute_task_streak(
    daily_completions: dict[str, int],
    *,
    today: date | None = None,
) -> tuple[int, int]:
    """Return (current_streak_days, best_streak_days).

    Preserves an active streak ending yesterday until today's first task is checked.
    """
    ref = today or date.today()
    active_days: set[date] = set()
    for k, v in daily_completions.items():
        try:
            d = date.fromisoformat(str(k))
            cnt = int(v)
        except (ValueError, TypeError):
            continue
        if cnt > 0 and d <= ref:
            active_days.add(d)

    if not active_days:
        return 0, 0

    anchor = ref if ref in active_days else (ref - timedelta(days=1))
    current = 0
    cursor = anchor
    while cursor in active_days:
        current += 1
        cursor -= timedelta(days=1)

    ordered = sorted(active_days)
    best = 1
    run = 1
    for prev, nxt in zip(ordered, ordered[1:]):
        if (nxt - prev).days == 1:
            run += 1
            if run > best:
                best = run
        else:
            run = 1
    return current, best


def streak_multiplier(streak_days: int) -> float:
    """Return RP multiplier from 1.0x up to 2.0x based on consecutive active days."""
    s = max(0, int(streak_days))
    if s <= 1:
        return 1.0
    return round(min(2.0, 1.0 + (s - 1) * 0.15), 2)


def load_rank_state(paths: AppPaths) -> dict[str, Any]:
    raw = read_json_safe(task_rank_file(paths), {})
    daily_raw = raw.get("daily_completions", {})
    daily: dict[str, int] = {}
    if isinstance(daily_raw, dict):
        for k, v in daily_raw.items():
            try:
                date.fromisoformat(str(k))
                iv = int(v)
                if iv > 0:
                    daily[str(k)] = iv
            except (ValueError, TypeError):
                continue

    awarded_raw = raw.get("awarded_today_ids", [])
    awarded = [int(x) for x in awarded_raw if isinstance(x, int) and not isinstance(x, bool)] if isinstance(awarded_raw, list) else []

    return {
        "rp": max(0, int(raw.get("rp", 0) or 0)),
        "total_completed": max(0, int(raw.get("total_completed", 0) or 0)),
        "daily_completions": daily,
        "awarded_day": str(raw.get("awarded_day", "")),
        "awarded_today_ids": awarded,
        "challenge_wins": max(0, int(raw.get("challenge_wins", 0) or 0)),
        "challenge_losses": max(0, int(raw.get("challenge_losses", 0) or 0)),
    }


def _save_rank_state(paths: AppPaths, state: dict[str, Any], ref_date: date) -> None:
    cutoff = ref_date - timedelta(days=MAX_HISTORY_DAYS)
    pruned = {
        k: v
        for k, v in sorted(state.get("daily_completions", {}).items())
        if date.fromisoformat(k) >= cutoff and int(v) > 0
    }
    state["daily_completions"] = pruned
    write_json_atomic(task_rank_file(paths), state, fsync=False)


def record_task_completion(
    paths: AppPaths,
    task_id: int,
    bucket: str = "today",
    completed: bool = True,
    *,
    day_str: str | None = None,
) -> tuple[int, dict[str, Any]]:
    """Award RP when a task is completed (deduplicated per day so toggling cannot farm RP).

    Returns (rp_delta, updated_snapshot).
    """
    ref = date.fromisoformat(day_str) if day_str else date.today()
    iso = ref.isoformat()
    state = load_rank_state(paths)

    if state["awarded_day"] != iso:
        state["awarded_day"] = iso
        state["awarded_today_ids"] = []

    if not completed:
        return 0, build_rank_snapshot(paths, today=ref)

    if task_id in state["awarded_today_ids"]:
        return 0, build_rank_snapshot(paths, today=ref)

    state["awarded_today_ids"].append(int(task_id))
    state["daily_completions"][iso] = state["daily_completions"].get(iso, 0) + 1
    state["total_completed"] = state.get("total_completed", 0) + 1

    cur_streak, _best = compute_task_streak(state["daily_completions"], today=ref)
    mult = streak_multiplier(cur_streak)
    base_rp = BASE_RP_BY_BUCKET.get(bucket, 20)
    delta = int(round(base_rp * mult))
    state["rp"] = max(0, state["rp"] + delta)

    _save_rank_state(paths, state, ref)
    return delta, build_rank_snapshot(paths, today=ref)


def apply_challenge_rp(
    paths: AppPaths,
    delta: int,
    *,
    won: bool,
    day_str: str | None = None,
) -> dict[str, Any]:
    """Apply RP bonus (win) or penalty (loss) from the AI Roast & Challenge Agent."""
    ref = date.fromisoformat(day_str) if day_str else date.today()
    state = load_rank_state(paths)
    state["rp"] = max(0, state["rp"] + int(delta))
    if won:
        state["challenge_wins"] = state.get("challenge_wins", 0) + 1
    else:
        state["challenge_losses"] = state.get("challenge_losses", 0) + 1
    _save_rank_state(paths, state, ref)
    return build_rank_snapshot(paths, today=ref)


def build_rank_snapshot(paths: AppPaths, *, today: date | None = None) -> dict[str, Any]:
    ref = today or date.today()
    iso = ref.isoformat()
    state = load_rank_state(paths)
    info = compute_rank_info(state["rp"])
    cur_streak, best_streak = compute_task_streak(state["daily_completions"], today=ref)
    return {
        "tier": info.tier,
        "division": info.division,
        "label": info.label,
        "color_hex": info.color_hex,
        "accent_hex": info.accent_hex,
        "rp": info.rp,
        "division_rp": info.division_rp,
        "division_cap": info.division_cap,
        "progress": info.progress,
        "is_apex": info.is_apex,
        "tier_index": info.tier_index,
        "current_streak": cur_streak,
        "best_streak": best_streak,
        "multiplier": streak_multiplier(cur_streak),
        "today_completed": int(state["daily_completions"].get(iso, 0)),
        "total_completed": int(state["total_completed"]),
        "challenge_wins": int(state["challenge_wins"]),
        "challenge_losses": int(state["challenge_losses"]),
    }
