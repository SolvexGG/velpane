"""Standalone Study Timer, 12h AM/PM Weekly Timetable, Anti-Exploit Breaks & AI Early-Finish Overlay.

Launched on demand via ~/.local/bin/dashboard-study (bind to Ctrl+Shift+S).
- --toggle: if already open, closes cleanly; if closed, opens and focuses.
- Feature 1 (Simple Timer): Presets + custom Min/Sec countdown; runs independently alongside
  Focus Mode and rings the configurable loud alarm on 00:00.
- Feature 2 (Focused Study Session): 12-hour AM/PM weekly timetable (Mon-Sun), anti-exploit
  multiple breaks (<= 60m each, <= 180m net/day), and Finish Study Early (3-question AI quiz
  using your configured API keys, or Urgent Exit that moves the topic to Agenda Backlog).
"""

from __future__ import annotations

import argparse
import fcntl
import math
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import AppPaths, hex_to_rgb, load_config, save_config
from .coaching_overlay import COACHING_EXTRA_CSS, CoachingCardController
from .modules.study_stats import (
    build_weekly_stats,
    format_duration_short,
    record_study_minutes,
)
from .modules.agenda import (
    add_task,
    build_agenda_snapshot,
    edit_task,
    remove_task,
    toggle_task,
)
from .modules.diary import (
    ratios_to_screen_pos,
    screen_pos_to_ratios,
    snap_to_nearest_zone,
)
from .modules.study import (
    DAY_KEYS,
    DAY_LABELS,
    MAX_DAILY_BREAK_MIN,
    MAX_SINGLE_BREAK_MIN,
    add_study_break,
    check_timer_finished,
    enforce_focus_window_guard,
    extend_focus_slot,
    format_time_12h,
    generate_study_quiz,
    get_current_focus_slot_key,
    grade_study_quiz,
    hhmm_to_12h_parts,
    is_quiz_locked_for_slot,
    is_slot_early_finished,
    is_study_focus_active,
    load_study_state,
    load_timer_state,
    mark_slot_early_finished,
    mark_slot_quiz_failed,
    parts_12h_to_hhmm,
    pause_timer,
    remaining_break_minutes_today,
    remove_study_break,
    render_latex_to_pango,
    reset_focus_guard_session,
    reset_timer,
    resume_early_finished_slot,
    start_study_sync_server,
    start_timer,
    take_break_now,
    total_break_minutes_today,
    urgent_exit_to_backlog,
)
from .sound import play_event_sound
from .themes import derive_surface_colors, get_aura_stops, rgba_css


def _build_study_css(theme: dict[str, Any]) -> bytes:
    s = derive_surface_colors(theme)
    css = f"""
window {{
    background-color: transparent;
}}
.study-inner {{
    padding: 12px 14px;
}}
.study-title {{
    color: {s['accent1']};
    font-family: "Inter", "Ubuntu", "Cantarell", sans-serif;
    font-size: 11px;
    font-weight: 800;
}}
.study-btn {{
    background-color: {rgba_css(s['text'], 0.06)};
    border: 1px solid {rgba_css(s['border'], 0.35)};
    border-radius: 6px;
    color: {s['text']};
    padding: 2px 8px;
    min-height: 22px;
    font-size: 11px;
    font-weight: 600;
}}
.study-btn:hover {{
    background-color: {rgba_css(s['accent1'], 0.24)};
    border-color: {rgba_css(s['accent1'], 0.65)};
    color: #FFFFFF;
}}
.study-mini-btn {{
    background-color: {rgba_css(s['accent1'], 0.20)};
    border: 1px solid {rgba_css(s['accent1'], 0.65)};
    border-radius: 8px;
    color: {s['text']};
    padding: 0;
    min-width: 32px;
    min-height: 32px;
    font-size: 16px;
    font-weight: 800;
}}
.study-mini-btn:hover {{
    background-color: {rgba_css(s['accent1'], 0.36)};
    color: #FFFFFF;
}}
.coach-folder-selected {{
    background-color: transparent;
    border-top: none;
    border-left: none;
    border-right: none;
    border-bottom: 1px dotted {s['accent2']};
    border-radius: 0;
    padding: 0 2px 1px 2px;
    min-height: 0;
    min-width: 0;
    font-size: 10px;
    font-weight: 600;
    color: {s['accent2']};
}}
.coach-folder-selected:hover {{
    color: {s['text']};
    border-bottom-color: {s['text']};
}}
.study-primary-btn {{
    background-color: {rgba_css(s['accent1'], 0.22)};
    border: 1px solid {rgba_css(s['accent1'], 0.70)};
    border-radius: 6px;
    color: #FFFFFF;
    padding: 3px 11px;
    min-height: 24px;
    font-size: 11px;
    font-weight: 700;
}}
.study-primary-btn:hover {{
    background-color: {rgba_css(s['accent1'], 0.38)};
}}
.study-danger-btn {{
    background-color: rgba(248, 113, 113, 0.18);
    border: 1px solid rgba(248, 113, 113, 0.65);
    border-radius: 6px;
    color: #FCA5A5;
    padding: 3px 10px;
    min-height: 24px;
    font-size: 11px;
    font-weight: 700;
}}
.study-danger-btn:hover {{
    background-color: rgba(248, 113, 113, 0.32);
    color: #FFFFFF;
}}
.study-snap-on {{
    background-color: {rgba_css(s['accent2'], 0.26)};
    border-color: {rgba_css(s['accent2'], 0.78)};
    color: {s['text']};
}}
.study-focus-on {{
    background-color: rgba(52, 211, 153, 0.20);
    border: 1px solid rgba(52, 211, 153, 0.70);
    border-radius: 6px;
    color: #6EE7B7;
    padding: 2px 9px;
    font-size: 10px;
    font-weight: 700;
}}
.study-focus-break {{
    background-color: rgba(251, 191, 36, 0.20);
    border: 1px solid rgba(251, 191, 36, 0.65);
    border-radius: 6px;
    color: #FDE68A;
    padding: 2px 9px;
    font-size: 10px;
    font-weight: 700;
}}
.study-focus-off {{
    background-color: {rgba_css(s['text'], 0.06)};
    border: 1px solid {rgba_css(s['border'], 0.32)};
    border-radius: 6px;
    color: {s['muted']};
    padding: 2px 9px;
    font-size: 10px;
    font-weight: 600;
}}
.study-timer-readout {{
    color: {s['text']};
    font-family: "JetBrains Mono", "Ubuntu Mono", monospace;
    font-size: 30px;
    font-weight: 800;
}}
.study-timer-done {{
    color: #FBBF24;
}}
.study-card {{
    background-color: {rgba_css(s['input_bg'], 0.55)};
    border: 1px solid {rgba_css(s['border'], 0.25)};
    border-radius: 10px;
    padding: 9px 11px;
}}
.study-section-lbl {{
    color: {s['accent2']};
    font-size: 10px;
    font-weight: 800;
}}
.study-entry {{
    background-color: {rgba_css(s['input_bg'], 0.90)};
    border: 1px solid {rgba_css(s['border'], 0.40)};
    border-radius: 6px;
    color: {s['text']};
    padding: 2px 6px;
    min-height: 22px;
    font-family: "JetBrains Mono", "Ubuntu Mono", monospace;
    font-size: 11px;
}}
.study-mer-combo button {{
    background-color: {rgba_css(s['text'], 0.07)};
    border: 1px solid {rgba_css(s['border'], 0.35)};
    border-radius: 6px;
    color: {s['text']};
    padding: 1px 5px;
    min-height: 22px;
    font-size: 10px;
    font-weight: 700;
}}
.study-day-lbl {{
    color: {s['text']};
    font-size: 11px;
    font-weight: 700;
}}
.study-quiz-q {{
    color: {s['text']};
    font-size: 11px;
    font-weight: 700;
}}
.study-quiz-opt label {{
    color: {s['text']};
    font-size: 11px;
}}
.study-hint {{
    color: {s['muted']};
    font-size: 10px;
}}
.study-saved {{
    color: #34D399;
    font-size: 10px;
    font-weight: 700;
}}
.study-error {{
    color: #F87171;
    font-size: 10px;
    font-weight: 600;
}}
.study-agenda-hdr {{
    background-color: transparent;
    border: none;
    color: {s['accent1']};
    font-size: 11px;
    font-weight: 800;
    padding: 2px 2px;
}}
.study-agenda-hdr:hover {{
    color: #FFFFFF;
}}
.study-agenda-sub {{
    background-color: transparent;
    border: none;
    color: {s['muted']};
    font-size: 10px;
    font-weight: 700;
    padding: 1px 0px;
}}
.study-agenda-sub:hover {{
    color: {s['text']};
}}
.study-agenda-sub-today {{
    color: {s['accent1']};
}}
.study-agenda-sub-tomorrow {{
    color: {s['accent2']};
}}
.study-agenda-bucket {{
    background-color: {rgba_css(s['accent1'], 0.16)};
    border: 1px solid {rgba_css(s['accent1'], 0.48)};
    border-radius: 5px;
    color: {s['text']};
    padding: 1px 6px;
    min-height: 20px;
    font-size: 10px;
    font-weight: 700;
}}
.study-task-check label {{
    color: {s['text']};
    font-size: 11px;
}}
.study-task-done label {{
    color: {s['muted']};
    font-size: 11px;
}}
.study-icon-btn {{
    background-color: transparent;
    border: none;
    color: {s['muted']};
    padding: 0px 4px;
    min-height: 18px;
    min-width: 18px;
    font-size: 11px;
}}
.study-icon-btn:hover {{
    color: #FFFFFF;
}}
"""
    return (css + COACHING_EXTRA_CSS).encode("utf-8")


def snap_mini_to_edge(
    x: int,
    y: int,
    size: int,
    mon_x: int,
    mon_y: int,
    mon_w: int,
    mon_h: int,
    margin: int = 6,
) -> tuple[int, int, str]:
    """Snap a minimized floating box to the nearest monitor edge and return (x, y, arrow_label)."""
    min_x = mon_x + margin
    max_x = max(min_x, mon_x + mon_w - size - margin)
    min_y = mon_y + margin
    max_y = max(min_y, mon_y + mon_h - size - margin)
    cx = max(min_x, min(max_x, int(x)))
    cy = max(min_y, min(max_y, int(y)))

    dists = {
        "right": (mon_x + mon_w) - (cx + size),
        "left": cx - mon_x,
        "top": cy - mon_y,
        "bottom": (mon_y + mon_h) - (cy + size),
    }
    edge = min(dists, key=lambda k: dists[k])
    if edge == "left":
        return min_x, cy, ">"
    if edge == "top":
        return cx, min_y, "∨"
    if edge == "bottom":
        return cx, max_y, "∧"
    return max_x, cy, "<"


def _rounded_rect(cr: Any, x: float, y: float, w: float, h: float, r: float) -> None:
    r = max(0.0, min(r, w / 2.0, h / 2.0))
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2.0, 0.0)
    cr.arc(x + w - r, y + h - r, r, 0.0, math.pi / 2.0)
    cr.arc(x + r, y + h - r, r, math.pi / 2.0, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3.0 * math.pi / 2.0)
    cr.close_path()


def _signal_existing(pid_file: Path, *, toggle: bool) -> bool:
    try:
        pid = int(pid_file.read_text(encoding="utf-8").strip())
        if pid > 1 and pid != os.getpid():
            os.kill(pid, signal.SIGTERM if toggle else signal.SIGUSR1)
            return True
    except (OSError, ValueError):
        pass
    return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Study Timer & Focused Study Timetable Overlay")
    parser.add_argument("--toggle", action="store_true", help="Close overlay if already open")
    args = parser.parse_args(argv)

    paths = AppPaths.detect()
    paths.ensure_dirs()
    lock_path = paths.runtime_dir / "study_overlay.lock"
    pid_path = paths.runtime_dir / "study_overlay.pid"

    lock_fh = open(lock_path, "w", encoding="utf-8")
    try:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        _signal_existing(pid_path, toggle=bool(args.toggle))
        lock_fh.close()
        return 0

    try:
        pid_path.write_text(str(os.getpid()), encoding="utf-8")
    except OSError:
        pass

    try:
        import cairo  # type: ignore[import-not-found]
        import gi  # type: ignore[import-not-found]

        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        gi.require_version("Pango", "1.0")
        from gi.repository import Gdk, GLib, Gtk, Pango  # type: ignore[import-not-found]
    except (ImportError, ValueError) as exc:
        print(f"GTK3/Cairo unavailable: {exc}", file=sys.stderr)
        lock_fh.close()
        return 1

    config = load_config(paths)
    study_cfg = config.setdefault("study", {})
    if not isinstance(study_cfg, dict):
        study_cfg = {}
        config["study"] = study_cfg

    card_w = max(480, min(720, int(study_cfg.get("width", 520))))
    card_h = max(500, min(690, int(study_cfg.get("height", 610))))
    magnetic_snap = bool(study_cfg.get("magnetic_snap", True))
    pos_rx = float(study_cfg.get("pos_rx", 0.5))
    pos_ry = float(study_cfg.get("pos_ry", 0.5))

    theme_cfg = config.get("theme", {})
    theme_surfaces = derive_surface_colors(theme_cfg)
    theme_stops = get_aura_stops(theme_cfg)
    try:
        provider = Gtk.CssProvider()
        provider.load_from_data(_build_study_css(theme_cfg))
        scr = Gdk.Screen.get_default()
        if scr is not None:
            Gtk.StyleContext.add_provider_for_screen(
                scr, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )
    except Exception as exc:
        print(f"Study CSS warning: {exc}", file=sys.stderr)

    sync_port = int(study_cfg.get("sync_port", 17420))
    local_sync_server = start_study_sync_server(paths, port=sync_port)

    def _make_ampm_combo(initial: str = "PM") -> Gtk.ComboBoxText:
        cb = Gtk.ComboBoxText()
        cb.append("AM", "AM")
        cb.append("PM", "PM")
        cb.set_active_id("AM" if str(initial).upper() == "AM" else "PM")
        cb.get_style_context().add_class("study-mer-combo")
        return cb

    class StudyOverlayWindow(Gtk.Window):
        def __init__(self) -> None:
            super().__init__(type=Gtk.WindowType.TOPLEVEL)
            self.set_title("Velpane Study")
            self.set_decorated(False)
            self.set_resizable(False)
            self.set_skip_taskbar_hint(True)
            self.set_skip_pager_hint(True)
            self.set_keep_above(True)
            self.stick()
            self.set_app_paintable(True)
            self.set_size_request(card_w, card_h)
            self.resize(card_w, card_h)

            screen = self.get_screen()
            vis = screen.get_rgba_visual()
            if vis is not None and screen.is_composited():
                self.set_visual(vis)

            self._magnetic_snap = magnetic_snap
            self._pos_rx = pos_rx
            self._pos_ry = pos_ry
            self._dragging = False
            self._drag_off_x = 0
            self._drag_off_y = 0
            self._move_anim_id: int | None = None
            self._tick_id: int | None = None
            self._status_timer_id: int | None = None
            self._day_widgets: dict[
                str,
                tuple[Gtk.CheckButton, Gtk.Entry, Gtk.ComboBoxText, Gtk.Entry, Gtk.ComboBoxText],
            ] = {}
            self._quiz_questions: list[dict[str, Any]] = []
            self._quiz_radios: list[list[tuple[str, Gtk.RadioButton]]] = []
            self._quiz_loading = False
            self._finish_panel_open = False
            self._agenda_expanded: bool = bool(study_cfg.get("agenda_expanded", True))
            self._agenda_show_add: bool = False
            self._agenda_add_bucket: str = "today"
            self._agenda_editing_id: int | None = None
            self._agenda_today_exp: bool = True
            self._agenda_tomorrow_exp: bool = True
            self._agenda_backlog_exp: bool = False

            self.add_events(
                Gdk.EventMask.BUTTON_PRESS_MASK
                | Gdk.EventMask.BUTTON_RELEASE_MASK
                | Gdk.EventMask.POINTER_MOTION_MASK
            )
            self.connect("draw", self._on_draw)
            self.connect("key-press-event", self._on_key_press)
            self.connect("button-press-event", self._on_button_press)
            self.connect("motion-notify-event", self._on_motion)
            self.connect("button-release-event", self._on_button_release)
            self.connect("destroy", self._on_destroy)

            self._minimized: bool = False
            self._saved_geom: tuple[int, int, int, int] | None = None

            root_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            self.add(root_box)

            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            outer.get_style_context().add_class("study-inner")
            self._full_box = outer
            root_box.pack_start(outer, True, True, 0)

            self._mini_dragging: bool = False
            self._mini_dragged: bool = False
            self._mini_press_root: tuple[float, float] = (0.0, 0.0)
            self._mini_press_win: tuple[int, int] = (0, 0)

            mini_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            mini_box.set_border_width(6)
            mini_box.set_no_show_all(True)
            mini_expand_btn = Gtk.Button(label="<")
            mini_expand_btn.set_tooltip_text("Click to expand Study Mode · Drag to any screen edge")
            mini_expand_btn.get_style_context().add_class("study-mini-btn")
            mini_expand_btn.add_events(
                Gdk.EventMask.BUTTON_PRESS_MASK
                | Gdk.EventMask.POINTER_MOTION_MASK
                | Gdk.EventMask.BUTTON_RELEASE_MASK
            )
            mini_expand_btn.connect("button-press-event", self._on_mini_press)
            mini_expand_btn.connect("motion-notify-event", self._on_mini_motion)
            mini_expand_btn.connect("button-release-event", self._on_mini_release)
            mini_box.pack_start(mini_expand_btn, True, True, 0)
            self._mini_expand_btn = mini_expand_btn
            self._mini_box = mini_box
            root_box.pack_start(mini_box, True, True, 0)

            # Header
            hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            title = Gtk.Label(label="STUDY & FOCUS")
            title.get_style_context().add_class("study-title")

            self.focus_badge = Gtk.Label(label="○ FOCUS OFF")
            self.focus_badge.get_style_context().add_class("study-focus-off")

            self.snap_btn = Gtk.Button(label="⊞")
            self.snap_btn.get_style_context().add_class("study-btn")
            self.snap_btn.connect("clicked", self._on_toggle_snap)
            self._sync_snap_btn_style()

            close_btn = Gtk.Button(label="×")
            close_btn.set_tooltip_text("Close")
            close_btn.get_style_context().add_class("study-btn")
            close_btn.connect("clicked", lambda *_: Gtk.main_quit())

            hdr.pack_start(title, False, False, 0)
            hdr.pack_start(self.focus_badge, False, False, 4)
            min_btn = Gtk.Button(label="—")
            min_btn.set_tooltip_text("Minimize to compact tab")
            min_btn.get_style_context().add_class("study-btn")
            min_btn.connect("clicked", self._on_toggle_minimize)

            hdr.pack_end(close_btn, False, False, 0)
            hdr.pack_end(min_btn, False, False, 0)
            hdr.pack_end(self.snap_btn, False, False, 0)
            outer.pack_start(hdr, False, False, 0)

            # Scrollable body so all 4 cards always fit cleanly on 1366x768
            sc = Gtk.ScrolledWindow()
            sc.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            sc.add(body)
            outer.pack_start(sc, True, True, 0)

            # --- CARD 1: SIMPLE TIMER (works independently alongside Focus Mode) ---
            timer_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            timer_card.get_style_context().add_class("study-card")

            t_top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            t_lbl = Gtk.Label(label="STUDY TIMER")
            t_lbl.get_style_context().add_class("study-section-lbl")
            t_top.pack_start(t_lbl, False, False, 0)

            preset_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            for mins in (15, 25, 45, 60, 90):
                pb = Gtk.Button(label=f"{mins}m")
                pb.get_style_context().add_class("study-btn")
                pb.connect("clicked", self._on_preset_timer, mins)
                preset_box.pack_start(pb, False, False, 0)
            t_top.pack_end(preset_box, False, False, 0)
            timer_card.pack_start(t_top, False, False, 0)

            self.timer_readout = Gtk.Label(label="45:00")
            self.timer_readout.get_style_context().add_class("study-timer-readout")
            timer_card.pack_start(self.timer_readout, False, False, 0)

            ctrl_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            self.min_entry = Gtk.Entry()
            self.min_entry.set_width_chars(3)
            self.min_entry.set_text(str(int(study_cfg.get("timer_minutes", 45))))
            self.min_entry.set_tooltip_text("Minutes")
            self.min_entry.get_style_context().add_class("study-entry")
            self.min_entry.connect("activate", self._on_set_custom_timer)

            colon = Gtk.Label(label=":")
            colon.get_style_context().add_class("study-day-lbl")

            self.sec_entry = Gtk.Entry()
            self.sec_entry.set_width_chars(3)
            self.sec_entry.set_text(f"{int(study_cfg.get('timer_seconds', 0)):02d}")
            self.sec_entry.set_tooltip_text("Seconds")
            self.sec_entry.get_style_context().add_class("study-entry")
            self.sec_entry.connect("activate", self._on_set_custom_timer)

            set_btn = Gtk.Button(label="Set")
            set_btn.get_style_context().add_class("study-btn")
            set_btn.connect("clicked", self._on_set_custom_timer)

            self.start_btn = Gtk.Button(label="Start")
            self.start_btn.get_style_context().add_class("study-primary-btn")
            self.start_btn.connect("clicked", self._on_start_pause_timer)

            reset_btn = Gtk.Button(label="Reset")
            reset_btn.get_style_context().add_class("study-btn")
            reset_btn.connect("clicked", self._on_reset_timer)

            ring_btn = Gtk.Button(label="🔔")
            ring_btn.set_tooltip_text("Test alarm")
            ring_btn.get_style_context().add_class("study-btn")
            ring_btn.connect("clicked", lambda *_: play_event_sound(paths, config, "alarm", force=True))

            ctrl_row.pack_start(self.min_entry, False, False, 0)
            ctrl_row.pack_start(colon, False, False, 0)
            ctrl_row.pack_start(self.sec_entry, False, False, 0)
            ctrl_row.pack_start(set_btn, False, False, 0)
            ctrl_row.pack_end(ring_btn, False, False, 0)
            ctrl_row.pack_end(reset_btn, False, False, 0)
            ctrl_row.pack_end(self.start_btn, False, False, 0)
            timer_card.pack_start(ctrl_row, False, False, 0)
            body.pack_start(timer_card, False, False, 0)

            # --- CARD 1B: STUDY STREAK & WEEKLY HOURS MINI-CHART (Cairo, 0 MB idle RAM) ---
            stats_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            stats_card.get_style_context().add_class("study-card")

            st_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            st_lbl = Gtk.Label(label="WEEKLY STUDY")
            st_lbl.get_style_context().add_class("study-section-lbl")
            self.streak_lbl = Gtk.Label(label="○ 0d streak")
            self.streak_lbl.get_style_context().add_class("study-hint")
            self.week_total_lbl = Gtk.Label(label="7d: 0m")
            self.week_total_lbl.get_style_context().add_class("study-hint")

            quick_log_btn = Gtk.Button(label="+30m")
            quick_log_btn.set_tooltip_text("Log 30 minutes of offline study to today's bar")
            quick_log_btn.get_style_context().add_class("study-btn")
            quick_log_btn.connect("clicked", self._on_quick_log_study, 30.0)

            st_hdr.pack_start(st_lbl, False, False, 0)
            st_hdr.pack_start(self.streak_lbl, False, False, 4)
            st_hdr.pack_end(quick_log_btn, False, False, 0)
            st_hdr.pack_end(self.week_total_lbl, False, False, 4)
            stats_card.pack_start(st_hdr, False, False, 0)

            self._weekly_stats: dict[str, Any] = build_weekly_stats(paths)
            self.weekly_chart = Gtk.DrawingArea()
            self.weekly_chart.set_size_request(-1, 74)
            self.weekly_chart.connect("draw", self._on_draw_weekly_chart)
            stats_card.pack_start(self.weekly_chart, False, False, 0)
            self._sync_weekly_labels()
            body.pack_start(stats_card, False, False, 0)

            # --- CARD 2: FINISH STUDY EARLY (AI 3-QUESTION GATE & URGENT BACKLOG EXIT) ---
            self.early_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            self.early_card.get_style_context().add_class("study-card")

            e_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            e_lbl = Gtk.Label(label="FINISH STUDY EARLY")
            e_lbl.get_style_context().add_class("study-section-lbl")
            self.finish_early_btn = Gtk.Button(label="Finish Study Before Time…")
            self.finish_early_btn.get_style_context().add_class("study-btn")
            self.finish_early_btn.connect("clicked", self._on_toggle_finish_panel)

            self.resume_session_btn = Gtk.Button(label="Resume Study Session")
            self.resume_session_btn.set_tooltip_text(
                "Re-enter Study Mode for the remaining scheduled time and clear your backlog"
            )
            self.resume_session_btn.get_style_context().add_class("study-primary-btn")
            self.resume_session_btn.set_no_show_all(True)
            self.resume_session_btn.connect("clicked", self._on_resume_session)

            e_hdr.pack_start(e_lbl, True, True, 0)
            e_hdr.pack_end(self.resume_session_btn, False, False, 0)
            e_hdr.pack_end(self.finish_early_btn, False, False, 0)
            self.early_card.pack_start(e_hdr, False, False, 0)

            # Compact today-only extension row (visible when scheduled Focus Mode is active)
            self.extend_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            self.extend_row.set_no_show_all(True)
            ext_lbl = Gtk.Label(label="Extend today:")
            ext_lbl.get_style_context().add_class("study-hint")
            self.extend_row.pack_start(ext_lbl, False, False, 0)
            for mins_val, btn_txt in ((15, "+15m"), (30, "+30m"), (60, "+1h")):
                eb = Gtk.Button(label=btn_txt)
                eb.get_style_context().add_class("study-btn")
                eb.set_tooltip_text(f"Extend today's active study block by {btn_txt} (does not alter weekly timetable)")
                eb.connect("clicked", self._on_extend_quick, mins_val)
                self.extend_row.pack_start(eb, False, False, 0)

            self.extend_time_entry = Gtk.Entry()
            self.extend_time_entry.set_width_chars(5)
            self.extend_time_entry.set_placeholder_text("11:00")
            self.extend_time_entry.get_style_context().add_class("study-entry")
            self.extend_time_entry.connect("activate", self._on_extend_custom)

            self.extend_ampm_combo = Gtk.ComboBoxText()
            self.extend_ampm_combo.append_text("AM")
            self.extend_ampm_combo.append_text("PM")
            self.extend_ampm_combo.set_active(1)

            ext_set_btn = Gtk.Button(label="Until")
            ext_set_btn.get_style_context().add_class("study-btn")
            ext_set_btn.set_tooltip_text("Extend today's active session until this 12h time (cannot shorten)")
            ext_set_btn.connect("clicked", self._on_extend_custom)

            self.extend_row.pack_end(ext_set_btn, False, False, 0)
            self.extend_row.pack_end(self.extend_ampm_combo, False, False, 0)
            self.extend_row.pack_end(self.extend_time_entry, False, False, 0)
            self.early_card.pack_start(self.extend_row, False, False, 0)

            self.finish_panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            self.finish_panel.set_no_show_all(True)

            topic_lbl = Gtk.Label(label="What topic or subject did you learn?")
            topic_lbl.set_xalign(0.0)
            topic_lbl.get_style_context().add_class("study-hint")
            self.topic_entry = Gtk.Entry()
            self.topic_entry.set_placeholder_text("e.g. Rotational Motion - Moment of Inertia")
            self.topic_entry.get_style_context().add_class("study-entry")
            self.topic_entry.connect("activate", self._on_start_ai_quiz)

            f_btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            self.quiz_start_btn = Gtk.Button(label="Verify with 3 AI Questions")
            self.quiz_start_btn.get_style_context().add_class("study-primary-btn")
            self.quiz_start_btn.connect("clicked", self._on_start_ai_quiz)

            self.urgent_btn = Gtk.Button(label="Urgent Exit → Agenda Backlog")
            self.urgent_btn.set_tooltip_text("Adds this topic to your Agenda Backlog and exits Study Mode immediately")
            self.urgent_btn.get_style_context().add_class("study-danger-btn")
            self.urgent_btn.connect("clicked", self._on_urgent_exit)

            f_btn_row.pack_start(self.quiz_start_btn, True, True, 0)
            f_btn_row.pack_end(self.urgent_btn, False, False, 0)

            self.quiz_status_lbl = Gtk.Label(label="")
            self.quiz_status_lbl.set_xalign(0.0)
            self.quiz_status_lbl.set_line_wrap(True)
            self.quiz_status_lbl.get_style_context().add_class("study-hint")

            self.quiz_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)

            self.finish_panel.pack_start(topic_lbl, False, False, 0)
            self.finish_panel.pack_start(self.topic_entry, False, False, 0)
            self.finish_panel.pack_start(f_btn_row, False, False, 0)
            self.finish_panel.pack_start(self.quiz_status_lbl, False, False, 0)
            self.finish_panel.pack_start(self.quiz_box, False, False, 0)
            self.early_card.pack_start(self.finish_panel, False, False, 0)
            body.pack_start(self.early_card, False, False, 0)

            # --- CARD 3: STUDY BREAKS (MAX 60m EACH, MAX 180m/DAY) ---
            brk_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            brk_card.get_style_context().add_class("study-card")

            b_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            b_lbl = Gtk.Label(label="STUDY BREAKS")
            b_lbl.get_style_context().add_class("study-section-lbl")
            self.brk_quota_lbl = Gtk.Label(label="0 / 180 min used")
            self.brk_quota_lbl.get_style_context().add_class("study-hint")
            b_hdr.pack_start(b_lbl, True, True, 0)
            b_hdr.pack_end(self.brk_quota_lbl, False, False, 0)
            brk_card.pack_start(b_hdr, False, False, 0)

            quick_b_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            qb_lbl = Gtk.Label(label="Break Now:")
            qb_lbl.get_style_context().add_class("study-hint")
            quick_b_row.pack_start(qb_lbl, False, False, 0)
            for bmin in (15, 30, 45, 60):
                qb = Gtk.Button(label=f"+{bmin}m")
                qb.get_style_context().add_class("study-btn")
                qb.connect("clicked", self._on_quick_break, bmin)
                quick_b_row.pack_start(qb, False, False, 0)
            brk_card.pack_start(quick_b_row, False, False, 0)

            plan_b_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            pb_lbl = Gtk.Label(label="Plan:")
            pb_lbl.get_style_context().add_class("study-hint")
            self.brk_start_entry = Gtk.Entry()
            self.brk_start_entry.set_width_chars(5)
            self.brk_start_entry.set_text("5:00")
            self.brk_start_entry.set_tooltip_text("Break start time")
            self.brk_start_entry.get_style_context().add_class("study-entry")
            self.brk_mer_combo = _make_ampm_combo("PM")

            dur_lbl = Gtk.Label(label="for")
            dur_lbl.get_style_context().add_class("study-hint")
            self.brk_dur_entry = Gtk.Entry()
            self.brk_dur_entry.set_width_chars(3)
            self.brk_dur_entry.set_text("30")
            self.brk_dur_entry.set_tooltip_text("Minutes")
            self.brk_dur_entry.get_style_context().add_class("study-entry")
            min_lbl = Gtk.Label(label="min")
            min_lbl.get_style_context().add_class("study-hint")

            add_brk_btn = Gtk.Button(label="+ Add Break")
            add_brk_btn.get_style_context().add_class("study-btn")
            add_brk_btn.connect("clicked", self._on_add_planned_break)

            plan_b_row.pack_start(pb_lbl, False, False, 0)
            plan_b_row.pack_start(self.brk_start_entry, False, False, 0)
            plan_b_row.pack_start(self.brk_mer_combo, False, False, 0)
            plan_b_row.pack_start(dur_lbl, False, False, 2)
            plan_b_row.pack_start(self.brk_dur_entry, False, False, 0)
            plan_b_row.pack_start(min_lbl, False, False, 0)
            plan_b_row.pack_end(add_brk_btn, False, False, 0)
            brk_card.pack_start(plan_b_row, False, False, 0)

            self.breaks_list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            brk_card.pack_start(self.breaks_list_box, False, False, 0)
            body.pack_start(brk_card, False, False, 0)

            # --- CARD 4: WEEKLY 12-HOUR AM/PM TIMETABLE ---
            focus_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            focus_card.get_style_context().add_class("study-card")

            f_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            f_lbl = Gtk.Label(label="WEEKLY TIMETABLE")
            f_lbl.get_style_context().add_class("study-section-lbl")

            self.manual_btn = Gtk.Button(label="Start Focus Now")
            self.manual_btn.get_style_context().add_class("study-btn")
            self.manual_btn.connect("clicked", self._on_toggle_manual_focus)

            sched_lbl = Gtk.Label(label="Schedule")
            sched_lbl.get_style_context().add_class("study-hint")
            self.sched_sw = Gtk.Switch()
            self.sched_sw.set_active(bool(study_cfg.get("schedule_enabled", True)))
            self.sched_sw.connect("notify::active", self._on_toggle_schedule)

            f_hdr.pack_start(f_lbl, True, True, 0)
            f_hdr.pack_end(self.sched_sw, False, False, 0)
            f_hdr.pack_end(sched_lbl, False, False, 2)
            f_hdr.pack_end(self.manual_btn, False, False, 4)
            focus_card.pack_start(f_hdr, False, False, 0)

            tt_grid = Gtk.Grid(column_spacing=5, row_spacing=4)
            timetable = study_cfg.get("timetable", {})
            for idx, dkey in enumerate(DAY_KEYS):
                slots = timetable.get(dkey, []) if isinstance(timetable, dict) else []
                slot = slots[0] if slots and isinstance(slots[0], dict) else None
                enabled = slot is not None
                s_hhmm = str(slot.get("start", "14:00")) if slot else "14:00"
                e_hhmm = str(slot.get("end", "20:00")) if slot else "20:00"
                s_12, s_mer = hhmm_to_12h_parts(s_hhmm)
                e_12, e_mer = hhmm_to_12h_parts(e_hhmm)

                chk = Gtk.CheckButton(label=DAY_LABELS[dkey])
                chk.set_active(enabled)
                chk.get_style_context().add_class("study-day-lbl")
                chk.connect("toggled", self._on_save_timetable)

                s_ent = Gtk.Entry()
                s_ent.set_width_chars(5)
                s_ent.set_text(s_12)
                s_ent.set_tooltip_text("Start time")
                s_ent.get_style_context().add_class("study-entry")
                s_ent.connect("activate", self._on_save_timetable)
                s_cb = _make_ampm_combo(s_mer)

                dash_lbl = Gtk.Label(label="to")
                dash_lbl.get_style_context().add_class("study-hint")

                e_ent = Gtk.Entry()
                e_ent.set_width_chars(5)
                e_ent.set_text(e_12)
                e_ent.set_tooltip_text("End time")
                e_ent.get_style_context().add_class("study-entry")
                e_ent.connect("activate", self._on_save_timetable)
                e_cb = _make_ampm_combo(e_mer)

                tt_grid.attach(chk, 0, idx, 1, 1)
                tt_grid.attach(s_ent, 1, idx, 1, 1)
                tt_grid.attach(s_cb, 2, idx, 1, 1)
                tt_grid.attach(dash_lbl, 3, idx, 1, 1)
                tt_grid.attach(e_ent, 4, idx, 1, 1)
                tt_grid.attach(e_cb, 5, idx, 1, 1)
                self._day_widgets[dkey] = (chk, s_ent, s_cb, e_ent, e_cb)

            focus_card.pack_start(tt_grid, False, False, 0)

            tt_ftr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            allow_lbl = Gtk.Label(label="Allowed: Widget Apps · Obsidian · Brave · Spotify · Thunar")
            allow_lbl.set_xalign(0.0)
            allow_lbl.get_style_context().add_class("study-hint")
            save_tt_btn = Gtk.Button(label="Save Timetable")
            save_tt_btn.get_style_context().add_class("study-primary-btn")
            save_tt_btn.connect("clicked", self._on_save_timetable)
            tt_ftr.pack_start(allow_lbl, True, True, 0)
            tt_ftr.pack_end(save_tt_btn, False, False, 0)
            focus_card.pack_start(tt_ftr, False, False, 0)
            body.pack_start(focus_card, False, False, 0)

            # --- CARD 5: MERGED COLLAPSIBLE AGENDA (expanded by default) ---
            agenda_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            agenda_card.get_style_context().add_class("study-card")

            ag_hdr_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            self.agenda_toggle_btn = Gtk.Button(label="▾ TASKS")
            self.agenda_toggle_btn.set_relief(Gtk.ReliefStyle.NONE)
            self.agenda_toggle_btn.set_halign(Gtk.Align.START)
            self.agenda_toggle_btn.get_style_context().add_class("study-agenda-hdr")
            self.agenda_toggle_btn.connect("clicked", self._on_toggle_agenda_panel)

            self.agenda_meta_lbl = Gtk.Label(label="0/0")
            self.agenda_meta_lbl.set_xalign(0.0)
            self.agenda_meta_lbl.get_style_context().add_class("study-hint")

            ag_add_btn = Gtk.Button(label="+")
            ag_add_btn.set_tooltip_text("Add task to Agenda")
            ag_add_btn.get_style_context().add_class("study-btn")
            ag_add_btn.connect("clicked", self._on_agenda_toggle_add)

            ag_hdr_row.pack_start(self.agenda_toggle_btn, False, False, 0)
            ag_hdr_row.pack_start(self.agenda_meta_lbl, True, True, 4)
            ag_hdr_row.pack_end(ag_add_btn, False, False, 0)
            agenda_card.pack_start(ag_hdr_row, False, False, 0)

            self.agenda_panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            self.agenda_panel.set_no_show_all(True)
            agenda_card.pack_start(self.agenda_panel, False, False, 0)
            body.pack_start(agenda_card, False, False, 0)

            # --- CARD 6: COACHING MODE (MCP + PYQ CAPTURE + 1-3-5-7 REGIMEN) ---
            self._coaching_ctrl = CoachingCardController(
                paths,
                on_flash_status=lambda m, err: self._flash_status(m, is_error=err),
            )
            body.pack_start(self._coaching_ctrl.card, False, False, 0)

            # Footer status
            self.status_lbl = Gtk.Label(label=f"Brave Sync: http://127.0.0.1:{sync_port}/study-status · Esc close")
            self.status_lbl.set_xalign(0.0)
            self.status_lbl.get_style_context().add_class("study-hint")
            outer.pack_end(self.status_lbl, False, False, 0)

            self._apply_ratio_position(animate=False)
            self._rebuild_breaks_list()
            self._rebuild_agenda_panel()
            self._refresh_ui()
            self._tick_id = GLib.timeout_add_seconds(1, self._on_tick)

        def _get_workarea(self) -> tuple[int, int, int, int]:
            display = Gdk.Display.get_default()
            mon = (display.get_primary_monitor() or display.get_monitor(0)) if display else None
            wa = mon.get_workarea() if mon else None
            return (wa.x, wa.y, wa.width, wa.height) if wa else (0, 0, 1366, 736)

        def _persist_study_cfg(self) -> None:
            study_cfg["magnetic_snap"] = self._magnetic_snap
            study_cfg["pos_rx"] = round(self._pos_rx, 4)
            study_cfg["pos_ry"] = round(self._pos_ry, 4)
            study_cfg["agenda_expanded"] = self._agenda_expanded
            save_config(paths, config, fsync=False)

        def _sync_widget_snapshot(self) -> None:
            upd_bin = shutil.which("dashboard-update") or str(Path.home() / ".local/bin/dashboard-update")
            if Path(upd_bin).exists():
                try:
                    subprocess.Popen(
                        [upd_bin, "--render-only"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        start_new_session=True,
                    )
                except OSError:
                    pass

        def _flash_status(self, msg: str, *, is_error: bool = False) -> None:
            if self._status_timer_id is not None:
                GLib.source_remove(self._status_timer_id)
                self._status_timer_id = None
            ctx = self.status_lbl.get_style_context()
            ctx.remove_class("study-hint")
            ctx.remove_class("study-saved")
            ctx.remove_class("study-error")
            ctx.add_class("study-error" if is_error else "study-saved")
            self.status_lbl.set_text(msg)

            def _restore() -> bool:
                self._status_timer_id = None
                c = self.status_lbl.get_style_context()
                c.remove_class("study-saved")
                c.remove_class("study-error")
                c.add_class("study-hint")
                self.status_lbl.set_text(
                    f"Brave Sync: http://127.0.0.1:{sync_port}/study-status · Esc close"
                )
                return False

            self._status_timer_id = GLib.timeout_add(2600, _restore)

        def _rebuild_breaks_list(self) -> None:
            for ch in list(self.breaks_list_box.get_children()):
                self.breaks_list_box.remove(ch)
                ch.destroy()

            state = load_study_state(paths)
            used = total_break_minutes_today(state)
            left = remaining_break_minutes_today(state)
            self.brk_quota_lbl.set_text(f"{used} / {MAX_DAILY_BREAK_MIN} min used · {left} min left")

            cur_min = datetime.now().hour * 60 + datetime.now().minute
            breaks = state.get("breaks", [])
            if not breaks:
                em = Gtk.Label(label="No breaks scheduled today.")
                em.set_xalign(0.0)
                em.get_style_context().add_class("study-hint")
                self.breaks_list_box.pack_start(em, False, False, 0)
            else:
                for br in breaks:
                    bid = int(br.get("id", 0))
                    s_s = str(br.get("start", ""))
                    e_s = str(br.get("end", ""))
                    dur = int(br.get("duration_min", 0))
                    s_m = int(s_s[:2]) * 60 + int(s_s[3:]) if len(s_s) == 5 else 0
                    e_m = int(e_s[:2]) * 60 + int(e_s[3:]) if len(e_s) == 5 else 0
                    if cur_min >= e_m:
                        tag = "Used"
                        can_rm = False
                    elif s_m <= cur_min < e_m:
                        tag = "Active"
                        can_rm = True
                    else:
                        tag = "Upcoming"
                        can_rm = True

                    row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                    lbl = Gtk.Label(label=f"{format_time_12h(s_s)} – {format_time_12h(e_s)} ({dur}m · {tag})")
                    lbl.set_xalign(0.0)
                    lbl.get_style_context().add_class("study-day-lbl" if tag == "Active" else "study-hint")
                    row.pack_start(lbl, True, True, 0)
                    if can_rm:
                        rm_btn = Gtk.Button(label="End" if tag == "Active" else "×")
                        rm_btn.get_style_context().add_class("study-btn")
                        rm_btn.connect("clicked", self._on_remove_break, bid)
                        row.pack_end(rm_btn, False, False, 0)
                    self.breaks_list_box.pack_start(row, False, False, 0)
            self.breaks_list_box.show_all()

        def _on_quick_break(self, _btn: Gtk.Button, mins: int) -> None:
            ok, msg, _entry = take_break_now(paths, mins)
            self._flash_status(msg, is_error=not ok)
            self._rebuild_breaks_list()
            self._refresh_ui()

        def _on_add_planned_break(self, *_args: Any) -> None:
            hhmm = parts_12h_to_hhmm(self.brk_start_entry.get_text(), self.brk_mer_combo.get_active_id() or "PM")
            if not hhmm:
                self._flash_status("Invalid break start time (use e.g. 5:00 PM).", is_error=True)
                return
            try:
                dur = int(self.brk_dur_entry.get_text().strip())
            except ValueError:
                self._flash_status(f"Enter break duration in minutes (1–{MAX_SINGLE_BREAK_MIN}).", is_error=True)
                return
            ok, msg, _entry = add_study_break(paths, hhmm, dur)
            self._flash_status(msg, is_error=not ok)
            self._rebuild_breaks_list()
            self._refresh_ui()

        def _on_remove_break(self, _btn: Gtk.Button, break_id: int) -> None:
            ok, msg = remove_study_break(paths, break_id)
            self._flash_status(msg, is_error=not ok)
            self._rebuild_breaks_list()
            self._refresh_ui()

        def _on_toggle_finish_panel(self, *_args: Any) -> None:
            self._finish_panel_open = not self._finish_panel_open
            if self._finish_panel_open:
                self.finish_panel.set_no_show_all(False)
                self.finish_panel.show_all()
                self.finish_panel.set_no_show_all(True)
                self.topic_entry.grab_focus()
            else:
                self.finish_panel.hide()
            self._refresh_ui()

        def _clear_quiz_box(self) -> None:
            self._quiz_questions = []
            self._quiz_radios = []
            for ch in list(self.quiz_box.get_children()):
                self.quiz_box.remove(ch)
                ch.destroy()

        def _on_start_ai_quiz(self, *_args: Any) -> None:
            if self._quiz_loading:
                return
            slot_key = get_current_focus_slot_key(study_cfg, study_state=load_study_state(paths))
            state = load_study_state(paths)
            if is_quiz_locked_for_slot(state, slot_key):
                self._flash_status("Quiz already failed for this block — stay in Study Mode or use Urgent Exit.", is_error=True)
                return
            topic = self.topic_entry.get_text().strip()
            if not topic:
                self._flash_status("Enter the topic or subject you studied first.", is_error=True)
                self.topic_entry.grab_focus()
                return

            self._quiz_loading = True
            self.quiz_start_btn.set_sensitive(False)
            self.quiz_status_lbl.set_text(f"Asking AI to generate 3 questions on '{topic}'…")
            self._clear_quiz_box()

            def _worker() -> None:
                questions, info = generate_study_quiz(paths, config, topic)
                GLib.idle_add(self._on_quiz_ready, questions, info)

            threading.Thread(target=_worker, daemon=True).start()

        def _on_quiz_ready(self, questions: list[dict[str, Any]] | None, info: str) -> bool:
            self._quiz_loading = False
            self.quiz_start_btn.set_sensitive(True)
            if not questions:
                self.quiz_status_lbl.set_text(info)
                self._flash_status(info, is_error=True)
                return False

            self._quiz_questions = questions
            self._quiz_radios = []
            self.quiz_status_lbl.set_text(f"Answer all 3 questions ({info}). Failing ≥ 2 locks Study Mode until schedule ends:")

            letters = ("A", "B", "C", "D")
            for idx, q in enumerate(questions):
                qlbl = Gtk.Label()
                try:
                    qlbl.set_markup(f"<b>Q{idx + 1}.</b> {render_latex_to_pango(q['q'])}")
                except Exception:
                    qlbl.set_text(f"Q{idx + 1}. {q['q']}")
                qlbl.set_xalign(0.0)
                qlbl.set_line_wrap(True)
                qlbl.get_style_context().add_class("study-quiz-q")
                self.quiz_box.pack_start(qlbl, False, False, 2)

                group_radios: list[tuple[str, Gtk.RadioButton]] = []
                first_rb: Gtk.RadioButton | None = None
                for opt_idx, opt_txt in enumerate(q["options"][:4]):
                    letter = letters[opt_idx]
                    rb = Gtk.RadioButton.new_with_label_from_widget(first_rb, "")
                    if first_rb is None:
                        first_rb = rb
                    rb.get_style_context().add_class("study-quiz-opt")
                    lbl_ch = rb.get_child()
                    if isinstance(lbl_ch, Gtk.Label):
                        try:
                            lbl_ch.set_markup(render_latex_to_pango(opt_txt))
                        except Exception:
                            lbl_ch.set_text(opt_txt)
                        lbl_ch.set_line_wrap(True)
                        lbl_ch.set_xalign(0.0)
                    self.quiz_box.pack_start(rb, False, False, 0)
                    group_radios.append((letter, rb))
                self._quiz_radios.append(group_radios)

            sub_btn = Gtk.Button(label="Submit 3 Answers")
            sub_btn.get_style_context().add_class("study-primary-btn")
            sub_btn.connect("clicked", self._on_submit_quiz)
            self.quiz_box.pack_start(sub_btn, False, False, 4)
            self.quiz_box.show_all()
            return False

        def _on_submit_quiz(self, *_args: Any) -> None:
            if not self._quiz_questions:
                return
            chosen: list[str] = []
            for group in self._quiz_radios:
                sel = ""
                for letter, rb in group:
                    if rb.get_active():
                        sel = letter
                        break
                chosen.append(sel)

            correct, failed, passed = grade_study_quiz(self._quiz_questions, chosen)
            slot_key = get_current_focus_slot_key(study_cfg, study_state=load_study_state(paths))
            self._clear_quiz_box()

            if passed:
                mark_slot_early_finished(paths, slot_key, config=config)
                self._finish_panel_open = False
                self.finish_panel.hide()
                self._flash_status(f"Passed ({correct}/3)! Study session finished early ✓")
            else:
                mark_slot_quiz_failed(paths, slot_key)
                self.quiz_status_lbl.set_text(
                    f"Failed {failed}/3 questions (Score {correct}/3). Back to Study Mode until your scheduled time ends!"
                )
                self._flash_status(f"Quiz failed ({correct}/3) — Study Mode stays locked!", is_error=True)
            self._refresh_ui()

        def _on_urgent_exit(self, *_args: Any) -> None:
            topic = self.topic_entry.get_text().strip()
            if not topic:
                self._flash_status("Enter the topic/subject so it can be saved to your Agenda Backlog.", is_error=True)
                self.topic_entry.grab_focus()
                return
            slot_key = get_current_focus_slot_key(study_cfg, study_state=load_study_state(paths))
            added_title = urgent_exit_to_backlog(paths, config, topic, slot_key)
            self._clear_quiz_box()
            self._finish_panel_open = False
            self.finish_panel.hide()
            self.topic_entry.set_text("")
            self._sync_widget_snapshot()
            self._flash_status(f"Urgent exit: added '{added_title}' to Backlog & closed Study Mode ✓")
            self._refresh_ui()

        def _on_resume_session(self, *_args: Any) -> None:
            sstate = load_study_state(paths)
            can_resume, slot_key, end_12h = is_slot_early_finished(study_cfg, sstate)
            if not can_resume or not slot_key:
                self._flash_status("No finished-early study block left to resume right now.", is_error=True)
                self._refresh_ui()
                return
            ok, msg = resume_early_finished_slot(paths, slot_key)
            if ok:
                suffix = f" until {end_12h}" if end_12h else ""
                self._flash_status(f"Study Mode resumed{suffix} ✓ — clear your Backlog below!")
            else:
                self._flash_status(msg, is_error=True)
            self._refresh_ui()

        def _on_extend_quick(self, _btn: Gtk.Button, add_mins: int) -> None:
            sstate = load_study_state(paths)
            slot_key = get_current_focus_slot_key(study_cfg, study_state=sstate)
            ok, msg = extend_focus_slot(paths, slot_key, add_minutes=add_mins)
            self._flash_status(msg, is_error=not ok)
            self._refresh_ui()

        def _on_extend_custom(self, *_args: Any) -> None:
            raw_t = self.extend_time_entry.get_text().strip()
            ampm = self.extend_ampm_combo.get_active_text() or "PM"
            hhmm = parts_12h_to_hhmm(raw_t, ampm)
            if not hhmm:
                self._flash_status("Enter a valid 12h end time (e.g. 11:00 PM).", is_error=True)
                self.extend_time_entry.grab_focus()
                return
            sstate = load_study_state(paths)
            slot_key = get_current_focus_slot_key(study_cfg, study_state=sstate)
            ok, msg = extend_focus_slot(paths, slot_key, target_end_hhmm=hhmm)
            if ok:
                self.extend_time_entry.set_text("")
            self._flash_status(msg, is_error=not ok)
            self._refresh_ui()

        def _on_toggle_agenda_panel(self, *_args: Any) -> None:
            self._agenda_expanded = not self._agenda_expanded
            self._persist_study_cfg()
            self._rebuild_agenda_panel()

        def _on_agenda_toggle_add(self, *_args: Any) -> None:
            self._agenda_show_add = not self._agenda_show_add
            if self._agenda_show_add and not self._agenda_expanded:
                self._agenda_expanded = True
                self._persist_study_cfg()
            self._rebuild_agenda_panel()

        def _on_agenda_open_add_bucket(self, _btn: Gtk.Button, bucket: str) -> None:
            self._agenda_add_bucket = bucket
            self._agenda_show_add = True
            if not self._agenda_expanded:
                self._agenda_expanded = True
                self._persist_study_cfg()
            self._rebuild_agenda_panel()

        def _on_agenda_cycle_bucket(self, btn: Gtk.Button, entry: Gtk.Entry) -> None:
            order = ("today", "tomorrow", "backlog")
            labels = {"today": "Today", "tomorrow": "Tomorrow", "backlog": "Backlog"}
            idx = order.index(self._agenda_add_bucket) if self._agenda_add_bucket in order else 0
            nxt = order[(idx + 1) % len(order)]
            self._agenda_add_bucket = nxt
            btn.set_label(labels[nxt])
            entry.set_placeholder_text(f"Add to {labels[nxt]}… Enter")
            entry.grab_focus()

        def _on_agenda_cancel_inline(self, *_args: Any) -> None:
            self._agenda_show_add = False
            self._agenda_editing_id = None
            self._rebuild_agenda_panel()

        def _on_agenda_inline_key(self, _w: Any, ev: Any) -> bool:
            if ev.keyval == Gdk.KEY_Escape:
                self._on_agenda_cancel_inline()
                return True
            return False

        def _on_agenda_submit_add(self, entry: Gtk.Entry) -> None:
            text = entry.get_text().strip()
            if text:
                carry = bool(config.get("agenda", {}).get("carry_over_unfinished", True))
                add_task(paths, text, carry_over_unfinished=carry, bucket=self._agenda_add_bucket)
                play_event_sound(paths, config, "add")
                self._sync_widget_snapshot()
            self._agenda_show_add = False
            self._rebuild_agenda_panel()

        def _on_agenda_toggle_task(self, _chk: Gtk.CheckButton, task_id: int) -> None:
            carry = bool(config.get("agenda", {}).get("carry_over_unfinished", True))
            toggle_task(paths, task_id, carry_over_unfinished=carry)
            play_event_sound(paths, config, "check")
            self._sync_widget_snapshot()
            self._rebuild_agenda_panel()

        def _on_agenda_start_edit(self, _btn: Gtk.Button, task_id: int) -> None:
            self._agenda_editing_id = task_id
            self._rebuild_agenda_panel()

        def _on_agenda_submit_edit(self, entry: Gtk.Entry, task_id: int) -> None:
            text = entry.get_text().strip()
            self._agenda_editing_id = None
            if text:
                carry = bool(config.get("agenda", {}).get("carry_over_unfinished", True))
                edit_task(paths, task_id, text, carry_over_unfinished=carry)
                play_event_sound(paths, config, "add")
                self._sync_widget_snapshot()
            self._rebuild_agenda_panel()

        def _on_agenda_delete_task(self, _btn: Gtk.Button, task_id: int) -> None:
            carry = bool(config.get("agenda", {}).get("carry_over_unfinished", True))
            remove_task(paths, task_id, carry_over_unfinished=carry)
            self._sync_widget_snapshot()
            self._rebuild_agenda_panel()

        def _on_agenda_toggle_sub(self, _btn: Gtk.Button, sub_key: str) -> None:
            if sub_key == "today":
                self._agenda_today_exp = not self._agenda_today_exp
            elif sub_key == "tomorrow":
                self._agenda_tomorrow_exp = not self._agenda_tomorrow_exp
            else:
                self._agenda_backlog_exp = not self._agenda_backlog_exp
            self._rebuild_agenda_panel()

        def _rebuild_agenda_panel(self) -> None:
            ag = build_agenda_snapshot(paths, config)
            arrow = "▾" if self._agenda_expanded else "▸"
            self.agenda_toggle_btn.set_label(f"{arrow} TASKS")
            bp_count = int(ag.get("backlog_pending_count", 0))
            meta = f"{ag.get('done_count', 0)}/{ag.get('total_count', 0)}"
            if bp_count > 0:
                meta = f"{meta} · {bp_count} backlog"
            self.agenda_meta_lbl.set_text(meta)

            for ch in list(self.agenda_panel.get_children()):
                self.agenda_panel.remove(ch)
                ch.destroy()

            if not self._agenda_expanded:
                self.agenda_panel.hide()
                return

            focus_target: Gtk.Widget | None = None
            if self._agenda_show_add:
                add_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
                labels = {"today": "Today", "tomorrow": "Tomorrow", "backlog": "Backlog"}
                b_btn = Gtk.Button(label=labels.get(self._agenda_add_bucket, "Today"))
                b_btn.get_style_context().add_class("study-agenda-bucket")
                ent = Gtk.Entry()
                ent.set_placeholder_text(f"Add to {labels.get(self._agenda_add_bucket, 'Today')}… Enter")
                ent.get_style_context().add_class("study-entry")
                b_btn.connect("clicked", self._on_agenda_cycle_bucket, ent)
                ent.connect("activate", self._on_agenda_submit_add)
                ent.connect("key-press-event", self._on_agenda_inline_key)
                c_btn = Gtk.Button(label="×")
                c_btn.get_style_context().add_class("study-icon-btn")
                c_btn.connect("clicked", self._on_agenda_cancel_inline)
                add_row.pack_start(b_btn, False, False, 0)
                add_row.pack_start(ent, True, True, 0)
                add_row.pack_end(c_btn, False, False, 0)
                self.agenda_panel.pack_start(add_row, False, False, 0)
                focus_target = ent

            inner_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)

            def _add_sub(
                sub_key: str,
                title: str,
                items: list[dict[str, Any]],
                expanded: bool,
                empty_txt: str,
                extra_cls: str | None = None,
                show_age: bool = False,
            ) -> None:
                nonlocal focus_target
                s_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
                s_arrow = "▾" if expanded else "▸"
                s_btn = Gtk.Button(label=f"{s_arrow} {title} ({len(items)})")
                s_btn.set_relief(Gtk.ReliefStyle.NONE)
                s_btn.set_halign(Gtk.Align.START)
                s_btn.get_style_context().add_class("study-agenda-sub")
                if extra_cls:
                    s_btn.get_style_context().add_class(extra_cls)
                s_btn.connect("clicked", self._on_agenda_toggle_sub, sub_key)

                s_add = Gtk.Button(label="+")
                s_add.set_relief(Gtk.ReliefStyle.NONE)
                s_add.get_style_context().add_class("study-icon-btn")
                s_add.connect("clicked", self._on_agenda_open_add_bucket, sub_key)
                s_row.pack_start(s_btn, True, True, 0)
                s_row.pack_end(s_add, False, False, 0)
                inner_box.pack_start(s_row, False, False, 0)

                if not expanded:
                    return
                if not items:
                    em = Gtk.Label(label=empty_txt)
                    em.set_xalign(0.0)
                    em.get_style_context().add_class("study-hint")
                    inner_box.pack_start(em, False, False, 1)
                    return

                for task in items:
                    tid = int(task.get("id", 0))
                    t_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
                    if self._agenda_editing_id == tid:
                        ed = Gtk.Entry()
                        ed.set_text(str(task.get("title", "")))
                        ed.get_style_context().add_class("study-entry")
                        ed.connect("activate", self._on_agenda_submit_edit, tid)
                        ed.connect("key-press-event", self._on_agenda_inline_key)
                        c_ed = Gtk.Button(label="×")
                        c_ed.get_style_context().add_class("study-icon-btn")
                        c_ed.connect("clicked", self._on_agenda_cancel_inline)
                        t_row.pack_start(ed, True, True, 0)
                        t_row.pack_end(c_ed, False, False, 0)
                        focus_target = ed
                    else:
                        chk = Gtk.CheckButton(label=str(task.get("title", "")))
                        is_done = bool(task.get("completed", False))
                        chk.set_active(is_done)
                        chk.set_valign(Gtk.Align.START)
                        chk.get_style_context().add_class("study-task-done" if is_done else "study-task-check")
                        lbl_child = chk.get_child()
                        if isinstance(lbl_child, Gtk.Label):
                            lbl_child.set_line_wrap(True)
                            lbl_child.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
                            lbl_child.set_xalign(0.0)
                        chk.connect("toggled", self._on_agenda_toggle_task, tid)
                        t_row.pack_start(chk, True, True, 0)

                        if show_age and str(task.get("age_label", "")).strip():
                            age_l = Gtk.Label(label=str(task.get("age_label", "")))
                            age_l.get_style_context().add_class("study-hint")
                            t_row.pack_start(age_l, False, False, 2)

                        ed_btn = Gtk.Button(label="✎")
                        ed_btn.set_relief(Gtk.ReliefStyle.NONE)
                        ed_btn.get_style_context().add_class("study-icon-btn")
                        ed_btn.connect("clicked", self._on_agenda_start_edit, tid)
                        del_btn = Gtk.Button(label="×")
                        del_btn.set_relief(Gtk.ReliefStyle.NONE)
                        del_btn.get_style_context().add_class("study-icon-btn")
                        del_btn.connect("clicked", self._on_agenda_delete_task, tid)
                        t_row.pack_end(del_btn, False, False, 0)
                        t_row.pack_end(ed_btn, False, False, 0)
                    inner_box.pack_start(t_row, False, False, 1)

            _add_sub(
                "today",
                "TODAY'S TO-DO",
                ag.get("today_tasks", []),
                self._agenda_today_exp,
                "Today is clear — click + to add",
                extra_cls="study-agenda-sub-today",
            )
            _add_sub(
                "tomorrow",
                "TOMORROW'S TO-DO",
                ag.get("tomorrow_tasks", []),
                self._agenda_tomorrow_exp,
                "Nothing queued for tomorrow",
                extra_cls="study-agenda-sub-tomorrow",
            )
            _add_sub(
                "backlog",
                "BACKLOG",
                ag.get("backlog_tasks", []),
                self._agenda_backlog_exp,
                "No backlog tasks",
                show_age=True,
            )

            self.agenda_panel.pack_start(inner_box, False, False, 0)
            self.agenda_panel.set_no_show_all(False)
            self.agenda_panel.show_all()
            self.agenda_panel.set_no_show_all(True)
            if focus_target is not None:
                GLib.idle_add(lambda w=focus_target: (w.grab_focus(), False)[1])

        def _refresh_ui(self) -> None:
            tstate = load_timer_state(paths, study_cfg)
            rem = int(tstate["remaining_sec"])
            hrs, rem_m = divmod(rem, 3600)
            mins, secs = divmod(rem_m, 60)
            txt = f"{hrs}:{mins:02d}:{secs:02d}" if hrs > 0 else f"{mins:02d}:{secs:02d}"
            self.timer_readout.set_text(txt)
            r_ctx = self.timer_readout.get_style_context()
            if tstate.get("alarm_ringing"):
                r_ctx.add_class("study-timer-done")
            else:
                r_ctx.remove_class("study-timer-done")
            self.start_btn.set_label("Pause" if tstate["running"] else "Start")

            sstate = load_study_state(paths)
            active, reason, _ends_at = is_study_focus_active(study_cfg, study_state=sstate)
            f_ctx = self.focus_badge.get_style_context()
            f_ctx.remove_class("study-focus-on")
            f_ctx.remove_class("study-focus-break")
            f_ctx.remove_class("study-focus-off")
            if active:
                f_ctx.add_class("study-focus-on")
                self.focus_badge.set_text(f"● {reason}")
            elif reason.startswith("On Break"):
                f_ctx.add_class("study-focus-break")
                self.focus_badge.set_text(f"☕ {reason}")
            else:
                f_ctx.add_class("study-focus-off")
                self.focus_badge.set_text(f"○ {reason}")

            can_resume, _res_slot, res_end_12h = is_slot_early_finished(study_cfg, sstate)
            if can_resume and not active:
                self.finish_early_btn.hide()
                lbl = f"Resume Session (until {res_end_12h})" if res_end_12h else "Resume Study Session"
                self.resume_session_btn.set_label(lbl)
                self.resume_session_btn.show()
            else:
                self.resume_session_btn.hide()
                self.finish_early_btn.show()
                self.finish_early_btn.set_sensitive(active)
            slot_key = get_current_focus_slot_key(study_cfg, study_state=sstate)
            if active and slot_key and slot_key != "manual":
                self.extend_row.set_no_show_all(False)
                self.extend_row.show_all()
                self.extend_row.set_no_show_all(True)
            else:
                self.extend_row.hide()
            locked = is_quiz_locked_for_slot(sstate, slot_key)
            self.quiz_start_btn.set_sensitive(active and not locked and not self._quiz_loading)
            if locked and active:
                self.quiz_start_btn.set_label("Quiz Failed (Locked)")
            else:
                self.quiz_start_btn.set_label("Verify with 3 AI Questions")

            manual_on = bool(study_cfg.get("focus_manual_active", False))
            self.manual_btn.set_label("Stop Manual Focus" if manual_on else "Start Focus Now")

        def _sync_weekly_labels(self) -> None:
            st = self._weekly_stats
            cur = int(st.get("current_streak", 0))
            best = int(st.get("best_streak", 0))
            if cur > 0:
                streak_txt = f"🔥 {cur}d streak" + (f" · Best {best}d" if best > cur else "")
            else:
                streak_txt = "○ 0d streak" + (f" · Best {best}d" if best > 0 else "")
            self.streak_lbl.set_text(streak_txt)
            tot_txt = format_duration_short(float(st.get("total_minutes", 0.0)))
            today_txt = format_duration_short(float(st.get("today_minutes", 0.0)))
            self.week_total_lbl.set_text(f"Today {today_txt} · 7d {tot_txt}")

        def _refresh_weekly_stats(self) -> None:
            self._weekly_stats = build_weekly_stats(paths)
            self._sync_weekly_labels()
            self.weekly_chart.queue_draw()

        def _on_quick_log_study(self, _btn: Gtk.Button, minutes: float) -> None:
            record_study_minutes(paths, minutes)
            self._refresh_weekly_stats()

        def _on_draw_weekly_chart(self, widget: Gtk.DrawingArea, cr: cairo.Context) -> bool:
            alloc = widget.get_allocation()
            w = max(1, float(alloc.width))
            h = max(1, float(alloc.height))
            st = self._weekly_stats
            days = st.get("days", [])
            if not days:
                return False

            scale_max = max(60.0, float(st.get("scale_max_minutes", 60.0)))
            a1_r, a1_g, a1_b = hex_to_rgb(str(theme_surfaces.get("accent1", "#38BDF8")))
            a2_r, a2_g, a2_b = hex_to_rgb(str(theme_surfaces.get("accent2", "#A855F7")))
            txt_r, txt_g, txt_b = hex_to_rgb(str(theme_surfaces.get("text", "#E2E8F0")))
            mut_r, mut_g, mut_b = hex_to_rgb(str(theme_surfaces.get("muted", "#94A3B8")))

            pad_l = 6.0
            pad_r = 6.0
            pad_top = 14.0
            pad_bot = 16.0
            plot_w = max(10.0, w - pad_l - pad_r)
            plot_h = max(10.0, h - pad_top - pad_bot)
            base_y = pad_top + plot_h

            # Subtle baseline and top scale guide
            cr.set_line_width(1.0)
            cr.set_source_rgba(mut_r, mut_g, mut_b, 0.22)
            cr.move_to(pad_l, base_y)
            cr.line_to(w - pad_r, base_y)
            cr.stroke()

            cr.set_source_rgba(mut_r, mut_g, mut_b, 0.10)
            cr.move_to(pad_l, pad_top)
            cr.line_to(w - pad_r, pad_top)
            cr.stroke()

            n = len(days)
            slot_w = plot_w / n
            bar_w = min(28.0, max(10.0, slot_w * 0.56))
            rad = min(4.0, bar_w * 0.25)

            cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            for idx, day in enumerate(days):
                mins = float(day.get("minutes", 0.0))
                is_today = bool(day.get("is_today", False))
                cx = pad_l + slot_w * (idx + 0.5)
                bx = cx - bar_w / 2.0

                if mins > 0:
                    bh = max(4.0, (mins / scale_max) * plot_h)
                    by = base_y - bh
                    r = min(rad, bh / 2.0)
                    cr.new_sub_path()
                    cr.arc(bx + r, by + r, r, math.pi, 1.5 * math.pi)
                    cr.arc(bx + bar_w - r, by + r, r, 1.5 * math.pi, 2.0 * math.pi)
                    cr.line_to(bx + bar_w, base_y)
                    cr.line_to(bx, base_y)
                    cr.close_path()
                    if is_today:
                        cr.set_source_rgba(a2_r, a2_g, a2_b, 0.92)
                    else:
                        cr.set_source_rgba(a1_r, a1_g, a1_b, 0.78)
                    cr.fill()

                    # Compact value above bar
                    val_txt = format_duration_short(mins)
                    cr.set_font_size(8.5)
                    ext = cr.text_extents(val_txt)
                    cr.set_source_rgba(txt_r, txt_g, txt_b, 0.88 if is_today else 0.70)
                    cr.move_to(cx - ext.width / 2.0, max(9.5, by - 3.0))
                    cr.show_text(val_txt)
                else:
                    # Subtle empty tick bar
                    cr.set_source_rgba(mut_r, mut_g, mut_b, 0.16)
                    cr.rectangle(bx, base_y - 2.0, bar_w, 2.0)
                    cr.fill()

                # Weekday label
                lbl = "Today" if is_today else str(day.get("label", ""))
                cr.set_font_size(8.5)
                ext = cr.text_extents(lbl)
                if is_today:
                    cr.set_source_rgba(a2_r, a2_g, a2_b, 0.95)
                else:
                    cr.set_source_rgba(mut_r, mut_g, mut_b, 0.78)
                cr.move_to(cx - ext.width / 2.0, h - 3.0)
                cr.show_text(lbl)

            return False

        def _on_tick(self) -> bool:
            if check_timer_finished(paths):
                self._refresh_weekly_stats()
                play_event_sound(paths, config, "alarm", force=True)
                notify = shutil.which("notify-send")
                if notify:
                    try:
                        subprocess.Popen(
                            [notify, "-u", "critical", "Study Timer Finished", "Time is up!"],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                        )
                    except OSError:
                        pass
            sstate = load_study_state(paths)
            active, _reason, ends_at = is_study_focus_active(study_cfg, study_state=sstate)
            if active:
                enforce_focus_window_guard(study_cfg, ends_at=ends_at)
            else:
                reset_focus_guard_session()
            self._refresh_ui()
            return True

        def _on_preset_timer(self, _btn: Gtk.Button, mins: int) -> None:
            self.min_entry.set_text(str(mins))
            self.sec_entry.set_text("00")
            study_cfg["timer_minutes"] = mins
            study_cfg["timer_seconds"] = 0
            self._persist_study_cfg()
            reset_timer(paths, mins * 60)
            self._refresh_ui()

        def _on_set_custom_timer(self, *_args: Any) -> None:
            try:
                m = max(0, int(self.min_entry.get_text().strip() or "0"))
                s = max(0, min(59, int(self.sec_entry.get_text().strip() or "0")))
            except ValueError:
                self._flash_status("Enter valid numbers for minutes/seconds.", is_error=True)
                return
            total = max(1, m * 60 + s)
            study_cfg["timer_minutes"] = m
            study_cfg["timer_seconds"] = s
            self._persist_study_cfg()
            reset_timer(paths, total)
            self._refresh_ui()
            self._flash_status(f"Timer set to {m:02d}:{s:02d} ✓")

        def _on_start_pause_timer(self, *_args: Any) -> None:
            tstate = load_timer_state(paths, study_cfg)
            if tstate["running"]:
                pause_timer(paths)
            else:
                dur = None if tstate["remaining_sec"] > 0 else tstate["duration_sec"]
                start_timer(paths, duration_sec=dur)
            self._refresh_ui()

        def _on_reset_timer(self, *_args: Any) -> None:
            try:
                m = max(0, int(self.min_entry.get_text().strip() or "45"))
                s = max(0, min(59, int(self.sec_entry.get_text().strip() or "0")))
                total = max(1, m * 60 + s)
            except ValueError:
                total = int(study_cfg.get("timer_minutes", 45)) * 60
            reset_timer(paths, total)
            self._refresh_ui()

        def _on_toggle_manual_focus(self, *_args: Any) -> None:
            study_cfg["focus_manual_active"] = not bool(study_cfg.get("focus_manual_active", False))
            self._persist_study_cfg()
            self._refresh_ui()
            if study_cfg["focus_manual_active"]:
                enforce_focus_window_guard(study_cfg, ends_at="Manual")

        def _on_toggle_schedule(self, sw: Gtk.Switch, _pspec: Any) -> None:
            study_cfg["schedule_enabled"] = bool(sw.get_active())
            self._persist_study_cfg()
            self._refresh_ui()

        def _on_save_timetable(self, *_args: Any) -> None:
            new_tt: dict[str, list[dict[str, str]]] = {}
            for dkey, (chk, s_ent, s_cb, e_ent, e_cb) in self._day_widgets.items():
                if not chk.get_active():
                    new_tt[dkey] = []
                    continue
                s_norm = parts_12h_to_hhmm(s_ent.get_text(), s_cb.get_active_id() or "PM")
                e_norm = parts_12h_to_hhmm(e_ent.get_text(), e_cb.get_active_id() or "PM")
                if not s_norm or not e_norm or s_norm == e_norm:
                    self._flash_status(
                        f"Invalid 12h time on {DAY_LABELS[dkey]} (enter 1:00–12:59 and pick AM/PM)",
                        is_error=True,
                    )
                    return
                s12, smer = hhmm_to_12h_parts(s_norm)
                e12, emer = hhmm_to_12h_parts(e_norm)
                s_ent.set_text(s12)
                s_cb.set_active_id(smer)
                e_ent.set_text(e12)
                e_cb.set_active_id(emer)
                new_tt[dkey] = [{"start": s_norm, "end": e_norm}]
            study_cfg["timetable"] = new_tt
            self._persist_study_cfg()
            self._refresh_ui()
            self._flash_status("12-hour weekly timetable saved & synced ✓")

        def _stop_move_anim(self) -> None:
            if self._move_anim_id is not None:
                GLib.source_remove(self._move_anim_id)
                self._move_anim_id = None

        def _animate_move_to(self, target_x: int, target_y: int, *, duration_ms: int = 220) -> None:
            self._stop_move_anim()
            start_x, start_y = self.get_position()
            dx = target_x - start_x
            dy = target_y - start_y
            if abs(dx) <= 2 and abs(dy) <= 2:
                self.move(target_x, target_y)
                return
            t0 = time.monotonic()
            dur_s = max(0.06, duration_ms / 1000.0)

            def _step() -> bool:
                elapsed = time.monotonic() - t0
                u = min(1.0, elapsed / dur_s)
                eased = 1.0 - (1.0 - u) ** 3
                self.move(int(round(start_x + dx * eased)), int(round(start_y + dy * eased)))
                if u >= 1.0:
                    self._move_anim_id = None
                    return False
                return True

            self._move_anim_id = GLib.timeout_add(16, _step)

        def _sync_snap_btn_style(self) -> None:
            ctx = self.snap_btn.get_style_context()
            if self._magnetic_snap:
                ctx.add_class("study-snap-on")
            else:
                ctx.remove_class("study-snap-on")

        def _apply_ratio_position(self, *, animate: bool = False) -> None:
            ax, ay, aw, ah = self._get_workarea()
            if self._magnetic_snap:
                _z, self._pos_rx, self._pos_ry = snap_to_nearest_zone(self._pos_rx, self._pos_ry)
            x, y = ratios_to_screen_pos(self._pos_rx, self._pos_ry, ax, ay, aw, ah, card_w, card_h)
            if animate:
                self._animate_move_to(x, y)
            else:
                self._stop_move_anim()
                self.move(x, y)

        def _on_toggle_snap(self, *_args: Any) -> None:
            self._magnetic_snap = not self._magnetic_snap
            self._sync_snap_btn_style()
            if self._magnetic_snap:
                ax, ay, aw, ah = self._get_workarea()
                cx, cy = self.get_position()
                rx, ry = screen_pos_to_ratios(cx, cy, ax, ay, aw, ah, card_w, card_h)
                _z, self._pos_rx, self._pos_ry = snap_to_nearest_zone(rx, ry)
                nx, ny = ratios_to_screen_pos(self._pos_rx, self._pos_ry, ax, ay, aw, ah, card_w, card_h)
                self._animate_move_to(nx, ny)
            self._persist_study_cfg()

        def _on_button_press(self, _w: Any, ev: Any) -> bool:
            if ev.button != 1:
                return False
            self._stop_move_anim()
            wx, wy = self.get_position()
            self._dragging = True
            self._drag_off_x = int(ev.x_root) - wx
            self._drag_off_y = int(ev.y_root) - wy
            return True

        def _on_motion(self, _w: Any, ev: Any) -> bool:
            if not self._dragging:
                return False
            ax, ay, aw, ah = self._get_workarea()
            nx = max(ax, min(ax + aw - card_w, int(ev.x_root) - self._drag_off_x))
            ny = max(ay, min(ay + ah - card_h, int(ev.y_root) - self._drag_off_y))
            self.move(nx, ny)
            return True

        def _on_button_release(self, _w: Any, _ev: Any) -> bool:
            if not self._dragging:
                return False
            self._dragging = False
            ax, ay, aw, ah = self._get_workarea()
            cx, cy = self.get_position()
            rx, ry = screen_pos_to_ratios(cx, cy, ax, ay, aw, ah, card_w, card_h)
            if self._magnetic_snap:
                _z, rx, ry = snap_to_nearest_zone(rx, ry)
                nx, ny = ratios_to_screen_pos(rx, ry, ax, ay, aw, ah, card_w, card_h)
                self._animate_move_to(nx, ny)
            self._pos_rx, self._pos_ry = rx, ry
            self._persist_study_cfg()
            return True

        def focus_input(self) -> bool:
            self._rebuild_breaks_list()
            self._rebuild_agenda_panel()
            self._apply_ratio_position(animate=False)
            self.present()
            return False

        def _current_monitor_workarea(self) -> tuple[int, int, int, int]:
            display = Gdk.Display.get_default()
            if display is not None:
                gdk_win = self.get_window()
                mon = (
                    display.get_monitor_at_window(gdk_win)
                    if gdk_win is not None
                    else display.get_primary_monitor() or display.get_monitor(0)
                )
                if mon is not None:
                    wa = mon.get_workarea()
                    return int(wa.x), int(wa.y), int(wa.width), int(wa.height)
            scr = self.get_screen()
            if scr is not None:
                return 0, 0, int(scr.get_width()), int(scr.get_height())
            return 0, 0, 1366, 768

        def _snap_mini_box(self, x: int, y: int) -> None:
            mx, my, mw, mh = self._current_monitor_workarea()
            nx, ny, arrow = snap_mini_to_edge(x, y, 44, mx, my, mw, mh)
            self._mini_expand_btn.set_label(arrow)
            self.move(nx, ny)

        def _on_mini_press(self, _w: Any, ev: Any) -> bool:
            if ev.button != 1:
                return False
            self._mini_dragging = True
            self._mini_dragged = False
            self._mini_press_root = (float(ev.x_root), float(ev.y_root))
            wx, wy = self.get_position()
            self._mini_press_win = (int(wx), int(wy))
            return True

        def _on_mini_motion(self, _w: Any, ev: Any) -> bool:
            if not self._mini_dragging:
                return False
            dx = float(ev.x_root) - self._mini_press_root[0]
            dy = float(ev.y_root) - self._mini_press_root[1]
            if not self._mini_dragged and (abs(dx) >= 6.0 or abs(dy) >= 6.0):
                self._mini_dragged = True
            if self._mini_dragged:
                self.move(int(round(self._mini_press_win[0] + dx)), int(round(self._mini_press_win[1] + dy)))
                return True
            return False

        def _on_mini_release(self, _w: Any, ev: Any) -> bool:
            if ev.button != 1 or not self._mini_dragging:
                return False
            self._mini_dragging = False
            if self._mini_dragged:
                self._mini_dragged = False
                cx, cy = self.get_position()
                self._snap_mini_box(int(cx), int(cy))
                return True
            self._on_toggle_minimize()
            return True

        def _on_toggle_minimize(self, *_args: Any) -> None:
            if not self._minimized:
                x, y = self.get_position()
                w, h = self.get_size()
                self._saved_geom = (x, y, w, h)
                self._minimized = True
                self._full_box.hide()
                self._full_box.set_no_show_all(True)
                self._mini_box.set_no_show_all(False)
                self._mini_box.show_all()
                self.set_size_request(44, 44)
                self.resize(44, 44)
                self._snap_mini_box(x + max(0, w - 44), y)
            else:
                self._minimized = False
                self._mini_box.hide()
                self._mini_box.set_no_show_all(True)
                self._full_box.set_no_show_all(False)
                self._full_box.show_all()
                if self._saved_geom is not None:
                    sx, sy, sw, sh = self._saved_geom
                    tw, th = max(card_w, sw), max(card_h, sh)
                    self.set_size_request(tw, th)
                    self.resize(tw, th)
                    self.move(sx, sy)
                else:
                    self.set_size_request(card_w, card_h)
                    self.resize(card_w, card_h)

        def _on_key_press(self, _w: Any, ev: Any) -> bool:
            if ev.keyval == Gdk.KEY_Escape:
                if self._minimized:
                    self._on_toggle_minimize()
                    return True
                Gtk.main_quit()
                return True
            return False

        def _on_draw(self, widget: Any, cr: Any) -> bool:
            alloc = widget.get_allocation()
            w, h = float(alloc.width), float(alloc.height)
            cr.set_operator(cairo.OPERATOR_SOURCE)
            cr.set_source_rgba(0.0, 0.0, 0.0, 0.0)
            cr.paint()
            cr.set_operator(cairo.OPERATOR_OVER)

            rad = max(6.0, min(20.0, float(theme_cfg.get("corner_radius", 12))))
            bg_r, bg_g, bg_b = theme_surfaces["bg_rgb"]
            bg_a = max(0.86, min(0.97, float(theme_cfg.get("opacity", 0.92)) + 0.05))
            _rounded_rect(cr, 1.5, 1.5, max(10.0, w - 3.0), max(10.0, h - 3.0), rad)
            cr.set_source_rgba(bg_r, bg_g, bg_b, bg_a)
            cr.fill_preserve()

            grad = cairo.LinearGradient(0.0, h, w, 0.0)
            for pos, sr, sg, sb in theme_stops:
                grad.add_color_stop_rgba(pos, sr, sg, sb, 0.85)
            cr.set_line_width(max(1.0, float(theme_cfg.get("border_width", 1.4))))
            cr.set_source(grad)
            cr.stroke()
            return False

        def _on_destroy(self, *_args: Any) -> None:
            self._stop_move_anim()
            try:
                self._coaching_ctrl.shutdown()
            except Exception:
                pass
            if self._tick_id is not None:
                GLib.source_remove(self._tick_id)
                self._tick_id = None
            if self._status_timer_id is not None:
                GLib.source_remove(self._status_timer_id)
                self._status_timer_id = None
            try:
                pid_path.unlink(missing_ok=True)
            except OSError:
                pass
            Gtk.main_quit()

    win = StudyOverlayWindow()

    def _handle_usr1(*_args: Any) -> None:
        GLib.idle_add(win.focus_input)

    def _handle_term(*_args: Any) -> None:
        GLib.idle_add(Gtk.main_quit)

    signal.signal(signal.SIGUSR1, _handle_usr1)
    signal.signal(signal.SIGTERM, _handle_term)

    win.show_all()
    GLib.idle_add(win.focus_input)
    try:
        Gtk.main()
    finally:
        if local_sync_server is not None:
            try:
                local_sync_server.shutdown()
                local_sync_server.server_close()
            except Exception:
                pass
        try:
            pid_path.unlink(missing_ok=True)
        except OSError:
            pass
        lock_fh.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
