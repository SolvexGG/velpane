"""Study Timer, Weekly 12h/24h Timetable, Anti-Exploit Breaks, AI Early-Finish Quiz, X11 App Guard, and Brave Sync."""

from __future__ import annotations

import html
import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

from ..config import AppPaths, load_config, read_json_safe, save_config, write_json_atomic
from ..llm import chat_json_failover
from .agenda import add_task

DAY_KEYS: tuple[str, ...] = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DAY_LABELS: dict[str, str] = {
    "mon": "Mon",
    "tue": "Tue",
    "wed": "Wed",
    "thu": "Thu",
    "fri": "Fri",
    "sat": "Sat",
    "sun": "Sun",
}

MAX_SINGLE_BREAK_MIN = 60
MAX_DAILY_BREAK_MIN = 180
MAX_SLOT_EXTENSION_MIN = 480  # Max +8h today-only extension per scheduled block

DEFAULT_ALLOWED_APPS: tuple[str, ...] = (
    "obsidian",
    "brave",
    "brave-browser",
    "brave-browser-stable",
    "spotify",
    "thunar",
)

# Core Xfce / X11 / Desktop Dashboard processes that must NEVER be blocked
SYSTEM_SAFE_PROCESSES: frozenset[str] = frozenset({
    "xfwm4",
    "xfce4-panel",
    "xfdesktop",
    "xfce4-session",
    "xfsettingsd",
    "xfce4-notifyd",
    "xfce4-power-manager",
    "xfce4-screensaver",
    "xfce4-appfinder",
    "lightdm",
    "xorg",
    "xorg.bin",
    "wrapper-2.0",
    "panel-1-whisker",
    "whiskermenu",
    "nm-applet",
    "blueman-applet",
    "polkit-gnome-authentication-agent-1",
    "polkit-mate-authentication-agent-1",
    "ibus-daemon",
    "fcitx",
    "fcitx5",
    "at-spi-bus-launcher",
    "gsd-xsettings",
    "pipewire",
    "pulseaudio",
    "parec",
    "notify-osd",
    "dunst",
    # Screenshot tools
    "xfce4-screenshooter",
    "flameshot",
    "gnome-screenshot",
    "spectacle",
    "scrot",
    "maim",
    # Essential Xfce / Linux Mint utilities, settings, clipboard, audio, calculators & archives
    "xfce4-settings-manager",
    "xfce4-display-settings",
    "xfce4-keyboard-settings",
    "xfce4-taskmanager",
    "xfce4-clipman",
    "copyq",
    "pavucontrol",
    # Audio EQ / DSP utilities
    "easyeffects",
    "pulseeffects",
    "jamesdsp",
    "helvum",
    "qpwgraph",
    # Hardware & system monitors
    "psensor",
    "xsensors",
    "hardinfo",
    "hardinfo2",
    "cpu-x",
    "missioncenter",
    "gnome-system-monitor",
    "mate-system-monitor",
    "resources",
    "stacer",
    "corectrl",
    "coolercontrol",
    "hwmonitor",
    "nvtop",
    "btop",
    "htop",
    "conky",
    "blueman-manager",
    "nm-connection-editor",
    "galculator",
    "gnome-calculator",
    "mate-calc",
    "xcalc",
    "mousepad",
    "xed",
    "engrampa",
    "file-roller",
    "mintupdate",
    "mintreport",
    "redshift",
    "redshift-gtk",
    "protonvpn",
    "protonvpn-app",
    "proton-vpn-gtk-app",
    # Document / PDF readers (essential for study PDFs & notes)
    "xreader",
    "evince",
    "okular",
    "atril",
    "zathura",
    "mupdf",
    "pdfcraft",
    "libreoffice",
    "soffice.bin",
})

DASHBOARD_PROC_TOKENS: tuple[str, ...] = (
    "dashboard.widget",
    "dashboard.settings_app",
    "dashboard.diary_overlay",
    "dashboard.agent_widget",
    "dashboard.study_overlay",
    "dashboard-widget",
    "dashboard-settings",
    "dashboard-diary",
    "dashboard-agent",
    "dashboard-study",
)

_TIME_RE = re.compile(r"^\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*$", re.IGNORECASE)
_TIME_12H_RE = re.compile(r"^\s*(\d{1,2})(?::(\d{2}))?\s*$")
_LAST_NOTIFY_BY_APP: dict[str, float] = {}


def parse_time_str(raw: str) -> str | None:
    """Parse '14:00', '2:00 PM', '2pm', '17:30' into normalized 'HH:MM' 24h format."""
    m = _TIME_RE.match(str(raw or ""))
    if not m:
        return None
    hour = int(m.group(1))
    minute = int(m.group(2) or "0")
    ampm = (m.group(3) or "").lower()
    if minute < 0 or minute > 59:
        return None
    if ampm:
        if hour < 1 or hour > 12:
            return None
        if ampm == "am":
            hour = 0 if hour == 12 else hour
        else:
            hour = 12 if hour == 12 else hour + 12
    else:
        if hour < 0 or hour > 23:
            return None
    return f"{hour:02d}:{minute:02d}"


def format_time_12h(hhmm: str) -> str:
    """Format 'HH:MM' into compact '2:00 PM'."""
    norm = parse_time_str(hhmm)
    if not norm:
        return hhmm
    h, m = int(norm[:2]), int(norm[3:])
    suffix = "AM" if h < 12 else "PM"
    h12 = h % 12 or 12
    return f"{h12}:{m:02d} {suffix}"


def hhmm_to_12h_parts(hhmm: str) -> tuple[str, str]:
    """Convert '14:00' -> ('2:00', 'PM'), '00:30' -> ('12:30', 'AM')."""
    norm = parse_time_str(hhmm) or "14:00"
    h, m = int(norm[:2]), int(norm[3:])
    meridiem = "AM" if h < 12 else "PM"
    h12 = h % 12 or 12
    return f"{h12}:{m:02d}", meridiem


def parts_12h_to_hhmm(time_text: str, meridiem: str) -> str | None:
    """Convert 12-hour text ('2:00' or '2') + meridiem ('AM'/'PM') to 24h 'HH:MM'."""
    mer = str(meridiem or "").strip().upper()
    if mer not in ("AM", "PM"):
        return None
    m = _TIME_12H_RE.match(str(time_text or ""))
    if not m:
        # Fallback: if user typed '2:00 PM' directly inside the box, honor it
        return parse_time_str(time_text)
    hour = int(m.group(1))
    minute = int(m.group(2) or "0")
    if hour < 1 or hour > 12 or minute < 0 or minute > 59:
        return None
    if mer == "AM":
        h24 = 0 if hour == 12 else hour
    else:
        h24 = 12 if hour == 12 else hour + 12
    return f"{h24:02d}:{minute:02d}"


def _to_minutes(hhmm: str) -> int | None:
    norm = parse_time_str(hhmm)
    if not norm:
        return None
    return int(norm[:2]) * 60 + int(norm[3:])


def _minutes_to_hhmm(total_min: int) -> str:
    clamped = max(0, min(23 * 60 + 59, int(total_min)))
    return f"{clamped // 60:02d}:{clamped % 60:02d}"


# ---------------------------------------------------------------------------
# Daily Study State (Breaks with Anti-Exploit Quotas + Early Finish / Quiz Lock)
# ---------------------------------------------------------------------------

def _empty_study_state(day_str: str) -> dict[str, Any]:
    return {
        "date": day_str,
        "breaks": [],
        "ended_early_minutes": 0,
        "early_finished_slots": [],
        "quiz_failed_slots": [],
        "slot_extensions": {},
    }


def load_study_state(paths: AppPaths, today_str: str | None = None) -> dict[str, Any]:
    cur_day = today_str or date.today().isoformat()
    raw = read_json_safe(paths.study_state_file, _empty_study_state(cur_day))
    if str(raw.get("date", "")) != cur_day:
        fresh = _empty_study_state(cur_day)
        write_json_atomic(paths.study_state_file, fresh, fsync=False)
        return fresh
    breaks = raw.get("breaks", [])
    if not isinstance(breaks, list):
        breaks = []
    return {
        "date": cur_day,
        "breaks": [b for b in breaks if isinstance(b, dict)],
        "ended_early_minutes": max(0, int(raw.get("ended_early_minutes", 0))),
        "early_finished_slots": list(raw.get("early_finished_slots", []) or []),
        "quiz_failed_slots": list(raw.get("quiz_failed_slots", []) or []),
        "slot_extensions": {
            str(k): max(0, min(MAX_SLOT_EXTENSION_MIN, int(v)))
            for k, v in (raw.get("slot_extensions") or {}).items()
            if isinstance(v, (int, float)) and int(v) > 0
        },
    }


def save_study_state(paths: AppPaths, state: dict[str, Any]) -> bool:
    return write_json_atomic(paths.study_state_file, state, fsync=False)


def total_break_minutes_today(state: dict[str, Any]) -> int:
    scheduled = sum(max(0, int(b.get("duration_min", 0))) for b in state.get("breaks", []))
    return scheduled + max(0, int(state.get("ended_early_minutes", 0)))


def remaining_break_minutes_today(state: dict[str, Any]) -> int:
    return max(0, MAX_DAILY_BREAK_MIN - total_break_minutes_today(state))


def get_active_break(state: dict[str, Any], now: datetime | None = None) -> dict[str, Any] | None:
    dt = now or datetime.now()
    cur_min = dt.hour * 60 + dt.minute
    for br in state.get("breaks", []):
        s_min = _to_minutes(str(br.get("start", "")))
        e_min = _to_minutes(str(br.get("end", "")))
        if s_min is not None and e_min is not None and s_min <= cur_min < e_min:
            return br
    return None


def add_study_break(
    paths: AppPaths,
    start_hhmm: str,
    duration_min: int,
    *,
    now: datetime | None = None,
) -> tuple[bool, str, dict[str, Any] | None]:
    """Add a break for today enforcing <= 60 min per break and <= 180 min net total/day."""
    dt = now or datetime.now()
    day_str = dt.date().isoformat()
    norm_start = parse_time_str(start_hhmm)
    if not norm_start:
        return False, "Invalid break start time.", None
    try:
        dur = int(duration_min)
    except (TypeError, ValueError):
        return False, "Break duration must be a whole number of minutes.", None
    if dur < 1 or dur > MAX_SINGLE_BREAK_MIN:
        return False, f"Each break must be 1 to {MAX_SINGLE_BREAK_MIN} minutes (max 1 hour).", None

    state = load_study_state(paths, today_str=day_str)
    used = total_break_minutes_today(state)
    if used + dur > MAX_DAILY_BREAK_MIN:
        left = max(0, MAX_DAILY_BREAK_MIN - used)
        return (
            False,
            f"Daily break limit is {MAX_DAILY_BREAK_MIN} min (3 hours). Used {used} min, only {left} min left today.",
            None,
        )

    s_min = _to_minutes(norm_start)
    assert s_min is not None
    e_min = min(23 * 60 + 59, s_min + dur)
    if e_min <= s_min:
        return False, "Break must end before midnight.", None
    actual_dur = e_min - s_min

    # Prevent overlapping breaks
    for existing in state["breaks"]:
        es = _to_minutes(str(existing.get("start", "")))
        ee = _to_minutes(str(existing.get("end", "")))
        if es is not None and ee is not None and max(s_min, es) < min(e_min, ee):
            return False, "This break overlaps an existing break.", None

    next_id = max((int(b.get("id", 0)) for b in state["breaks"]), default=0) + 1
    entry = {
        "id": next_id,
        "start": norm_start,
        "end": _minutes_to_hhmm(e_min),
        "duration_min": actual_dur,
    }
    state["breaks"].append(entry)
    state["breaks"].sort(key=lambda b: str(b.get("start", "")))
    save_study_state(paths, state)
    return True, f"Break added ({format_time_12h(entry['start'])} – {format_time_12h(entry['end'])})", entry


def take_break_now(
    paths: AppPaths,
    duration_min: int,
    *,
    now: datetime | None = None,
) -> tuple[bool, str, dict[str, Any] | None]:
    dt = now or datetime.now()
    return add_study_break(paths, dt.strftime("%H:%M"), duration_min, now=dt)


def remove_study_break(
    paths: AppPaths,
    break_id: int,
    *,
    now: datetime | None = None,
) -> tuple[bool, str]:
    """Remove an upcoming break (full refund) or end an active break early (elapsed minutes kept)."""
    dt = now or datetime.now()
    cur_min = dt.hour * 60 + dt.minute
    state = load_study_state(paths, today_str=dt.date().isoformat())

    target: dict[str, Any] | None = None
    for br in state["breaks"]:
        if int(br.get("id", 0)) == int(break_id):
            target = br
            break
    if target is None:
        return False, "Break not found."

    s_min = _to_minutes(str(target.get("start", ""))) or 0
    e_min = _to_minutes(str(target.get("end", ""))) or 0
    if cur_min >= e_min:
        return False, "Completed breaks cannot be deleted (3h daily quota enforced)."

    state["breaks"] = [b for b in state["breaks"] if int(b.get("id", 0)) != int(break_id)]
    if s_min <= cur_min < e_min:
        elapsed = max(1, cur_min - s_min)
        state["ended_early_minutes"] = int(state.get("ended_early_minutes", 0)) + elapsed
        save_study_state(paths, state)
        return True, f"Break ended early ({elapsed}m counted toward daily quota)."

    save_study_state(paths, state)
    return True, "Upcoming break removed."


# ---------------------------------------------------------------------------
# Schedule Evaluation (Honors Breaks & Early Finishes)
# ---------------------------------------------------------------------------

def _from_minutes(total_min: int) -> str:
    h, m = divmod(int(total_min) % 1440, 60)
    return f"{h:02d}:{m:02d}"


def _effective_slot_end_min(s_min: int, e_min: int, extra_min: int) -> tuple[int, bool]:
    """Return (effective_end_min, crosses_midnight) after applying today-only extra_min."""
    base_dur = (e_min - s_min) if e_min > s_min else (1440 - s_min + e_min)
    total_dur = min(1439, base_dur + max(0, int(extra_min)))
    eff_end = (s_min + total_dur) % 1440
    crosses_midnight = (s_min + total_dur) >= 1440
    return eff_end, crosses_midnight


def _format_ext_duration(mins: int) -> str:
    h, m = divmod(max(0, int(mins)), 60)
    if h > 0 and m > 0:
        return f"+{h}h {m}m"
    if h > 0:
        return f"+{h}h"
    return f"+{m}m"


def get_current_focus_slot_key(
    study_cfg: dict[str, Any],
    now: datetime | None = None,
    study_state: dict[str, Any] | None = None,
) -> str | None:
    """Return the active scheduled slot key (e.g. 'mon:14:00-20:00') or 'manual' or None."""
    if bool(study_cfg.get("focus_manual_active", False)):
        return "manual"
    if not bool(study_cfg.get("schedule_enabled", True)):
        return None
    dt = now or datetime.now()
    cur_min = dt.hour * 60 + dt.minute
    today_idx = dt.weekday()
    today_key = DAY_KEYS[today_idx]
    prev_key = DAY_KEYS[(today_idx - 1) % 7]
    timetable = study_cfg.get("timetable", {})
    if not isinstance(timetable, dict):
        return None
    extensions = (study_state or {}).get("slot_extensions", {}) or {}

    for slot in timetable.get(today_key, []) or []:
        if not isinstance(slot, dict):
            continue
        s_norm = parse_time_str(str(slot.get("start", "")))
        e_norm = parse_time_str(str(slot.get("end", "")))
        if not s_norm or not e_norm or s_norm == e_norm:
            continue
        s_min = _to_minutes(s_norm)
        e_min = _to_minutes(e_norm)
        assert s_min is not None and e_min is not None
        slot_key = f"{today_key}:{s_norm}-{e_norm}"
        extra = int(extensions.get(slot_key, 0) or 0)
        eff_end, crosses = _effective_slot_end_min(s_min, e_min, extra)
        if (not crosses and s_min <= cur_min < eff_end) or (crosses and cur_min >= s_min):
            return slot_key

    for slot in timetable.get(prev_key, []) or []:
        if not isinstance(slot, dict):
            continue
        s_norm = parse_time_str(str(slot.get("start", "")))
        e_norm = parse_time_str(str(slot.get("end", "")))
        if not s_norm or not e_norm or s_norm == e_norm:
            continue
        s_min = _to_minutes(s_norm)
        e_min = _to_minutes(e_norm)
        assert s_min is not None and e_min is not None
        slot_key = f"{prev_key}:{s_norm}-{e_norm}"
        extra = int(extensions.get(slot_key, 0) or 0)
        eff_end, crosses = _effective_slot_end_min(s_min, e_min, extra)
        if crosses and cur_min < eff_end:
            return slot_key
    return None


def is_study_focus_active(
    study_cfg: dict[str, Any],
    now: datetime | None = None,
    study_state: dict[str, Any] | None = None,
) -> tuple[bool, str, str]:
    """Return (active, human_reason, ends_at_str)."""
    dt = now or datetime.now()

    # 1. Check active break window first
    if study_state is not None:
        active_br = get_active_break(study_state, now=dt)
        if active_br is not None:
            end_s = str(active_br.get("end", ""))
            return False, f"On Break (until {format_time_12h(end_s)})", end_s

    if bool(study_cfg.get("focus_manual_active", False)):
        return True, "Manual Focus Active", "Manual"

    if not bool(study_cfg.get("schedule_enabled", True)):
        return False, "Schedule Paused", ""

    cur_min = dt.hour * 60 + dt.minute
    today_idx = dt.weekday()  # 0=Mon .. 6=Sun
    today_key = DAY_KEYS[today_idx]
    prev_key = DAY_KEYS[(today_idx - 1) % 7]

    timetable = study_cfg.get("timetable", {})
    if not isinstance(timetable, dict):
        return False, "No Timetable", ""

    early_done = set((study_state or {}).get("early_finished_slots", []) or [])
    extensions = (study_state or {}).get("slot_extensions", {}) or {}

    # Check today's slots
    for slot in timetable.get(today_key, []) or []:
        if not isinstance(slot, dict):
            continue
        s_raw = str(slot.get("start", ""))
        e_raw = str(slot.get("end", ""))
        s_norm = parse_time_str(s_raw)
        e_norm = parse_time_str(e_raw)
        if not s_norm or not e_norm or s_norm == e_norm:
            continue
        s_min = _to_minutes(s_norm)
        e_min = _to_minutes(e_norm)
        assert s_min is not None and e_min is not None
        slot_key = f"{today_key}:{s_norm}-{e_norm}"
        extra = int(extensions.get(slot_key, 0) or 0)
        eff_end, crosses = _effective_slot_end_min(s_min, e_min, extra)
        in_slot = (not crosses and s_min <= cur_min < eff_end) or (crosses and cur_min >= s_min)
        if in_slot:
            if slot_key in early_done:
                return False, "Finished Early ✓", ""
            eff_end_hhmm = _from_minutes(eff_end)
            ext_tag = f" · {_format_ext_duration(extra)}" if extra > 0 else ""
            return (
                True,
                f"Scheduled ({DAY_LABELS[today_key]} {format_time_12h(s_norm)}–{format_time_12h(eff_end_hhmm)}{ext_tag})",
                eff_end_hhmm,
            )

    # Check yesterday's overnight slots spilling into early morning today
    for slot in timetable.get(prev_key, []) or []:
        if not isinstance(slot, dict):
            continue
        s_raw = str(slot.get("start", ""))
        e_raw = str(slot.get("end", ""))
        s_norm = parse_time_str(s_raw)
        e_norm = parse_time_str(e_raw)
        if not s_norm or not e_norm or s_norm == e_norm:
            continue
        s_min = _to_minutes(s_norm)
        e_min = _to_minutes(e_norm)
        assert s_min is not None and e_min is not None
        slot_key = f"{prev_key}:{s_norm}-{e_norm}"
        extra = int(extensions.get(slot_key, 0) or 0)
        eff_end, crosses = _effective_slot_end_min(s_min, e_min, extra)
        if crosses and cur_min < eff_end:
            if slot_key in early_done:
                return False, "Finished Early ✓", ""
            eff_end_hhmm = _from_minutes(eff_end)
            ext_tag = f" · {_format_ext_duration(extra)}" if extra > 0 else ""
            return (
                True,
                f"Scheduled ({DAY_LABELS[prev_key]} {format_time_12h(s_norm)}–{format_time_12h(eff_end_hhmm)}{ext_tag})",
                eff_end_hhmm,
            )

    return False, "Off-schedule", ""


# ---------------------------------------------------------------------------
# AI 3-Question Early Finish Verification & Urgent Exit to Backlog
# ---------------------------------------------------------------------------

def is_quiz_locked_for_slot(state: dict[str, Any], slot_key: str | None) -> bool:
    if not slot_key:
        return False
    return slot_key in set(state.get("quiz_failed_slots", []) or [])


def mark_slot_early_finished(
    paths: AppPaths,
    slot_key: str | None,
    config: dict[str, Any] | None = None,
    *,
    today_str: str | None = None,
) -> None:
    if config is not None and bool(config.get("study", {}).get("focus_manual_active", False)):
        config.setdefault("study", {})["focus_manual_active"] = False
        save_config(paths, config, fsync=False)
    if slot_key and slot_key != "manual":
        state = load_study_state(paths, today_str=today_str)
        if slot_key not in state["early_finished_slots"]:
            state["early_finished_slots"].append(slot_key)
        save_study_state(paths, state)



def is_slot_early_finished(
    study_cfg: dict[str, Any],
    study_state: dict[str, Any] | None,
    now: datetime | None = None,
) -> tuple[bool, str | None, str]:
    """Return (can_resume, slot_key, ends_at_12h) if inside a scheduled slot finished early."""
    if bool(study_cfg.get("focus_manual_active", False)):
        return False, None, ""
    if not bool(study_cfg.get("schedule_enabled", True)):
        return False, None, ""
    early_done = set((study_state or {}).get("early_finished_slots", []) or [])
    if not early_done:
        return False, None, ""
    slot_key = get_current_focus_slot_key(study_cfg, now=now, study_state=study_state)
    if not slot_key or slot_key == "manual" or slot_key not in early_done:
        return False, None, ""
    # Extract effective end time (including any today-only extension) from "day:HH:MM-HH:MM"
    ends_at_12h = ""
    try:
        _, span = slot_key.split(":", 1)
        start_hhmm, end_hhmm = span.split("-", 1)
        s_min = _to_minutes(start_hhmm)
        e_min = _to_minutes(end_hhmm)
        extra = int(((study_state or {}).get("slot_extensions") or {}).get(slot_key, 0) or 0)
        if s_min is not None and e_min is not None:
            eff_end, _ = _effective_slot_end_min(s_min, e_min, extra)
            ends_at_12h = format_time_12h(_from_minutes(eff_end))
        else:
            ends_at_12h = format_time_12h(end_hhmm)
    except ValueError:
        ends_at_12h = ""
    return True, slot_key, ends_at_12h


def extend_focus_slot(
    paths: AppPaths,
    slot_key: str | None,
    *,
    add_minutes: int | None = None,
    target_end_hhmm: str | None = None,
    today_str: str | None = None,
) -> tuple[bool, str]:
    """Extend an active scheduled study slot for today only (never shortens, max +8h total)."""
    if not slot_key or slot_key == "manual" or ":" not in slot_key or "-" not in slot_key:
        return False, "No active scheduled study block to extend right now."
    try:
        _, span = slot_key.split(":", 1)
        start_hhmm, end_hhmm = span.split("-", 1)
    except ValueError:
        return False, "Invalid study block identifier."
    s_min = _to_minutes(start_hhmm)
    e_min = _to_minutes(end_hhmm)
    if s_min is None or e_min is None:
        return False, "Invalid study block times."

    state = load_study_state(paths, today_str=today_str)
    exts = dict(state.get("slot_extensions") or {})
    cur_extra = int(exts.get(slot_key, 0) or 0)
    cur_eff_end, _ = _effective_slot_end_min(s_min, e_min, cur_extra)

    if add_minutes is not None:
        delta = int(add_minutes)
        if delta <= 0:
            return False, "Extension must be greater than 0 minutes."
    elif target_end_hhmm is not None:
        norm_target = parse_time_str(target_end_hhmm)
        if not norm_target:
            return False, "Enter a valid time (e.g. 11:00 PM)."
        t_min = _to_minutes(norm_target)
        assert t_min is not None
        delta = (t_min - cur_eff_end) % 1440
        if delta == 0:
            return False, f"Session already ends at {format_time_12h(norm_target)}."
        if cur_extra + delta > MAX_SLOT_EXTENSION_MIN:
            return False, "Can only extend forward (up to +8h total) — cannot shorten an active block."
    else:
        return False, "Specify minutes to add or a new end time."

    new_extra = cur_extra + delta
    if new_extra > MAX_SLOT_EXTENSION_MIN:
        rem = MAX_SLOT_EXTENSION_MIN - cur_extra
        return False, f"Max extension is +8h per block ({rem}m remaining)."

    exts[slot_key] = new_extra
    state["slot_extensions"] = exts
    save_study_state(paths, state)
    new_eff_end, _ = _effective_slot_end_min(s_min, e_min, new_extra)
    new_end_12h = format_time_12h(_from_minutes(new_eff_end))
    return True, f"Extended today's session until {new_end_12h} ({_format_ext_duration(new_extra)} today) ✓"


def resume_early_finished_slot(
    paths: AppPaths,
    slot_key: str | None,
    *,
    today_str: str | None = None,
) -> tuple[bool, str]:
    """Re-enter a scheduled study block that was finished early or urgently exited.

    Preserves quiz_failed_slots (anti-exploit) and resets the 5-minute save grace
    period so any apps opened while away get a fresh save window.
    """
    if not slot_key or slot_key == "manual":
        return False, "No scheduled study block to resume right now."
    state = load_study_state(paths, today_str=today_str)
    early_list = list(state.get("early_finished_slots", []) or [])
    if slot_key not in early_list:
        return False, "This study block is not marked finished early."
    state["early_finished_slots"] = [k for k in early_list if k != slot_key]
    save_study_state(paths, state)
    reset_focus_guard_session()
    return True, "Study session resumed for the remaining scheduled time ✓"


def mark_slot_quiz_failed(
    paths: AppPaths,
    slot_key: str | None,
    *,
    today_str: str | None = None,
) -> None:
    if not slot_key:
        return
    state = load_study_state(paths, today_str=today_str)
    if slot_key not in state["quiz_failed_slots"]:
        state["quiz_failed_slots"].append(slot_key)
    save_study_state(paths, state)


def urgent_exit_to_backlog(
    paths: AppPaths,
    config: dict[str, Any],
    topic: str,
    slot_key: str | None,
    *,
    today_str: str | None = None,
) -> str:
    """Add topic to Agenda Backlog and immediately close the current Study session."""
    cleaned = " ".join(str(topic or "").strip().split()) or "Unfinished study session"
    carry = bool(config.get("agenda", {}).get("carry_over_unfinished", True))
    task_title = f"[Study] {cleaned}"
    add_task(paths, task_title, carry_over_unfinished=carry, bucket="backlog")
    mark_slot_early_finished(paths, slot_key, config=config, today_str=today_str)
    return task_title



# ---------------------------------------------------------------------------
# LaTeX Math / Calculus / Formula Renderer -> Native GTK3 Pango Markup
# ---------------------------------------------------------------------------

_LATEX_SYMBOLS: dict[str, str] = {
    # Calculus & operators
    "iint": "∬", "iiint": "∭", "oint": "∮", "int": "∫",
    "sum": "∑", "prod": "∏", "partial": "∂", "nabla": "∇",
    "infty": "∞", "pm": "±", "mp": "∓", "times": "×", "cdot": "·", "div": "÷",
    "leq": "≤", "le": "≤", "geq": "≥", "ge": "≥", "neq": "≠", "ne": "≠",
    "approx": "≈", "equiv": "≡", "propto": "∝", "sim": "∼", "simeq": "≃",
    "rightarrow": "→", "to": "→", "leftarrow": "←", "leftrightarrow": "↔",
    "Rightarrow": "⇒", "Leftarrow": "⇐", "Leftrightarrow": "⇔", "iff": "⇔",
    "in": "∈", "notin": "∉", "subset": "⊂", "subseteq": "⊆", "supset": "⊃",
    "cup": "∪", "cap": "∩", "emptyset": "∅", "forall": "∀", "exists": "∃",
    "therefore": "∴", "because": "∵", "angle": "∠", "perp": "⊥", "parallel": "∥",
    "circ": "°", "degree": "°", "dots": "…", "ldots": "…", "cdots": "⋯",
    # Greek lowercase
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε",
    "varepsilon": "ε", "zeta": "ζ", "eta": "η", "theta": "θ", "vartheta": "ϑ",
    "iota": "ι", "kappa": "κ", "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ",
    "pi": "π", "rho": "ρ", "sigma": "σ", "tau": "τ", "upsilon": "υ",
    "phi": "φ", "varphi": "φ", "chi": "χ", "psi": "ψ", "omega": "ω",
    # Greek uppercase
    "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ",
    "Pi": "Π", "Sigma": "Σ", "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
    # Standard functions
    "sin": "sin", "cos": "cos", "tan": "tan", "cot": "cot", "sec": "sec", "csc": "csc",
    "arcsin": "arcsin", "arccos": "arccos", "arctan": "arctan",
    "sinh": "sinh", "cosh": "cosh", "tanh": "tanh",
    "lim": "lim", "log": "log", "ln": "ln", "exp": "exp", "det": "det",
    "max": "max", "min": "min", "deg": "deg",
}

_SUP_CHARS = str.maketrans("0123456789+-=()ni", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱ")


def _extract_braced(s: str, pos: int) -> tuple[str, int]:
    """Extract balanced {...} group starting at pos, or a single token if unbraced."""
    n = len(s)
    while pos < n and s[pos] == " ":
        pos += 1
    if pos >= n:
        return "", pos
    if s[pos] != "{":
        if s[pos] == "\\":
            m = re.match(r"\\[A-Za-z]+", s[pos:])
            if m:
                return m.group(0), pos + len(m.group(0))
        return s[pos], pos + 1
    depth = 0
    start = pos + 1
    i = pos
    while i < n:
        if s[i] == "{":
            depth += 1
        elif s[i] == "}":
            depth -= 1
            if depth == 0:
                return s[start:i], i + 1
        i += 1
    return s[start:], n


def _latex_expr_to_pango(expr: str) -> str:
    """Convert a LaTeX math/text string (already unescaped) into valid Pango markup."""
    out: list[str] = []
    i = 0
    n = len(expr)
    while i < n:
        ch = expr[i]
        if ch == "\\":
            # Escaped punctuation or spacing commands
            if i + 1 < n and not expr[i + 1].isalpha():
                nxt = expr[i + 1]
                if nxt in (",", ";", ":", " "):
                    out.append(" ")
                elif nxt == "!":
                    pass
                elif nxt in ("(", ")", "[", "]"):
                    pass
                elif nxt in ("{", "}", "%", "_", "^", "$", "#"):
                    out.append(html.escape(nxt))
                else:
                    out.append(html.escape(nxt))
                i += 2
                continue
            m = re.match(r"\\([A-Za-z]+)", expr[i:])
            if not m:
                out.append(html.escape(ch))
                i += 1
                continue
            cmd = m.group(1)
            i += len(m.group(0))

            if cmd in ("left", "right", "big", "Big", "bigg", "Bigg", "displaystyle", "textstyle"):
                continue
            if cmd in ("frac", "dfrac", "tfrac"):
                num, i = _extract_braced(expr, i)
                den, i = _extract_braced(expr, i)
                num_p = _latex_expr_to_pango(num).strip()
                den_p = _latex_expr_to_pango(den).strip()
                if len(num) > 2 and not (num.startswith("(") and num.endswith(")")):
                    num_p = f"({num_p})"
                if len(den) > 2 and not (den.startswith("(") and den.endswith(")")):
                    den_p = f"({den_p})"
                out.append(f"{num_p}/{den_p}")
                continue
            if cmd == "sqrt":
                root_idx = ""
                if i < n and expr[i] == "[":
                    end_b = expr.find("]", i + 1)
                    if end_b != -1:
                        root_idx = expr[i + 1:end_b].strip()
                        i = end_b + 1
                body, i = _extract_braced(expr, i)
                body_p = _latex_expr_to_pango(body).strip()
                prefix = f"<sup>{html.escape(root_idx)}</sup>" if root_idx else ""
                out.append(f"{prefix}√({body_p})")
                continue
            if cmd in ("text", "mathrm", "mathbf", "mathit", "operatorname", "boldsymbol"):
                body, i = _extract_braced(expr, i)
                body_p = _latex_expr_to_pango(body)
                if cmd in ("mathbf", "boldsymbol"):
                    out.append(f"<b>{body_p}</b>")
                else:
                    out.append(body_p)
                continue
            if cmd == "vec":
                body, i = _extract_braced(expr, i)
                out.append(f"{_latex_expr_to_pango(body)}⃗")
                continue
            if cmd == "hat":
                body, i = _extract_braced(expr, i)
                out.append(f"{_latex_expr_to_pango(body)}̂")
                continue
            if cmd in ("bar", "overline"):
                body, i = _extract_braced(expr, i)
                out.append(f"{_latex_expr_to_pango(body)}̄")
                continue
            if cmd == "quad":
                out.append("  ")
                continue
            if cmd == "qquad":
                out.append("    ")
                continue
            if cmd in _LATEX_SYMBOLS:
                out.append(html.escape(_LATEX_SYMBOLS[cmd]))
                continue
            out.append(html.escape(cmd))
            continue

        if ch == "^":
            grp, i = _extract_braced(expr, i + 1)
            if grp.strip() in (r"\circ", "°"):
                out.append("°")
            else:
                out.append(f"<sup>{_latex_expr_to_pango(grp)}</sup>")
            continue

        if ch == "_":
            grp, i = _extract_braced(expr, i + 1)
            out.append(f"<sub>{_latex_expr_to_pango(grp)}</sub>")
            continue

        if ch in ("$", "{", "}"):
            i += 1
            continue

        out.append(html.escape(ch))
        i += 1

    return "".join(out)


def render_latex_to_pango(text: str) -> str:
    r"""Render mixed prose and LaTeX math ($...$, $$...$$, \(...\), \[...\]) to valid GTK3 Pango markup."""
    raw = str(text or "")
    # Normalize $...$, \[...\], \(...\) and convert everything cleanly
    cleaned = raw.replace("$$", "$")
    return _latex_expr_to_pango(cleaned)


def generate_study_quiz(
    paths: AppPaths,
    config: dict[str, Any],
    topic: str,
    *,
    poster_fn: Any | None = None,
) -> tuple[list[dict[str, Any]] | None, str]:
    """Use configured AI API keys (via llm.py) to generate 3 conceptual MCQ questions on topic."""
    cleaned = " ".join(str(topic or "").strip().split())
    if not cleaned:
        return None, "Please enter the topic or subject you studied."

    system_prompt = (
        "You are a strict exam tutor verifying whether a student actually learned a topic. "
        "Return ONLY valid JSON with no markdown prose. Schema:\n"
        '{"questions": [{"q": "Question text", "options": ["A) ...", "B) ...", "C) ...", "D) ..."], '
        '"correct": "A", "explanation": "Short reason"}]}\n'
        "Generate exactly 3 distinct, non-trivial conceptual or problem-solving questions. "
        'Each "correct" value MUST be a single uppercase letter: "A", "B", "C", or "D".'
    )
    user_prompt = f"Topic/Subject studied: {cleaned}\nGenerate 3 verification questions now."

    data, source = chat_json_failover(
        paths,
        config,
        system_prompt,
        user_prompt,
        max_tokens=800,
        poster_fn=poster_fn,
    )
    if not data or not isinstance(data.get("questions"), list):
        return None, "Could not reach an AI provider. Check your API keys in Settings → AI Providers."

    valid: list[dict[str, Any]] = []
    for item in data["questions"]:
        if not isinstance(item, dict):
            continue
        q_text = str(item.get("q", "")).strip()
        opts = item.get("options", [])
        corr = str(item.get("correct", "")).strip().upper()[:1]
        if not q_text or not isinstance(opts, list) or len(opts) < 4 or corr not in ("A", "B", "C", "D"):
            continue
        valid.append({
            "q": q_text,
            "options": [str(o).strip() for o in opts[:4]],
            "correct": corr,
            "explanation": str(item.get("explanation", "")).strip(),
        })
        if len(valid) == 3:
            break

    if len(valid) < 3:
        return None, "AI returned an incomplete quiz. Try again or refine the topic name."
    return valid, source


def grade_study_quiz(
    questions: list[dict[str, Any]],
    selected_answers: list[str],
) -> tuple[int, int, bool]:
    """Grade 3 quiz answers. Failing >= 2 questions forces return to Study Mode (passed=False)."""
    total = len(questions)
    correct = 0
    for idx, q in enumerate(questions):
        expected = str(q.get("correct", "")).strip().upper()[:1]
        chosen = str(selected_answers[idx] if idx < len(selected_answers) else "").strip().upper()[:1]
        if expected and chosen == expected:
            correct += 1
    failed = total - correct
    passed = failed < 2
    return correct, failed, passed


# ---------------------------------------------------------------------------
# Persistent Timer State
# ---------------------------------------------------------------------------

def default_timer_state(study_cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    mins = int((study_cfg or {}).get("timer_minutes", 45))
    secs = int((study_cfg or {}).get("timer_seconds", 0))
    total = max(1, mins * 60 + secs)
    return {
        "running": False,
        "duration_sec": total,
        "remaining_sec": total,
        "end_epoch": 0.0,
        "alarm_ringing": False,
    }


def load_timer_state(paths: AppPaths, study_cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    default = default_timer_state(study_cfg)
    raw = read_json_safe(paths.study_timer_file, default)
    state = {
        "running": bool(raw.get("running", False)),
        "duration_sec": max(1, int(raw.get("duration_sec", default["duration_sec"]))),
        "remaining_sec": max(0, int(raw.get("remaining_sec", default["remaining_sec"]))),
        "end_epoch": float(raw.get("end_epoch", 0.0)),
        "alarm_ringing": bool(raw.get("alarm_ringing", False)),
    }
    if state["running"]:
        rem = max(0, int(round(state["end_epoch"] - time.time())))
        state["remaining_sec"] = rem
    return state


def save_timer_state(paths: AppPaths, state: dict[str, Any]) -> bool:
    return write_json_atomic(paths.study_timer_file, state, fsync=False)


def start_timer(paths: AppPaths, duration_sec: int | None = None) -> dict[str, Any]:
    state = load_timer_state(paths)
    if duration_sec is not None:
        total = max(1, int(duration_sec))
        state["duration_sec"] = total
        state["remaining_sec"] = total
    elif state["remaining_sec"] <= 0:
        state["remaining_sec"] = state["duration_sec"]
    state["running"] = True
    state["alarm_ringing"] = False
    state["end_epoch"] = round(time.time() + state["remaining_sec"], 3)
    save_timer_state(paths, state)
    return state


def pause_timer(paths: AppPaths) -> dict[str, Any]:
    state = load_timer_state(paths)
    if state["running"]:
        state["remaining_sec"] = max(0, int(round(state["end_epoch"] - time.time())))
        state["running"] = False
        state["end_epoch"] = 0.0
        save_timer_state(paths, state)
    return state


def reset_timer(paths: AppPaths, duration_sec: int | None = None) -> dict[str, Any]:
    state = load_timer_state(paths)
    total = max(1, int(duration_sec)) if duration_sec is not None else state["duration_sec"]
    new_state = {
        "running": False,
        "duration_sec": total,
        "remaining_sec": total,
        "end_epoch": 0.0,
        "alarm_ringing": False,
    }
    save_timer_state(paths, new_state)
    return new_state


def check_timer_finished(paths: AppPaths) -> bool:
    """Return True exactly once when a running timer hits 00:00."""
    state = load_timer_state(paths)
    if state["running"] and time.time() >= state["end_epoch"]:
        completed_sec = max(0, int(state.get("duration_sec", 0)))
        state["running"] = False
        state["remaining_sec"] = 0
        state["end_epoch"] = 0.0
        state["alarm_ringing"] = True
        save_timer_state(paths, state)
        if completed_sec >= 30:
            try:
                from .study_stats import record_study_minutes

                record_study_minutes(paths, round(completed_sec / 60.0, 1))
            except Exception:
                pass
        return True
    return False


# ---------------------------------------------------------------------------
# X11 Focused Study App Guard
# ---------------------------------------------------------------------------

def _read_proc_identity(pid: int) -> tuple[str, str]:
    comm = ""
    cmdline = ""
    try:
        comm = Path(f"/proc/{pid}/comm").read_text(encoding="utf-8", errors="ignore").strip().lower()
    except OSError:
        pass
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
        cmdline = raw.replace(b"\x00", b" ").decode("utf-8", errors="ignore").strip().lower()
    except OSError:
        pass
    return comm, cmdline


def is_process_allowed(
    comm: str,
    cmdline: str,
    wm_class: str = "",
    allowed_apps: list[str] | tuple[str, ...] | None = None,
) -> bool:
    """Return True if process is a core desktop service, dashboard widget, or allowed study app."""
    c_low = (comm or "").strip().lower()
    cmd_low = (cmdline or "").strip().lower()
    cls_low = (wm_class or "").strip().lower()

    if c_low in SYSTEM_SAFE_PROCESSES:
        return True
    if any(tok in cmd_low or tok in c_low for tok in DASHBOARD_PROC_TOKENS):
        return True

    allow_list = [str(a).strip().lower() for a in (allowed_apps or DEFAULT_ALLOWED_APPS) if str(a).strip()]
    exe_base = ""
    if cmd_low:
        first_arg = cmd_low.split(" ", 1)[0]
        exe_base = Path(first_arg).name.lower()

    for app in allow_list:
        if app in c_low or app in exe_base or app in cls_low:
            return True
        if f"/{app}" in cmd_low or f" {app}" in cmd_low or cmd_low.startswith(app):
            return True
    return False


_FOCUS_GUARD_SESSION: dict[str, Any] = {
    "active": False,
    "started_mono": 0.0,
    "pre_existing_pids": set(),
    "grace_notified": False,
}


def reset_focus_guard_session() -> None:
    """Call when Focus Mode turns OFF so the next session gets a fresh 5-min save grace period."""
    _FOCUS_GUARD_SESSION["active"] = False
    _FOCUS_GUARD_SESSION["started_mono"] = 0.0
    _FOCUS_GUARD_SESSION["pre_existing_pids"] = set()
    _FOCUS_GUARD_SESSION["grace_notified"] = False


def _list_x11_windows() -> list[tuple[str, int, str, bool]]:
    """Return list of (win_id_hex, pid, wm_class, is_hidden) for normal desktop client windows."""
    results: list[tuple[str, int, str, bool]] = []
    xprop = shutil.which("xprop")
    if xprop:
        try:
            out = subprocess.check_output(
                [xprop, "-root", "_NET_CLIENT_LIST"],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=1.5,
            )
        except (OSError, subprocess.SubprocessError):
            out = ""
        win_ids = re.findall(r"0x[0-9a-fA-F]+", out)
        for wid in win_ids:
            try:
                info = subprocess.check_output(
                    [xprop, "-id", wid, "_NET_WM_PID", "_NET_WM_WINDOW_TYPE", "_NET_WM_STATE", "WM_CLASS"],
                    text=True,
                    stderr=subprocess.DEVNULL,
                    timeout=1.0,
                )
            except (OSError, subprocess.SubprocessError):
                continue
            if any(
                wt in info
                for wt in (
                    "_NET_WM_WINDOW_TYPE_DESKTOP",
                    "_NET_WM_WINDOW_TYPE_DOCK",
                    "_NET_WM_WINDOW_TYPE_NOTIFICATION",
                    "_NET_WM_WINDOW_TYPE_SPLASH",
                )
            ):
                continue
            pid_m = re.search(r"_NET_WM_PID\(CARDINAL\)\s*=\s*(\d+)", info)
            if not pid_m:
                continue
            pid = int(pid_m.group(1))
            cls_m = re.search(r"WM_CLASS\(STRING\)\s*=\s*(.+)", info)
            wm_class = cls_m.group(1) if cls_m else ""
            is_hidden = "_NET_WM_STATE_HIDDEN" in info
            results.append((wid, pid, wm_class, is_hidden))
        return results

    wmctrl = shutil.which("wmctrl")
    if wmctrl:
        try:
            out = subprocess.check_output([wmctrl, "-lp"], text=True, stderr=subprocess.DEVNULL, timeout=1.5)
        except (OSError, subprocess.SubprocessError):
            return results
        for line in out.splitlines():
            parts = line.split(None, 4)
            if len(parts) >= 3 and parts[2].isdigit():
                results.append((parts[0], int(parts[2]), parts[4] if len(parts) >= 5 else "", False))
    return results


def _minimize_x11_window(wid: str) -> bool:
    """Non-destructively minimize/hide a window (NEVER kills or terminates the process)."""
    xdotool = shutil.which("xdotool")
    if xdotool:
        try:
            subprocess.run([xdotool, "windowminimize", wid], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1.0)
            return True
        except (OSError, subprocess.SubprocessError):
            pass
    wmctrl = shutil.which("wmctrl")
    if wmctrl:
        try:
            subprocess.run([wmctrl, "-ir", wid, "-b", "add,hidden"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1.0)
            return True
        except (OSError, subprocess.SubprocessError):
            pass
    return False


def enforce_focus_window_guard(study_cfg: dict[str, Any], ends_at: str = "") -> list[str]:
    """Non-destructively minimize non-allowed GUI windows during Study Mode (0% risk of data loss).

    - Apps already open when Study Mode begins receive a 5-minute Save Grace Period.
    - After the grace period (or immediately for newly launched apps), blocked windows are
      minimized/hidden instead of killed, preserving all unsaved work in VS Code, Blender, Godot, etc.
    """
    allowed = study_cfg.get("allowed_apps", list(DEFAULT_ALLOWED_APPS))
    grace_sec = max(0, int(study_cfg.get("grace_period_sec", 300)))
    blocked: list[str] = []
    my_pid = os.getpid()
    notify = shutil.which("notify-send")
    now_m = time.monotonic()

    windows = _list_x11_windows()

    # Detect transition into Focus Mode -> snapshot already-open non-allowed apps for 5-min grace period
    if not _FOCUS_GUARD_SESSION["active"]:
        _FOCUS_GUARD_SESSION["active"] = True
        _FOCUS_GUARD_SESSION["started_mono"] = now_m
        pre_pids: set[int] = set()
        pre_names: list[str] = []
        for _wid, pid, wm_class, _hidden in windows:
            if pid <= 1 or pid == my_pid:
                continue
            comm, cmdline = _read_proc_identity(pid)
            if (comm or cmdline) and not is_process_allowed(comm, cmdline, wm_class=wm_class, allowed_apps=allowed):
                pre_pids.add(pid)
                name = comm or Path(cmdline.split(" ", 1)[0]).name or "App"
                if name not in pre_names:
                    pre_names.append(name)
        _FOCUS_GUARD_SESSION["pre_existing_pids"] = pre_pids
        _FOCUS_GUARD_SESSION["grace_notified"] = True
        if pre_names and grace_sec > 0 and notify:
            mins_g = max(1, round(grace_sec / 60))
            listed = ", ".join(pre_names[:4])
            try:
                subprocess.Popen(
                    [
                        notify, "-u", "normal",
                        "Study Mode Starting — Save Your Work",
                        f"{mins_g}-min grace period to save ({listed}). They will be minimized afterward (never killed).",
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except OSError:
                pass

    in_grace = (now_m - float(_FOCUS_GUARD_SESSION["started_mono"])) < grace_sec
    pre_existing: set[int] = _FOCUS_GUARD_SESSION["pre_existing_pids"]

    for wid, pid, wm_class, is_hidden in windows:
        if pid <= 1 or pid == my_pid or is_hidden:
            continue
        comm, cmdline = _read_proc_identity(pid)
        if not comm and not cmdline:
            continue
        if is_process_allowed(comm, cmdline, wm_class=wm_class, allowed_apps=allowed):
            continue
        # Respect 5-min save grace period for apps that were already open before Study Mode started
        if in_grace and pid in pre_existing:
            continue

        app_label = comm or Path(cmdline.split(" ", 1)[0]).name or "App"
        if _minimize_x11_window(wid):
            blocked.append(app_label)
            last_n = _LAST_NOTIFY_BY_APP.get(app_label, 0.0)
            if notify and (now_m - last_n) >= 12.0:
                _LAST_NOTIFY_BY_APP[app_label] = now_m
                until_txt = f" until {format_time_12h(ends_at)}" if ends_at and ends_at != "Manual" else ""
                try:
                    subprocess.Popen(
                        [notify, "-u", "normal", "Study Focus Active", f"Minimized '{app_label}'{until_txt} (unsaved work kept safe)."],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                except OSError:
                    pass
    return blocked


# ---------------------------------------------------------------------------
# Localhost HTTP Sync Server for Brave Violentmonkey
# ---------------------------------------------------------------------------

def build_study_status_payload(paths: AppPaths) -> dict[str, Any]:
    cfg = load_config(paths)
    study_cfg = cfg.get("study", {})
    if not isinstance(study_cfg, dict):
        study_cfg = {}
    state = load_study_state(paths)
    active, reason, ends_at = is_study_focus_active(study_cfg, study_state=state)
    active_br = get_active_break(state)
    return {
        "focus_active": active,
        "on_break": active_br is not None,
        "reason": reason,
        "ends_at": ends_at,
        "schedule_enabled": bool(study_cfg.get("schedule_enabled", True)),
        "focus_manual_active": bool(study_cfg.get("focus_manual_active", False)),
        "timetable": study_cfg.get("timetable", {}),
        "breaks_today": state.get("breaks", []),
        "break_quota_used_min": total_break_minutes_today(state),
        "break_quota_max_min": MAX_DAILY_BREAK_MIN,
        "early_finished_slots": state.get("early_finished_slots", []),
        "youtube_whitelist": study_cfg.get("youtube_whitelist", []),
        "server_epoch": round(time.time(), 3),
        "server_time": datetime.now().isoformat(timespec="seconds"),
    }


def start_study_sync_server(
    paths: AppPaths,
    port: int = 17420,
    payload_fn: Callable[[AppPaths], dict[str, Any]] = build_study_status_payload,
) -> ThreadingHTTPServer | None:
    """Start a zero-CPU-when-idle localhost JSON server for Brave Violentmonkey sync."""

    class _StudyHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            if self.path.split("?", 1)[0] not in ("/study-status", "/status.json", "/"):
                self.send_response(404)
                self.end_headers()
                return
            try:
                body = json.dumps(payload_fn(paths), ensure_ascii=False).encode("utf-8")
            except Exception:  # noqa: BLE001
                body = b'{"focus_active": false}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _fmt: str, *_args: Any) -> None:
            return

    class _ReusableServer(ThreadingHTTPServer):
        allow_reuse_address = True
        daemon_threads = True

    try:
        server = _ReusableServer(("127.0.0.1", int(port)), _StudyHandler)
    except OSError:
        return None

    t = threading.Thread(target=server.serve_forever, name="study-sync-http", daemon=True)
    t.start()
    return server
