"""Velpane Agent — Embedded Vte.Terminal running Pi or Hermes with auto-OmniRoute."""

from __future__ import annotations

import argparse
import fcntl
import math
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from .agent_backend import (
    get_configured_clis,
    is_omniroute_up,
    resolve_cli_profile,
    start_omniroute_if_needed,
    stop_agent_services,
)
from .config import AppPaths, load_config, read_json_safe
from .themes import derive_surface_colors, get_aura_stops, rgba_css
from .easing import evaluate_easing

def _build_agent_css(theme: dict[str, Any]) -> bytes:
    s = derive_surface_colors(theme)
    css = f"""
window, .agent-root {{
    background-color: transparent;
    color: {s['text']};
    font-family: "Ubuntu", "Noto Sans", "DejaVu Sans", sans-serif;
}}
.agent-inner {{
    padding: 10px 10px 10px 10px;
}}
.prism-brand {{
    font-size: 12px;
    font-weight: 700;
    color: {s['accent1']};
}}
.agent-btn {{
    background-color: transparent;
    border: none;
    box-shadow: none;
    color: {s['muted']};
    padding: 2px 6px;
    border-radius: 6px;
    font-size: 11px;
}}
.agent-btn:hover {{
    color: {s['accent2']};
    background-color: {rgba_css(s['accent2'], 0.16)};
}}
.agent-btn-active {{
    color: {s['text']};
    background-color: {rgba_css(s['accent1'], 0.28)};
    border-radius: 6px;
    font-weight: 700;
}}
.agent-collapse-tab {{
    background-color: transparent;
    border: none;
    box-shadow: none;
    color: {s['accent1']};
    font-size: 15px;
    font-weight: 700;
    padding: 8px 6px;
}}
.agent-collapse-tab:hover {{
    color: {s['accent2']};
}}
.status-lbl {{
    font-size: 10px;
    color: {s['muted']};
}}
"""
    return css.encode("utf-8")

def _rounded_rect(cr: Any, x: float, y: float, w: float, h: float, r: float) -> None:
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def _create_prism_logo(size: int, Gtk: Any, cairo: Any) -> Any:
    da = Gtk.DrawingArea()
    da.set_size_request(size, size)

    def on_draw(_w: Any, cr: Any) -> bool:
        cx, cy = size / 2.0, size / 2.0
        r = size * 0.44
        cr.move_to(cx, cy - r)
        cr.line_to(cx + r * 0.85, cy)
        cr.line_to(cx, cy + r)
        cr.line_to(cx - r * 0.85, cy)
        cr.close_path()
        grad = cairo.LinearGradient(cx - r, cy - r, cx + r, cy + r)
        grad.add_color_stop_rgba(0.0, 0.62, 0.07, 0.22, 0.98)
        grad.add_color_stop_rgba(0.55, 0.96, 0.25, 0.37, 0.98)
        grad.add_color_stop_rgba(1.0, 0.22, 0.74, 0.97, 0.98)
        cr.set_source(grad)
        cr.fill_preserve()
        cr.set_line_width(1.0)
        cr.set_source_rgba(1.0, 0.85, 0.90, 0.65)
        cr.stroke()
        return False

    da.connect("draw", on_draw)
    return da


def _rgba(Gdk: Any, hex_str: str, alpha: float = 1.0) -> Any:
    c = Gdk.RGBA()
    c.parse(hex_str)
    c.alpha = alpha
    return c


def _launch_xfce_terminal_fallback(agent_cmd: str, main_x: int, main_y: int, main_h: int) -> int:
    """Fallback if gir1.2-vte-2.91 is not installed yet: opens positioned xfce4-terminal."""
    term = shutil.which("xfce4-terminal") or shutil.which("x-terminal-emulator")
    if not term:
        return 1
    x = max(10, main_x - 460 - 10)
    y = max(16, main_y + max(0, main_h - 540))
    cmd = [
        term,
        "--hide-menubar",
        "--hide-borders",
        "--hide-scrollbar",
        "--title=Velpane Agent",
        f"--geometry=56x28+{x}+{y}",
        "-e",
        f"bash -lc '{agent_cmd}; exec bash'",
    ]
    subprocess.Popen(cmd, start_new_session=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Velpane embedded CLI terminal.")
    parser.add_argument("--cli", default=None, help="Which configured CLI agent ID to run.")
    args = parser.parse_args(argv)

    paths = AppPaths.detect()
    paths.ensure_dirs()
    config = load_config(paths)
    initial_profile = resolve_cli_profile(config, args.cli)
    args.cli = initial_profile["id"]

    lock_fh = open(paths.runtime_dir / "agent_widget.lock", "w", encoding="utf-8")
    try:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock_fh.close()
        return 0

    try:
        import cairo  # type: ignore[import-not-found]
        import gi  # type: ignore[import-not-found]

        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        gi.require_version("Vte", "2.91")
        from gi.repository import Gdk, Gio, GLib, Gtk, Pango, Vte  # type: ignore[import-not-found]
    except (ImportError, ValueError):
        # Only boot OmniRoute if the chosen CLI profile requires it
        if initial_profile.get("needs_omniroute", False):
            start_omniroute_if_needed(paths)
        g = read_json_safe(paths.runtime_dir / "main_geom.json", {"x": 920, "y": 16, "h": 680})
        return _launch_xfce_terminal_fallback(
            initial_profile["command"], int(g.get("x", 920)), int(g.get("y", 16)), int(g.get("h", 680))
        )

    provider = Gtk.CssProvider()
    try:
        provider.load_from_data(_build_agent_css(config.get("theme", {})))
        scr = Gdk.Screen.get_default()
        if scr is not None:
            Gtk.StyleContext.add_provider_for_screen(
                scr, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )
    except Exception as exc:
        print(f"Agent CSS warning: {exc}", file=sys.stderr)

    class PrismTerminalWindow(Gtk.Window):
        def __init__(self) -> None:
            super().__init__(type=Gtk.WindowType.TOPLEVEL)
            self.set_title("Velpane Agent")
            self.set_decorated(False)
            self.set_resizable(False)
            self.set_skip_taskbar_hint(True)
            self.set_skip_pager_hint(True)
            self.set_keep_below(True)
            self.stick()
            self.set_app_paintable(True)

            screen = self.get_screen()
            vis = screen.get_rgba_visual()
            if vis is not None and screen.is_composited():
                self.set_visual(vis)

            self.active_cli = args.cli
            self._spawn_gen: int = 0
            self.config = config
            self.collapsed = False
            self.parent_collapsed = bool(config.get("layout", {}).get("collapsed", False))
            self._anim_progress: float = 1.0
            self._anim_start: float = 0.0
            self._anim_timer_id: int | None = None
            self._anim_hide_after: bool = False
            self._hover_pos: tuple[float, float] | None = None
            self._last_hover_draw: float = 0.0
            ag_cfg = self.config.get("agent", {})
            self.card_w = max(420, min(860, int(ag_cfg.get("width", 620))))
            self.card_h = max(360, min(680, int(ag_cfg.get("height", 560))))

            self.add_events(Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
            self.connect("draw", self._on_draw)
            self.connect("motion-notify-event", self._on_motion)
            self.connect("leave-notify-event", self._on_leave)
            self.connect("destroy", Gtk.main_quit)

            self.shell_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            self.add(self.shell_box)

            # Collapsed inner-edge '<' tab aligned beside the main widget's AGENT row
            self.collapsed_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            exp_btn = Gtk.Button(label="<")
            exp_btn.set_tooltip_text("Expand Agent")
            exp_btn.get_style_context().add_class("agent-collapse-tab")
            exp_btn.connect("clicked", self._on_toggle_collapse)
            self.collapsed_box.pack_start(exp_btn, True, True, 0)
            self.shell_box.pack_start(self.collapsed_box, True, True, 0)

            # Expanded Prism Fracture Terminal Container
            self.expanded_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            self.expanded_box.get_style_context().add_class("agent-inner")
            self.shell_box.pack_start(self.expanded_box, True, True, 0)

            # Header bar: Prism Logo + Dynamic CLI switcher + Collapse (>) + Power Off (⏻)
            hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            logo = _create_prism_logo(18, Gtk, cairo)
            brand = Gtk.Label(label="AGENT")
            brand.get_style_context().add_class("prism-brand")

            self._cli_btns_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=3)
            self._cli_btns: dict[str, Gtk.Button] = {}
            self._rebuild_cli_buttons()

            collapse_btn = Gtk.Button(label=">")
            collapse_btn.set_tooltip_text("Collapse panel")
            collapse_btn.get_style_context().add_class("agent-btn")
            collapse_btn.connect("clicked", self._on_toggle_collapse)

            power_btn = Gtk.Button(label="⏻")
            power_btn.set_tooltip_text("Stop active agents")
            power_btn.get_style_context().add_class("agent-btn")
            power_btn.connect("clicked", self._on_power_off)

            hdr.pack_start(logo, False, False, 2)
            hdr.pack_start(brand, False, False, 2)
            hdr.pack_start(self._cli_btns_box, True, True, 2)
            hdr.pack_end(power_btn, False, False, 0)
            hdr.pack_end(collapse_btn, False, False, 0)
            self.expanded_box.pack_start(hdr, False, False, 0)

            # Native Vte.Terminal reskinned to Prism Fracture palette
            self.term = Vte.Terminal()
            self.term.set_scrollback_lines(2000)
            term_pt = max(8, min(15, int(ag_cfg.get("font_size", 9))))
            self.term.set_font(Pango.FontDescription(f"DejaVu Sans Mono {term_pt}"))
            self.term.set_clear_background(False)
            palette = [
                _rgba(Gdk, "#18181B"), _rgba(Gdk, "#F43F5E"), _rgba(Gdk, "#34D399"), _rgba(Gdk, "#FB923C"),
                _rgba(Gdk, "#38BDF8"), _rgba(Gdk, "#A855F7"), _rgba(Gdk, "#22D3EE"), _rgba(Gdk, "#E2E8F0"),
                _rgba(Gdk, "#52525B"), _rgba(Gdk, "#FB7185"), _rgba(Gdk, "#4ADE80"), _rgba(Gdk, "#FACC15"),
                _rgba(Gdk, "#60A5FA"), _rgba(Gdk, "#C084FC"), _rgba(Gdk, "#67E8F9"), _rgba(Gdk, "#F8FAFC"),
            ]
            t_surf = derive_surface_colors(self.config.get("theme", {}))
            self.term.set_colors(
                _rgba(Gdk, t_surf["text"], 1.0),
                _rgba(Gdk, t_surf["bg"], 0.0),
                palette,
            )
            self.term.set_color_cursor(_rgba(Gdk, t_surf["accent1"], 1.0))

            sc = Gtk.ScrolledWindow()
            sc.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            sc.add(self.term)
            self.expanded_box.pack_start(sc, True, True, 0)

            self.status_lbl = Gtk.Label(label="Initializing CLI session…")
            self.status_lbl.set_xalign(0.0)
            self.status_lbl.get_style_context().add_class("status-lbl")
            self.expanded_box.pack_end(self.status_lbl, False, False, 0)

            self._last_alloc_w: int = 0
            self._target_x: int | None = None
            self._target_y: int | None = None
            self._reposition_retries: int = 0
            self.connect("configure-event", self._on_self_configure)
            self._update_cli_buttons()
            self._position_beside_main()
            self._cfg_mon = Gio.File.new_for_path(str(paths.config_file)).monitor_file(
                Gio.FileMonitorFlags.NONE, None
            )
            self._cfg_mon.connect('changed', self._on_parent_cfg_changed)
            self._geom_mon = Gio.File.new_for_path(str(paths.runtime_dir / "main_geom.json")).monitor_file(
                Gio.FileMonitorFlags.NONE, None
            )
            self._geom_mon.connect('changed', self._on_main_geom_changed)
            threading.Thread(target=self._boot_and_spawn, daemon=True).start()

        def _rebuild_cli_buttons(self) -> None:
            for ch in list(self._cli_btns_box.get_children()):
                self._cli_btns_box.remove(ch)
            self._cli_btns = {}
            clis = get_configured_clis(self.config, only_enabled=True)
            if not any(c["id"] == self.active_cli for c in clis):
                clis.append(resolve_cli_profile(self.config, self.active_cli))
            for cli in clis:
                btn = Gtk.Button(label=cli["name"])
                mode = "+ OmniRoute" if cli.get("needs_omniroute") else "Direct CLI"
                btn.set_tooltip_text(f"Run `{cli['command']}` ({mode})")
                btn.get_style_context().add_class("agent-btn")
                btn.connect("clicked", self._on_switch_cli, cli["id"])
                self._cli_btns_box.pack_start(btn, False, False, 0)
                self._cli_btns[cli["id"]] = btn
            self._cli_btns_box.show_all()

        def _update_cli_buttons(self) -> None:
            for key, btn in self._cli_btns.items():
                ctx = btn.get_style_context()
                if self.active_cli == key:
                    ctx.add_class("agent-btn-active")
                else:
                    ctx.remove_class("agent-btn-active")

        def _boot_and_spawn(self, gen: int | None = None) -> None:
            if gen is None:
                gen = self._spawn_gen
            profile = resolve_cli_profile(self.config, self.active_cli)
            if gen != self._spawn_gen:
                return
            if profile.get("needs_omniroute", False):
                GLib.idle_add(self.status_lbl.set_text, f"Starting OmniRoute (port 20128) for {profile['name']}…")
                ok, msg = start_omniroute_if_needed(paths)
                if gen != self._spawn_gen:
                    return
                GLib.idle_add(self._spawn_shell_agent, profile, ok, msg, gen)
            else:
                GLib.idle_add(self._spawn_shell_agent, profile, None, "Direct", gen)

        def _spawn_shell_agent(self, profile: dict[str, Any], omni_ok: bool | None, msg: str, gen: int | None = None) -> bool:
            if gen is not None and gen != self._spawn_gen:
                return False
            if profile.get("needs_omniroute", False):
                omni_txt = "OmniRoute: Ready (20128)" if omni_ok else f"OmniRoute: {msg}"
            else:
                omni_txt = "Direct CLI (OmniRoute off)" if not is_omniroute_up(0.05) else "Direct CLI (OmniRoute running)"
            self.status_lbl.set_text(f"{omni_txt} · Active: {profile['name']}")

            shell = os.environ.get("SHELL", "/bin/bash")
            launch_cmd = f"{profile['command']}; exec bash"

            env_map = os.environ.copy()
            env_map["TERM"] = "xterm-256color"
            env_map["COLORTERM"] = "truecolor"
            for k, v in (profile.get("env") or {}).items():
                env_map[str(k)] = str(v)
            env_list = [f"{k}={v}" for k, v in env_map.items()]

            raw_wd = str(profile.get("workdir", "")).strip()
            wd = os.path.expanduser(raw_wd) if raw_wd else os.path.expanduser("~")
            if not os.path.isdir(wd):
                wd = os.path.expanduser("~")

            self.term.reset(True, True)
            self.term.spawn_async(
                Vte.PtyFlags.DEFAULT,
                wd,
                [shell, "-lic", launch_cmd],
                env_list,
                GLib.SpawnFlags.SEARCH_PATH,
                None,
                None,
                -1,
                None,
                None,
            )
            self.term.grab_focus()
            return False

        def _on_switch_cli(self, _btn: Any, cli_name: str) -> None:
            if cli_name == self.active_cli:
                return
            self.active_cli = cli_name
            self._update_cli_buttons()
            self._spawn_gen += 1
            threading.Thread(target=self._boot_and_spawn, args=(self._spawn_gen,), daemon=True).start()

        def _get_workarea(self) -> tuple[int, int, int, int]:
            display = Gdk.Display.get_default()
            mon = (display.get_primary_monitor() or display.get_monitor(0)) if display else None
            wa = mon.get_workarea() if mon else None
            return (wa.x, wa.y, wa.width, wa.height) if wa else (0, 0, 1366, 736)

        def _on_self_configure(self, _widget: Any, ev: Any) -> bool:
            if self.parent_collapsed:
                return False
            w = int(ev.width)
            size_changed = w > 0 and w != self._last_alloc_w
            pos_drifted = (
                self._target_x is not None
                and self._target_y is not None
                and (abs(int(ev.x) - self._target_x) > 2 or abs(int(ev.y) - self._target_y) > 2)
            )
            if size_changed:
                self._last_alloc_w = w
                self._reposition_retries = 0
                GLib.idle_add(lambda: (self._position_beside_main(), False)[1])
            elif pos_drifted and self._reposition_retries < 5:
                self._reposition_retries += 1
                GLib.idle_add(lambda: (self._position_beside_main(), False)[1])
            return False

        def _get_main_geom(self) -> tuple[int, int, int, int, int]:
            g = read_json_safe(paths.runtime_dir / "main_geom.json", {})
            if all(k in g for k in ("x", "y", "w", "h")):
                return int(g["x"]), int(g["y"]), int(g["w"]), int(g["h"]), int(g.get("bloom_margin", 0))
            ax, ay, aw, ah = self._get_workarea()
            mw = int(config.get("layout", {}).get("width", 360))
            return ax + aw - mw - 16, ay + 16, mw, ah - 32, 0

        def _position_beside_main(self) -> None:
            ax, ay, _aw, ah = self._get_workarea()
            main_x, main_y, _main_w, main_h, bloom_m = self._get_main_geom()
            # Outer edge of the visible main widget card (excluding transparent bloom margin)
            card_left_x = main_x + bloom_m
            card_top_y = main_y + bloom_m
            card_h_vis = max(120, main_h - 2 * bloom_m)
            gap_px = 10
            if self.collapsed:
                tab_w, tab_h = 32, 38
                self.set_size_request(tab_w, tab_h)
                self.resize(tab_w, tab_h)
                self._last_alloc_w = tab_w
                tab_x = max(ax + 4, card_left_x - tab_w - gap_px)
                tab_y = min(ay + ah - tab_h - 14, max(ay + 12, card_top_y + card_h_vis - tab_h - 40))
                self._target_x, self._target_y = tab_x, tab_y
                self.move(tab_x, tab_y)
            else:
                ag_cfg = self.config.get("agent", {})
                self.card_w = max(420, min(860, int(ag_cfg.get("width", 620))))
                want_h = max(360, min(680, int(ag_cfg.get("height", 560))))
                self.card_h = min(want_h, max(360, ah - 72))
                self.set_size_request(self.card_w, self.card_h)
                self.resize(self.card_w, self.card_h)
                # Account for Vte.Terminal minimum/natural width so right edge never overlaps main widget
                _min_w, nat_w = self.get_preferred_width()
                cur_w, cur_h = self.get_size()
                actual_w = max(self.card_w, nat_w, cur_w, self._last_alloc_w)
                actual_h = max(self.card_h, cur_h)
                self._last_alloc_w = actual_w
                y_pos = min(ay + ah - actual_h - 16, max(ay + 12, card_top_y + card_h_vis - actual_h))
                x_pos = max(ax + 4, card_left_x - actual_w - gap_px)
                self._target_x, self._target_y = x_pos, y_pos
                self.move(x_pos, y_pos)

        def _on_main_geom_changed(self, _m: Any, _f: Any, _o: Any, ev: Any) -> None:
            if ev in (
                Gio.FileMonitorEvent.CHANGED,
                Gio.FileMonitorEvent.CREATED,
                Gio.FileMonitorEvent.CHANGES_DONE_HINT,
                Gio.FileMonitorEvent.MOVED_IN,
            ):
                if not self.parent_collapsed:
                    GLib.idle_add(lambda: (self._position_beside_main(), False)[1])

        def _on_parent_cfg_changed(self, _m: Any, _f: Any, _o: Any, ev: Any) -> None:
            if ev in (
                Gio.FileMonitorEvent.CHANGED,
                Gio.FileMonitorEvent.CREATED,
                Gio.FileMonitorEvent.CHANGES_DONE_HINT,
                Gio.FileMonitorEvent.MOVED_IN,
            ):
                GLib.idle_add(self._apply_parent_config)

        def _apply_parent_config(self) -> bool:
            self.config = load_config(paths)
            try:
                provider.load_from_data(_build_agent_css(self.config.get("theme", {})))
                t_surf = derive_surface_colors(self.config.get("theme", {}))
                self.term.set_color_foreground(_rgba(Gdk, t_surf["text"], 1.0))
                self.term.set_color_cursor(_rgba(Gdk, t_surf["accent1"], 1.0))
                self._rebuild_cli_buttons()
                self._update_cli_buttons()
                self.queue_draw()
            except Exception:
                pass
            if not self.config.get("widget_enabled", True):
                self.hide()
                return False
            new_parent_col = bool(self.config.get("layout", {}).get("collapsed", False))
            if new_parent_col != self.parent_collapsed:
                self.parent_collapsed = new_parent_col
                if self.parent_collapsed:
                    # Smoothly fade out and hide when parent main widget collapses
                    self._start_anim(fade_out=True)
                else:
                    # Reappear smoothly when parent main widget expands again
                    self.show()
                    self._sync_visibility(animate=True)
            elif not self.parent_collapsed:
                if not self.get_visible():
                    # Was hidden by widget_enabled=False; show again when re-enabled
                    self.show()
                    self._sync_visibility(animate=True)
                else:
                    self._position_beside_main()
            return False

        def _start_anim(self, *, fade_out: bool = False) -> None:
            eff = self.config.get("effects", {})
            if not eff.get("agent_animations", True):
                self._anim_progress = 1.0
                self.shell_box.set_opacity(1.0)
                if fade_out:
                    self.hide()
                self.queue_draw()
                return
            easing_name = str(eff.get("easing", "s_curve"))
            if easing_name == "none":
                self._anim_progress = 1.0
                self.shell_box.set_opacity(1.0)
                if fade_out:
                    self.hide()
                self.queue_draw()
                return

            if self._anim_timer_id is not None:
                GLib.source_remove(self._anim_timer_id)
                self._anim_timer_id = None
            self._anim_progress = 0.0
            self._anim_start = time.monotonic()
            self._anim_hide_after = fade_out
            self._anim_timer_id = GLib.timeout_add(16, self._tick_anim)

        def _tick_anim(self) -> bool:
            eff = self.config.get("effects", {})
            dur_ms = max(120, int(eff.get("animate_ms", 450)))
            easing_name = str(eff.get("easing", "s_curve"))
            t = min(1.0, ((time.monotonic() - self._anim_start) * 1000.0) / float(dur_ms))
            p = evaluate_easing(easing_name, t)
            self._anim_progress = p

            if self._anim_hide_after:
                self.shell_box.set_opacity(max(0.0, 1.0 - p))
            else:
                self.shell_box.set_opacity(max(0.2, min(1.0, 0.25 + 0.75 * p)))
            self.queue_draw()

            if t >= 1.0:
                self._anim_timer_id = None
                if self._anim_hide_after:
                    self.hide()
                self.shell_box.set_opacity(1.0)
                return False
            return True

        def _sync_visibility(self, *, animate: bool = False) -> None:
            if self.parent_collapsed or not self.config.get("widget_enabled", True):
                self.hide()
                return
            if self.collapsed:
                self.expanded_box.hide()
                self.collapsed_box.show_all()
            else:
                self.collapsed_box.hide()
                self.expanded_box.show_all()
                self.term.grab_focus()
            self._position_beside_main()
            if animate:
                self._start_anim(fade_out=False)
            self.queue_draw()

        def _on_toggle_collapse(self, *_a: Any) -> None:
            self.collapsed = not self.collapsed
            self._sync_visibility(animate=True)

        def _on_motion(self, _w: Any, event: Any) -> bool:
            now = time.monotonic()
            if (now - self._last_hover_draw) >= 0.033:
                wx, wy = self.get_position()
                self._hover_pos = (float(event.x_root) - wx, float(event.y_root) - wy)
                self._last_hover_draw = now
                self.queue_draw()
            return False

        def _on_leave(self, _w: Any, _e: Any) -> bool:
            if self._hover_pos is not None:
                self._hover_pos = None
                self.queue_draw()
            return False

        def _on_draw(self, widget: Gtk.Widget, cr: Any) -> bool:
            alloc = widget.get_allocation()
            w, h = float(alloc.width), float(alloc.height)
            radius = 11.0 if self.collapsed else 16.0

            cr.set_operator(cairo.OPERATOR_SOURCE)
            cr.set_source_rgba(0, 0, 0, 0)
            cr.paint()
            cr.set_operator(cairo.OPERATOR_OVER)

            t_cfg = self.config.get("theme", {})
            t_surf = derive_surface_colors(t_cfg)
            t_stops = get_aura_stops(t_cfg)
            bg_r, bg_g, bg_b = t_surf["bg_rgb"]
            bd_r, bd_g, bd_b = t_surf["bd_rgb"]
            bg_a = max(0.82, min(0.96, float(t_cfg.get("opacity", 0.90))))

            _rounded_rect(cr, 2.0, 2.0, w - 4.0, h - 4.0, radius)
            cr.set_source_rgba(bg_r, bg_g, bg_b, bg_a)
            cr.fill_preserve()

            _rounded_rect(cr, 2.0, 2.0, w - 4.0, h - 4.0, radius)
            cr.set_line_width(max(1.0, float(t_cfg.get("border_width", 1.2))))
            cr.set_source_rgba(bd_r, bd_g, bd_b, 0.45)
            cr.stroke()

            if self._hover_pos is not None:
                hx, hy = self._hover_pos
                edge_dist = min(hx, hy, w - hx, h - hy)
                if edge_dist < 110.0:
                    prox = max(0.18, min(1.0, 1.0 - (edge_dist / 110.0)))
                    cr.save()
                    rgb = cairo.LinearGradient(0.0, 0.0, w, h)
                    for pos, sr, sg, sb in t_stops:
                        rgb.add_color_stop_rgba(pos, sr, sg, sb, 0.95 * prox)
                    cr.arc(hx, hy, 125.0, 0.0, 2.0 * math.pi)
                    cr.clip()
                    for lw in (4.8, 2.0):
                        _rounded_rect(cr, 2.0, 2.0, w - 4.0, h - 4.0, radius)
                        cr.set_line_width(lw)
                        cr.set_source(rgb)
                        cr.stroke()
                    cr.restore()
            if 0.0 < self._anim_progress < 1.0 and self.config.get("effects", {}).get("neon_sweep", True):
                cr.save()
                _rounded_rect(cr, 2.0, 2.0, w - 4.0, h - 4.0, radius)
                cr.clip()
                p_clamped = max(0.0, min(1.0, self._anim_progress))
                sw = (w - 4.0) * p_clamped
                alpha = math.sin(p_clamped * math.pi) * 0.95
                g = cairo.LinearGradient(2.0, 0.0, max(3.0, sw), 0.0)
                a1r, a1g, a1b = t_surf["a1_rgb"]
                a2r, a2g, a2b = t_surf["a2_rgb"]
                g.add_color_stop_rgba(0.0, a1r, a1g, a1b, alpha)
                g.add_color_stop_rgba(1.0, a2r, a2g, a2b, alpha)
                cr.set_source(g)
                cr.rectangle(2.0, 2.0, sw, 3.0)
                cr.fill()
                cr.restore()
            return False

        def _on_power_off(self, *_a: Any) -> None:
            stop_bin = Path.home() / '.local/bin/dashboard-agent-stop'
            if stop_bin.exists():
                subprocess.Popen([str(stop_bin)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            stop_agent_services(paths)
            Gtk.main_quit()

    win = PrismTerminalWindow()
    win.show_all()
    win._sync_visibility(animate=True)
    # Re-apply position after Xfwm4 finishes initial Smart Placement on map
    GLib.idle_add(lambda: (win._position_beside_main(), False)[1])
    GLib.timeout_add(120, lambda: (win._position_beside_main(), False)[1])
    Gtk.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
