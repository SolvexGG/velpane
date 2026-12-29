"""Original Tactical Task Rank, Bi-Monthly Seasons & Soft Rubber-Banding Engine for Velpane.

Pure Python stdlib, atomic JSON persistence under `paths.data_dir / task_rank.json`.
Features:
- Bi-monthly Ranked Seasons (Jan-Feb, Mar-Apr, May-Jun, Jul-Aug, Sep-Oct, Nov-Dec)
  with automatic rollover and Peak Rank season history.
- Base 7,200 RP Apex target (300 RP/division x 24 divisions) with soft, capped
  rubber-banding (0.35x damping, 1.00x-1.50x cap -> max 10,800 RP) and Sovereign
  Lock-In (freezes Apex target at 80% progress so the finish line never drifts).
- Earned Streak Shields (1 per 5 consecutive active days, max 3 banked) to bridge
  rest days without auto-generating fake filler tasks.
- Daily anti-spam diminishing returns (tasks 1-6: 100%, 7-10: 60%, 11+: 25%),
  while massive 150+ RP feats bypass dimming and pay full flat RP without
  inflating your rolling daily pace.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from ..config import AppPaths, read_json_safe, write_json_atomic

BASE_RP_PER_DIVISION = 300
RP_PER_DIVISION = BASE_RP_PER_DIVISION
DIVISIONS_PER_TIER = 3
MAX_HISTORY_DAYS = 365
MAX_SEASON_HISTORY = 24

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
TOTAL_DIVISIONS = len(RANK_TIERS) * DIVISIONS_PER_TIER  # 24 divisions
BASE_APEX_THRESHOLD_RP = TOTAL_DIVISIONS * BASE_RP_PER_DIVISION  # 7200 RP
APEX_THRESHOLD_RP = BASE_APEX_THRESHOLD_RP

# Soft, capped rubber-banding constants
PACE_BASELINE_RP_PER_DAY = 120.0
RUBBER_BAND_DAMPING = 0.35
RUBBER_BAND_MIN_SCALE = 1.0
RUBBER_BAND_MAX_SCALE = 1.50
PACE_ROLLING_ACTIVE_DAYS = 14
SOVEREIGN_LOCK_RATIO = 0.80

# Anti-spam dimmer & massive feat threshold
MASSIVE_FEAT_RP_THRESHOLD = 150
STREAK_SHIELD_EARN_EVERY = 5
STREAK_SHIELD_MAX = 3

_ROMAN = ("I", "II", "III")
_MONTH_ABBR = (
    "", "Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
)

BASE_RP_BY_BUCKET: dict[str, int] = {
    "today": 25,
    "tomorrow": 25,
    "backlog": 35,
    "projects": 250,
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
    apex_threshold: int = BASE_APEX_THRESHOLD_RP


def task_rank_file(paths: AppPaths) -> Path:
    return paths.data_dir / "task_rank.json"


def get_season_info(ref: date | None = None) -> dict[str, Any]:
    """Return bi-monthly season metadata (6 seasons/year: Jan-Feb .. Nov-Dec)."""
    d = ref or date.today()
    season_num = ((d.month - 1) // 2) + 1
    start_month = (season_num - 1) * 2 + 1
    end_month = start_month + 1
    start_date = date(d.year, start_month, 1)
    end_day = calendar.monthrange(d.year, end_month)[1]
    end_date = date(d.year, end_month, end_day)
    days_remaining = max(1, (end_date - d).days + 1)
    season_id = f"{d.year}-S{season_num}"
    label = f"S{season_num} · {_MONTH_ABBR[start_month]}–{_MONTH_ABBR[end_month]}"
    return {
        "season_id": season_id,
        "season_num": season_num,
        "label": label,
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "days_remaining": days_remaining,
    }


def daily_diminishing_multiplier(regular_count_today: int) -> float:
    """Return daily anti-spam multiplier for the Nth regular (<150 RP) task today."""
    n = max(1, int(regular_count_today))
    if n <= 6:
        return 1.0
    if n <= 10:
        return 0.60
    return 0.25


def compute_dynamic_apex_target(
    daily_pace_rp: dict[str, int],
    *,
    current_rp: int = 0,
    locked_apex_rp: int = 0,
) -> tuple[int, float, bool]:
    """Compute (apex_target_rp, scale_factor, is_locked) with soft capped rubber-banding.

    - Baseline pace is 120 RP/active day -> 1.00x (7,200 RP, 300 RP/div).
    - Above baseline, scales sub-linearly with 0.35x damping up to a hard 1.50x cap (10,800 RP).
    - Once `current_rp >= 80%` of the current target (Sovereign Lock-In), the finish line freezes.
    """
    if locked_apex_rp >= BASE_APEX_THRESHOLD_RP:
        safe_locked = int(locked_apex_rp)
        scale = round(safe_locked / float(BASE_APEX_THRESHOLD_RP), 2)
        return safe_locked, scale, True

    active_values: list[int] = []
    for k in sorted(daily_pace_rp.keys()):
        try:
            date.fromisoformat(str(k))
            val = int(daily_pace_rp[k])
        except (ValueError, TypeError):
            continue
        if val > 0:
            active_values.append(val)

    recent = active_values[-PACE_ROLLING_ACTIVE_DAYS:]
    if recent:
        avg_daily = sum(recent) / float(len(recent))
    else:
        avg_daily = PACE_BASELINE_RP_PER_DAY

    raw_scale = 1.0 + RUBBER_BAND_DAMPING * (
        (avg_daily - PACE_BASELINE_RP_PER_DAY) / PACE_BASELINE_RP_PER_DAY
    )
    clamped_scale = max(RUBBER_BAND_MIN_SCALE, min(RUBBER_BAND_MAX_SCALE, raw_scale))
    div_cap = max(BASE_RP_PER_DIVISION, int(round(BASE_RP_PER_DIVISION * clamped_scale)))
    apex_target = div_cap * TOTAL_DIVISIONS
    scale = round(apex_target / float(BASE_APEX_THRESHOLD_RP), 2)
    is_locked = int(current_rp) >= int(round(apex_target * SOVEREIGN_LOCK_RATIO))
    return apex_target, scale, is_locked


def compute_rank_info(rp: int, *, apex_threshold: int = BASE_APEX_THRESHOLD_RP) -> RankInfo:
    """Map season RP (>= 0) to the tactical rank tier, division, colors, and progress."""
    safe_rp = max(0, int(rp))
    safe_apex = max(TOTAL_DIVISIONS, int(apex_threshold))
    div_cap = max(1, safe_apex // TOTAL_DIVISIONS)
    effective_apex = div_cap * TOTAL_DIVISIONS

    if safe_rp >= effective_apex:
        apex_extra = safe_rp - effective_apex
        return RankInfo(
            tier=APEX_TIER[0],
            division="",
            label=APEX_TIER[0],
            color_hex=APEX_TIER[1],
            accent_hex=APEX_TIER[2],
            rp=safe_rp,
            division_rp=apex_extra,
            division_cap=div_cap,
            progress=1.0,
            is_apex=True,
            tier_index=len(RANK_TIERS),
            apex_threshold=effective_apex,
        )

    total_div = safe_rp // div_cap
    tier_idx = min(len(RANK_TIERS) - 1, total_div // DIVISIONS_PER_TIER)
    div_idx = total_div % DIVISIONS_PER_TIER
    div_rp = safe_rp % div_cap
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
        division_cap=div_cap,
        progress=round(div_rp / float(div_cap), 3),
        is_apex=False,
        tier_index=tier_idx,
        apex_threshold=effective_apex,
    )


def compute_task_streak(
    daily_completions: dict[str, int],
    *,
    shielded_days: list[str] | set[str] | None = None,
    today: date | None = None,
) -> tuple[int, int]:
    """Return (current_streak_days, best_streak_days).

    Preserves an active streak ending yesterday until today's first task is checked.
    Shielded rest days bridge gaps without adding fake active days to the count.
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

    shielded: set[date] = set()
    for s in shielded_days or ():
        try:
            sd = date.fromisoformat(str(s))
        except (ValueError, TypeError):
            continue
        if sd <= ref and sd not in active_days:
            shielded.add(sd)

    if not active_days:
        return 0, 0

    anchor = ref if ref in active_days else (ref - timedelta(days=1))
    current = 0
    cursor = anchor
    while cursor in active_days or cursor in shielded:
        if cursor in active_days:
            current += 1
        cursor -= timedelta(days=1)

    # Best streak across all recorded active + shielded days
    all_days = sorted(active_days | shielded)
    best = 0
    run = 0
    prev_day: date | None = None
    for d in all_days:
        if prev_day is not None and (d - prev_day).days > 1:
            run = 0
        if d in active_days:
            run += 1
            if run > best:
                best = run
        prev_day = d
    return current, max(best, current)


def streak_multiplier(streak_days: int) -> float:
    """Return RP multiplier from 1.0x up to 2.0x based on consecutive active days."""
    s = max(0, int(streak_days))
    if s <= 1:
        return 1.0
    return round(min(2.0, 1.0 + (s - 1) * 0.15), 2)


def _reconcile_streak_shields(state: dict[str, Any], ref: date) -> bool:
    """Auto-apply banked Streak Shields to bridge missed past days (< ref) when possible.

    Never wastes shields if the missed gap exceeds the number of banked shields.
    Returns True if state was mutated.
    """
    shields = int(state.get("streak_shields", 0) or 0)
    if shields <= 0:
        return False

    active_dates: set[date] = set()
    for k, v in state.get("daily_completions", {}).items():
        try:
            d = date.fromisoformat(str(k))
            if int(v) > 0 and d < ref:
                active_dates.add(d)
        except (ValueError, TypeError):
            continue
    if not active_dates:
        return False

    shielded_set: set[date] = set()
    for s in state.get("shielded_days", []):
        try:
            sd = date.fromisoformat(str(s))
            if sd < ref:
                shielded_set.add(sd)
        except (ValueError, TypeError):
            continue

    last_covered = max(active_dates | shielded_set)
    yesterday = ref - timedelta(days=1)
    gap_days = (yesterday - last_covered).days
    if gap_days <= 0 or gap_days > shields:
        return False

    # Bridge every missed day between last_covered and yesterday
    for offset in range(1, gap_days + 1):
        miss = last_covered + timedelta(days=offset)
        shielded_set.add(miss)
    state["streak_shields"] = shields - gap_days
    state["shielded_days"] = sorted(d.isoformat() for d in shielded_set)
    return True


def _ensure_current_season(state: dict[str, Any], ref: date) -> bool:
    """Roll over bi-monthly season when crossing a boundary, archiving Peak Rank."""
    season = get_season_info(ref)
    cur_sid = season["season_id"]
    stored_sid = str(state.get("season_id", "") or "")

    if not stored_sid:
        # Fresh state or one-time migration from legacy pre-season data
        state["season_id"] = cur_sid
        apex_target, _, is_locked = compute_dynamic_apex_target(
            state.get("daily_pace_rp", {}),
            current_rp=state.get("rp", 0),
            locked_apex_rp=state.get("locked_apex_rp", 0),
        )
        if is_locked and state.get("locked_apex_rp", 0) <= 0:
            state["locked_apex_rp"] = apex_target
        info = compute_rank_info(state.get("rp", 0), apex_threshold=apex_target)
        if state.get("rp", 0) >= state.get("peak_rp", 0):
            state["peak_rp"] = state.get("rp", 0)
            state["peak_label"] = info.label
        return True

    if stored_sid == cur_sid:
        return False

    # Season boundary crossed -> archive finished season and reset seasonal RP
    old_rp = int(state.get("rp", 0) or 0)
    old_apex, _, _ = compute_dynamic_apex_target(
        state.get("daily_pace_rp", {}),
        current_rp=old_rp,
        locked_apex_rp=int(state.get("locked_apex_rp", 0) or 0),
    )
    old_peak_rp = max(old_rp, int(state.get("peak_rp", 0) or 0))
    old_peak_label = str(state.get("peak_label", "") or compute_rank_info(old_peak_rp, apex_threshold=old_apex).label)

    history = list(state.get("season_history", []))
    history.append({
        "season_id": stored_sid,
        "final_rp": old_rp,
        "peak_rp": old_peak_rp,
        "peak_label": old_peak_label,
        "apex_target": old_apex,
        "reached_apex": old_peak_rp >= old_apex,
    })
    state["season_history"] = history[-MAX_SEASON_HISTORY:]
    state["season_id"] = cur_sid
    state["rp"] = 0
    state["peak_rp"] = 0
    state["peak_label"] = "Drifter I"
    state["locked_apex_rp"] = 0
    state["daily_pace_rp"] = {}
    state["challenge_wins"] = 0
    state["challenge_losses"] = 0
    return True


def _clean_daily_int_map(raw_map: Any) -> dict[str, int]:
    cleaned: dict[str, int] = {}
    if isinstance(raw_map, dict):
        for k, v in raw_map.items():
            try:
                date.fromisoformat(str(k))
                iv = int(v)
                if iv > 0:
                    cleaned[str(k)] = iv
            except (ValueError, TypeError):
                continue
    return cleaned


def load_rank_state(paths: AppPaths) -> dict[str, Any]:
    raw = read_json_safe(task_rank_file(paths), {})
    daily = _clean_daily_int_map(raw.get("daily_completions", {}))
    daily_pace = _clean_daily_int_map(raw.get("daily_pace_rp", {}))

    awarded_raw = raw.get("awarded_today_ids", [])
    awarded = (
        [int(x) for x in awarded_raw if isinstance(x, int) and not isinstance(x, bool)]
        if isinstance(awarded_raw, list)
        else []
    )

    shielded_raw = raw.get("shielded_days", [])
    shielded: list[str] = []
    if isinstance(shielded_raw, list):
        for s in shielded_raw:
            try:
                date.fromisoformat(str(s))
                shielded.append(str(s))
            except (ValueError, TypeError):
                continue

    history_raw = raw.get("season_history", [])
    season_history = [x for x in history_raw if isinstance(x, dict)] if isinstance(history_raw, list) else []

    return {
        "season_id": str(raw.get("season_id", "") or ""),
        "rp": max(0, int(raw.get("rp", 0) or 0)),
        "peak_rp": max(0, int(raw.get("peak_rp", 0) or 0)),
        "peak_label": str(raw.get("peak_label", "Drifter I") or "Drifter I"),
        "locked_apex_rp": max(0, int(raw.get("locked_apex_rp", 0) or 0)),
        "total_completed": max(0, int(raw.get("total_completed", 0) or 0)),
        "daily_completions": daily,
        "daily_pace_rp": daily_pace,
        "awarded_day": str(raw.get("awarded_day", "")),
        "awarded_today_ids": awarded,
        "regular_today_count": max(0, int(raw.get("regular_today_count", 0) or 0)),
        "streak_shields": max(0, min(STREAK_SHIELD_MAX, int(raw.get("streak_shields", 0) or 0))),
        "shielded_days": sorted(set(shielded)),
        "last_shield_award_day": str(raw.get("last_shield_award_day", "") or ""),
        "challenge_wins": max(0, int(raw.get("challenge_wins", 0) or 0)),
        "challenge_losses": max(0, int(raw.get("challenge_losses", 0) or 0)),
        "season_history": season_history[-MAX_SEASON_HISTORY:],
    }


def _save_rank_state(paths: AppPaths, state: dict[str, Any], ref_date: date) -> None:
    cutoff = ref_date - timedelta(days=MAX_HISTORY_DAYS)
    state["daily_completions"] = {
        k: v
        for k, v in sorted(state.get("daily_completions", {}).items())
        if date.fromisoformat(k) >= cutoff and int(v) > 0
    }
    state["daily_pace_rp"] = {
        k: v
        for k, v in sorted(state.get("daily_pace_rp", {}).items())
        if date.fromisoformat(k) >= cutoff and int(v) > 0
    }
    state["shielded_days"] = sorted(
        s for s in set(state.get("shielded_days", []))
        if date.fromisoformat(s) >= cutoff
    )
    write_json_atomic(task_rank_file(paths), state, fsync=False)


def _update_peak_and_lock(state: dict[str, Any]) -> None:
    apex_target, _, is_locked = compute_dynamic_apex_target(
        state.get("daily_pace_rp", {}),
        current_rp=state.get("rp", 0),
        locked_apex_rp=state.get("locked_apex_rp", 0),
    )
    if is_locked and int(state.get("locked_apex_rp", 0) or 0) < BASE_APEX_THRESHOLD_RP:
        state["locked_apex_rp"] = apex_target
    info = compute_rank_info(state.get("rp", 0), apex_threshold=apex_target)
    if state.get("rp", 0) >= int(state.get("peak_rp", 0) or 0):
        state["peak_rp"] = state["rp"]
        state["peak_label"] = info.label


def record_task_completion(
    paths: AppPaths,
    task_id: int,
    bucket: str = "today",
    completed: bool = True,
    *,
    base_rp: int | None = None,
    day_str: str | None = None,
) -> tuple[int, dict[str, Any]]:
    """Award RP when a task is completed (deduplicated per day so toggling cannot farm RP).

    - Regular tasks (<150 RP) scale with streak multiplier and daily anti-spam dimming
      (1-6: 100%, 7-10: 60%, 11+: 25%), and feed the soft rubber-banding pace.
    - Massive feats (>=150 RP) pay full flat RP, bypass dimming, and do not inflate
      the rolling daily pace.

    Returns (rp_delta, updated_snapshot).
    """
    ref = date.fromisoformat(day_str) if day_str else date.today()
    iso = ref.isoformat()
    state = load_rank_state(paths)
    _ensure_current_season(state, ref)
    _reconcile_streak_shields(state, ref)

    if state["awarded_day"] != iso:
        state["awarded_day"] = iso
        state["awarded_today_ids"] = []
        state["regular_today_count"] = 0

    if not completed:
        return 0, build_rank_snapshot(paths, today=ref)

    if task_id in state["awarded_today_ids"]:
        return 0, build_rank_snapshot(paths, today=ref)

    state["awarded_today_ids"].append(int(task_id))
    prev_today_count = int(state["daily_completions"].get(iso, 0))
    state["daily_completions"][iso] = prev_today_count + 1
    state["total_completed"] = state.get("total_completed", 0) + 1

    # Remove today from shielded_days if somehow present
    if iso in state["shielded_days"]:
        state["shielded_days"] = [d for d in state["shielded_days"] if d != iso]

    cur_streak, _best = compute_task_streak(
        state["daily_completions"],
        shielded_days=state["shielded_days"],
        today=ref,
    )

    # Earn 1 Streak Shield every 5 consecutive active days (max 3 banked)
    if (
        prev_today_count == 0
        and cur_streak >= STREAK_SHIELD_EARN_EVERY
        and cur_streak % STREAK_SHIELD_EARN_EVERY == 0
        and state.get("last_shield_award_day") != iso
    ):
        state["streak_shields"] = min(STREAK_SHIELD_MAX, int(state.get("streak_shields", 0)) + 1)
        state["last_shield_award_day"] = iso

    raw_base = int(base_rp) if (base_rp is not None and int(base_rp) > 0) else BASE_RP_BY_BUCKET.get(bucket, 25)

    if raw_base >= MASSIVE_FEAT_RP_THRESHOLD:
        # Massive feat: full flat RP, no anti-spam dimmer, no pace inflation
        delta = raw_base
    else:
        state["regular_today_count"] = int(state.get("regular_today_count", 0)) + 1
        dim_mult = daily_diminishing_multiplier(state["regular_today_count"])
        mult = streak_multiplier(cur_streak)
        delta = max(1, int(round(raw_base * mult * dim_mult)))
        state["daily_pace_rp"][iso] = int(state["daily_pace_rp"].get(iso, 0)) + delta

    state["rp"] = max(0, state["rp"] + delta)
    _update_peak_and_lock(state)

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
    _ensure_current_season(state, ref)
    _reconcile_streak_shields(state, ref)

    state["rp"] = max(0, state["rp"] + int(delta))
    if won:
        state["challenge_wins"] = state.get("challenge_wins", 0) + 1
    else:
        state["challenge_losses"] = state.get("challenge_losses", 0) + 1
    _update_peak_and_lock(state)
    _save_rank_state(paths, state, ref)
    return build_rank_snapshot(paths, today=ref)


def build_rank_snapshot(paths: AppPaths, *, today: date | None = None) -> dict[str, Any]:
    ref = today or date.today()
    iso = ref.isoformat()
    state = load_rank_state(paths)
    mutated_season = _ensure_current_season(state, ref)
    mutated_shield = _reconcile_streak_shields(state, ref)
    if mutated_season or mutated_shield:
        _save_rank_state(paths, state, ref)

    apex_target, pace_scale, apex_locked = compute_dynamic_apex_target(
        state.get("daily_pace_rp", {}),
        current_rp=state.get("rp", 0),
        locked_apex_rp=state.get("locked_apex_rp", 0),
    )
    info = compute_rank_info(state["rp"], apex_threshold=apex_target)
    cur_streak, best_streak = compute_task_streak(
        state["daily_completions"],
        shielded_days=state["shielded_days"],
        today=ref,
    )
    season = get_season_info(ref)
    regular_today = int(state["regular_today_count"]) if state.get("awarded_day") == iso else 0
    next_dim = daily_diminishing_multiplier(regular_today + 1)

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
        "apex_threshold": apex_target,
        "pace_scale": pace_scale,
        "apex_locked": apex_locked,
        "season_id": season["season_id"],
        "season_label": season["label"],
        "season_days_remaining": season["days_remaining"],
        "peak_rp": int(state.get("peak_rp", info.rp)),
        "peak_label": str(state.get("peak_label", info.label)),
        "season_history": list(state.get("season_history", [])),
        "current_streak": cur_streak,
        "best_streak": best_streak,
        "multiplier": streak_multiplier(cur_streak),
        "streak_shields": int(state.get("streak_shields", 0)),
        "streak_shields_max": STREAK_SHIELD_MAX,
        "today_completed": int(state["daily_completions"].get(iso, 0)),
        "regular_today_count": regular_today,
        "next_dim_multiplier": next_dim,
        "total_completed": int(state["total_completed"]),
        "challenge_wins": int(state["challenge_wins"]),
        "challenge_losses": int(state["challenge_losses"]),
    }
