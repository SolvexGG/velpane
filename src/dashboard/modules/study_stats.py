"""Lightweight Study Streak & Weekly Hours persistence and aggregation.

Pure Python stdlib, atomic JSON storage under `paths.data_dir / study_history.json`,
and zero background processes (0 MB idle RAM).
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

from ..config import AppPaths, read_json_safe, write_json_atomic

MAX_HISTORY_DAYS = 365
_WEEKDAY_SHORT = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def study_history_file(paths: AppPaths) -> Path:
    return paths.data_dir / "study_history.json"


def load_study_history(paths: AppPaths) -> dict[str, float]:
    """Return mapping of ISO date ('YYYY-MM-DD') -> positive study minutes."""
    raw = read_json_safe(study_history_file(paths), {"daily_minutes": {}})
    dm = raw.get("daily_minutes", {})
    if not isinstance(dm, dict):
        return {}
    clean: dict[str, float] = {}
    for k, v in dm.items():
        if not isinstance(k, str):
            continue
        try:
            date.fromisoformat(k)
            val = float(v)
        except (ValueError, TypeError):
            continue
        if val > 0:
            clean[k] = round(min(1440.0, val), 1)
    return clean


def record_study_minutes(
    paths: AppPaths,
    minutes: float,
    *,
    day_str: str | None = None,
) -> dict[str, float]:
    """Atomically add completed study minutes to a day and prune entries > 365d."""
    try:
        add_val = float(minutes)
    except (TypeError, ValueError):
        return load_study_history(paths)
    if add_val <= 0:
        return load_study_history(paths)

    cur_day = day_str or date.today().isoformat()
    try:
        ref_date = date.fromisoformat(cur_day)
    except ValueError:
        ref_date = date.today()
        cur_day = ref_date.isoformat()

    history = load_study_history(paths)
    history[cur_day] = round(min(1440.0, history.get(cur_day, 0.0) + add_val), 1)

    cutoff = ref_date - timedelta(days=MAX_HISTORY_DAYS)
    pruned = {
        k: v
        for k, v in sorted(history.items())
        if date.fromisoformat(k) >= cutoff and v > 0
    }
    write_json_atomic(study_history_file(paths), {"daily_minutes": pruned}, fsync=False)
    return pruned


def compute_study_streak(
    daily_minutes: dict[str, float],
    *,
    today: date | None = None,
    min_minutes: float = 1.0,
) -> tuple[int, int]:
    """Return (current_streak_days, best_streak_days).

    If today has no logged minutes yet, an active streak ending yesterday is
    preserved so the user's streak does not reset mid-day before studying.
    """
    ref = today or date.today()
    qualifying: set[date] = set()
    for k, v in daily_minutes.items():
        try:
            d = date.fromisoformat(k)
            val = float(v)
        except (ValueError, TypeError):
            continue
        if val >= min_minutes and d <= ref:
            qualifying.add(d)

    if not qualifying:
        return 0, 0

    # Current streak
    anchor = ref if ref in qualifying else (ref - timedelta(days=1))
    current = 0
    cursor = anchor
    while cursor in qualifying:
        current += 1
        cursor -= timedelta(days=1)

    # Best streak across recorded history
    ordered = sorted(qualifying)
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


def format_duration_short(minutes: float) -> str:
    """Format minutes compactly: '0m', '45m', '1.5h', '12h'."""
    mins = max(0.0, float(minutes))
    if mins < 0.5:
        return "0m"
    if mins < 60.0:
        return f"{int(round(mins))}m"
    hrs = mins / 60.0
    if abs(hrs - round(hrs)) < 0.05:
        return f"{int(round(hrs))}h"
    return f"{hrs:.1f}h"


def build_weekly_stats(
    paths: AppPaths,
    *,
    today: date | None = None,
) -> dict[str, Any]:
    """Build 7-day bar chart dataset + streak metrics from study_history.json."""
    ref = today or date.today()
    history = load_study_history(paths)
    current_streak, best_streak = compute_study_streak(history, today=ref)

    days: list[dict[str, Any]] = []
    total_min = 0.0
    for offset in range(6, -1, -1):
        d = ref - timedelta(days=offset)
        iso = d.isoformat()
        mins = float(history.get(iso, 0.0))
        total_min += mins
        days.append(
            {
                "date": iso,
                "label": _WEEKDAY_SHORT[d.weekday()],
                "minutes": round(mins, 1),
                "hours": round(mins / 60.0, 2),
                "is_today": offset == 0,
            }
        )

    max_min = max((d["minutes"] for d in days), default=0.0)
    scale_max = max(60.0, max_min)

    return {
        "days": days,
        "total_minutes": round(total_min, 1),
        "total_hours": round(total_min / 60.0, 1),
        "today_minutes": days[-1]["minutes"] if days else 0.0,
        "current_streak": current_streak,
        "best_streak": best_streak,
        "scale_max_minutes": scale_max,
    }
