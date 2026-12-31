"""Standalone Quick-Capture Obsidian Daily Diary Overlay (zero idle RAM/CPU, zero polling).

Launched on demand via ~/.local/bin/dashboard-diary (bind to any Xfce keyboard shortcut).
- --toggle (modular, hotkey-independent): if already open, saves typed text & closes cleanly.
- Clickable file name (default YYYY-MM-DD): left-click to rename inline; Enter saves ONLY the name;
  click ×, press Esc, right-click anywhere, or click away to revert to the last saved name.
- File dropdown (▾) beside the file name: open any existing .md file in the selected folder
  (or switch back to today's append-only daily note).
- Folder dropdown: switch between saved Obsidian folders (or add one live).
- When writing box has focus: Enter saves & stays open, Shift+Enter inserts newline,
  Ctrl+Enter saves & closes, Esc dismisses.
- Grab header / footer / outer frame to drag freely; Magnetic Snap (⊞) smoothly glides to
  the closest of 8 resolution-scaled screen zones.
"""

from __future__ import annotations

import argparse
import fcntl
import math
import os
import signal
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import shutil
import subprocess

from .config import AppPaths, load_config, save_config
from .sound import play_event_sound
from .themes import derive_surface_colors, get_aura_stops, rgba_css
from .modules.agenda import (
    add_task,
    build_agenda_snapshot,
    edit_task,
    remove_task,
    toggle_task,
)
from .modules.diary import (
    append_diary_entry,
    get_configured_vault_dirs,
    list_folder_md_files,
    ratios_to_screen_pos,
    read_diary_file,
    rename_diary_file,
    screen_pos_to_ratios,
    snap_to_nearest_zone,
    write_diary_full_file,
)


def _build_diary_css(theme: dict[str, Any]) -> bytes:
    s = derive_surface_colors(theme)
    css = f"""
window {{
    background-color: transparent;
}}
.diary-inner {{
    padding: 12px 14px;
}}
.diary-title {{
    color: {s['accent1']};
    font-family: "Inter", "Ubuntu", "Cantarell", sans-serif;
    font-size: 11px;
    font-weight: 800;
}}
.diary-file-btn {{
    background-color: {rgba_css(s['text'], 0.06)};
    border: 1px solid {rgba_css(s['border'], 0.35)};
    border-radius: 6px;
    color: {s['text']};
    padding: 1px 7px;
    min-height: 22px;
    font-family: "Inter", "Ubuntu", "Cantarell", sans-serif;
    font-size: 11px;
    font-weight: 600;
}}
.diary-file-btn:hover {{
    background-color: {rgba_css(s['accent1'], 0.20)};
    border-color: {rgba_css(s['accent1'], 0.60)};
    color: #FFFFFF;
}}
.diary-rename-entry {{
    background-color: {rgba_css(s['input_bg'], 0.92)};
    border: 1px solid {rgba_css(s['accent2'], 0.80)};
    border-radius: 6px;
    color: {s['text']};
    padding: 1px 6px;
    min-height: 22px;
    font-size: 11px;
    font-weight: 600;
}}
.diary-folder-combo button {{
    background-color: {rgba_css(s['text'], 0.06)};
    border: 1px solid {rgba_css(s['border'], 0.35)};
    border-radius: 6px;
    color: {s['text']};
    padding: 1px 7px;
    min-height: 22px;
    font-size: 11px;
    font-weight: 600;
}}
.diary-folder-combo button:hover {{
    background-color: {rgba_css(s['accent2'], 0.20)};
    border-color: {rgba_css(s['accent2'], 0.60)};
}}
.diary-btn {{
    background-color: {rgba_css(s['text'], 0.06)};
    border: 1px solid {rgba_css(s['border'], 0.35)};
    border-radius: 6px;
    color: {s['text']};
    padding: 2px 7px;
    min-height: 22px;
    font-size: 11px;
    font-weight: 600;
}}
.diary-btn:hover {{
    background-color: {rgba_css(s['accent1'], 0.24)};
    border-color: {rgba_css(s['accent1'], 0.65)};
    color: #FFFFFF;
}}
.diary-mini-btn {{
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
.diary-mini-btn:hover {{
    background-color: {rgba_css(s['accent1'], 0.36)};
    color: #FFFFFF;
}}
.diary-snap-on {{
    background-color: {rgba_css(s['accent2'], 0.26)};
    border-color: {rgba_css(s['accent2'], 0.78)};
    color: {s['text']};
}}
.diary-save-btn {{
    background-color: {rgba_css(s['accent2'], 0.20)};
    border: 1px solid {rgba_css(s['accent2'], 0.60)};
    border-radius: 6px;
    color: {s['text']};
    padding: 2px 11px;
    min-height: 22px;
    font-size: 11px;
    font-weight: 700;
}}
.diary-save-btn:hover {{
    background-color: {rgba_css(s['accent2'], 0.36)};
    color: #FFFFFF;
}}
.diary-scroll {{
    background-color: {rgba_css(s['input_bg'], 0.78)};
    border: 1px solid {rgba_css(s['border'], 0.32)};
    border-radius: 8px;
}}
textview, textview text {{
    background-color: transparent;
    color: {s['text']};
    caret-color: {s['accent2']};
    font-family: "Inter", "Ubuntu", "Cantarell", sans-serif;
    font-size: 12px;
}}
.diary-hint {{
    color: {s['muted']};
    font-size: 10px;
}}
.diary-saved {{
    color: #34D399;
    font-size: 10px;
    font-weight: 700;
}}
.diary-error {{
    color: {s['accent1']};
    font-size: 10px;
    font-weight: 600;
}}
.diary-agenda-sep {{
    background-color: {rgba_css(s['border'], 0.25)};
    min-height: 1px;
}}
.diary-agenda-hdr {{
    background-color: transparent;
    border: none;
    color: {s['accent1']};
    font-size: 11px;
    font-weight: 800;
    padding: 2px 2px;
}}
.diary-agenda-hdr:hover {{
    color: #FFFFFF;
}}
.diary-agenda-meta {{
    color: {s['muted']};
    font-size: 10px;
    font-weight: 600;
}}
.diary-agenda-scroll {{
    background-color: {rgba_css(s['input_bg'], 0.45)};
    border: 1px solid {rgba_css(s['border'], 0.22)};
    border-radius: 8px;
    padding: 4px 6px;
}}
.diary-agenda-sub {{
    background-color: transparent;
    border: none;
    color: {s['muted']};
    font-size: 10px;
    font-weight: 700;
    padding: 1px 0px;
}}
.diary-agenda-sub:hover {{
    color: {s['text']};
}}
.diary-agenda-sub-today {{
    color: {s['accent1']};
}}
.diary-agenda-sub-tomorrow {{
    color: {s['accent2']};
}}
.diary-agenda-bucket {{
    background-color: {rgba_css(s['accent1'], 0.16)};
    border: 1px solid {rgba_css(s['accent1'], 0.48)};
    border-radius: 5px;
    color: {s['text']};
    padding: 1px 6px;
    min-height: 20px;
    font-size: 10px;
    font-weight: 700;
}}
.diary-agenda-entry {{
    background-color: {rgba_css(s['input_bg'], 0.92)};
    border: 1px solid {rgba_css(s['accent1'], 0.65)};
    border-radius: 6px;
    color: {s['text']};
    padding: 2px 6px;
    min-height: 22px;
    font-size: 11px;
}}
.diary-task-check label {{
    color: {s['text']};
    font-size: 11px;
}}
.diary-task-done label {{
    color: {s['muted']};
    font-size: 11px;
}}
.diary-age-badge {{
    color: {s['muted']};
    font-size: 9px;
    font-weight: 600;
}}
.diary-icon-btn {{
    background-color: transparent;
    border: none;
    color: {s['muted']};
    padding: 0px 4px;
    min-height: 18px;
    min-width: 18px;
    font-size: 11px;
}}
.diary-icon-btn:hover {{
    color: #FFFFFF;
}}
"""
    return css.encode("utf-8")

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
    """If an existing diary overlay is running, focus (SIGUSR1) or save-and-close (SIGTERM)."""
    try:
        pid = int(pid_file.read_text(encoding="utf-8").strip())
        if pid > 1 and pid != os.getpid():
            os.kill(pid, signal.SIGTERM if toggle else signal.SIGUSR1)
            return True
    except (OSError, ValueError):
        pass
    return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Quick-Capture Obsidian Daily Diary Overlay")
    parser.add_argument(
        "--toggle",
        action="store_true",
        help="Save typed text and close the overlay if already open (modular, hotkey-independent)",
    )
    args = parser.parse_args(argv)

    paths = AppPaths.detect()
    paths.ensure_dirs()
    lock_path = paths.runtime_dir / "diary_overlay.lock"
    pid_path = paths.runtime_dir / "diary_overlay.pid"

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
    diary_cfg = config.setdefault("diary", {})
    if not isinstance(diary_cfg, dict):
        diary_cfg = {}
        config["diary"] = diary_cfg

    vault_dirs = get_configured_vault_dirs(diary_cfg)
    active_vault = str(diary_cfg.get("active_vault_dir", "") or "").strip()
    if active_vault not in vault_dirs:
        active_vault = vault_dirs[0] if vault_dirs else ""
    anchor = str(diary_cfg.get("anchor", "right")).strip().lower()
    card_w = max(360, min(680, int(diary_cfg.get("width", 420))))
    card_h = max(180, min(520, int(diary_cfg.get("height", 260))))
    magnetic_snap = bool(diary_cfg.get("magnetic_snap", True))

    default_rx = 0.0 if anchor == "left" else 1.0
    pos_rx = float(diary_cfg.get("pos_rx", default_rx))
    pos_ry = float(diary_cfg.get("pos_ry", 0.5))

    theme_cfg = config.get("theme", {})
    theme_surfaces = derive_surface_colors(theme_cfg)
    theme_stops = get_aura_stops(theme_cfg)
    try:
        provider = Gtk.CssProvider()
        provider.load_from_data(_build_diary_css(theme_cfg))
        scr = Gdk.Screen.get_default()
        if scr is not None:
            Gtk.StyleContext.add_provider_for_screen(
                scr, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )
    except Exception as exc:
        print(f"Diary CSS warning: {exc}", file=sys.stderr)

    class DiaryOverlayWindow(Gtk.Window):
        def __init__(self) -> None:
            super().__init__(type=Gtk.WindowType.TOPLEVEL)
            self.set_title("Velpane Diary")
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

            self._vault_dirs: list[str] = list(vault_dirs)
            self._active_vault: str = active_vault
            self._committed_stem: str = datetime.now().strftime("%Y-%m-%d")
            self._loaded_text: str = ""
            self._editing_existing: bool = False
            self._renaming: bool = False
            self._magnetic_snap: bool = magnetic_snap
            self._pos_rx: float = pos_rx
            self._pos_ry: float = pos_ry
            self._dragging: bool = False
            self._drag_off_x: int = 0
            self._drag_off_y: int = 0
            self._suppress_combo: bool = False
            self._status_timer_id: int | None = None
            self._move_anim_id: int | None = None
            self._agenda_expanded: bool = bool(diary_cfg.get("agenda_expanded", True))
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
            outer.get_style_context().add_class("diary-inner")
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
            mini_expand_btn.set_tooltip_text("Click to expand Daily Notes · Drag to any screen edge")
            mini_expand_btn.get_style_context().add_class("diary-mini-btn")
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

            # Header: Title + Clickable File Name (inline rename) + File Dropdown + Folder Dropdown + Snap + Close
            hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
            title = Gtk.Label(label="DIARY")
            title.get_style_context().add_class("diary-title")

            # Clickable file name button (left-click to rename inline)
            self.file_name_btn = Gtk.Button(label=self._committed_stem)
            self.file_name_btn.set_tooltip_text("Rename note")
            self.file_name_btn.get_style_context().add_class("diary-file-btn")
            self.file_name_btn.connect("clicked", self._on_start_rename)

            # Inline rename entry + cancel 'x' button (hidden until renaming)
            self.rename_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=3)
            self.rename_box.set_no_show_all(True)
            self.rename_entry = Gtk.Entry()
            self.rename_entry.set_width_chars(12)
            self.rename_entry.get_style_context().add_class("diary-rename-entry")
            self.rename_entry.connect("activate", self._on_commit_rename)
            self.rename_entry.connect("key-press-event", self._on_rename_key_press)
            self.rename_entry.connect("focus-out-event", self._on_rename_focus_out)
            self.rename_cancel_btn = Gtk.Button(label="×")
            self.rename_cancel_btn.set_tooltip_text("Cancel rename")
            self.rename_cancel_btn.get_style_context().add_class("diary-btn")
            self.rename_cancel_btn.connect("clicked", lambda *_: self._cancel_rename())
            self.rename_box.pack_start(self.rename_entry, False, False, 0)
            self.rename_box.pack_start(self.rename_cancel_btn, False, False, 0)

            # File picker dropdown button beside the file name
            self.file_menu_btn = Gtk.Button(label="▾")
            self.file_menu_btn.set_tooltip_text("Open an existing .md file in this folder")
            self.file_menu_btn.get_style_context().add_class("diary-btn")
            self.file_menu_btn.connect("clicked", self._on_open_file_menu)

            # Folder dropdown
            self.folder_combo = Gtk.ComboBoxText()
            self.folder_combo.get_style_context().add_class("diary-folder-combo")
            self.folder_combo.connect("changed", self._on_folder_changed)
            self._rebuild_folder_combo()

            self.snap_btn = Gtk.Button(label="⊞")
            self.snap_btn.get_style_context().add_class("diary-btn")
            self.snap_btn.connect("clicked", self._on_toggle_snap)
            self._sync_snap_btn_style()

            close_btn = Gtk.Button(label="×")
            close_btn.set_tooltip_text("Dismiss")
            close_btn.get_style_context().add_class("diary-btn")
            close_btn.connect("clicked", lambda *_: Gtk.main_quit())

            hdr.pack_start(title, False, False, 0)
            hdr.pack_start(self.file_name_btn, False, False, 0)
            hdr.pack_start(self.rename_box, False, False, 0)
            hdr.pack_start(self.file_menu_btn, False, False, 0)
            hdr.pack_start(self.folder_combo, True, True, 2)
            min_btn = Gtk.Button(label="—")
            min_btn.set_tooltip_text("Minimize to compact tab")
            min_btn.get_style_context().add_class("diary-btn")
            min_btn.connect("clicked", self._on_toggle_minimize)

            hdr.pack_end(close_btn, False, False, 0)
            hdr.pack_end(min_btn, False, False, 0)
            hdr.pack_end(self.snap_btn, False, False, 0)
            outer.pack_start(hdr, False, False, 0)

            # Multi-line text box inside scrolled container
            sc = Gtk.ScrolledWindow()
            sc.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            sc.get_style_context().add_class("diary-scroll")
            self.text_view = Gtk.TextView()
            self.text_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
            self.text_view.set_left_margin(8)
            self.text_view.set_right_margin(8)
            self.text_view.set_top_margin(6)
            self.text_view.set_bottom_margin(6)
            self.text_view.connect("button-press-event", self._on_text_view_click)
            sc.add(self.text_view)
            outer.pack_start(sc, True, True, 0)

            # Merged Collapsible Agenda Section (expanded by default)
            ag_sep = Gtk.Box()
            ag_sep.get_style_context().add_class("diary-agenda-sep")
            outer.pack_start(ag_sep, False, False, 0)

            ag_hdr_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            self.agenda_toggle_btn = Gtk.Button(label="▾ TASKS")
            self.agenda_toggle_btn.set_relief(Gtk.ReliefStyle.NONE)
            self.agenda_toggle_btn.set_halign(Gtk.Align.START)
            self.agenda_toggle_btn.get_style_context().add_class("diary-agenda-hdr")
            self.agenda_toggle_btn.connect("clicked", self._on_toggle_agenda_panel)

            self.agenda_meta_lbl = Gtk.Label(label="0/0")
            self.agenda_meta_lbl.get_style_context().add_class("diary-agenda-meta")

            ag_add_btn = Gtk.Button(label="+")
            ag_add_btn.set_tooltip_text("Add task to Agenda")
            ag_add_btn.get_style_context().add_class("diary-btn")
            ag_add_btn.connect("clicked", self._on_agenda_toggle_add)

            ag_hdr_row.pack_start(self.agenda_toggle_btn, False, False, 0)
            ag_hdr_row.pack_start(self.agenda_meta_lbl, True, True, 4)
            ag_hdr_row.pack_end(ag_add_btn, False, False, 0)
            outer.pack_start(ag_hdr_row, False, False, 0)

            self.agenda_panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            self.agenda_panel.set_no_show_all(True)
            outer.pack_start(self.agenda_panel, False, False, 0)
            self._rebuild_agenda_panel()

            # Inline error label (hidden unless OSError occurs so typed text is never lost)
            self.err_lbl = Gtk.Label(label="")
            self.err_lbl.set_xalign(0.0)
            self.err_lbl.set_line_wrap(True)
            self.err_lbl.set_no_show_all(True)
            self.err_lbl.get_style_context().add_class("diary-error")
            outer.pack_start(self.err_lbl, False, False, 0)

            # Footer: Shortcut hints / live saved badge + Save & Close button
            ftr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            self.hint_lbl = Gtk.Label(label="Enter Save · Shift+Enter Newline · Ctrl+Enter Close · Esc")
            self.hint_lbl.set_xalign(0.0)
            self.hint_lbl.get_style_context().add_class("diary-hint")
            save_btn = Gtk.Button(label="Save")
            save_btn.set_tooltip_text("Save and close")
            save_btn.get_style_context().add_class("diary-save-btn")
            save_btn.connect("clicked", lambda *_: self._submit(close_after=True))
            ftr.pack_start(self.hint_lbl, True, True, 0)
            ftr.pack_end(save_btn, False, False, 0)
            outer.pack_end(ftr, False, False, 0)

            self._apply_ratio_position(animate=False)

        def _get_workarea(self) -> tuple[int, int, int, int]:
            display = Gdk.Display.get_default()
            mon = (display.get_primary_monitor() or display.get_monitor(0)) if display else None
            wa = mon.get_workarea() if mon else None
            return (wa.x, wa.y, wa.width, wa.height) if wa else (0, 0, 1366, 736)

        def _persist_diary_cfg(self) -> None:
            diary_cfg["vault_dirs"] = list(self._vault_dirs)
            diary_cfg["active_vault_dir"] = self._active_vault
            if self._active_vault:
                diary_cfg["vault_dir"] = self._active_vault
            diary_cfg["magnetic_snap"] = self._magnetic_snap
            diary_cfg["pos_rx"] = round(self._pos_rx, 4)
            diary_cfg["pos_ry"] = round(self._pos_ry, 4)
            diary_cfg["agenda_expanded"] = self._agenda_expanded
            save_config(paths, config, fsync=False)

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

        def _sync_file_name_label(self) -> None:
            self.file_name_btn.set_label(self._committed_stem)
            mode = "Full file edit" if self._editing_existing else "Append-only note"
            self.file_name_btn.set_tooltip_text(
                f"{self._committed_stem}.md ({mode}) — left-click to rename"
            )

        def _on_start_rename(self, *_args: Any) -> None:
            if self._renaming:
                return
            self._renaming = True
            self.file_name_btn.hide()
            self.rename_entry.set_text(self._committed_stem)
            self.rename_box.set_no_show_all(False)
            self.rename_box.show_all()
            self.rename_box.set_no_show_all(True)
            self.rename_entry.grab_focus()
            self.rename_entry.select_region(0, -1)

        def _cancel_rename(self) -> None:
            if not self._renaming:
                return
            self._renaming = False
            self.rename_entry.set_text(self._committed_stem)
            self.rename_box.hide()
            self.file_name_btn.show()
            self._sync_file_name_label()

        def _on_commit_rename(self, *_args: Any) -> None:
            if not self._renaming:
                return
            proposed = self.rename_entry.get_text().strip()
            ok, new_stem, err = rename_diary_file(self._active_vault, self._committed_stem, proposed)
            if ok:
                self._committed_stem = new_stem
                self.err_lbl.hide()
                self._renaming = False
                self.rename_box.hide()
                self.file_name_btn.show()
                self._sync_file_name_label()
                self._flash_status(f"Renamed → {new_stem}.md ✓")
                self.text_view.grab_focus()
            else:
                self.err_lbl.set_text(err)
                self.err_lbl.show()
                self.rename_entry.grab_focus()

        def _on_rename_key_press(self, _w: Any, ev: Any) -> bool:
            if ev.keyval == Gdk.KEY_Escape:
                self._cancel_rename()
                self.text_view.grab_focus()
                return True
            return False

        def _on_rename_focus_out(self, _w: Any, _ev: Any) -> bool:
            # Clicking anywhere else reverts to the last committed name (never today's date if already renamed)
            if self._renaming:
                GLib.idle_add(lambda: (self._cancel_rename(), False)[1])
            return False

        def _on_text_view_click(self, _w: Any, ev: Any) -> bool:
            if self._renaming and ev.button in (1, 3):
                self._cancel_rename()
            return False

        def _on_open_file_menu(self, btn: Gtk.Button) -> None:
            if self._renaming:
                self._cancel_rename()
            menu = Gtk.Menu()
            today_stem = datetime.now().strftime("%Y-%m-%d")

            new_item = Gtk.MenuItem(label=f"+ Today ({today_stem}.md)")
            new_item.connect("activate", lambda *_: self._switch_to_today(today_stem))
            menu.append(new_item)

            files = list_folder_md_files(self._active_vault)
            if files:
                menu.append(Gtk.SeparatorMenuItem())
                for stem in files[:35]:
                    prefix = "● " if stem == self._committed_stem else "   "
                    mi = Gtk.MenuItem(label=f"{prefix}{stem}.md")
                    mi.connect("activate", lambda _m, s=stem: self._open_existing_file(s))
                    menu.append(mi)
            else:
                empty_item = Gtk.MenuItem(label="(No .md files in this folder)")
                empty_item.set_sensitive(False)
                menu.append(empty_item)

            menu.show_all()
            menu.popup_at_widget(btn, Gdk.Gravity.SOUTH_WEST, Gdk.Gravity.NORTH_WEST, None)

        def _has_unsaved_changes(self) -> bool:
            buf = self.text_view.get_buffer()
            text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)
            return bool(text.strip()) and text != self._loaded_text

        def _switch_to_today(self, today_stem: str) -> None:
            if self._has_unsaved_changes():
                self.err_lbl.set_text("Unsaved changes — press Enter to save before switching files.")
                self.err_lbl.show()
                self.text_view.grab_focus()
                return
            self._committed_stem = today_stem
            self._loaded_text = ""
            self._editing_existing = False
            self.text_view.get_buffer().set_text("")
            self.err_lbl.hide()
            self._sync_file_name_label()
            self.text_view.grab_focus()

        def _open_existing_file(self, stem: str) -> None:
            if self._has_unsaved_changes():
                self.err_lbl.set_text("Unsaved changes — press Enter to save before switching files.")
                self.err_lbl.show()
                self.text_view.grab_focus()
                return
            ok, content, err = read_diary_file(self._active_vault, stem)
            if not ok:
                self.err_lbl.set_text(err)
                self.err_lbl.show()
                return
            self._committed_stem = stem
            self._loaded_text = content
            self._editing_existing = True
            buf = self.text_view.get_buffer()
            buf.set_text(content)
            buf.place_cursor(buf.get_end_iter())
            self.err_lbl.hide()
            self._sync_file_name_label()
            self.text_view.grab_focus()

        def _rebuild_folder_combo(self) -> None:
            self._suppress_combo = True
            self.folder_combo.remove_all()
            if not self._vault_dirs:
                self.folder_combo.append("__none__", "Select folder…")
            for fpath in self._vault_dirs:
                name = Path(fpath).expanduser().name or fpath
                self.folder_combo.append(fpath, name)
            self.folder_combo.append("__browse__", "+ Add Folder…")
            if self._active_vault and self._active_vault in self._vault_dirs:
                self.folder_combo.set_active_id(self._active_vault)
                self.folder_combo.set_tooltip_text(f"Target folder: {self._active_vault}")
            else:
                self.folder_combo.set_active(0)
                self.folder_combo.set_tooltip_text("Choose or add an Obsidian diary folder")
            self._suppress_combo = False

        def _on_folder_changed(self, combo: Gtk.ComboBoxText) -> None:
            if self._suppress_combo:
                return
            if self._renaming:
                self._cancel_rename()
            chosen_id = combo.get_active_id()
            if chosen_id == "__browse__":
                dlg = Gtk.FileChooserDialog(
                    title="Add Obsidian Diary Folder",
                    parent=self,
                    action=Gtk.FileChooserAction.SELECT_FOLDER,
                )
                dlg.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, Gtk.STOCK_OPEN, Gtk.ResponseType.OK)
                if self._active_vault and Path(self._active_vault).expanduser().is_dir():
                    dlg.set_current_folder(str(Path(self._active_vault).expanduser()))
                if dlg.run() == Gtk.ResponseType.OK:
                    new_dir = dlg.get_filename()
                    if new_dir:
                        if new_dir not in self._vault_dirs:
                            self._vault_dirs.append(new_dir)
                        self._active_vault = new_dir
                        self._persist_diary_cfg()
                dlg.destroy()
                self._rebuild_folder_combo()
                self.text_view.grab_focus()
                return
            if chosen_id and chosen_id != "__none__":
                self._active_vault = chosen_id
                self.folder_combo.set_tooltip_text(f"Target folder: {self._active_vault}")
                self._persist_diary_cfg()
                self.err_lbl.hide()
                self.text_view.grab_focus()

        def _sync_snap_btn_style(self) -> None:
            ctx = self.snap_btn.get_style_context()
            if self._magnetic_snap:
                ctx.add_class("diary-snap-on")
                self.snap_btn.set_tooltip_text("Magnetic snap enabled")
            else:
                ctx.remove_class("diary-snap-on")
                self.snap_btn.set_tooltip_text("Magnetic snap disabled")

        def _effective_height(self) -> int:
            _ax, _ay, _aw, ah = self._get_workarea()
            target_h = card_h + (205 if self._agenda_expanded else 0)
            return min(max(180, target_h), max(220, ah - 24))

        def _sync_window_size(self) -> None:
            eff_h = self._effective_height()
            self.set_size_request(card_w, eff_h)
            self.resize(card_w, eff_h)

        def _apply_ratio_position(self, *, animate: bool = False) -> None:
            self._sync_window_size()
            ax, ay, aw, ah = self._get_workarea()
            eff_h = self._effective_height()
            if self._magnetic_snap:
                _zone, self._pos_rx, self._pos_ry = snap_to_nearest_zone(self._pos_rx, self._pos_ry)
            x, y = ratios_to_screen_pos(self._pos_rx, self._pos_ry, ax, ay, aw, ah, card_w, eff_h)
            if animate:
                self._animate_move_to(x, y)
            else:
                self._stop_move_anim()
                self.move(x, y)

        def _on_toggle_snap(self, *_args: Any) -> None:
            if self._renaming:
                self._cancel_rename()
            self._magnetic_snap = not self._magnetic_snap
            self._sync_snap_btn_style()
            if self._magnetic_snap:
                ax, ay, aw, ah = self._get_workarea()
                cx, cy = self.get_position()
                rx, ry = screen_pos_to_ratios(cx, cy, ax, ay, aw, ah, card_w, self._effective_height())
                _zone, self._pos_rx, self._pos_ry = snap_to_nearest_zone(rx, ry)
                nx, ny = ratios_to_screen_pos(self._pos_rx, self._pos_ry, ax, ay, aw, ah, card_w, self._effective_height())
                self._animate_move_to(nx, ny)
            self._persist_diary_cfg()
            self.text_view.grab_focus()

        def _on_button_press(self, _w: Any, ev: Any) -> bool:
            if ev.button == 3 and self._renaming:
                # Right-clicking anywhere cancels rename and reverts to last committed name
                self._cancel_rename()
                return True
            if ev.button != 1:
                return False
            if self._renaming:
                self._cancel_rename()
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
            ny = max(ay, min(ay + ah - self._effective_height(), int(ev.y_root) - self._drag_off_y))
            self.move(nx, ny)
            return True

        def _on_button_release(self, _w: Any, _ev: Any) -> bool:
            if not self._dragging:
                return False
            self._dragging = False
            ax, ay, aw, ah = self._get_workarea()
            cx, cy = self.get_position()
            rx, ry = screen_pos_to_ratios(cx, cy, ax, ay, aw, ah, card_w, self._effective_height())
            if self._magnetic_snap:
                _zone, rx, ry = snap_to_nearest_zone(rx, ry)
                nx, ny = ratios_to_screen_pos(rx, ry, ax, ay, aw, ah, card_w, self._effective_height())
                self._animate_move_to(nx, ny)
            self._pos_rx, self._pos_ry = rx, ry
            self._persist_diary_cfg()
            return True

        def focus_input(self) -> bool:
            self._rebuild_agenda_panel()
            self._apply_ratio_position(animate=False)
            self.present()
            self.text_view.grab_focus()
            return False

        def _flash_status(self, msg: str) -> None:
            if self._status_timer_id is not None:
                GLib.source_remove(self._status_timer_id)
                self._status_timer_id = None
            ctx = self.hint_lbl.get_style_context()
            ctx.remove_class("diary-hint")
            ctx.add_class("diary-saved")
            self.hint_lbl.set_text(msg)

            def _restore_hint() -> bool:
                self._status_timer_id = None
                c = self.hint_lbl.get_style_context()
                c.remove_class("diary-saved")
                c.add_class("diary-hint")
                self.hint_lbl.set_text("Enter Save · Shift+Enter Newline · Ctrl+Enter Close · Esc")
                return False

            self._status_timer_id = GLib.timeout_add(1600, _restore_hint)

        def _submit(self, *, close_after: bool = True) -> None:
            if self._renaming:
                self._cancel_rename()
            buf = self.text_view.get_buffer()
            raw = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)
            if not raw.strip():
                if close_after:
                    Gtk.main_quit()
                return
            if self._editing_existing:
                ok, _target, err = write_diary_full_file(self._active_vault, self._committed_stem, raw)
            else:
                ok, _target, err = append_diary_entry(
                    self._active_vault, raw, file_stem=self._committed_stem
                )
            if ok:
                self.err_lbl.hide()
                if close_after:
                    Gtk.main_quit()
                else:
                    if not self._editing_existing:
                        buf.set_text("")
                        self._loaded_text = ""
                    else:
                        self._loaded_text = raw
                    self._flash_status(f"Saved {self._committed_stem}.md ✓ {datetime.now().strftime('%H:%M')}")
                    self.text_view.grab_focus()
            else:
                self.err_lbl.set_text(err)
                self.err_lbl.show()
                self.text_view.grab_focus()

        def _sync_widget_agenda(self) -> None:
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

        def _on_toggle_agenda_panel(self, *_args: Any) -> None:
            self._agenda_expanded = not self._agenda_expanded
            self._persist_diary_cfg()
            self._rebuild_agenda_panel()
            self._apply_ratio_position(animate=False)

        def _on_agenda_toggle_add(self, *_args: Any) -> None:
            self._agenda_show_add = not self._agenda_show_add
            if self._agenda_show_add and not self._agenda_expanded:
                self._agenda_expanded = True
                self._persist_diary_cfg()
                self._apply_ratio_position(animate=False)
            self._rebuild_agenda_panel()

        def _on_agenda_open_add_bucket(self, _btn: Gtk.Button, bucket: str) -> None:
            self._agenda_add_bucket = bucket
            self._agenda_show_add = True
            if not self._agenda_expanded:
                self._agenda_expanded = True
                self._persist_diary_cfg()
                self._apply_ratio_position(animate=False)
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
            self.text_view.grab_focus()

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
                self._sync_widget_agenda()
            self._agenda_show_add = False
            self._rebuild_agenda_panel()

        def _on_agenda_toggle_task(self, _chk: Gtk.CheckButton, task_id: int) -> None:
            carry = bool(config.get("agenda", {}).get("carry_over_unfinished", True))
            toggle_task(paths, task_id, carry_over_unfinished=carry)
            play_event_sound(paths, config, "check")
            self._sync_widget_agenda()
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
                self._sync_widget_agenda()
            self._rebuild_agenda_panel()

        def _on_agenda_delete_task(self, _btn: Gtk.Button, task_id: int) -> None:
            carry = bool(config.get("agenda", {}).get("carry_over_unfinished", True))
            remove_task(paths, task_id, carry_over_unfinished=carry)
            self._sync_widget_agenda()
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
            self.agenda_meta_lbl.set_xalign(0.0)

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
                b_btn.get_style_context().add_class("diary-agenda-bucket")
                ent = Gtk.Entry()
                ent.set_placeholder_text(f"Add to {labels.get(self._agenda_add_bucket, 'Today')}… Enter")
                ent.get_style_context().add_class("diary-agenda-entry")
                b_btn.connect("clicked", self._on_agenda_cycle_bucket, ent)
                ent.connect("activate", self._on_agenda_submit_add)
                ent.connect("key-press-event", self._on_agenda_inline_key)
                c_btn = Gtk.Button(label="×")
                c_btn.get_style_context().add_class("diary-icon-btn")
                c_btn.connect("clicked", self._on_agenda_cancel_inline)
                add_row.pack_start(b_btn, False, False, 0)
                add_row.pack_start(ent, True, True, 0)
                add_row.pack_end(c_btn, False, False, 0)
                self.agenda_panel.pack_start(add_row, False, False, 0)
                focus_target = ent

            sc = Gtk.ScrolledWindow()
            sc.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            sc.set_propagate_natural_height(True)
            sc.set_max_content_height(155)
            sc.get_style_context().add_class("diary-agenda-scroll")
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
                s_btn.get_style_context().add_class("diary-agenda-sub")
                if extra_cls:
                    s_btn.get_style_context().add_class(extra_cls)
                s_btn.connect("clicked", self._on_agenda_toggle_sub, sub_key)

                s_add = Gtk.Button(label="+")
                s_add.set_relief(Gtk.ReliefStyle.NONE)
                s_add.get_style_context().add_class("diary-icon-btn")
                s_add.connect("clicked", self._on_agenda_open_add_bucket, sub_key)
                s_row.pack_start(s_btn, True, True, 0)
                s_row.pack_end(s_add, False, False, 0)
                inner_box.pack_start(s_row, False, False, 0)

                if not expanded:
                    return
                if not items:
                    em = Gtk.Label(label=empty_txt)
                    em.set_xalign(0.0)
                    em.get_style_context().add_class("diary-hint")
                    inner_box.pack_start(em, False, False, 1)
                    return

                for task in items:
                    tid = int(task.get("id", 0))
                    t_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
                    if self._agenda_editing_id == tid:
                        ed = Gtk.Entry()
                        ed.set_text(str(task.get("title", "")))
                        ed.get_style_context().add_class("diary-agenda-entry")
                        ed.connect("activate", self._on_agenda_submit_edit, tid)
                        ed.connect("key-press-event", self._on_agenda_inline_key)
                        c_ed = Gtk.Button(label="×")
                        c_ed.get_style_context().add_class("diary-icon-btn")
                        c_ed.connect("clicked", self._on_agenda_cancel_inline)
                        t_row.pack_start(ed, True, True, 0)
                        t_row.pack_end(c_ed, False, False, 0)
                        focus_target = ed
                    else:
                        chk = Gtk.CheckButton(label=str(task.get("title", "")))
                        is_done = bool(task.get("completed", False))
                        chk.set_active(is_done)
                        chk.set_valign(Gtk.Align.START)
                        chk.get_style_context().add_class("diary-task-done" if is_done else "diary-task-check")
                        lbl_child = chk.get_child()
                        if isinstance(lbl_child, Gtk.Label):
                            lbl_child.set_line_wrap(True)
                            lbl_child.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
                            lbl_child.set_xalign(0.0)
                        chk.connect("toggled", self._on_agenda_toggle_task, tid)
                        t_row.pack_start(chk, True, True, 0)

                        if show_age and str(task.get("age_label", "")).strip():
                            age_l = Gtk.Label(label=str(task.get("age_label", "")))
                            age_l.get_style_context().add_class("diary-age-badge")
                            t_row.pack_start(age_l, False, False, 2)

                        ed_btn = Gtk.Button(label="✎")
                        ed_btn.set_relief(Gtk.ReliefStyle.NONE)
                        ed_btn.get_style_context().add_class("diary-icon-btn")
                        ed_btn.connect("clicked", self._on_agenda_start_edit, tid)
                        del_btn = Gtk.Button(label="×")
                        del_btn.set_relief(Gtk.ReliefStyle.NONE)
                        del_btn.get_style_context().add_class("diary-icon-btn")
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
                extra_cls="diary-agenda-sub-today",
            )
            _add_sub(
                "tomorrow",
                "TOMORROW'S TO-DO",
                ag.get("tomorrow_tasks", []),
                self._agenda_tomorrow_exp,
                "Nothing queued for tomorrow",
                extra_cls="diary-agenda-sub-tomorrow",
            )
            _add_sub(
                "backlog",
                "BACKLOG",
                ag.get("backlog_tasks", []),
                self._agenda_backlog_exp,
                "No backlog tasks",
                show_age=True,
            )

            sc.add(inner_box)
            self.agenda_panel.pack_start(sc, True, True, 0)
            self.agenda_panel.set_no_show_all(False)
            self.agenda_panel.show_all()
            self.agenda_panel.set_no_show_all(True)
            if focus_target is not None:
                GLib.idle_add(lambda w=focus_target: (w.grab_focus(), False)[1])

        def _on_key_press(self, _w: Any, ev: Any) -> bool:
            keyval = ev.keyval
            state = ev.state
            if keyval == Gdk.KEY_Escape:
                if self._minimized:
                    self._on_toggle_minimize()
                    return True
                if self._renaming:
                    self._cancel_rename()
                    self.text_view.grab_focus()
                    return True
                Gtk.main_quit()
                return True
            # Full .md save on Enter / Ctrl+Enter ONLY when the writing TextView has focus
            if self.text_view.has_focus() and keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
                if state & Gdk.ModifierType.CONTROL_MASK:
                    self._submit(close_after=True)
                    return True
                if state & Gdk.ModifierType.SHIFT_MASK:
                    return False
                self._submit(close_after=False)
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
            bg_a = max(0.84, min(0.97, float(theme_cfg.get("opacity", 0.92)) + 0.05))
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

        def _on_destroy(self, *_args: Any) -> None:
            self._stop_move_anim()
            if self._status_timer_id is not None:
                GLib.source_remove(self._status_timer_id)
                self._status_timer_id = None
            try:
                pid_path.unlink(missing_ok=True)
            except OSError:
                pass
            Gtk.main_quit()

    win = DiaryOverlayWindow()

    def _handle_usr1(*_args: Any) -> None:
        GLib.idle_add(win.focus_input)

    def _handle_term(*_args: Any) -> None:
        GLib.idle_add(lambda: (win._submit(close_after=True), False)[1])

    signal.signal(signal.SIGUSR1, _handle_usr1)
    signal.signal(signal.SIGTERM, _handle_term)

    win.show_all()
    GLib.idle_add(win.focus_input)
    GLib.timeout_add(80, win.focus_input)
    try:
        Gtk.main()
    finally:
        try:
            pid_path.unlink(missing_ok=True)
        except OSError:
            pass
        lock_fh.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
