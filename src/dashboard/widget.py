"""Phase 3.5 Customizable GTK3 + Cairo Desktop Widget for Linux Mint Xfce.

- Live-reloads theme, colors, opacity, radius, effects, layout, and modules via inotify
- 0.0% idle CPU; 60 FPS custom easing animations only during refresh transitions
- Interactive drag-to-move with magnetic desktop border snapping & resize grip
- Built-in synthesized UI sound effects & Cairo light effects (glow, sheen, spotlight)
"""

from __future__ import annotations

import ctypes
import fcntl
import gc
import math
import re
import socket
import shutil
import subprocess
import sys
import threading
import time
from datetime import date
from typing import Any

from pathlib import Path
from .agent_backend import get_configured_clis
from .themes import derive_surface_colors, get_aura_stops
from .config import AppPaths, hex_to_rgb, load_config, read_json_safe, save_config, write_json_atomic
from .easing import evaluate_easing, snap_position
from .fx_engine import (
    BackdropFXRenderer,
    JellyPhysicsEngine,
    MediaBackdropEngine,
    Tilt3DEngine,
    WaterRippleEngine,
    build_section_override_css,
)
from .modules.agenda import add_task, remove_task, toggle_task
from .modules.study import (
    check_timer_finished,
    enforce_focus_window_guard,
    is_study_focus_active,
    load_study_state,
    reset_focus_guard_session,
    start_study_sync_server,
)
CATEGORIES: tuple[str, ...] = ("CPU", "GPU", "RAM", "SSD", "MOBO", "PSU", "MONITOR", "OTHER")
from .power import set_widget_enabled
from .modules.audiovis import AudioVisEngine, NUM_BANDS, PRISM_FRAG_SHADER, PRISM_VERT_SHADER
from .modules.aura_bg import create_aura_backing_window
from .modules.sysmon import LiveSystemSampler
from .sound import play_event_sound


def _safe_float(val: Any, default: float) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _safe_int(val: Any, default: int) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        try:
            return int(float(val))
        except (TypeError, ValueError):
            return default


def _build_css(config: dict[str, Any]) -> bytes:
    theme = config.get("theme", {})
    if not isinstance(theme, dict):
        theme = {}
    layout = config.get("layout", {})
    if not isinstance(layout, dict):
        layout = {}
    # derive_surface_colors cleans every hex to a safe #RRGGBB value, so a
    # hand-edited or imported config can never inject broken CSS here.
    _surfaces = derive_surface_colors(theme)
    accent1 = str(_surfaces.get("accent1", "#38BDF8"))
    accent2 = str(_surfaces.get("accent2", "#A855F7"))
    text_col = str(_surfaces.get("text", "#E2E8F0"))
    scale = max(0.8, min(1.4, _safe_float(theme.get("font_scale", 1.0), 1.0)))
    pad = max(8, min(28, _safe_int(layout.get("padding", 16), 16)))

    def fs(px: float) -> str:
        return f"{px * scale:.1f}px"

    css = f"""
    window, .dashboard-root {{
        background-color: transparent;
        color: {text_col};
        font-family: "Ubuntu", "Noto Sans", "DejaVu Sans", sans-serif;
    }}
    .card-inner {{
        padding: {pad}px {pad}px {max(8, pad - 4)}px {pad}px;
    }}
    .section-badge {{
        font-size: {fs(9.0)};
        font-weight: 700;
        letter-spacing: 1.2px;
        color: {accent1};
    }}
    .section-toggle-btn {{
        background: transparent;
        border: none;
        box-shadow: none;
        color: {accent1};
        opacity: 0.78;
        font-size: {fs(10.0)};
        padding: 0px 2px;
        min-height: 0;
        min-width: 14px;
    }}
    .section-toggle-btn:hover {{
        opacity: 1.0;
        color: {text_col};
        background-color: rgba(148, 163, 184, 0.14);
        border-radius: 4px;
    }}
    .section-drag-handle {{
        color: #94A3B8;
        opacity: 0.0;
        font-size: {fs(10.5)};
        padding: 0px 3px;
        border-radius: 4px;
    }}
    .sec-hdr-row:hover .section-drag-handle,
    .section-drag-handle:hover {{
        opacity: 0.90;
        color: {accent1};
        background-color: rgba(148, 163, 184, 0.14);
    }}
    .top-chrome-bar {{
        padding: 0px 2px 4px 2px;
    }}
    .brand-wordmark {{
        font-size: {fs(10.2)};
        font-weight: 700;
        letter-spacing: 1.6px;
        color: rgba(226, 232, 240, 0.72);
    }}
    .section-surface {{
        background-color: rgba(255, 255, 255, 0.032);
        border: 1px solid rgba(148, 163, 184, 0.11);
        border-radius: 10px;
        padding: 7px 10px;
    }}
    .sec-scroll-inner {{
        padding-bottom: 8px;
    }}
    .section-dragging {{
        opacity: 0.72;
        background-color: rgba(56, 189, 248, 0.08);
        border-radius: 8px;
    }}
    .section-meta {{
        font-size: {fs(10.0)};
        color: #94A3B8;
    }}
    .weather-temp {{
        font-size: {fs(27.0)};
        font-weight: 700;
        color: {text_col};
    }}
    .weather-cond {{
        font-size: {fs(12.0)};
        font-weight: 600;
        color: {text_col};
    }}
    .weather-stats {{
        font-size: {fs(10.5)};
        color: #94A3B8;
    }}
    .divider {{
        background-color: transparent;
        min-height: 0px;
        margin-top: 0px;
        margin-bottom: 0px;
    }}
    .item-text {{
        font-size: {fs(11.5)};
        color: {text_col};
    }}
    .item-muted {{
        font-size: {fs(11.0)};
        color: #94A3B8;
    }}
    .tag-pill {{
        font-size: {fs(9.0)};
        font-weight: 700;
        color: {accent2};
        background-color: rgba(139, 92, 246, 0.18);
        border-radius: 4px;
        padding: 1px 6px;
        min-width: 48px;
    }}
    .icon-btn {{
        background: transparent;
        border: none;
        box-shadow: none;
        color: #94A3B8;
        padding: 2px 5px;
        min-height: 0;
        min-width: 0;
        font-size: {fs(12.0)};
    }}
    .upd-pill {{
        font-size: {fs(8.6)};
        font-weight: 600;
        border-radius: 6px;
        padding: 1px 6px;
        min-height: 0px;
        min-width: 0px;
        border: 1px solid rgba(148, 163, 184, 0.22);
        background-color: rgba(30, 41, 59, 0.55);
        color: #CBD5E1;
    }}
    .upd-pill:hover {{
        border-color: {accent1};
        color: {text_col};
        background-color: rgba(56, 189, 248, 0.14);
    }}
    .upd-pill-avail {{
        border-color: #34D399;
        color: #34D399;
        background-color: rgba(52, 211, 153, 0.16);
    }}
    .upd-pill-avail:hover {{
        background-color: rgba(52, 211, 153, 0.28);
        color: #ECFDF5;
    }}
    .upd-pill-busy {{
        border-color: #38BDF8;
        color: #38BDF8;
        background-color: rgba(56, 189, 248, 0.14);
    }}
    .upd-pill-muted {{
        border-color: rgba(100, 116, 139, 0.25);
        color: #64748B;
        background-color: rgba(15, 23, 42, 0.35);
    }}
    .upd-pill-err {{
        border-color: #F43F5E;
        color: #FDA4AF;
        background-color: rgba(244, 63, 94, 0.16);
    }}
    .upd-pill-rollback {{
        border-color: rgba(56, 189, 248, 0.32);
        color: #7DD3FC;
        background-color: rgba(56, 189, 248, 0.10);
    }}
    .upd-pill-rollback:hover {{
        border-color: #38BDF8;
        color: #E0F2FE;
        background-color: rgba(56, 189, 248, 0.22);
    }}
    .icon-btn:hover {{
        color: {accent1};
        background-color: rgba(56, 189, 248, 0.14);
        border-radius: 6px;
    }}
    .task-check {{
        font-size: {fs(11.5)};
        color: {text_col};
    }}
    .task-done {{
        font-size: {fs(11.5)};
        color: #64748B;
    }}
    .backlog-hdr {{
        font-size: {fs(8.8)};
        font-weight: 700;
        letter-spacing: 0.8px;
        color: #F59E0B;
        background-color: transparent;
        border: none;
        padding: 4px 0px 1px 0px;
    }}
    .backlog-hdr:hover {{
        color: {text_col};
    }}
    .agenda-sub-today {{
        color: {accent1};
    }}
    .agenda-sub-tomorrow {{
        color: {accent2};
    }}
    .agenda-bucket-pill {{
        font-size: {fs(9.2)};
        font-weight: 700;
        color: {accent1};
        background-color: rgba(56, 189, 248, 0.14);
        border: 1px solid rgba(56, 189, 248, 0.35);
        border-radius: 6px;
        padding: 2px 7px;
        min-height: 0;
        min-width: 0;
    }}
    .agenda-bucket-pill:hover {{
        background-color: rgba(56, 189, 248, 0.24);
        color: {text_col};
    }}
    .backlog-age {{
        font-size: {fs(8.5)};
        font-weight: 600;
        color: #94A3B8;
        background-color: rgba(148, 163, 184, 0.14);
        border-radius: 4px;
        padding: 1px 4px;
    }}
    .inline-entry {{
        background-color: rgba(15, 23, 42, 0.88);
        color: {text_col};
        border: 1px solid {accent1};
        border-radius: 8px;
        padding: 4px 8px;
        font-size: {fs(11.5)};
    }}
    .hw-cat-pill {{
        font-size: {fs(8.5)};
        font-weight: 700;
        color: {accent1};
        background-color: rgba(56, 189, 248, 0.16);
        border-radius: 4px;
        padding: 1px 5px;
    }}
    .hw-price {{
        font-size: {fs(11.5)};
        font-weight: 700;
        color: {text_col};
    }}
    .hw-delta-down {{
        font-size: {fs(9.5)};
        font-weight: 700;
        color: #34D399;
    }}
    .hw-delta-up {{
        font-size: {fs(9.5)};
        font-weight: 700;
        color: #FBBF24;
    }}
    .hw-paused {{
        opacity: 0.45;
    }}
    .collapse-tab-btn {{
        background: transparent;
        border: none;
        box-shadow: none;
        color: {accent1};
        font-size: {fs(15.0)};
        font-weight: 700;
        padding: 10px 6px;
        min-width: 24px;
    }}
    .collapse-tab-btn:hover {{
        color: {text_col};
    }}
    scrolledwindow, viewport {{
        background-color: transparent;
        border: none;
    }}
    scrollbar {{
        background-color: transparent;
        border: none;
    }}
    scrollbar slider {{
        min-width: 4px;
        min-height: 20px;
        border-radius: 4px;
        background-color: rgba(148, 163, 184, 0.35);
    }}
    scrollbar slider:hover {{
        background-color: {accent1};
    }}
    .agent-pwr-on {{
        color: #34D399;
        background-color: rgba(52, 211, 153, 0.16);
        border-radius: 6px;
        font-weight: 700;
    }}
    .agent-pwr-off {{
        color: #64748B;
    }}
    .sysmon-val {{
        font-family: "JetBrains Mono", "DejaVu Sans Mono", monospace;
        font-size: {fs(10.0)};
        color: #94A3B8;
    }}
    .sysmon-bar,
    .sysmon-bar trough {{
        background-color: rgba(148, 163, 184, 0.14);
        border-radius: 99px;
        min-height: 5px;
        min-width: 18px;
        border: none;
    }}
    .sysmon-bar progress {{
        border-radius: 99px;
        min-height: 5px;
        min-width: 0px;
        border: none;
    }}
    .sysmon-ok progress {{
        background-color: #38BDF8;
    }}
    .sysmon-warn progress {{
        background-color: #F59E0B;
    }}
    .sysmon-hot progress {{
        background-color: #F43F5E;
    }}
    .footer-row {{
        border-top: 1px solid rgba(148, 163, 184, 0.12);
        padding-top: 6px;
    }}
    .footer-text {{
        font-size: {fs(9.5)};
        color: #64748B;
    }}
    """
    # Per-section overrides from Settings -> FX Studio -> Sections were
    # generated but never loaded; append them so sec-card-* classes apply.
    try:
        _overrides = build_section_override_css(config)
    except Exception:
        _overrides = ""
    if _overrides:
        css = f"{css}\n{_overrides}"
    return css.encode("utf-8")




def _spawn_bin(name: str, *args: str) -> None:
    """Launch a short-lived dashboard CLI wrapper non-blocking (zero GTK UI stall)."""
    cmd = [str(Path.home() / ".local/bin" / name), *args]
    subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _parse_sysmon_pct(val_str: str) -> float | None:
    """Extract a 0.0..1.0 utilization ratio from a sysmon value string like '59%' or '2.19 / 3.7 GB (59%)'."""
    m = re.search(r"(\d+(?:\.\d+)?)\s*%", val_str)
    if not m:
        return None
    try:
        return max(0.0, min(1.0, float(m.group(1)) / 100.0))
    except ValueError:
        return None


def _trim_memory() -> None:
    """Force Python GC and ask glibc to release freed heap pages back to Linux."""
    gc.collect()
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except OSError:
        pass


def _rounded_rect(cr: Any, x: float, y: float, w: float, h: float, r: float) -> None:
    r = max(0.0, min(r, min(w, h) / 2.0))
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def _prism_color_at(t: float) -> tuple[float, float, float]:
    """Sample the 5-stop Prism Fracture palette smoothly at t in [0, 1)."""
    stops = (
        (0.96, 0.25, 0.37),  # Rose #F43F5E (bass)
        (0.66, 0.33, 0.97),  # Violet #A855F7
        (0.22, 0.74, 0.97),  # Cyan #38BDF8 (mids)
        (0.20, 0.83, 0.60),  # Emerald #34D399
        (0.98, 0.57, 0.24),  # Amber #FB923C (highs)
    )
    u = (t % 1.0) * len(stops)
    i0 = int(u) % len(stops)
    i1 = (i0 + 1) % len(stops)
    f = u - math.floor(u)
    c0, c1 = stops[i0], stops[i1]
    return (
        c0[0] + (c1[0] - c0[0]) * f,
        c0[1] + (c1[1] - c0[1]) * f,
        c0[2] + (c1[2] - c0[2]) * f,
    )


def build_draw_cache(config: dict[str, Any]) -> dict[str, Any]:
    """Pre-compute Cairo RGB tuples and numeric style params once per config change (zero per-frame parsing)."""
    theme = config.get("theme", {})
    if not isinstance(theme, dict):
        theme = {}
    effects = config.get("effects", {})
    if not isinstance(effects, dict):
        effects = {}
    layout = config.get("layout", {})
    if not isinstance(layout, dict):
        layout = {}
    return {
        "radius": _safe_float(theme.get("corner_radius", 16), 16.0),
        "opacity": _safe_float(theme.get("opacity", 0.86), 0.86),
        "border_w": _safe_float(theme.get("border_width", 1.2), 1.2),
        "bg_rgb": hex_to_rgb(str(theme.get("bg_color", "#0F131C"))),
        "a1_rgb": hex_to_rgb(str(theme.get("accent_primary", "#38BDF8"))),
        "a2_rgb": hex_to_rgb(str(theme.get("accent_secondary", "#A855F7"))),
        "bd_rgb": hex_to_rgb(str(theme.get("border_color", "#94A3B8"))),
        "border_glow": bool(effects.get("border_glow", True)),
        "rgb_edge_glow": bool(theme.get("rgb_edge_glow", theme.get("preset") == "Prism Fracture")),
        "aura_stops": get_aura_stops(theme),
        "glass_sheen": bool(effects.get("glass_sheen", True)),
        "cursor_spotlight": bool(effects.get("cursor_spotlight", True)),
        "neon_sweep": bool(effects.get("neon_sweep", True)),
        "unlocked_drag": bool(layout.get("unlocked_drag", False)),
        "easing": str(effects.get("easing", "s_curve")),
        "anim_style": str(effects.get("anim_style", "fade_slide")),
        "animate_ms": max(120, _safe_int(effects.get("animate_ms", 450), 450)),
    }



def open_in_brave(url: str) -> None:
    """Open URL in Brave Browser if installed, falling back cleanly to xdg-open."""
    browser = shutil.which("brave-browser") or shutil.which("brave") or shutil.which("xdg-open")
    if browser:
        subprocess.Popen([browser, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _create_aa_chart_widget(
    models: list[dict[str, Any]],
    cyclic_enabled: bool,
    cycle_sec: int,
    accent_rgb: tuple[float, float, float],
    text_rgb: tuple[float, float, float],
    Gtk: Any,
    Gdk: Any,
    GLib: Any,
    cairo: Any,
    is_paused_fn: Any = None,
) -> Any:
    """Native Cairo Bar Graph replicating the Artificial Analysis Intelligence Index chart."""

    class AABarChart(Gtk.DrawingArea):
        def __init__(self) -> None:
            super().__init__()
            self.models = models[:20]
            self.cyclic_enabled = cyclic_enabled
            self.cycle_sec = max(1, cycle_sec)
            self.accent_rgb = accent_rgb
            self.text_rgb = text_rgb
            self.hover_idx: int | None = None
            self.cycle_idx: int = 0
            self._bar_rects: list[tuple[float, float, float, float]] = []
            self._timer_id: int | None = None

            self.set_size_request(-1, 116)
            self.add_events(
                Gdk.EventMask.POINTER_MOTION_MASK
                | Gdk.EventMask.LEAVE_NOTIFY_MASK
                | Gdk.EventMask.BUTTON_PRESS_MASK
            )
            self.connect("draw", self._on_draw)
            self.connect("motion-notify-event", self._on_motion)
            self.connect("leave-notify-event", self._on_leave)
            self.connect("button-press-event", self._on_click)
            self.connect("destroy", self._on_destroy)

            if self.cyclic_enabled and len(self.models) > 1:
                self._timer_id = GLib.timeout_add_seconds(self.cycle_sec, self._on_cycle_tick)

        def _on_destroy(self, *_args: Any) -> None:
            if self._timer_id is not None:
                GLib.source_remove(self._timer_id)
                self._timer_id = None

        def _on_cycle_tick(self) -> bool:
            if not self.get_visible() or not self.get_mapped() or not self.models:
                return True
            if is_paused_fn is not None and is_paused_fn():
                return True
            if self.hover_idx is None:
                self.cycle_idx = (self.cycle_idx + 1) % len(self.models)
                self.queue_draw()
            return True

        def _hit_test(self, x: float) -> int | None:
            for i, (bx, _by, bw, _bh) in enumerate(self._bar_rects):
                if bx - 2.0 <= x <= bx + bw + 2.0:
                    return i
            return None

        def _on_motion(self, _w: Any, event: Any) -> bool:
            idx = self._hit_test(float(event.x))
            if idx != self.hover_idx:
                self.hover_idx = idx
                self.queue_draw()
            return False

        def _on_leave(self, _w: Any, _event: Any) -> bool:
            if self.hover_idx is not None:
                self.hover_idx = None
                self.queue_draw()
            return False

        def _on_click(self, _w: Any, event: Any) -> bool:
            if event.button != 1:
                return False
            idx = self._hit_test(float(event.x))
            if idx is not None and 0 <= idx < len(self.models):
                url = str(self.models[idx].get("url", "https://artificialanalysis.ai/leaderboards/models"))
            else:
                url = "https://artificialanalysis.ai/leaderboards/models"
            open_in_brave(url)
            return True

        def _on_draw(self, widget: Any, cr: Any) -> bool:
            alloc = widget.get_allocation()
            w, h = float(alloc.width), float(alloc.height)
            if not self.models or w < 40:
                return False

            top_callout_h = 30.0
            bottom_pad = 6.0
            chart_top = top_callout_h
            chart_h = max(40.0, h - top_callout_h - bottom_pad)
            n = len(self.models)
            gap = 2.0 if n > 12 else 4.0
            bar_w = max(7.0, (w - gap * (n - 1)) / float(n))
            max_score = max(float(m.get("score", 1.0)) for m in self.models)
            scale_max = max(max_score * 1.12, 10.0)

            # Subtle dotted horizontal gridlines (replicates AA chart)
            cr.save()
            cr.set_source_rgba(0.58, 0.64, 0.72, 0.22)
            cr.set_line_width(1.0)
            cr.set_dash([2.0, 3.0])
            for frac in (0.0, 0.5, 1.0):
                gy = chart_top + chart_h * frac
                cr.move_to(0, gy)
                cr.line_to(w, gy)
            cr.stroke()
            cr.restore()

            active_idx = self.hover_idx if self.hover_idx is not None else (self.cycle_idx if self.cyclic_enabled else None)
            self._bar_rects = []

            for i, m in enumerate(self.models):
                bx = i * (bar_w + gap)
                score = float(m.get("score", 0.0))
                bh = max(18.0, (score / scale_max) * chart_h)
                by = chart_top + chart_h - bh
                self._bar_rects.append((bx, by, bar_w, bh))

                # Vertical hover/active column highlight (like AA gray column)
                if active_idx == i:
                    cr.set_source_rgba(1.0, 1.0, 1.0, 0.09)
                    cr.rectangle(bx - 1.5, chart_top, bar_w + 3.0, chart_h)
                    cr.fill()

                # Rounded-top bar in exact creator brand color
                r, g, b = hex_to_rgb(str(m.get("color", "#64748B")))
                rad = min(2.5 if n > 12 else 4.0, bar_w / 2.5)
                cr.new_sub_path()
                cr.arc(bx + bar_w - rad, by + rad, rad, -math.pi / 2, 0)
                cr.line_to(bx + bar_w, chart_top + chart_h)
                cr.line_to(bx, chart_top + chart_h)
                cr.arc(bx + rad, by + rad, rad, math.pi, 3 * math.pi / 2)
                cr.close_path()

                alpha = 1.0 if (active_idx is None or active_idx == i) else 0.78
                cr.set_source_rgba(r, g, b, alpha)
                cr.fill_preserve()

                # Subtle outline so dark OpenAI charcoal bars pop cleanly on dark glass
                if (r + g + b) < 0.65 or active_idx == i:
                    cr.set_line_width(1.0)
                    cr.set_source_rgba(0.9, 0.94, 1.0, 0.45 if active_idx == i else 0.22)
                    cr.stroke()
                else:
                    cr.new_path()

                # Score centered vertically inside each bar
                score_txt = str(m.get("score_int", int(round(score))))
                cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
                cr.set_font_size(7.2 if n > 12 else 9.5)
                ext = cr.text_extents(score_txt)
                # Dark text on bright mint/cyan bars (e.g. StepFun), crisp white otherwise
                luma = 0.299 * r + 0.587 * g + 0.114 * b
                if luma > 0.68:
                    cr.set_source_rgba(0.08, 0.1, 0.14, 0.95)
                else:
                    cr.set_source_rgba(0.98, 0.99, 1.0, 0.96)
                tx = bx + (bar_w - ext.width) / 2.0 - ext.x_bearing
                ty = by + (bh + ext.height) / 2.0
                cr.move_to(tx, ty)
                cr.show_text(score_txt)

            # Floating model name callout above the hovered or cyclic-active bar
            if active_idx is not None and 0 <= active_idx < n:
                m = self.models[active_idx]
                bx, _by, bw, _bh = self._bar_rects[active_idx]
                label = f"#{active_idx + 1} {m['name']} · {m['creator']} ({m['score_int']})"
                cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
                cr.set_font_size(9.5)
                ext = cr.text_extents(label)
                pill_w = min(w, ext.width + 14.0)
                pill_h = 20.0
                cx = bx + bw / 2.0
                px = max(0.0, min(w - pill_w, cx - pill_w / 2.0))
                py = 4.0

                _rounded_rect(cr, px, py, pill_w, pill_h, 6.0)
                cr.set_source_rgba(0.08, 0.11, 0.16, 0.94)
                cr.fill_preserve()
                ar, ag, ab = self.accent_rgb
                cr.set_line_width(1.0)
                cr.set_source_rgba(ar, ag, ab, 0.55)
                cr.stroke()

                tr, tg, tb = self.text_rgb
                cr.set_source_rgba(tr, tg, tb, 0.98)
                cr.move_to(px + 7.0, py + 13.5)
                cr.show_text(label)

            return False

    return AABarChart()


def _create_audio_vis_widget(
    engine: AudioVisEngine,
    is_paused_fn: Any,
    Gtk: Any,
    GLib: Any,
    cairo: Any,
) -> Any:
    """Sleek bottom-edge Prism Fracture audio-reactive visualizer (GLSL shader or Cairo plasma fallback)."""

    # Try GPU GLSL fragment shader via Gtk.GLArea + PyOpenGL; cleanly fall back to Cairo plasma ribbons
    try:
        from OpenGL import GL as gl  # type: ignore

        class PrismGLVisualizer(Gtk.GLArea):
            def __init__(self) -> None:
                super().__init__()
                self.set_has_alpha(True)
                self.set_auto_render(True)
                self.set_size_request(-1, 38)
                self._prog: int = 0
                self._vao: int = 0
                self._vbo: int = 0
                self._t0: float = time.monotonic()
                self._bands: list[float] = [0.0] * NUM_BANDS
                self._energy: tuple[float, float, float] = (0.0, 0.0, 0.0)
                self._active_blend: float = 0.0
                self._timer_id: int | None = None
                self._fast_mode: bool = False
                self.connect("realize", self._on_realize)
                self.connect("render", self._on_render)
                self.connect("unrealize", self._on_unrealize)
                self.connect("destroy", self._on_destroy)
                self._schedule(fast=False)

            def _schedule(self, *, fast: bool) -> None:
                if self._timer_id is not None:
                    GLib.source_remove(self._timer_id)
                self._fast_mode = fast
                self._timer_id = GLib.timeout_add(33, self._on_tick) if fast else GLib.timeout_add_seconds(1, self._on_tick)

            def _on_destroy(self, *_a: Any) -> None:
                if self._timer_id is not None:
                    GLib.source_remove(self._timer_id)
                    self._timer_id = None

            def _on_tick(self) -> bool:
                if not self.get_visible() or not self.get_mapped() or is_paused_fn():
                    engine.set_paused(True)
                    if self._fast_mode:
                        self._schedule(fast=False)
                    return True
                engine.set_paused(False)
                active, bands, energy = engine.poll()
                self._bands = bands
                self._energy = energy
                if active:
                    self._active_blend = min(1.0, self._active_blend + 0.18)
                    if not self._fast_mode:
                        self._schedule(fast=True)
                    self.queue_render()
                elif self._active_blend > 0.01:
                    self._active_blend = max(0.0, self._active_blend - 0.12)
                    self.queue_render()
                elif self._fast_mode:
                    self._schedule(fast=False)
                return True

            def _on_realize(self, area: Any) -> None:
                area.make_current()
                if area.get_error() is not None:
                    return
                vs = gl.glCreateShader(gl.GL_VERTEX_SHADER)
                gl.glShaderSource(vs, PRISM_VERT_SHADER)
                gl.glCompileShader(vs)
                fs = gl.glCreateShader(gl.GL_FRAGMENT_SHADER)
                gl.glShaderSource(fs, PRISM_FRAG_SHADER)
                gl.glCompileShader(fs)
                prog = gl.glCreateProgram()
                gl.glAttachShader(prog, vs)
                gl.glAttachShader(prog, fs)
                gl.glLinkProgram(prog)
                gl.glDeleteShader(vs)
                gl.glDeleteShader(fs)
                self._prog = int(prog)
                verts = (ctypes.c_float * 8)(-1.0, -1.0, 1.0, -1.0, -1.0, 1.0, 1.0, 1.0)
                self._vao = int(gl.glGenVertexArrays(1))
                self._vbo = int(gl.glGenBuffers(1))
                gl.glBindVertexArray(self._vao)
                gl.glBindBuffer(gl.GL_ARRAY_BUFFER, self._vbo)
                gl.glBufferData(gl.GL_ARRAY_BUFFER, ctypes.sizeof(verts), verts, gl.GL_STATIC_DRAW)
                gl.glEnableVertexAttribArray(0)
                gl.glVertexAttribPointer(0, 2, gl.GL_FLOAT, gl.GL_FALSE, 0, None)
                gl.glBindVertexArray(0)

            def _on_unrealize(self, area: Any) -> None:
                area.make_current()
                if self._prog:
                    gl.glDeleteProgram(self._prog)
                    self._prog = 0

            def _on_render(self, _area: Any, _ctx: Any) -> bool:
                gl.glClearColor(0.0, 0.0, 0.0, 0.0)
                gl.glClear(gl.GL_COLOR_BUFFER_BIT)
                if not self._prog:
                    return True
                gl.glUseProgram(self._prog)
                gl.glUniform1f(gl.glGetUniformLocation(self._prog, "u_time"), time.monotonic() - self._t0)
                gl.glUniform1f(gl.glGetUniformLocation(self._prog, "u_bass"), self._energy[0])
                gl.glUniform1f(gl.glGetUniformLocation(self._prog, "u_mid"), self._energy[1])
                gl.glUniform1f(gl.glGetUniformLocation(self._prog, "u_high"), self._energy[2])
                gl.glUniform1f(gl.glGetUniformLocation(self._prog, "u_active"), self._active_blend)
                arr = (ctypes.c_float * NUM_BANDS)(*self._bands)
                gl.glUniform1fv(gl.glGetUniformLocation(self._prog, "u_bands"), NUM_BANDS, arr)
                gl.glBindVertexArray(self._vao)
                gl.glDrawArrays(gl.GL_TRIANGLE_STRIP, 0, 4)
                gl.glBindVertexArray(0)
                return True

        return PrismGLVisualizer()
    except Exception:  # noqa: BLE001
        pass

    class PrismCairoVisualizer(Gtk.DrawingArea):
        def __init__(self) -> None:
            super().__init__()
            self.set_size_request(-1, 38)
            self._t0: float = time.monotonic()
            self._bands: list[float] = [0.0] * NUM_BANDS
            self._energy: tuple[float, float, float] = (0.0, 0.0, 0.0)
            self._active_blend: float = 0.0
            self._timer_id: int | None = None
            self._fast_mode: bool = False
            self.connect("draw", self._on_draw)
            self.connect("destroy", self._on_destroy)
            self._schedule(fast=False)

        def _schedule(self, *, fast: bool) -> None:
            if self._timer_id is not None:
                GLib.source_remove(self._timer_id)
            self._fast_mode = fast
            self._timer_id = GLib.timeout_add(33, self._on_tick) if fast else GLib.timeout_add_seconds(1, self._on_tick)

        def _on_destroy(self, *_a: Any) -> None:
            if self._timer_id is not None:
                GLib.source_remove(self._timer_id)
                self._timer_id = None

        def _on_tick(self) -> bool:
            if not self.get_visible() or not self.get_mapped() or is_paused_fn():
                engine.set_paused(True)
                if self._fast_mode:
                    self._schedule(fast=False)
                return True
            engine.set_paused(False)
            active, bands, energy = engine.poll()
            self._bands = bands
            self._energy = energy
            if active:
                self._active_blend = min(1.0, self._active_blend + 0.18)
                if not self._fast_mode:
                    self._schedule(fast=True)
                self.queue_draw()
            elif self._active_blend > 0.01:
                self._active_blend = max(0.0, self._active_blend - 0.12)
                self.queue_draw()
            elif self._fast_mode:
                self._schedule(fast=False)
            return True

        def _prism_grad(self, w: float, alpha: float, shift: float = 0.0) -> Any:
            g = cairo.LinearGradient(0.0, 0.0, w, 0.0)
            stops = (
                (0.00, 0.22, 0.74, 0.97),  # Cyan #38BDF8
                (0.25, 0.66, 0.33, 0.97),  # Violet #A855F7
                (0.50, 0.96, 0.25, 0.37),  # Rose #F43F5E
                (0.75, 0.98, 0.57, 0.24),  # Amber #FB923C
                (1.00, 0.20, 0.83, 0.60),  # Emerald #34D399
            )
            for pos, r, gg, b in stops:
                p = (pos + shift) % 1.0
                g.add_color_stop_rgba(p, r, gg, b, alpha)
            return g

        def _on_draw(self, widget: Any, cr: Any) -> bool:
            alloc = widget.get_allocation()
            w, h = float(alloc.width), float(alloc.height)
            if w < 40 or h < 10:
                return False

            base_y = h - 4.0
            t = time.monotonic() - self._t0
            blend = self._active_blend
            bass, mid, high = self._energy

            # Dormant Prism Fracture hairline along bottom edge
            hair = self._prism_grad(w, 0.28 + 0.45 * blend)
            cr.set_source(hair)
            cr.set_line_width(1.4)
            cr.move_to(4.0, base_y)
            cr.line_to(w - 4.0, base_y)
            cr.stroke()

            if blend <= 0.01:
                return False

            # 3 layered organic Prism Fracture ribbons (bass fill + mid wave + high shimmer)
            layers = (
                (0.95, 1.0, 0.0, 0.24 * blend, True),
                (0.78, 1.45, 1.7, 0.52 * blend, False),
                (0.55, 2.2, 3.4, 0.82 * blend, False),
            )
            n = NUM_BANDS
            step_x = (w - 8.0) / float(n - 1)

            cr.save()
            cr.set_operator(cairo.OPERATOR_ADD)
            for amp_scale, freq_mul, phase, alpha, do_fill in layers:
                pts: list[tuple[float, float]] = []
                for i in range(n):
                    frac = i / float(n - 1)
                    edge_env = math.sin(frac * math.pi) ** 0.55
                    b_val = self._bands[i]
                    warp = 0.14 * math.sin(frac * 7.0 * freq_mul + t * (2.6 + bass * 3.5) + phase)
                    lift = max(0.0, (b_val + warp * (0.25 + mid)) * edge_env * amp_scale * blend)
                    x = 4.0 + i * step_x
                    y = max(3.0, base_y - lift * (h - 8.0))
                    pts.append((x, y))

                cr.new_path()
                cr.move_to(pts[0][0], pts[0][1])
                for i in range(1, n):
                    px, py = pts[i - 1]
                    cx, cy = pts[i]
                    mx = (px + cx) * 0.5
                    cr.curve_to(mx, py, mx, cy, cx, cy)

                if do_fill:
                    cr.line_to(pts[-1][0], base_y)
                    cr.line_to(pts[0][0], base_y)
                    cr.close_path()
                    cr.set_source(self._prism_grad(w, alpha))
                    cr.fill()
                else:
                    cr.set_source(self._prism_grad(w, alpha))
                    cr.set_line_width(1.6 + high * 1.1)
                    cr.stroke()

            # Subtle crystalline Prism shards along the baseline
            bar_w = max(2.0, (w - 16.0) / float(n) - 2.0)
            for i in range(n):
                frac = i / float(n - 1)
                bh = self._bands[i] * (h * 0.42) * blend * (math.sin(frac * math.pi) ** 0.4)
                if bh < 1.2:
                    continue
                bx = 8.0 + i * ((w - 16.0) / float(n))
                cr.set_source(self._prism_grad(w, 0.32 * blend))
                cr.rectangle(bx, base_y - bh, bar_w, bh)
                cr.fill()
            cr.restore()
            return False

    return PrismCairoVisualizer()


def main() -> int:
    try:
        import cairo  # type: ignore[import-not-found]
        import gi  # type: ignore[import-not-found]

        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk, Gio, GLib, Gtk, Pango  # type: ignore[import-not-found]
    except (ImportError, ValueError) as exc:
        print(f"GTK3/Cairo unavailable: {exc}", file=sys.stderr)
        return 1

    paths = AppPaths.detect()
    paths.ensure_dirs()

    # Single-instance lock (prevents duplicate overlapping desktop widgets on login/restart)
    lock_path = paths.runtime_dir / "widget.lock"
    lock_fh = open(lock_path, "w", encoding="utf-8")
    try:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("Velpane is already running.", file=sys.stderr)
        lock_fh.close()
        return 0

    class DashboardWidget(Gtk.Window):
        def __init__(self) -> None:
            super().__init__(type=Gtk.WindowType.TOPLEVEL)
            self.set_title("DesktopDashboardWidget")
            self.set_decorated(False)
            self.set_resizable(False)
            self.set_skip_taskbar_hint(True)
            self.set_skip_pager_hint(True)
            self.set_keep_below(True)
            self.stick()
            self.set_app_paintable(True)

            screen = self.get_screen()
            visual = screen.get_rgba_visual()
            if visual is not None and screen.is_composited():
                self.set_visual(visual)

            self.config: dict[str, Any] = load_config(paths)
            self._css_provider = Gtk.CssProvider()
            Gtk.StyleContext.add_provider_for_screen(
                Gdk.Screen.get_default(), self._css_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )

            self._anim_progress: float = 1.0
            self._anim_start: float = 0.0
            self._anim_timer_id: int | None = None
            self._last_epoch: float = -1.0
            self._last_snap_mtime: float = 0.0
            self._pending_snapshot_reload: bool = False
            self._last_auto_upd_mono: float = 0.0
            self._show_add_entry: bool = False
            self._add_task_bucket: str = "today"
            self._editing_task_id: int | None = None
            self._inline_group_widgets: list[Any] = []
            self._today_expanded: bool = True
            self._tomorrow_expanded: bool = True
            self._backlog_expanded: bool = True
            self._projects_expanded: bool = True
            self._roast_busy: bool = False
            self._rp_audit_timer_id: int = 0
            self._rp_audit_busy: bool = False
            self._sections_scroll: Gtk.ScrolledWindow | None = None
            self._saved_scroll_y: float = 0.0
            self._agenda_last_day: str = date.today().isoformat()
            self._show_hw_entry: bool = False
            self._hw_replace_id: int | None = None
            self._collapsed: bool = bool(self.config.get('layout', {}).get('collapsed', False))
            self._collapsed_sections: set[str] = set(
                str(s) for s in self.config.get("layout", {}).get("collapsed_sections", [])
            )
            self._section_bodies: dict[str, Gtk.Widget] = {}
            self._section_toggle_btns: dict[str, Gtk.Button] = {}
            self._sections_container: Gtk.Box | None = None
            self._section_order: list[str] = []
            self._section_boxes: dict[str, Gtk.Box] = {}
            self._section_dividers: dict[str, Gtk.Box] = {}
            self._drag_section_key: str | None = None
            self._drag_section_moved: bool = False
            self._section_anim_timer_id: int | None = None
            self._section_anim_widgets: list[Gtk.Widget] = []

            # Drag / resize / cursor spotlight state
            self._dragging: bool = False
            self._resizing: bool = False
            self._drag_offset_x: int = 0
            self._drag_offset_y: int = 0
            self._resize_start_x: float = 0.0
            self._resize_start_w: int = 340
            self._hover_pos: tuple[float, float] | None = None
            self._last_hover_draw: float = 0.0
            self._last_css_bytes: bytes = b""
            self._last_self_cfg_write: float = 0.0
            self._cfg_reload_timer_id: int | None = None
            self._draw_cache: dict[str, Any] = build_draw_cache(self.config)
            self._card_surf_key: tuple[Any, ...] | None = None
            self._card_surf: Any | None = None
            self._sysmon_sampler = LiveSystemSampler()
            self._audio_vis_engine = AudioVisEngine(paths)
            self._perim_bands: list[float] = [0.0] * NUM_BANDS
            self._perim_energy: tuple[float, float, float] = (0.0, 0.0, 0.0)
            self._perim_blend: float = 0.0
            self._perim_t0: float = time.monotonic()
            self._perim_timer_id: int | None = None
            self._perim_fast_mode: bool = False
            if self._get_vis_style() != "off" and self._audio_vis_engine.available:
                self._audio_vis_engine.start()
            self._sysmon_meta_lbl: Gtk.Label | None = None
            self._sysmon_val_labels: dict[str, Gtk.Label] = {}
            self._sysmon_bars: dict[str, Gtk.ProgressBar] = {}
            self._upd_strip: Gtk.Box | None = None
            self._last_main_geom: tuple[int, int, int, int] | None = None
            self._agent_pwr_btn: Gtk.Button | None = None
            self._agent_pwr_last_on: bool | None = None
            self._live_tick_count: int = 0
            self._fullscreen_paused: bool = False
            self._upd_btn: Gtk.Button | None = None
            self._upd_btn_lbl: Gtk.Label | None = None
            self._upd_spinner: Gtk.Spinner | None = None
            self._rollback_btn: Gtk.Button | None = None
            self._upd_no_update_timer_id: int | None = None
            self._upd_no_update_expired: bool = False
            self._upd_success_timer_id: int | None = None
            self._upd_success_expired: bool = False
            self._upd_success_seen_sig: str = ""
            self._upd_checking_local: bool = False
            self._upd_check_start_epoch: float = 0.0
            self._upd_check_fallback_timer_id: int | None = None
            self._upd_last_checked_seen: float = 0.0
            self._upd_state_cache: dict[str, Any] = {}
            self._refresh_btn: Gtk.Button | None = None
            self._refresh_lbl: Gtk.Label | None = None
            self._refresh_spinner: Gtk.Spinner | None = None
            self._refresh_busy: bool = False
            self._refresh_fallback_timer_id: int | None = None
            self._sysmon_timer_id: int | None = GLib.timeout_add_seconds(2, self._tick_live_sysmon)
            self._fx_tilt = Tilt3DEngine()
            self._fx_jelly = JellyPhysicsEngine()
            self._fx_water = WaterRippleEngine()
            self._fx_backdrop = BackdropFXRenderer()
            self._fx_media = MediaBackdropEngine()
            self._fx_timer_id: int | None = None
            self._fx_last_t: float = time.monotonic()

            self.add_events(
                Gdk.EventMask.BUTTON_PRESS_MASK
                | Gdk.EventMask.BUTTON_RELEASE_MASK
                | Gdk.EventMask.POINTER_MOTION_MASK
                | Gdk.EventMask.LEAVE_NOTIFY_MASK
            )
            self.connect("draw", self._on_draw)
            self.connect("button-press-event", self._on_button_press)
            self.connect("button-release-event", self._on_button_release)
            self.connect("motion-notify-event", self._on_motion)
            self.connect("leave-notify-event", self._on_leave)
            self.connect("configure-event", self._on_configure_event)
            self.connect("destroy", self._on_widget_destroy)

            # Separate click-through backing window for 24 FPS pre-baked 12-shell bloom (0 FPS foreground repaints)
            self._aura_win = create_aura_backing_window(
                Gtk,
                Gdk,
                cairo,
                state_provider=self._collect_aura_state,
            )

            # Dual persistent containers for instant expand/collapse
            self.root_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            self.add(self.root_box)

            self._bloom_margin: int = 20
            self.content_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            self.content_box.get_style_context().add_class("card-inner")
            self.content_box.set_margin_start(self._bloom_margin)
            self.content_box.set_margin_end(self._bloom_margin)
            self.content_box.set_margin_top(self._bloom_margin)
            self.content_box.set_margin_bottom(self._bloom_margin)
            self.root_box.pack_start(self.content_box, True, True, 0)

            self.collapsed_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            self.collapse_tab_btn = Gtk.Button(label="<")
            self.collapse_tab_btn.set_tooltip_text("Expand Velpane")
            self.collapse_tab_btn.get_style_context().add_class("collapse-tab-btn")
            self.collapse_tab_btn.connect("clicked", self._on_toggle_collapse)
            self.collapsed_box.pack_start(self.collapse_tab_btn, True, True, 0)
            self.root_box.pack_start(self.collapsed_box, True, True, 0)

            self._apply_css()
            self._load_and_render(animate=True, play_sound=False)
            self._sync_collapsed_visibility(animate=False)
            self._setup_monitors()

        def _request_bg_redraw(self) -> None:
            self.queue_draw()
            if self._aura_win is not None and not self._collapsed:
                self._aura_win.queue_draw()

        def _request_aura_redraw(self) -> None:
            if self._aura_win is not None and not self._collapsed:
                if getattr(self._aura_win, "should_redraw", None) is None or self._aura_win.should_redraw():
                    if hasattr(self._aura_win, "queue_hollow_redraw"):
                        self._aura_win.queue_hollow_redraw()
                    else:
                        self._aura_win.queue_draw()
            else:
                self.queue_draw()

        def _on_configure_event(self, _widget: Any, ev: Any) -> bool:
            ex, ey, ew, eh = int(ev.x), int(ev.y), int(ev.width), int(ev.height)
            self._sync_aura_window(ex, ey, ew, eh)
            if not self._collapsed and ew >= 100 and eh >= 100:
                geom = (ex, ey, ew, eh)
                if geom != self._last_main_geom:
                    self._last_main_geom = geom
                    write_json_atomic(
                        paths.runtime_dir / "main_geom.json",
                        {"x": ex, "y": ey, "w": ew, "h": eh, "bloom_margin": self._bloom_margin},
                        fsync=False,
                    )
            return False

        def _sync_aura_window(self, x: int | None = None, y: int | None = None, w: int | None = None, h: int | None = None) -> None:
            if self._aura_win is None:
                return
            if self._collapsed:
                self._aura_win.sync_with_main(self, 0, 0, 0, 0, visible=False)
                return
            if x is None or y is None:
                x, y = self.get_position()
            if w is None or h is None:
                w, h = self.get_size()
            self._aura_win.sync_with_main(self, x, y, int(w), int(h), visible=True)

        def _collect_aura_state(self) -> dict[str, Any]:
            dc = self._draw_cache
            perim_active = (
                not self._collapsed
                and self._get_vis_style() == "prism_perimeter"
                and self._perim_blend > 0.01
            )
            return {
                "pad": float(self._bloom_margin + 2),
                "radius": dc["radius"],
                "a1_rgb": dc["a1_rgb"],
                "a2_rgb": dc["a2_rgb"],
                "border_glow": dc["border_glow"],
                "rgb_edge_glow": dc["rgb_edge_glow"],
                "aura_stops": dc.get("aura_stops"),
                "perim_active": perim_active,
                "perim_blend": self._perim_blend,
                "bands": self._perim_bands,
            }

        def _apply_css(self) -> None:
            new_css = _build_css(self.config)
            if new_css != self._last_css_bytes:
                self._css_provider.load_from_data(new_css)
                self._last_css_bytes = new_css
            self._draw_cache = build_draw_cache(self.config)
            base_w = int(self.config.get("layout", {}).get("width", 340))
            width = 36 if self._collapsed else (base_w + 2 * self._bloom_margin)
            self.set_size_request(width, -1)
            self._sync_fx_state()

        def _get_workarea(self) -> tuple[int, int, int, int]:
            from .modules.desktop_shortcuts import select_monitor_workarea

            display = Gdk.Display.get_default()
            if display is None:
                return (0, 0, 1366, 768)
            n_mon = max(0, int(display.get_n_monitors()))
            primary_mon = display.get_primary_monitor()
            monitors: list[tuple[int, int, int, int]] = []
            primary_idx = 0
            for idx in range(n_mon):
                m = display.get_monitor(idx)
                if m is None:
                    continue
                if primary_mon is not None and m == primary_mon:
                    primary_idx = len(monitors)
                g = m.get_workarea()
                monitors.append((g.x, g.y, g.width, g.height))
            req_idx = self.config.get("layout", {}).get("monitor_index")
            return select_monitor_workarea(monitors, req_idx, primary_index=primary_idx)

        def _reposition(self) -> None:
            layout = self.config.get("layout", {})
            ax, ay, aw, ah = self._get_workarea()
            _min_w, nat_w = self.get_preferred_width()
            _min_h, nat_h = self.get_preferred_height()
            bm = 0 if self._collapsed else self._bloom_margin
            vis_mx = max(0, int(layout.get("margin_x", 16)))
            vis_my = max(0, int(layout.get("margin_y", 16)))
            anchor = str(layout.get("anchor", "top_right"))

            if self._collapsed:
                w = max(36, nat_w)
                h = max(36, nat_h)
                x = ax + vis_mx if "left" in anchor else ax + aw - w - vis_mx
                y = ay + ah - h - vis_my if "bottom" in anchor else ay + vis_my
                x, y = snap_position(
                    x, y, w, h, ax, ay, aw, ah,
                    margin_x=vis_mx, margin_y=vis_my,
                    threshold=int(layout.get("snap_distance_px", 22)),
                    enabled=bool(layout.get("snap_to_edges", True)),
                )
            else:
                cur_w, cur_h = self.get_size()
                w = max(int(layout.get("width", 340)) + 2 * bm, nat_w, cur_w)
                h = cur_h if cur_h >= 120 else max(120, min(nat_h, ah))
                h = min(h, ah)
                vis_w = max(40, w - 2 * bm)
                vis_h = max(40, h - 2 * bm)
                max_vx = ax + max(0, aw - vis_w)
                max_vy = ay + max(0, ah - vis_h)

                cx = layout.get("custom_x")
                cy = layout.get("custom_y")
                has_custom = isinstance(cx, (int, float)) and isinstance(cy, (int, float))
                if has_custom:
                    x, y = int(cx), int(cy)
                else:
                    vx_target = (ax + vis_mx) if "left" in anchor else (ax + aw - vis_w - vis_mx)
                    if "bottom" in anchor:
                        vy_target = ay + ah - vis_h - vis_my
                    else:
                        vy_target = ay + vis_my
                    vx_target = max(ax, min(max_vx, vx_target))
                    vy_target = max(ay, min(max_vy, vy_target))
                    x, y = vx_target - bm, vy_target - bm

                # Snap the VISIBLE card (inset by bm) inside the workarea while honoring user margins
                vx, vy = snap_position(
                    x + bm,
                    y + bm,
                    vis_w,
                    vis_h,
                    ax,
                    ay,
                    aw,
                    ah,
                    margin_x=vis_mx,
                    margin_y=vis_my,
                    threshold=int(layout.get("snap_distance_px", 22)),
                    enabled=bool(layout.get("snap_to_edges", True)),
                )
                vx = max(ax, min(max_vx, vx))
                vy = max(ay, min(max_vy, vy))
                x, y = vx - bm, vy - bm
            self.move(x, y)
            cur_w, cur_h = self.get_size()
            self._sync_aura_window(x, y, cur_w, cur_h)
            if not self._collapsed:
                geom = (x, y, cur_w, cur_h)
                if geom != self._last_main_geom:
                    self._last_main_geom = geom
                    write_json_atomic(
                        paths.runtime_dir / 'main_geom.json',
                        {'x': x, 'y': y, 'w': cur_w, 'h': cur_h, 'bloom_margin': self._bloom_margin},
                        fsync=False,
                    )

        def _setup_monitors(self) -> None:
            self._snap_mon = Gio.File.new_for_path(str(paths.runtime_snapshot_file)).monitor_file(
                Gio.FileMonitorFlags.NONE, None
            )
            self._snap_mon.connect("changed", self._on_snap_changed)
            self._snap_dir_mon = Gio.File.new_for_path(str(paths.runtime_dir)).monitor_directory(
                Gio.FileMonitorFlags.NONE, None
            )
            self._snap_dir_mon.connect("changed", self._on_snap_dir_changed)
            GLib.timeout_add_seconds(30, self._poll_snapshot_and_staleness)
            sync_port = int(self.config.get("study", {}).get("sync_port", 17420))
            self._study_sync_server = start_study_sync_server(paths, port=sync_port)
            GLib.timeout_add_seconds(2, self._tick_study_service)

            self._cfg_mon = Gio.File.new_for_path(str(paths.config_file)).monitor_file(
                Gio.FileMonitorFlags.NONE, None
            )
            self._cfg_mon.connect("changed", self._on_cfg_changed)

            self._preview_mon = Gio.File.new_for_path(str(paths.preview_trigger_file)).monitor_file(
                Gio.FileMonitorFlags.NONE, None
            )
            self._preview_mon.connect("changed", self._on_preview_trigger)
            if paths.state_dir is not None:
                paths.state_dir.mkdir(parents=True, exist_ok=True)
                self._upd_dir_mon = Gio.File.new_for_path(str(paths.state_dir)).monitor_directory(
                    Gio.FileMonitorFlags.NONE, None
                )
                self._upd_dir_mon.connect("changed", self._on_update_state_changed)

        def _on_snap_dir_changed(self, _m: Any, f: Any, other: Any, ev: Any) -> None:
            target_name = paths.runtime_snapshot_file.name
            f_name = f.get_basename() if f is not None else ""
            o_name = other.get_basename() if other is not None else ""
            if f_name == target_name or o_name == target_name:
                if ev in (
                    Gio.FileMonitorEvent.CHANGED,
                    Gio.FileMonitorEvent.CREATED,
                    Gio.FileMonitorEvent.CHANGES_DONE_HINT,
                    Gio.FileMonitorEvent.MOVED_IN,
                    Gio.FileMonitorEvent.RENAMED,
                    Gio.FileMonitorEvent.ATTRIBUTE_CHANGED,
                ):
                    GLib.idle_add(self._reload_snapshot_if_new)

        def _tick_study_service(self) -> bool:
            try:
                if check_timer_finished(paths):
                    play_event_sound(paths, self.config, "alarm", force=True)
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
                study_cfg = self.config.get("study", {})
                if isinstance(study_cfg, dict):
                    s_state = load_study_state(paths)
                    active, _reason, ends_at = is_study_focus_active(study_cfg, study_state=s_state)
                    if active:
                        enforce_focus_window_guard(study_cfg, ends_at=ends_at)
                    else:
                        reset_focus_guard_session()
            except Exception:
                pass
            return True

        def _poll_snapshot_and_staleness(self) -> bool:
            # Lightweight 30s stat() watchdog — runs even while collapsed (0.0% idle CPU)
            try:
                st = paths.runtime_snapshot_file.stat()
                if st.st_mtime != self._last_snap_mtime:
                    self._last_snap_mtime = st.st_mtime
                    self._reload_snapshot_if_new()
            except OSError:
                pass
            # Apply a snapshot/config reload deferred while an inline entry was open
            if getattr(self, "_pending_snapshot_reload", False) and not self._has_open_inline_input():
                self._reload_snapshot_if_new()
                if self._pending_snapshot_reload and not self._has_open_inline_input():
                    # Deferred for a structural config change, not a new snapshot
                    self._load_and_render(animate=False, play_sound=False)
            cur_day = date.today().isoformat()
            if cur_day != self._agenda_last_day:
                self._agenda_last_day = cur_day
                if "_spawn_bin" in globals():
                    _spawn_bin("dashboard-update", "--render-only")

            # If snapshot is older than weather interval (e.g. after suspend/collapse), trigger non-blocking update
            weather_iv = max(300, int(self.config.get("intervals_sec", {}).get("weather", 1800)))
            now_wall = time.time()
            now_mono = time.monotonic()
            if self._last_epoch > 0.0 and (now_wall - self._last_epoch) >= weather_iv:
                if (now_mono - self._last_auto_upd_mono) >= 120.0:
                    self._last_auto_upd_mono = now_mono
                    if "_spawn_bin" in globals():
                        _spawn_bin("dashboard-update")
            return True

        def _on_snap_changed(self, _m: Any, _f: Any, _o: Any, ev: Any) -> None:
            if ev in (
                Gio.FileMonitorEvent.CHANGED,
                Gio.FileMonitorEvent.CREATED,
                Gio.FileMonitorEvent.CHANGES_DONE_HINT,
                Gio.FileMonitorEvent.MOVED_IN,
            ):
                GLib.idle_add(self._reload_snapshot_if_new)

        def _on_cfg_changed(self, _m: Any, _f: Any, _o: Any, ev: Any) -> None:
            if ev in (
                Gio.FileMonitorEvent.CHANGED,
                Gio.FileMonitorEvent.CREATED,
                Gio.FileMonitorEvent.CHANGES_DONE_HINT,
                Gio.FileMonitorEvent.MOVED_IN,
            ):
                # Ignore self-triggered echo right after drag/collapse writes
                if (time.monotonic() - self._last_self_cfg_write) < 0.25:
                    return
                if self._cfg_reload_timer_id is not None:
                    GLib.source_remove(self._cfg_reload_timer_id)
                self._cfg_reload_timer_id = GLib.timeout_add(35, self._reload_config)

        def _on_preview_trigger(self, _m: Any, _f: Any, _o: Any, ev: Any) -> None:
            if ev in (Gio.FileMonitorEvent.CHANGED, Gio.FileMonitorEvent.CREATED, Gio.FileMonitorEvent.MOVED_IN):
                GLib.idle_add(self._trigger_preview)

        def _trigger_preview(self) -> bool:
            self.config = load_config(paths)
            self._start_animation()
            play_event_sound(paths, self.config, "refresh")
            return False

        def _reload_config(self) -> bool:
            self._cfg_reload_timer_id = None
            prev_cfg = self.config
            new_cfg = load_config(paths)
            self.config = new_cfg
            if not new_cfg.get("widget_enabled", True):
                Gtk.main_quit()
                return False

            prev_collapsed = self._collapsed
            self._collapsed = bool(new_cfg.get("layout", {}).get("collapsed", False))
            new_col_secs = set(str(s) for s in new_cfg.get("layout", {}).get("collapsed_sections", []))
            if new_col_secs != self._collapsed_sections:
                self._collapsed_sections = new_col_secs
                for sec_key, body in self._section_bodies.items():
                    is_col = sec_key in self._collapsed_sections
                    self._set_collapsible_visible(body, not is_col)
                    btn = self._section_toggle_btns.get(sec_key)
                    if btn is not None:
                        btn.set_label("▸" if is_col else "▾")
            self._apply_css()

            # Fast path: if enabled modules & agenda max_visible didn't change, skip rebuilding child widgets!
            structural_change = (
                prev_cfg.get("enabled_modules") != new_cfg.get("enabled_modules")
                or prev_cfg.get("agenda", {}).get("max_visible_tasks") != new_cfg.get("agenda", {}).get("max_visible_tasks")
                or prev_cfg.get("layout", {}).get("anchor") != new_cfg.get("layout", {}).get("anchor")
                or prev_cfg.get("layout", {}).get("section_order") != new_cfg.get("layout", {}).get("section_order")
                or prev_cfg.get("effects", {}).get("audio_visualizer") != new_cfg.get("effects", {}).get("audio_visualizer")
                or prev_cfg.get("effects", {}).get("audio_visualizer_style") != new_cfg.get("effects", {}).get("audio_visualizer_style")
                or prev_cfg.get("aa_index") != new_cfg.get("aa_index")
            )
            if structural_change:
                if self._has_open_inline_input():
                    # Never rebuild while the user is typing in an inline entry;
                    # the 30s poll (or inline submit/cancel render) applies it.
                    self._pending_snapshot_reload = True
                else:
                    self._load_and_render(animate=False, play_sound=False)

            if prev_collapsed != self._collapsed or structural_change:
                self._sync_collapsed_visibility(animate=False)
            else:
                GLib.idle_add(self._fit_window_size)
            self._request_bg_redraw()
            return False

        def _reload_snapshot_if_new(self, animate: bool | None = None, play_sound: bool | None = None) -> bool:
            snap = read_json_safe(paths.runtime_snapshot_file, {})
            epoch = float(snap.get("updated_epoch", 0.0) or 0.0)
            if epoch != self._last_epoch:
                if self._has_open_inline_input():
                    # A background update must not destroy the entry being typed in.
                    self._pending_snapshot_reload = True
                    return False
                self._set_refresh_busy(False)
                do_anim = (not self._collapsed) if animate is None else animate
                do_snd = (not self._collapsed) if play_sound is None else play_sound
                self._load_and_render(animate=do_anim, play_sound=do_snd)
            return False

        def _get_cust_cfg(self) -> dict[str, Any]:
            c = self.config.get("customization")
            return c if isinstance(c, dict) else {}

        def _sync_fx_state(self) -> None:
            cust = self._get_cust_cfg()
            alloc = self.get_allocation()
            cw = max(240, int(alloc.width) - 2 * self._bloom_margin)
            ch = max(240, int(alloc.height) - 2 * self._bloom_margin)
            self._fx_media.sync_config(
                cust.get("media_backdrop") or {},
                cust.get("sticker_overlay") or {},
                cw,
                ch,
            )
            self._ensure_fx_timer()

        def _needs_continuous_fx(self) -> bool:
            if self._collapsed:
                return False
            cust = self._get_cust_cfg()
            if self._fullscreen_paused and bool(cust.get("auto_pause_fullscreen", True)):
                return False
            t3d = cust.get("tilt_3d") or {}
            if bool(t3d.get("enabled", False)) and str(t3d.get("mode", "cursor_tilt")) == "ambient_float":
                return True
            if self._fx_backdrop.is_enabled(cust.get("backdrop_fx") or {}):
                return True
            if self._fx_jelly.is_active():
                return True
            if self._fx_water.is_active(cust.get("water_ripples") or {}):
                return True
            if self._fx_media.needs_animation_tick(cust.get("media_backdrop") or {}, cust.get("sticker_overlay") or {}):
                return True
            return False

        def _ensure_fx_timer(self) -> None:
            if self._needs_continuous_fx():
                if self._fx_timer_id is None:
                    cust = self._get_cust_cfg()
                    fps = max(12, min(60, int(cust.get("fps_cap", 30))))
                    interval_ms = max(16, int(1000 / fps))
                    self._fx_last_t = time.monotonic()
                    self._fx_timer_id = GLib.timeout_add(interval_ms, self._tick_fx_engine)
            elif self._fx_timer_id is not None:
                GLib.source_remove(self._fx_timer_id)
                self._fx_timer_id = None

        def _tick_fx_engine(self) -> bool:
            if self._collapsed:
                self._fx_timer_id = None
                return False
            cust = self._get_cust_cfg()
            if self._fullscreen_paused and bool(cust.get("auto_pause_fullscreen", True)):
                return True
            now = time.monotonic()
            dt = max(0.004, min(0.08, now - self._fx_last_t))
            self._fx_last_t = now
            dirty = False
            dirty |= self._fx_tilt.step(cust.get("tilt_3d") or {}, dt)
            dirty |= self._fx_jelly.step(cust.get("jelly_physics") or {}, dt)
            dirty |= self._fx_water.step(cust.get("water_ripples") or {}, dt)
            dirty |= self._fx_backdrop.step(cust.get("backdrop_fx") or {}, dt)
            dirty |= self._fx_media.step()
            if dirty:
                self.queue_draw()
            if not self._needs_continuous_fx() and not dirty:
                self._fx_timer_id = None
                return False
            return True

        def _start_animation(self) -> None:
            effects = self.config.get("effects", {})
            easing_name = str(effects.get("easing", "s_curve"))
            if easing_name == "none":
                self._anim_progress = 1.0
                self.content_box.set_opacity(1.0)
                self.content_box.set_margin_top(0)
                self.queue_draw()
                return

            if self._anim_timer_id is not None:
                GLib.source_remove(self._anim_timer_id)
                self._anim_timer_id = None
            self._anim_progress = 0.0
            self._anim_start = time.monotonic()
            self._anim_timer_id = GLib.timeout_add(16, self._tick_animation)

        def _tick_animation(self) -> bool:
            dc = self._draw_cache
            elapsed_ms = (time.monotonic() - self._anim_start) * 1000.0
            t = min(1.0, elapsed_ms / float(dc["animate_ms"]))
            cust = self._get_cust_cfg()
            ent_curve = str((cust.get("element_animations") or {}).get("entrance", {}).get("curve", "") or dc["easing"])
            p = evaluate_easing(ent_curve, t, custom_curves=cust.get("curves"))
            self._anim_progress = p

            # Compositor-friendly opacity and Cairo sweep without per-frame GTK relayout
            if dc["anim_style"] in ("fade_slide", "fade_only"):
                active_box = self.collapsed_box if self._collapsed else self.content_box
                active_box.set_opacity(max(0.25, min(1.0, 0.35 + 0.65 * p)))

            self._request_bg_redraw()
            if t >= 1.0:
                self._anim_timer_id = None
                self.content_box.set_opacity(1.0)
                self.collapsed_box.set_opacity(1.0)
                return False
            return True

        def _on_button_press(self, _w: Any, event: Any) -> bool:
            if self._has_open_inline_input() and not self._has_active_inline_popup():
                clicked_inline = False
                for gw in self._inline_group_widgets:
                    try:
                        if not gw.get_mapped():
                            continue
                        coords = gw.translate_coordinates(self, 0, 0)
                        if coords is None:
                            continue
                        gx, gy = coords
                        alloc_g = gw.get_allocation()
                        if gx <= event.x <= gx + alloc_g.width and gy <= event.y <= gy + alloc_g.height:
                            clicked_inline = True
                            break
                    except Exception:
                        continue
                if not clicked_inline:
                    self._on_cancel_inline_inputs()
            if event.button == 3:
                self._show_context_menu(event)
                return True
            if event.button != 1:
                return False
            cust = self._get_cust_cfg()
            alloc_fx = self.get_allocation()
            if alloc_fx.width > 0 and alloc_fx.height > 0:
                nx_c = max(0.0, min(1.0, float(event.x) / float(alloc_fx.width)))
                ny_c = max(0.0, min(1.0, float(event.y) / float(alloc_fx.height)))
                jelly_cfg = cust.get("jelly_physics") or {}
                if bool(jelly_cfg.get("enabled", False)):
                    self._fx_jelly.impulse(nx_c, ny_c, jelly_cfg)
                    self._ensure_fx_timer()
                water_cfg = cust.get("water_ripples") or {}
                if bool(water_cfg.get("enabled", False)):
                    self._fx_water.spawn_ripple(float(event.x), float(event.y), strength=1.2)
                    self._ensure_fx_timer()
            layout = self.config.get("layout", {})
            unlocked = bool(layout.get("unlocked_drag", False))
            alt_held = bool(event.state & Gdk.ModifierType.MOD1_MASK)
            if not (unlocked or alt_held):
                return False

            alloc = self.get_allocation()
            # Bottom-right 18x18 corner initiates horizontal resize
            if event.x >= alloc.width - 18 and event.y >= alloc.height - 18:
                self._resizing = True
                self._resize_start_x = float(event.x_root)
                self._resize_start_w = int(layout.get("width", alloc.width))
                return True

            self._dragging = True
            win_x, win_y = self.get_position()
            self._drag_offset_x = int(event.x_root) - win_x
            self._drag_offset_y = int(event.y_root) - win_y
            return True

        def _on_motion(self, _w: Any, event: Any) -> bool:
            if self._resizing:
                delta = int(event.x_root - self._resize_start_x)
                new_w = max(270, min(520, self._resize_start_w + delta))
                self.config.setdefault("layout", {})["width"] = new_w
                self.set_size_request(new_w, -1)
                self.resize(new_w, 1)
                return True

            if self._dragging:
                layout = self.config.get("layout", {})
                ax, ay, aw, ah = self._get_workarea()
                alloc = self.get_allocation()
                raw_x = int(event.x_root) - self._drag_offset_x
                raw_y = int(event.y_root) - self._drag_offset_y
                bm = 0 if self._collapsed else self._bloom_margin
                vis_mx = max(0, int(layout.get("margin_x", 16)))
                vis_my = max(0, int(layout.get("margin_y", 16)))
                vx, vy = snap_position(
                    raw_x + bm,
                    raw_y + bm,
                    max(40, int(alloc.width) - 2 * bm),
                    max(40, int(alloc.height) - 2 * bm),
                    ax,
                    ay,
                    aw,
                    ah,
                    margin_x=vis_mx,
                    margin_y=vis_my,
                    threshold=int(layout.get("snap_distance_px", 22)),
                    enabled=bool(layout.get("snap_to_edges", True)),
                )
                nx, ny = vx - bm, vy - bm
                self.move(nx, ny)
                self._sync_aura_window(nx, ny, int(alloc.width), int(alloc.height))
                return True

            if self._draw_cache["cursor_spotlight"] or self._draw_cache["rgb_edge_glow"]:
                now_m = time.monotonic()
                if (now_m - self._last_hover_draw) >= 0.05:
                    win_x, win_y = self.get_position()
                    nx = float(event.x_root) - win_x
                    ny = float(event.y_root) - win_y
                    if self._hover_pos is None or abs(nx - self._hover_pos[0]) + abs(ny - self._hover_pos[1]) >= 6.0:
                        prev_pos = self._hover_pos
                        self._hover_pos = (nx, ny)
                        self._last_hover_draw = now_m
                        self._queue_hover_rect(prev_pos)
                        self._queue_hover_rect(self._hover_pos)
            cust = self._get_cust_cfg()
            t3d_on = bool((cust.get("tilt_3d") or {}).get("enabled", False))
            water_on = bool((cust.get("water_ripples") or {}).get("enabled", False))
            bg_on = self._fx_backdrop.is_enabled(cust.get("backdrop_fx") or {})
            med_on = bool((cust.get("media_backdrop") or {}).get("enabled", False))
            if t3d_on or water_on or bg_on or med_on:
                alloc_m = self.get_allocation()
                if alloc_m.width > 0 and alloc_m.height > 0:
                    nx01 = max(0.0, min(1.0, float(event.x) / float(alloc_m.width)))
                    ny01 = max(0.0, min(1.0, float(event.y) / float(alloc_m.height)))
                    if t3d_on:
                        self._fx_tilt.set_pointer(nx01 * 2.0 - 1.0, ny01 * 2.0 - 1.0)
                    if water_on:
                        self._fx_water.on_move(float(event.x), float(event.y), cust.get("water_ripples") or {})
                    if bg_on:
                        self._fx_backdrop.set_pointer(nx01, ny01)
                    if med_on:
                        self._fx_media.set_pointer(nx01, ny01)
                    self._ensure_fx_timer()
                    if t3d_on and not self._needs_continuous_fx():
                        if self._fx_tilt.step(cust.get("tilt_3d") or {}, 0.016):
                            self.queue_draw()
            return False

        def _queue_hover_rect(self, pos: tuple[float, float] | None) -> None:
            if pos is None:
                return
            alloc = self.get_allocation()
            w, h = int(alloc.width), int(alloc.height)
            if w <= 0 or h <= 0:
                return
            rad = 148
            x0 = max(0, int(pos[0]) - rad)
            y0 = max(0, int(pos[1]) - rad)
            x1 = min(w, int(pos[0]) + rad)
            y1 = min(h, int(pos[1]) + rad)
            if x1 > x0 and y1 > y0:
                self.queue_draw_area(x0, y0, x1 - x0, y1 - y0)

        def _on_button_release(self, _w: Any, _event: Any) -> bool:
            if self._dragging or self._resizing:
                if self._dragging:
                    x, y = self.get_position()
                    self.config.setdefault("layout", {})["custom_x"] = x
                    self.config.setdefault("layout", {})["custom_y"] = y
                self._dragging = False
                self._resizing = False
                self._last_self_cfg_write = time.monotonic()
                save_config(paths, self.config, fsync=False)
                return True
            return False

        def _on_leave(self, _w: Any, _event: Any) -> bool:
            if self._hover_pos is not None:
                prev_pos = self._hover_pos
                self._hover_pos = None
                self._queue_hover_rect(prev_pos)
            cust = self._get_cust_cfg()
            if bool((cust.get("tilt_3d") or {}).get("enabled", False)):
                self._fx_tilt.clear_pointer()
                self._fx_tilt.step(cust.get("tilt_3d") or {}, 0.05)
                self.queue_draw()
            return False

        def _on_draw(self, widget: Gtk.Widget, cr: Any) -> bool:
            alloc = widget.get_allocation()
            w, h = float(alloc.width), float(alloc.height)
            dc = self._draw_cache
            radius = dc["radius"]
            opacity = dc["opacity"]
            border_w = dc["border_w"]
            bg_r, bg_g, bg_b = dc["bg_rgb"]
            a1_r, a1_g, a1_b = dc["a1_rgb"]
            a2_r, a2_g, a2_b = dc["a2_rgb"]
            bd_r, bd_g, bd_b = dc["bd_rgb"]

            cr.set_operator(cairo.OPERATOR_SOURCE)
            cr.set_source_rgba(0, 0, 0, 0)
            cr.paint()
            cr.set_operator(cairo.OPERATOR_OVER)

            pad = 2.0 if self._collapsed else float(self._bloom_margin + 2)
            cw = max(20.0, w - 2.0 * pad)
            ch = max(20.0, h - 2.0 * pad)
            cust = self._get_cust_cfg() if not self._collapsed else {}
            t3d_cfg = cust.get("tilt_3d") or {}
            jelly_cfg = cust.get("jelly_physics") or {}
            water_cfg = cust.get("water_ripples") or {}
            bgfx_cfg = cust.get("backdrop_fx") or {}
            media_cfg = cust.get("media_backdrop") or {}
            sticker_cfg = cust.get("sticker_overlay") or {}

            fx_transform_active = (
                not self._collapsed
                and (
                    bool(t3d_cfg.get("enabled", False))
                    or (bool(jelly_cfg.get("enabled", False)) and self._fx_jelly.is_active())
                )
            )
            if fx_transform_active:
                cr.save()
                cx_t = w * 0.5
                cy_t = h * 0.5
                sx3, sy3, skx3, sky3 = self._fx_tilt.get_cairo_matrix_params(t3d_cfg)
                sxj, syj, shj = self._fx_jelly.get_scale_shear() if self._fx_jelly.is_active() else (1.0, 1.0, 0.0)
                cr.translate(cx_t, cy_t)
                mat = cairo.Matrix(sx3 * sxj, sky3, skx3 + shj, sy3 * syj, 0.0, 0.0)
                cr.transform(mat)
                cr.translate(-cx_t, -cy_t)
                if bool(t3d_cfg.get("enabled", False)):
                    self._fx_tilt.draw_extruded_depth(
                        cr, _rounded_rect, pad, cw, ch, radius, t3d_cfg, (a1_r, a1_g, a1_b), (bg_r, bg_g, bg_b)
                    )

            aura_external = self._aura_win is not None and not self._collapsed
            perim_active = (
                not aura_external
                and not self._collapsed
                and self._get_vis_style() == "prism_perimeter"
                and self._perim_blend > 0.01
            )
            t_shift = (time.monotonic() - self._perim_t0) * (0.04 + self._perim_energy[0] * 0.06)
            zones: tuple[tuple[float, float, float], ...] = ()
            if perim_active:
                blend = self._perim_blend
                bands = self._perim_bands

                def _zone_amp(i0: int, i1: int) -> float:
                    seg = bands[i0:i1]
                    return (sum(seg) / float(len(seg))) if seg else 0.0

                z_bass = min(1.0, _zone_amp(0, 5) * 1.15) * blend
                z_lmid = min(1.0, _zone_amp(5, 10) * 1.10) * blend
                z_mid = min(1.0, _zone_amp(10, 15) * 1.10) * blend
                z_hmid = min(1.0, _zone_amp(15, 20) * 1.10) * blend
                z_high = min(1.0, _zone_amp(20, 24) * 1.15) * blend
                zones = (
                    (0.00, z_bass, 0.00),
                    (0.25, z_lmid, 0.22),
                    (0.50, z_mid, 0.45),
                    (0.75, z_hmid, 0.68),
                    (1.00, z_high, 0.90),
                )

            # Layer 1: Fallback audio outer bloom (only when AuraBackingWindow is unavailable)
            if not aura_external and not self._collapsed and perim_active:
                cr.save()
                bass_boost = self._perim_energy[0] * self._perim_blend
                for off, shell_w, falloff in ((1.8, 4.2, 0.92), (5.2, 6.2, 0.46), (9.0, 7.6, 0.20)):
                    bloom_grad = cairo.LinearGradient(pad, pad + ch, pad, pad)
                    for stop_pos, z_amp, col_pos in zones:
                        rc, gc, bc = _prism_color_at(col_pos + t_shift)
                        a = falloff * (0.04 + 0.24 * (z_amp ** 0.9))
                        bloom_grad.add_color_stop_rgba(stop_pos, rc, gc, bc, a)
                    _rounded_rect(
                        cr,
                        pad - off,
                        pad - off,
                        cw + 2.0 * off,
                        ch + 2.0 * off,
                        radius + off * 0.65,
                    )
                    cr.set_line_width(shell_w + bass_boost * 1.4)
                    cr.set_source(bloom_grad)
                    cr.stroke()
                cr.restore()

            # Layer 2: Cached static frosted card + top glass sheen + hairline border (rebuilt only on resize/theme)
            iw, ih = max(1, int(w)), max(1, int(h))
            card_key = (
                iw,
                ih,
                round(pad, 1),
                round(radius, 1),
                dc["bg_rgb"],
                round(opacity, 3),
                dc["glass_sheen"],
                round(border_w, 2),
                dc["bd_rgb"],
            )
            if card_key != self._card_surf_key or self._card_surf is None:
                csurf = cairo.ImageSurface(cairo.FORMAT_ARGB32, iw, ih)
                ccr = cairo.Context(csurf)
                ccr.set_operator(cairo.OPERATOR_SOURCE)
                ccr.set_source_rgba(0.0, 0.0, 0.0, 0.0)
                ccr.paint()
                ccr.set_operator(cairo.OPERATOR_OVER)
                _rounded_rect(ccr, pad, pad, cw, ch, radius)
                ccr.set_source_rgba(bg_r, bg_g, bg_b, opacity)
                ccr.fill_preserve()
                if dc["glass_sheen"]:
                    ccr.save()
                    ccr.clip()
                    sheen_h = min(110.0, ch * 0.35)
                    sheen = cairo.LinearGradient(0, pad, 0, pad + sheen_h)
                    sheen.add_color_stop_rgba(0.0, 1.0, 1.0, 1.0, 0.08)
                    sheen.add_color_stop_rgba(1.0, 1.0, 1.0, 1.0, 0.0)
                    ccr.set_source(sheen)
                    ccr.rectangle(pad, pad, cw, sheen_h)
                    ccr.fill()
                    ccr.restore()
                if border_w > 0.0:
                    _rounded_rect(ccr, pad, pad, cw, ch, radius)
                    ccr.set_line_width(border_w)
                    ccr.set_source_rgba(bd_r, bd_g, bd_b, 0.28)
                    ccr.stroke()
                self._card_surf = csurf
                self._card_surf_key = card_key

            if not self._collapsed and bool(media_cfg.get("enabled", False)):
                self._fx_media.draw_backdrop(cr, cairo, Gdk, _rounded_rect, pad, cw, ch, radius, media_cfg)
            if not self._collapsed and self._fx_backdrop.is_enabled(bgfx_cfg):
                self._fx_backdrop.draw(cr, cairo, _rounded_rect, pad, cw, ch, radius, bgfx_cfg, (a1_r, a1_g, a1_b), (a2_r, a2_g, a2_b))
            cr.set_source_surface(self._card_surf, 0.0, 0.0)
            cr.paint()
            if not self._collapsed:
                if bool(water_cfg.get("enabled", False)):
                    self._fx_water.draw(cr, cairo, _rounded_rect, pad, cw, ch, radius, water_cfg, (a1_r, a1_g, a1_b))
                if self._fx_jelly.rings:
                    self._fx_jelly.draw_rings(cr, _rounded_rect, pad, cw, ch, radius, (a1_r, a1_g, a1_b))
                if bool(t3d_cfg.get("enabled", False)):
                    self._fx_tilt.draw_specular_glare(cr, cairo, _rounded_rect, pad, cw, ch, radius, t3d_cfg)
                if bool(sticker_cfg.get("enabled", False)):
                    self._fx_media.draw_sticker(cr, Gdk, _rounded_rect, pad, cw, ch, radius, sticker_cfg)

            # Clip dynamic interior light effects only when active
            has_interior_fx = (
                (self._hover_pos is not None and dc["cursor_spotlight"])
                or (dc["neon_sweep"] and 0.0 < self._anim_progress < 1.0)
                or dc["unlocked_drag"]
            )
            cr.save()
            if has_interior_fx:
                _rounded_rect(cr, pad, pad, cw, ch, radius)
                cr.clip()

            # Cursor spotlight on hover (Prism multi-tone when Prism Fracture active)
            if self._hover_pos is not None and dc["cursor_spotlight"]:
                hx, hy = self._hover_pos
                spot = cairo.RadialGradient(hx, hy, 4.0, hx, hy, 145.0)
                if dc["rgb_edge_glow"]:
                    spot.add_color_stop_rgba(0.0, 0.96, 0.25, 0.42, 0.16)
                    spot.add_color_stop_rgba(0.5, 0.22, 0.74, 0.97, 0.09)
                    spot.add_color_stop_rgba(1.0, 0.66, 0.33, 0.97, 0.00)
                else:
                    spot.add_color_stop_rgba(0.0, a1_r, a1_g, a1_b, 0.14)
                    spot.add_color_stop_rgba(1.0, a1_r, a1_g, a1_b, 0.0)
                cr.set_source(spot)
                cr.paint()

            # Neon sweep bar during refresh transition
            if dc["neon_sweep"] and 0.0 < self._anim_progress < 1.0:
                p = max(0.0, min(1.0, self._anim_progress))
                sweep_w = cw * p
                alpha = math.sin(p * math.pi) * 0.95
                grad = cairo.LinearGradient(pad, 0, pad + max(3.0, sweep_w), 0)
                grad.add_color_stop_rgba(0.0, a1_r, a1_g, a1_b, alpha)
                grad.add_color_stop_rgba(1.0, a2_r, a2_g, a2_b, alpha)
                cr.set_source(grad)
                cr.rectangle(pad, pad, sweep_w, 3.5)
                cr.fill()

            # Subtle resize grip indicator when drag/resize is unlocked
            if dc["unlocked_drag"]:
                cr.set_source_rgba(a1_r, a1_g, a1_b, 0.55)
                cr.set_line_width(1.2)
                for offset in (6, 10, 14):
                    cr.move_to(pad + cw - offset, pad + ch - 4)
                    cr.line_to(pad + cw - 4, pad + ch - offset)
                cr.stroke()

            cr.restore()

            # Layer 3 hairline border is already pre-baked inside self._card_surf above

            # Proximity-reactive RGB wallpaper boundary glow when mouse nears outer edge
            if self._hover_pos is not None and dc["rgb_edge_glow"]:
                hx, hy = self._hover_pos
                edge_dist = min(abs(hx - pad), abs(hy - pad), abs(pad + cw - hx), abs(pad + ch - hy))
                if edge_dist < 110.0:
                    prox = max(0.15, min(1.0, 1.0 - (edge_dist / 110.0)))
                    cr.save()
                    rgb_grad = cairo.LinearGradient(pad, pad, pad + cw, pad + ch)
                    rgb_grad.add_color_stop_rgba(0.00, 0.22, 0.74, 0.97, 0.95 * prox)
                    rgb_grad.add_color_stop_rgba(0.25, 0.66, 0.33, 0.97, 0.95 * prox)
                    rgb_grad.add_color_stop_rgba(0.50, 0.93, 0.28, 0.60, 0.95 * prox)
                    rgb_grad.add_color_stop_rgba(0.75, 0.98, 0.57, 0.24, 0.95 * prox)
                    rgb_grad.add_color_stop_rgba(1.00, 0.20, 0.83, 0.60, 0.95 * prox)
                    cr.arc(hx, hy, 125.0, 0.0, 2.0 * math.pi)
                    cr.clip()
                    for lw in (5.0, 2.2):
                        _rounded_rect(cr, pad, pad, cw, ch, radius)
                        cr.set_line_width(lw)
                        cr.set_source(rgb_grad)
                        cr.stroke()
                    cr.restore()

            # Audio-reactive Prism Perimeter Core + Inward Bleed + Smooth Hotspots
            if perim_active:
                # Pass 1: Soft continuous inward neon bleed (clipped cleanly inside the exact rounded card)
                cr.save()
                _rounded_rect(cr, pad, pad, cw, ch, radius)
                cr.clip()
                cr.set_operator(cairo.OPERATOR_ADD)
                bleed_grad = cairo.LinearGradient(pad, pad + ch, pad, pad)
                for stop_pos, z_amp, col_pos in zones:
                    rc, gc, bc = _prism_color_at(col_pos + t_shift)
                    bleed_grad.add_color_stop_rgba(stop_pos, rc, gc, bc, 0.02 + 0.24 * (z_amp ** 1.1))
                _rounded_rect(cr, pad, pad, cw, ch, radius)
                cr.set_line_width(11.0)
                cr.set_source(bleed_grad)
                cr.stroke()
                cr.restore()

                # Pass 2: Seamless single-path Prism Fracture neon core border
                cr.save()
                cr.set_operator(cairo.OPERATOR_ADD)
                border_grad = cairo.LinearGradient(pad, pad + ch, pad, pad)
                for stop_pos, z_amp, col_pos in zones:
                    rc, gc, bc = _prism_color_at(col_pos + t_shift)
                    border_grad.add_color_stop_rgba(stop_pos, rc, gc, bc, 0.16 + 0.82 * (z_amp ** 0.85))
                _rounded_rect(cr, pad, pad, cw, ch, radius)
                cr.set_line_width(2.2)
                cr.set_source(border_grad)
                cr.stroke()

                # Pass 3: Bass (bottom) & Treble (top) accent hotspots
                for hx, hy, hr, hamp, col_pos in (
                    (pad + cw * 0.5, pad + ch, max(70.0, cw * 0.44), z_bass, 0.00),
                    (pad + cw * 0.5, pad, max(70.0, cw * 0.42), z_high, 0.90),
                ):
                    if hamp < 0.25:
                        continue
                    rc, gc, bc = _prism_color_at(col_pos + t_shift)
                    rg = cairo.RadialGradient(hx, hy, 1.0, hx, hy, hr)
                    rg.add_color_stop_rgba(0.0, rc, gc, bc, min(0.85, (hamp - 0.18) * 0.95))
                    rg.add_color_stop_rgba(1.0, rc, gc, bc, 0.0)
                    _rounded_rect(cr, pad, pad, cw, ch, radius)
                    cr.set_line_width(2.4)
                    cr.set_source(rg)
                    cr.stroke()
                cr.restore()

            if fx_transform_active:
                cr.restore()
            return False

        def _make_scroll_box(self, max_height: int) -> tuple[Gtk.Widget, Gtk.Box]:
            # Master widget body now scrolls smoothly via self._sections_scroll,
            # so inner sections expand naturally with full breathing room and zero nested scroll traps.
            inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            return inner, inner

        def _make_divider(self) -> Gtk.Box:
            div = Gtk.Box()
            div.get_style_context().add_class("divider")
            return div

        def _make_header(
            self,
            title: str,
            meta: str,
            actions: list[Gtk.Widget] | None = None,
            section_key: str | None = None,
        ) -> Gtk.Box:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            row.get_style_context().add_class("sec-hdr-row")
            if section_key is not None:
                is_col = section_key in self._collapsed_sections
                tog_btn = Gtk.Button(label="▸" if is_col else "▾")
                tog_btn.set_relief(Gtk.ReliefStyle.NONE)
                tog_btn.set_tooltip_text(f"Expand {title.title()}" if is_col else f"Collapse {title.title()}")
                tog_btn.get_style_context().add_class("section-toggle-btn")
                tog_btn.connect("clicked", self._on_toggle_section, section_key, title)
                self._section_toggle_btns[section_key] = tog_btn
                row.pack_start(tog_btn, False, False, 0)

                drag_ev = Gtk.EventBox()
                drag_ev.set_visible_window(False)
                drag_ev.add_events(
                    Gdk.EventMask.BUTTON_PRESS_MASK
                    | Gdk.EventMask.BUTTON_RELEASE_MASK
                    | Gdk.EventMask.POINTER_MOTION_MASK
                    | Gdk.EventMask.ENTER_NOTIFY_MASK
                    | Gdk.EventMask.LEAVE_NOTIFY_MASK
                )
                drag_lbl = Gtk.Label(label="≡")
                drag_lbl.get_style_context().add_class("section-drag-handle")
                drag_ev.add(drag_lbl)
                drag_ev.set_tooltip_text(f"Drag to reorder {title.title()}")
                drag_ev.connect("enter-notify-event", self._on_drag_handle_enter)
                drag_ev.connect("leave-notify-event", self._on_drag_handle_leave)
                drag_ev.connect("button-press-event", self._on_section_drag_start, section_key)
                drag_ev.connect("motion-notify-event", self._on_section_drag_motion)
                drag_ev.connect("button-release-event", self._on_section_drag_end)
                row.pack_start(drag_ev, False, False, 0)
            lbl = Gtk.Label(label=title)
            lbl.set_xalign(0.0)
            lbl.get_style_context().add_class("section-badge")
            row.pack_start(lbl, False, False, 0)

            if actions:
                for act in reversed(actions):
                    row.pack_end(act, False, False, 0)

            meta_lbl = Gtk.Label(label=meta)
            meta_lbl.set_xalign(1.0)
            meta_lbl.set_ellipsize(3)
            meta_lbl.get_style_context().add_class("section-meta")
            row.pack_end(meta_lbl, True, True, 2)
            return row

        def _set_collapsible_visible(self, widget: Gtk.Widget, visible: bool) -> None:
            widget.set_no_show_all(False)
            if visible:
                widget.show_all()
            else:
                widget.hide()
            widget.set_no_show_all(True)

        def _wrap_section_body(self, section_key: str, body: Gtk.Widget) -> Gtk.Widget:
            self._set_collapsible_visible(body, section_key not in self._collapsed_sections)
            self._section_bodies[section_key] = body
            return body

        def _fit_window_size(self) -> bool:
            if self._collapsed:
                self.resize(36, 1)
            else:
                w = int(self.config.get("layout", {}).get("width", 340)) + 2 * self._bloom_margin
                _, _, _, work_h = self._get_workarea()
                vis_my = max(0, int(self.config.get("layout", {}).get("margin_y", 16)))
                max_win_h = max(160, min(work_h, work_h - 2 * vis_my + 2 * self._bloom_margin))
                if self._sections_scroll is not None:
                    # Leave clean room for header/rank/footer chrome + bloom padding so nothing clips
                    chrome_reserve = 2 * self._bloom_margin + 96
                    self._sections_scroll.set_max_content_height(max(120, max_win_h - chrome_reserve))
                _min_h, nat_h = self.root_box.get_preferred_height_for_width(w)
                self.resize(w, max(1, min(nat_h, max_win_h)))
            GLib.idle_add(self._reposition)
            return False

        def _on_toggle_section(self, btn: Gtk.Button, section_key: str, title: str = "") -> None:
            is_col = section_key not in self._collapsed_sections
            if is_col:
                self._collapsed_sections.add(section_key)
            else:
                self._collapsed_sections.discard(section_key)
            btn.set_label("▸" if is_col else "▾")
            label_title = title.title() if title else section_key.replace("_", " ").title()
            btn.set_tooltip_text(f"Expand {label_title}" if is_col else f"Collapse {label_title}")
            body = self._section_bodies.get(section_key)
            if body is not None:
                self._set_collapsible_visible(body, not is_col)
            GLib.idle_add(self._fit_window_size)
            self.config.setdefault("layout", {})["collapsed_sections"] = sorted(self._collapsed_sections)
            self._last_self_cfg_write = time.monotonic()
            GLib.idle_add(lambda: (save_config(paths, self.config, fsync=False), False)[1])
            if section_key == "sysmon":
                if self._sysmon_meta_lbl is not None:
                    self._set_collapsible_visible(self._sysmon_meta_lbl, is_col)
                self._sysmon_sampler.set_active(not is_col and not self._collapsed)
                if not is_col:
                    GLib.idle_add(lambda: (self._tick_live_sysmon(), False)[1])

        def _sync_section_dividers(self) -> None:
            for idx, sec_key in enumerate(self._section_order):
                div = self._section_dividers.get(sec_key)
                if div is not None:
                    self._set_collapsible_visible(div, idx > 0)

        def _on_drag_handle_enter(self, widget: Gtk.Widget, _ev: Any) -> bool:
            win = widget.get_window()
            if win is not None:
                cur = Gdk.Cursor.new_for_display(widget.get_display(), Gdk.CursorType.SB_V_DOUBLE_ARROW)
                win.set_cursor(cur)
            return False

        def _on_drag_handle_leave(self, widget: Gtk.Widget, _ev: Any) -> bool:
            if self._drag_section_key is None:
                win = widget.get_window()
                if win is not None:
                    win.set_cursor(None)
            return False

        def _on_section_drag_start(self, _widget: Gtk.Widget, event: Any, section_key: str) -> bool:
            if event.button != 1:
                return False
            self._drag_section_key = section_key
            self._drag_section_moved = False
            sec_box = self._section_boxes.get(section_key)
            if sec_box is not None:
                sec_box.get_style_context().add_class("section-dragging")
            return True

        def _stop_section_swap_anim(self) -> None:
            if self._section_anim_timer_id is not None:
                GLib.source_remove(self._section_anim_timer_id)
                self._section_anim_timer_id = None
            for w in self._section_anim_widgets:
                try:
                    w.set_margin_top(0)
                    w.set_margin_bottom(0)
                    w.set_opacity(1.0)
                except Exception:  # noqa: BLE001
                    pass
            self._section_anim_widgets.clear()

        def _animate_section_swap(self, moved_box: Gtk.Widget, other_box: Gtk.Widget, direction: int) -> None:
            """Smooth 180 ms cubic ease-out slide/fade when two services swap positions."""
            self._stop_section_swap_anim()
            self._section_anim_widgets = [moved_box, other_box]
            t0 = time.monotonic()
            dur_s = 0.18
            slide_px = 14.0

            def _step() -> bool:
                u = min(1.0, (time.monotonic() - t0) / dur_s)
                eased = 1.0 - (1.0 - u) ** 3
                rem = int(round(slide_px * (1.0 - eased)))
                try:
                    if direction < 0:
                        moved_box.set_margin_top(rem)
                        other_box.set_margin_bottom(rem)
                    else:
                        moved_box.set_margin_bottom(rem)
                        other_box.set_margin_top(rem)
                    moved_box.set_opacity(0.78 + 0.22 * eased)
                    other_box.set_opacity(0.68 + 0.32 * eased)
                except Exception:  # noqa: BLE001
                    self._section_anim_timer_id = None
                    self._section_anim_widgets.clear()
                    return False
                if u >= 1.0:
                    self._stop_section_swap_anim()
                    return False
                return True

            self._section_anim_timer_id = GLib.timeout_add(16, _step)

        def _on_section_drag_motion(self, _widget: Gtk.Widget, event: Any) -> bool:
            key = self._drag_section_key
            if key is None or self._sections_container is None or key not in self._section_order:
                return False
            _wx, wy = self.get_position()
            rel_y = float(event.y_root) - float(wy)
            cur_idx = self._section_order.index(key)

            # Move upward if pointer crossed above previous section's midpoint
            if cur_idx > 0:
                prev_box = self._section_boxes.get(self._section_order[cur_idx - 1])
                if prev_box is not None:
                    pa = prev_box.get_allocation()
                    if rel_y < pa.y + pa.height * 0.5:
                        moved_box = self._section_boxes[key]
                        self._section_order.pop(cur_idx)
                        self._section_order.insert(cur_idx - 1, key)
                        self._sections_container.reorder_child(moved_box, cur_idx - 1)
                        self._sync_section_dividers()
                        self._animate_section_swap(moved_box, prev_box, -1)
                        self._drag_section_moved = True
                        return True

            # Move downward if pointer crossed below next section's midpoint
            if cur_idx < len(self._section_order) - 1:
                next_box = self._section_boxes.get(self._section_order[cur_idx + 1])
                if next_box is not None:
                    na = next_box.get_allocation()
                    if rel_y > na.y + na.height * 0.5:
                        moved_box = self._section_boxes[key]
                        self._section_order.pop(cur_idx)
                        self._section_order.insert(cur_idx + 1, key)
                        self._sections_container.reorder_child(moved_box, cur_idx + 1)
                        self._sync_section_dividers()
                        self._animate_section_swap(moved_box, next_box, 1)
                        self._drag_section_moved = True
                        return True
            return True

        def _on_section_drag_end(self, widget: Gtk.Widget, _event: Any) -> bool:
            key = self._drag_section_key
            if key is None:
                return False
            self._drag_section_key = None
            sec_box = self._section_boxes.get(key)
            if sec_box is not None:
                sec_box.get_style_context().remove_class("section-dragging")
            win = widget.get_window()
            if win is not None:
                win.set_cursor(None)
            if self._drag_section_moved:
                self._drag_section_moved = False
                new_order = list(self._section_order)
                self.config.setdefault("layout", {})["section_order"] = new_order
                cur_enabled = set(self.config.get("enabled_modules", []))
                new_enabled = [m for m in new_order if m in cur_enabled]
                for m in self.config.get("enabled_modules", []):
                    if m not in new_enabled:
                        new_enabled.append(m)
                self.config["enabled_modules"] = new_enabled
                self._last_self_cfg_write = time.monotonic()
                GLib.idle_add(lambda: (save_config(paths, self.config, fsync=False), False)[1])
                # Re-render once so global top-row icons (↻ ⚙ >) move to the new top service
                GLib.idle_add(lambda: (self._load_and_render(animate=False, play_sound=False), False)[1])
            return True

        def _load_and_render(self, animate: bool = False, play_sound: bool = False) -> None:
            self._pending_snapshot_reload = False
            if self._sections_scroll is not None:
                try:
                    vadj = self._sections_scroll.get_vadjustment()
                    if vadj is not None:
                        self._saved_scroll_y = float(vadj.get_value())
                except Exception:
                    pass
            snap = read_json_safe(paths.runtime_snapshot_file, {})
            if not snap:
                _spawn_bin('dashboard-update', '--render-only')
                snap = {}
            self._last_epoch = float(snap.get("updated_epoch", 0.0))

            for child in self.content_box.get_children():
                self.content_box.remove(child)
                child.destroy()
            self._section_bodies = {}
            self._section_toggle_btns = {}
            self._section_boxes = {}
            self._section_dividers = {}
            self._section_order = []
            self._drag_section_key = None
            self._drag_section_moved = False

            anchor = str(self.config.get("layout", {}).get("anchor", "top_right"))
            is_left = "left" in anchor

            self.collapse_tab_btn.set_label(">" if is_left else "<")

            enabled = list(self.config.get("enabled_modules", ["weather", "news", "hardware", "agenda"]))
            available_sections = list(enabled)
            if bool(self.config.get("roast_agent", {}).get("enabled", False)) and "roast" not in available_sections:
                if "agenda" in available_sections:
                    available_sections.insert(available_sections.index("agenda") + 1, "roast")
                else:
                    available_sections.append("roast")
            available_sections.append("agent")
            saved_order = [str(s) for s in self.config.get("layout", {}).get("section_order", [])]
            render_order = [s for s in saved_order if s in available_sections] + [
                s for s in available_sections if s not in saved_order
            ]
            self.content_box.pack_start(self._build_update_header_strip(), False, False, 2)

            # Global top chrome bar: VELPANE  ↻  ⚙    [Rank Pill]    >
            collapse_icon = "<" if is_left else ">"
            collapse_btn = Gtk.Button(label=collapse_icon)
            collapse_btn.set_tooltip_text("Collapse widget to desktop edge")
            collapse_btn.get_style_context().add_class("icon-btn")
            collapse_btn.connect("clicked", self._on_toggle_collapse)

            gear_btn = Gtk.Button(label="⚙")
            gear_btn.set_tooltip_text("Velpane Settings")
            gear_btn.get_style_context().add_class("icon-btn")
            gear_btn.connect("clicked", self._on_open_settings)

            refresh_btn = Gtk.Button()
            refresh_btn.set_tooltip_text("Refresh all services now")
            refresh_btn.get_style_context().add_class("icon-btn")
            ref_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
            ref_lbl = Gtk.Label(label="↻")
            ref_lbl.set_no_show_all(True)
            ref_lbl.show()
            ref_spin = Gtk.Spinner()
            ref_spin.set_size_request(12, 12)
            ref_spin.set_no_show_all(True)
            ref_spin.hide()
            ref_box.pack_start(ref_lbl, False, False, 0)
            ref_box.pack_start(ref_spin, False, False, 0)
            refresh_btn.add(ref_box)
            refresh_btn.connect("clicked", self._on_manual_refresh)
            self._refresh_btn = refresh_btn
            self._refresh_lbl = ref_lbl
            self._refresh_spinner = ref_spin
            if self._refresh_busy:
                self._apply_refresh_btn_visual()

            top_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            top_bar.get_style_context().add_class("top-chrome-bar")
            brand_lbl = Gtk.Label(label="VELPANE")
            brand_lbl.set_xalign(0.0)
            brand_lbl.get_style_context().add_class("brand-wordmark")
            top_bar.pack_start(brand_lbl, False, False, 2)
            top_bar.pack_start(refresh_btn, False, False, 0)
            top_bar.pack_start(gear_btn, False, False, 0)

            rank_cfg = self.config.get("rank", {})
            rank_bar = None
            if bool(rank_cfg.get("enabled", False)) and bool(rank_cfg.get("show_corner_badge", True)):
                try:
                    from .rank_badge import create_inline_rank_widget

                    rank_bar = create_inline_rank_widget(paths, self.config)
                except Exception:
                    rank_bar = None
            if rank_bar is not None:
                top_bar.pack_start(rank_bar, True, True, 2)
            else:
                top_spacer = Gtk.Box()
                top_bar.pack_start(top_spacer, True, True, 0)

            top_bar.pack_end(collapse_btn, False, False, 0)
            self.content_box.pack_start(top_bar, False, False, 2)

            self._sections_scroll = Gtk.ScrolledWindow()
            self._sections_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            self._sections_scroll.set_overlay_scrolling(True)
            self._sections_scroll.set_shadow_type(Gtk.ShadowType.NONE)
            self._sections_scroll.set_propagate_natural_height(True)
            self._sections_scroll.set_vexpand(True)
            self._sections_container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            self._sections_container.get_style_context().add_class("sec-scroll-inner")
            self._sections_scroll.add(self._sections_container)
            self.content_box.pack_start(self._sections_scroll, True, True, 0)
            saved_y = self._saved_scroll_y
            if saved_y > 0:
                def _restore_scroll(val: float = saved_y) -> bool:
                    if self._sections_scroll is not None:
                        vadj = self._sections_scroll.get_vadjustment()
                        if vadj is not None:
                            vadj.set_value(min(val, max(0.0, vadj.get_upper() - vadj.get_page_size())))
                    return False
                GLib.idle_add(_restore_scroll)

            def add_section(sec_key: str, hdr_widget: Gtk.Widget, body_widget: Gtk.Widget, body_pad: int = 0) -> None:
                sec_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                sec_box.get_style_context().add_class("section-surface")
                sec_box.get_style_context().add_class(f"sec-card-{sec_key}")
                div = self._make_divider()
                self._set_collapsible_visible(div, False)
                sec_box.pack_start(div, False, False, 0)
                sec_box.pack_start(hdr_widget, False, False, 1)
                sec_box.pack_start(self._wrap_section_body(sec_key, body_widget), False, False, body_pad)
                self._section_order.append(sec_key)
                self._section_boxes[sec_key] = sec_box
                self._section_dividers[sec_key] = div
                assert self._sections_container is not None
                self._sections_container.pack_start(sec_box, False, False, 0)

            known_mods = {"weather", "news", "aa_index", "hardware", "sysmon", "agenda", "roast", "agent"}
            for mod_name in render_order:
                if mod_name not in known_mods and mod_name not in snap.get("plugins", {}):
                    continue
                actions_here = None

                if mod_name == "weather":
                    w = snap.get("weather", {})
                    city = str(w.get("city", "Local"))
                    stale_tag = " · stale" if w.get("stale") else ""
                    w_ref_btn = Gtk.Button(label="↻")
                    w_ref_btn.set_tooltip_text("Refresh weather only")
                    w_ref_btn.get_style_context().add_class("icon-btn")
                    w_ref_btn.connect("clicked", lambda *_: _spawn_bin("dashboard-update", "--weather-only"))
                    w_hdr = self._make_header("WEATHER", f"{city}{stale_tag}", [w_ref_btn], section_key="weather")
                    w_body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
                    temp_val = w.get("temp_c")
                    temp_str = f"{temp_val:.0f}°C" if isinstance(temp_val, (int, float)) else "--°C"
                    w_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
                    t_lbl = Gtk.Label(label=f"{w.get('icon', '☁')} {temp_str}")
                    t_lbl.get_style_context().add_class("weather-temp")
                    w_row.pack_start(t_lbl, False, False, 0)

                    w_details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                    c_lbl = Gtk.Label(label=str(w.get("condition", "Offline")))
                    c_lbl.set_xalign(0.0)
                    c_lbl.get_style_context().add_class("weather-cond")
                    w_details.pack_start(c_lbl, False, False, 0)

                    feels = w.get("feels_like_c")
                    if isinstance(feels, (int, float)):
                        stats = (
                            f"Feels {feels:.0f}° · Hum {w.get('humidity_pct')}% · "
                            f"Rain {w.get('rain_prob_pct')}% · {w.get('wind_kmh', 0):.0f} km/h"
                        )
                    else:
                        stats = "Click ↻ to fetch weather"
                    s_lbl = Gtk.Label(label=stats)
                    s_lbl.set_xalign(0.0)
                    s_lbl.get_style_context().add_class("weather-stats")
                    w_details.pack_start(s_lbl, False, False, 0)
                    w_row.pack_start(w_details, True, True, 0)
                    w_body.pack_start(w_row, False, False, 4)
                    add_section("weather", w_hdr, w_body)

                elif mod_name == "news":
                    news = snap.get("news", {})
                    news_model_info = str(news.get("status", "30m")).strip()
                    news_ref_btn = Gtk.Button(label="↻")
                    news_ref_btn.set_tooltip_text(
                        f"Refresh diverse news now ({news_model_info})" if news_model_info else "Refresh diverse news now"
                    )
                    news_ref_btn.get_style_context().add_class("icon-btn")
                    news_ref_btn.connect("clicked", lambda *_: _spawn_bin("dashboard-news", "--refresh"))

                    news_cfg_btn = Gtk.Button(label="☰")
                    news_cfg_btn.set_tooltip_text("News topics, custom topics & count")
                    news_cfg_btn.get_style_context().add_class("icon-btn")
                    news_cfg_btn.connect("clicked", self._on_open_news_popover)

                    n_actions = [news_ref_btn, news_cfg_btn]
                    n_hdr = self._make_header("NEWS", "", n_actions, section_key="news")
                    n_body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
                    stories = news.get("stories", [])
                    if not stories:
                        empty_n = Gtk.Label(label="Click ↻ to fetch live news")
                        empty_n.set_xalign(0.0)
                        empty_n.get_style_context().add_class("item-muted")
                        n_body.pack_start(empty_n, False, False, 2)
                    else:
                        n_sc, n_box = self._make_scroll_box(max_height=94)
                        for story in stories:
                            s_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                            tag = Gtk.Label(label=str(story.get("tag", "NEWS")))
                            tag.get_style_context().add_class("tag-pill")
                            btn = Gtk.Button()
                            btn.set_relief(Gtk.ReliefStyle.NONE)
                            btn.get_style_context().add_class("icon-btn")
                            hl = Gtk.Label(label=str(story.get("headline", "")))
                            hl.set_xalign(0.0)
                            hl.set_ellipsize(3)
                            hl.get_style_context().add_class("item-text")
                            btn.add(hl)
                            tip_parts = [p for p in (story.get("summary"), story.get("source")) if p]
                            if tip_parts:
                                btn.set_tooltip_text(" — ".join(str(p) for p in tip_parts))
                            url = str(story.get("url", "")).strip()
                            if url.startswith(("http://", "https://")):
                                btn.connect("clicked", self._on_open_url, url)
                            s_row.pack_start(tag, False, False, 0)
                            s_row.pack_start(btn, True, True, 0)
                            age_txt = str(story.get("age", "")).strip()
                            if age_txt:
                                age_lbl = Gtk.Label(label=age_txt)
                                age_lbl.set_xalign(1.0)
                                age_lbl.get_style_context().add_class("section-meta")
                                s_row.pack_end(age_lbl, False, False, 2)
                            n_box.pack_start(s_row, False, False, 1)
                        n_body.pack_start(n_sc, False, False, 1)
                    add_section("news", n_hdr, n_body)

                elif mod_name == "aa_index":
                    aa = snap.get("aa_index", {})
                    aa_models = aa.get("models", [])
                    aa_hdr = self._make_header(
                        "AI INDEX",
                        f"Artificial Analysis · {aa.get('status', '24h')}",
                        actions_here,
                        section_key="aa_index",
                    )
                    aa_body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
                    if not aa_models:
                        empty_aa = Gtk.Label(label="Add Artificial Analysis API key in Settings -> Modular Services")
                        empty_aa.set_xalign(0.0)
                        empty_aa.set_ellipsize(3)
                        empty_aa.get_style_context().add_class("item-muted")
                        aa_body.pack_start(empty_aa, False, False, 3)
                    else:
                        aa_cfg = self.config.get("aa_index", {})
                        chart = _create_aa_chart_widget(
                            aa_models,
                            cyclic_enabled=bool(aa_cfg.get("cyclic_names", True)),
                            cycle_sec=int(aa_cfg.get("cycle_sec", 3)),
                            accent_rgb=self._draw_cache["a1_rgb"],
                            text_rgb=hex_to_rgb(str(self.config.get("theme", {}).get("text_color", "#E2E8F0"))),
                            Gtk=Gtk,
                            Gdk=Gdk,
                            GLib=GLib,
                            cairo=cairo,
                            is_paused_fn=lambda: self._collapsed or self._fullscreen_paused,
                        )
                        aa_body.pack_start(chart, False, False, 2)
                    add_section("aa_index", aa_hdr, aa_body)

                elif mod_name == "hardware":
                    hw = snap.get("hardware", {})
                    hw_enabled = bool(hw.get("tracking_enabled", True))

                    hw_add_btn = Gtk.Button(label="+")
                    hw_add_btn.set_tooltip_text("Track a CPU, GPU, RAM, or SSD")
                    hw_add_btn.get_style_context().add_class("icon-btn")
                    hw_add_btn.connect("clicked", self._on_toggle_hw_entry)

                    hw_pause_btn = Gtk.Button(label="⏸" if hw_enabled else "▶")
                    hw_pause_btn.set_tooltip_text("Pause hardware tracking" if hw_enabled else "Resume hardware tracking")
                    hw_pause_btn.get_style_context().add_class("icon-btn")
                    hw_pause_btn.connect("clicked", self._on_toggle_hw_global, not hw_enabled)

                    hw_clear_btn = Gtk.Button(label="⌫")
                    hw_clear_btn.set_tooltip_text("Clear all tracked parts")
                    hw_clear_btn.get_style_context().add_class("icon-btn")
                    hw_clear_btn.connect("clicked", self._on_clear_hw)

                    hw_actions = [hw_add_btn, hw_pause_btn, hw_clear_btn] + (actions_here or [])
                    raw_hw_status = str(hw.get("status", "6h"))
                    hw_status_short = raw_hw_status.split(" · ", 1)[-1] if " · " in raw_hw_status else raw_hw_status
                    hw_hdr = self._make_header("HARDWARE", hw_status_short, hw_actions, section_key="hardware")
                    hw_body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)

                    if self._show_hw_entry:
                        picker_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
                        cat_combo = Gtk.ComboBoxText()
                        for c in CATEGORIES:
                            cat_combo.append_text(c)
                        cat_combo.set_active(0)
                        hw_entry = Gtk.Entry()
                        hw_entry.set_placeholder_text(
                            "Overwrite part name… Enter" if self._hw_replace_id else "e.g. Ryzen 5 5600 / RTX 4060"
                        )
                        hw_entry.get_style_context().add_class("inline-entry")
                        hw_entry.connect("activate", self._on_submit_hw_part, cat_combo)
                        cancel_hw_btn = Gtk.Button(label="×")
                        cancel_hw_btn.set_tooltip_text("Cancel")
                        cancel_hw_btn.get_style_context().add_class("icon-btn")
                        cancel_hw_btn.connect("clicked", self._on_cancel_inline_inputs)
                        picker_row.pack_start(cat_combo, False, False, 0)
                        picker_row.pack_start(hw_entry, True, True, 0)
                        picker_row.pack_end(cancel_hw_btn, False, False, 0)
                        self._wire_inline_cancel(hw_entry, [picker_row, cat_combo, hw_entry, cancel_hw_btn])
                        hw_body.pack_start(picker_row, False, False, 4)

                    hw_items = hw.get("items", [])
                    if not hw_enabled:
                        p_lbl = Gtk.Label(label="Tracking paused — click ▶ to resume")
                        p_lbl.set_xalign(0.0)
                        p_lbl.get_style_context().add_class("item-muted")
                        hw_body.pack_start(p_lbl, False, False, 3)
                    elif not hw_items:
                        e_lbl = Gtk.Label(label="No parts tracked — click + to add CPU, GPU, RAM, SSD")
                        e_lbl.set_xalign(0.0)
                        e_lbl.get_style_context().add_class("item-muted")
                        hw_body.pack_start(e_lbl, False, False, 3)
                    else:
                        hw_sc, hw_box = self._make_scroll_box(max_height=94)
                        for item in hw_items:
                            pid = int(item.get("id", 0))
                            is_on = bool(item.get("enabled", True))
                            h_ev = Gtk.EventBox()
                            h_ev.set_visible_window(False)
                            h_ev.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
                            h_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
                            if not is_on:
                                h_row.get_style_context().add_class("hw-paused")

                            cat_lbl = Gtk.Label(label=str(item.get("category", "PART")))
                            cat_lbl.get_style_context().add_class("hw-cat-pill")
                            h_row.pack_start(cat_lbl, False, False, 0)

                            name_btn = Gtk.Button()
                            name_btn.set_relief(Gtk.ReliefStyle.NONE)
                            name_btn.get_style_context().add_class("icon-btn")
                            nl = Gtk.Label(label=str(item.get("query", "")))
                            nl.set_xalign(0.0)
                            nl.set_ellipsize(3)
                            nl.get_style_context().add_class("item-text")
                            name_btn.add(nl)

                            store_name = str(item.get("store") or item.get("status", ""))
                            variant_note = str(item.get("variant_note") or item.get("query", ""))
                            stock_str = "In Stock" if item.get("in_stock", True) else "Out of Stock"
                            tip = f"{variant_note}\nStore: {store_name} · {stock_str} · Checked {item.get('last_checked', '--')}"
                            name_btn.set_tooltip_text(tip)
                            url = str(item.get("url", "")).strip()
                            if url.startswith(("http://", "https://")):
                                name_btn.connect("clicked", self._on_open_url, url)
                            h_row.pack_start(name_btn, True, True, 0)

                            status = str(item.get("status", "ok"))
                            if status == "searching":
                                price_txt = "Hunting…"
                            elif status == "no_key":
                                price_txt = "Set API key"
                            elif status == "paused":
                                price_txt = "Paused"
                            else:
                                price_txt = str(item.get("price_formatted", "—"))

                            pl = Gtk.Label(label=price_txt)
                            pl.set_xalign(1.0)
                            pl.get_style_context().add_class("hw-price" if status == "ok" else "item-muted")
                            h_row.pack_start(pl, False, False, 2)

                            d_txt = str(item.get("delta_text", ""))
                            if d_txt:
                                dl = Gtk.Label(label=d_txt)
                                dl.get_style_context().add_class(
                                    "hw-delta-down" if item.get("delta_dir") == "down" else "hw-delta-up"
                                )
                                h_row.pack_start(dl, False, False, 0)

                            hw_row_acts = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
                            hw_row_acts.set_no_show_all(True)

                            row_edit = Gtk.Button(label="✎")
                            row_edit.set_tooltip_text("Overwrite this part")
                            row_edit.get_style_context().add_class("icon-btn")
                            row_edit.connect("clicked", self._on_edit_hw_part, pid)
                            row_edit.show()

                            row_tog = Gtk.Button(label="⏸" if is_on else "▶")
                            row_tog.set_tooltip_text("Pause/resume this part")
                            row_tog.get_style_context().add_class("icon-btn")
                            row_tog.connect("clicked", self._on_toggle_hw_part, pid)
                            row_tog.show()

                            row_del = Gtk.Button(label="×")
                            row_del.set_tooltip_text("Remove this part")
                            row_del.get_style_context().add_class("icon-btn")
                            row_del.connect("clicked", self._on_remove_hw_part, pid)
                            row_del.show()

                            hw_row_acts.pack_start(row_edit, False, False, 0)
                            hw_row_acts.pack_start(row_tog, False, False, 0)
                            hw_row_acts.pack_start(row_del, False, False, 0)
                            hw_row_acts.hide()

                            def _hw_enter(_w: Gtk.Widget, _ev: Any, box_ref: Gtk.Box = hw_row_acts) -> bool:
                                box_ref.show()
                                return False

                            def _hw_leave(_w: Gtk.Widget, ev: Any, box_ref: Gtk.Box = hw_row_acts) -> bool:
                                if ev.detail != Gdk.NotifyType.INFERIOR:
                                    box_ref.hide()
                                return False

                            h_ev.connect("enter-notify-event", _hw_enter)
                            h_ev.connect("leave-notify-event", _hw_leave)
                            h_row.pack_end(hw_row_acts, False, False, 0)
                            h_ev.add(h_row)
                            hw_box.pack_start(h_ev, False, False, 1)
                        hw_body.pack_start(hw_sc, False, False, 1)
                    add_section("hardware", hw_hdr, hw_body)

                elif mod_name == "sysmon":
                    sm = self._sysmon_sampler.sample()
                    hdr_row = self._make_header("SYSTEM", str(sm.get("status", "")), actions_here, section_key="sysmon")
                    # Store direct reference to header meta label & value labels for O(1) 2-sec in-place updates
                    self._sysmon_meta_lbl = None
                    for ch in hdr_row.get_children():
                        if isinstance(ch, Gtk.Label) and ch.get_style_context().has_class("section-meta"):
                            self._sysmon_meta_lbl = ch
                            # Show inline CPU/GPU/RAM summary only when SYSTEM is collapsed
                            self._set_collapsible_visible(ch, "sysmon" in self._collapsed_sections)
                            break
                    sm_body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
                    self._sysmon_val_labels = {}
                    self._sysmon_bars = {}
                    for item in sm.get("items", []):
                        lbl_key = str(item.get("label", ""))
                        val_str = str(item.get("value", ""))
                        r = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                        l1 = Gtk.Label(label=lbl_key)
                        l1.set_xalign(0.0)
                        l1.set_size_request(64, -1)
                        l1.get_style_context().add_class("item-text")
                        l2 = Gtk.Label(label=val_str)
                        l2.set_xalign(1.0)
                        l2.get_style_context().add_class("sysmon-val")
                        self._sysmon_val_labels[lbl_key] = l2
                        r.pack_start(l1, False, False, 0)
                        pct = _parse_sysmon_pct(val_str)
                        if pct is not None:
                            pb = Gtk.ProgressBar()
                            pb.set_fraction(pct)
                            pb.set_size_request(24, -1)
                            pb.set_valign(Gtk.Align.CENTER)
                            pb.get_style_context().add_class("sysmon-bar")
                            pb.get_style_context().add_class(
                                "sysmon-hot" if pct >= 0.85 else ("sysmon-warn" if pct >= 0.60 else "sysmon-ok")
                            )
                            self._sysmon_bars[lbl_key] = pb
                            r.pack_start(pb, True, True, 0)
                        else:
                            r.pack_start(Gtk.Box(), True, True, 0)
                        r.pack_end(l2, False, False, 0)
                        sm_body.pack_start(r, False, False, 0)
                    add_section("sysmon", hdr_row, sm_body)

                elif mod_name == "agenda":
                    ag = snap.get("agenda", {})
                    add_btn = Gtk.Button(label="+")
                    add_btn.set_tooltip_text("Add task")
                    add_btn.get_style_context().add_class("icon-btn")
                    add_btn.connect("clicked", self._on_toggle_add_entry)
                    hdr_actions = [add_btn]
                    if bool(self.config.get("roast_agent", {}).get("enabled", False)):
                        roast_btn = Gtk.Button()
                        roast_btn.set_tooltip_text("Open AI Roast & 1-Day Challenge Agent")
                        roast_btn.get_style_context().add_class("icon-btn")
                        flame_da = Gtk.DrawingArea()
                        flame_da.set_size_request(13, 13)

                        def _draw_mono_flame(_w: Gtk.DrawingArea, cr: cairo.Context) -> bool:
                            cr.set_line_width(1.25)
                            cr.set_source_rgba(0.75, 0.82, 0.90, 0.88)
                            cr.move_to(6.5, 1.4)
                            cr.curve_to(11.0, 4.8, 11.2, 9.8, 6.5, 11.6)
                            cr.curve_to(1.8, 9.8, 2.0, 4.8, 6.5, 1.4)
                            cr.close_path()
                            cr.stroke()
                            cr.move_to(6.5, 5.6)
                            cr.curve_to(8.4, 7.6, 8.2, 10.0, 6.5, 10.8)
                            cr.curve_to(4.8, 10.0, 4.6, 7.6, 6.5, 5.6)
                            cr.close_path()
                            cr.stroke()
                            return False

                        flame_da.connect("draw", _draw_mono_flame)
                        roast_btn.add(flame_da)
                        roast_btn.connect("clicked", lambda *_: _spawn_bin("dashboard-roast"))
                        hdr_actions.append(roast_btn)
                    hdr_actions = hdr_actions + (actions_here or [])
                    bp_count = int(ag.get("backlog_pending_count", 0))
                    ag_meta = f"{ag.get('done_count', 0)}/{ag.get('total_count', 0)}"
                    if bp_count > 0:
                        ag_meta = f"{ag_meta} · {bp_count} backlog"
                    ag_hdr = self._make_header(
                        "TASKS",
                        ag_meta,
                        hdr_actions,
                        section_key="agenda",
                    )
                    ag_body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
                    if self._show_add_entry:
                        add_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
                        bucket_labels = {
                            "today": "Today",
                            "tomorrow": "Tomorrow",
                            "backlog": "Backlog",
                            "projects": "Projects",
                        }
                        bucket_btn = Gtk.Button(label=bucket_labels.get(self._add_task_bucket, "Today"))
                        bucket_btn.set_tooltip_text("Switch target list")
                        bucket_btn.get_style_context().add_class("agenda-bucket-pill")
                        entry = Gtk.Entry()
                        entry.set_placeholder_text(f"Add to {bucket_labels.get(self._add_task_bucket, 'Today')}… Enter")
                        entry.get_style_context().add_class("inline-entry")
                        bucket_btn.connect("clicked", self._on_cycle_add_bucket, entry)
                        entry.connect("activate", self._on_inline_add)
                        cancel_add_btn = Gtk.Button(label="×")
                        cancel_add_btn.set_tooltip_text("Cancel")
                        cancel_add_btn.get_style_context().add_class("icon-btn")
                        cancel_add_btn.connect("clicked", self._on_cancel_inline_inputs)
                        add_row.pack_start(bucket_btn, False, False, 0)
                        add_row.pack_start(entry, True, True, 0)
                        add_row.pack_end(cancel_add_btn, False, False, 0)
                        self._wire_inline_cancel(entry, [add_row, bucket_btn, entry, cancel_add_btn])
                        ag_body.pack_start(add_row, False, False, 4)

                    today_tasks = ag.get("today_tasks")
                    tomorrow_tasks = ag.get("tomorrow_tasks")
                    backlog_tasks = ag.get("backlog_tasks")
                    projects_tasks = ag.get("projects_tasks")
                    if today_tasks is None or tomorrow_tasks is None or backlog_tasks is None or projects_tasks is None:
                        all_t = ag.get("tasks", [])
                        today_tasks = [t for t in all_t if t.get("bucket", "backlog" if t.get("is_backlog") else "today") == "today"]
                        tomorrow_tasks = [t for t in all_t if t.get("bucket") == "tomorrow"]
                        backlog_tasks = [t for t in all_t if t.get("bucket", "backlog" if t.get("is_backlog") else "today") == "backlog"]
                        projects_tasks = [t for t in all_t if t.get("bucket") == "projects"]

                    def _render_task_row(task: dict[str, Any], show_age: bool = False) -> Gtk.Box:
                        tid = int(task.get("id", 0))
                        t_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
                        if self._editing_task_id == tid:
                            ed_entry = Gtk.Entry()
                            ed_entry.set_text(str(task.get("title", "")))
                            ed_entry.set_placeholder_text("Edit task… press Enter")
                            ed_entry.get_style_context().add_class("inline-entry")
                            ed_entry.connect("activate", self._on_submit_edit_task, tid)
                            cancel_ed_btn = Gtk.Button(label="×")
                            cancel_ed_btn.set_tooltip_text("Cancel edit (Esc)")
                            cancel_ed_btn.get_style_context().add_class("icon-btn")
                            cancel_ed_btn.connect("clicked", self._on_cancel_inline_inputs)
                            t_row.pack_start(ed_entry, True, True, 0)
                            t_row.pack_end(cancel_ed_btn, False, False, 0)
                            self._wire_inline_cancel(ed_entry, [t_row, ed_entry, cancel_ed_btn])
                            return t_row

                        chk = Gtk.CheckButton(label=str(task.get("title", "")))
                        is_done = bool(task.get("completed", False))
                        chk.set_active(is_done)
                        chk.set_valign(Gtk.Align.START)
                        chk.get_style_context().add_class("task-done" if is_done else "task-check")
                        self._configure_wrap_check(chk)
                        chk.connect("toggled", self._on_task_toggled, tid)
                        t_row.pack_start(chk, True, True, 0)

                        if show_age:
                            age_txt = str(task.get("age_label", "")).strip()
                            if age_txt:
                                age_lbl = Gtk.Label(label=age_txt)
                                age_lbl.set_valign(Gtk.Align.START)
                                age_lbl.get_style_context().add_class("backlog-age")
                                c_date = str(task.get("created_date", "")).strip()
                                if c_date:
                                    age_lbl.set_tooltip_text(f"From {c_date}")
                                t_row.pack_start(age_lbl, False, False, 2)

                        if bool(self.config.get("rank", {}).get("enabled", False)):
                            raw_rp = task.get("rp")
                            if isinstance(raw_rp, int) and raw_rp > 0:
                                rp_lbl = Gtk.Label(label=f"+{raw_rp}")
                                rp_lbl.set_valign(Gtk.Align.START)
                                rp_lbl.get_style_context().add_class("backlog-age")
                                diff_txt = str(task.get("difficulty", "") or "").strip()
                                rp_lbl.set_tooltip_text(
                                    f"{diff_txt} (+{raw_rp} base RP)" if diff_txt else f"+{raw_rp} base RP"
                                )
                                t_row.pack_start(rp_lbl, False, False, 2)
                            elif not is_done and not bool(task.get("rp_audited", False)):
                                self._schedule_rp_audit()

                        edit_btn = Gtk.Button(label="✎")
                        edit_btn.set_tooltip_text("Edit task")
                        edit_btn.set_valign(Gtk.Align.START)
                        edit_btn.get_style_context().add_class("icon-btn")
                        edit_btn.connect("clicked", self._on_start_edit_task, tid)

                        del_btn = Gtk.Button(label="×")
                        del_btn.set_tooltip_text("Delete task")
                        del_btn.set_valign(Gtk.Align.START)
                        del_btn.get_style_context().add_class("icon-btn")
                        del_btn.connect("clicked", self._on_task_deleted, tid)

                        t_row.pack_end(del_btn, False, False, 0)
                        t_row.pack_end(edit_btn, False, False, 0)
                        return t_row

                    if hasattr(self, "_make_scroll_box"):
                        ag_sc, ag_box = self._make_scroll_box(max_height=210)
                    else:
                        ag_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
                        ag_sc = ag_box

                    def _add_agenda_sub(
                        sub_key: str,
                        label_prefix: str,
                        tasks_list: list[dict[str, Any]],
                        expanded: bool,
                        empty_msg: str,
                        tooltip: str,
                        extra_cls: str | None = None,
                        show_age: bool = False,
                        _ag_box: Any = ag_box,
                    ) -> None:
                        sub_hdr_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
                        arrow = "▾" if expanded else "▸"
                        s_hdr = Gtk.Button(label=f"{arrow} {label_prefix} ({len(tasks_list)})")
                        s_hdr.set_relief(Gtk.ReliefStyle.NONE)
                        s_hdr.set_halign(Gtk.Align.START)
                        s_hdr.get_style_context().add_class("backlog-hdr")
                        if extra_cls:
                            s_hdr.get_style_context().add_class(extra_cls)
                        s_hdr.set_tooltip_text(tooltip)

                        sub_add = Gtk.Button(label="+")
                        sub_add.set_relief(Gtk.ReliefStyle.NONE)
                        sub_add.set_tooltip_text(f"Add task to {label_prefix.title()}")
                        sub_add.get_style_context().add_class("icon-btn")
                        sub_add.connect("clicked", self._on_open_add_for_bucket, sub_key)

                        sub_hdr_row.pack_start(s_hdr, True, True, 0)
                        sub_hdr_row.pack_end(sub_add, False, False, 0)
                        _ag_box.pack_start(sub_hdr_row, False, False, 1)

                        sub_body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
                        if not tasks_list:
                            em = Gtk.Label(label=empty_msg)
                            em.set_xalign(0.0)
                            em.get_style_context().add_class("item-muted")
                            sub_body.pack_start(em, False, False, 1)
                        else:
                            for task in tasks_list:
                                sub_body.pack_start(_render_task_row(task, show_age=show_age), False, False, 1)
                        self._set_collapsible_visible(sub_body, expanded)
                        s_hdr.connect("clicked", self._on_toggle_agenda_sub, sub_key, label_prefix, sub_body, len(tasks_list))
                        _ag_box.pack_start(sub_body, False, False, 0)

                    _add_agenda_sub(
                        "today",
                        "TODAY'S TO-DO",
                        today_tasks,
                        self._today_expanded,
                        "Today is clear — click + to add",
                        "Tasks for today (unfinished move to Backlog at 12:00 AM)",
                        extra_cls="agenda-sub-today",
                        show_age=False,
                    )
                    _add_agenda_sub(
                        "tomorrow",
                        "TOMORROW'S TO-DO",
                        tomorrow_tasks,
                        self._tomorrow_expanded,
                        "Nothing queued for tomorrow — click + to plan ahead",
                        "Flushes into Today's To-Do automatically at 12:00 AM",
                        extra_cls="agenda-sub-tomorrow",
                        show_age=False,
                    )
                    _add_agenda_sub(
                        "backlog",
                        "BACKLOG",
                        backlog_tasks,
                        self._backlog_expanded,
                        "No backlog tasks — click + to add",
                        "Backlog tasks (unfinished tasks from previous days or added manually)",
                        extra_cls=None,
                        show_age=True,
                    )
                    _add_agenda_sub(
                        "projects",
                        "LONG-TERM PROJECTS",
                        projects_tasks,
                        self._projects_expanded,
                        "No long-term projects — click + to add",
                        "Long-term projects & multi-week goals (never roll over into Backlog)",
                        extra_cls="agenda-sub-tomorrow",
                        show_age=False,
                    )

                    ag_body.pack_start(ag_sc, False, False, 1)
                    add_section("agenda", ag_hdr, ag_body)

                elif mod_name == "roast":
                    from .modules.roast_agent import evaluate_active_challenge, format_time_remaining

                    rst = evaluate_active_challenge(paths, self.config, use_ai_on_fail=False)
                    r_status = str(rst.get("status", "idle"))
                    if self._roast_busy:
                        r_meta = "Cooking roast…"
                    elif r_status == "active":
                        r_meta = format_time_remaining(float(rst.get("deadline_epoch", 0.0)))
                    elif r_status == "won":
                        r_meta = f"CLEARED ✓ · W:{rst.get('wins', 0)}"
                    elif r_status == "failed":
                        r_meta = f"FAILED · L:{rst.get('losses', 0)}"
                    else:
                        r_meta = str(self.config.get("roast_agent", {}).get("intensity", "savage")).title()

                    roast_go_btn = Gtk.Button(label="🔥")
                    roast_go_btn.set_tooltip_text("Generate AI Roast & 1-Day Challenge")
                    roast_go_btn.set_sensitive(not self._roast_busy)
                    roast_go_btn.get_style_context().add_class("icon-btn")
                    roast_go_btn.connect("clicked", self._on_inline_roast_generate)

                    roast_chk_btn = Gtk.Button(label="✓")
                    roast_chk_btn.set_tooltip_text("Verify 1-Day Challenge Progress")
                    roast_chk_btn.set_sensitive(not self._roast_busy)
                    roast_chk_btn.get_style_context().add_class("icon-btn")
                    roast_chk_btn.connect("clicked", self._on_inline_roast_verify)

                    r_actions = [roast_go_btn, roast_chk_btn] + (actions_here or [])
                    r_hdr = self._make_header("AI ROAST", r_meta, r_actions, section_key="roast")

                    r_body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
                    msg_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
                    msg_box.get_style_context().add_class("news-card")

                    if self._roast_busy:
                        roast_text = "Analyzing your Backlog, Today & Tomorrow tasks… cooking your roast."
                        taunt_text = ""
                    elif r_status == "failed":
                        roast_text = str(rst.get("failure_roast") or rst.get("roast") or "You failed the 1-day challenge.")
                        taunt_text = "FAILED (-40 RP) — Hit 🔥 to start your Redemption Challenge."
                    elif r_status == "won":
                        roast_text = "Respect. You cleared every challenged task before the 24h buzzer."
                        taunt_text = f"CHALLENGE WON (+50 RP) · Streak: {rst.get('challenge_streak', 1)}"
                    elif r_status == "active":
                        roast_text = str(rst.get("roast") or "")
                        taunt_text = str(rst.get("taunt") or "")
                    else:
                        roast_text = str(rst.get("roast") or "Ready to inspect your Backlog, Today & Tomorrow tasks.")
                        taunt_text = "Click 🔥 Roast Me below to get roasted and lock in a 24h challenge."

                    r_lbl = Gtk.Label(label=roast_text)
                    r_lbl.set_line_wrap(True)
                    r_lbl.set_xalign(0.0)
                    r_lbl.get_style_context().add_class("item-text")
                    msg_box.pack_start(r_lbl, False, False, 0)

                    if taunt_text:
                        t_lbl = Gtk.Label(label=taunt_text)
                        t_lbl.set_line_wrap(True)
                        t_lbl.set_xalign(0.0)
                        t_lbl.get_style_context().add_class("item-muted")
                        msg_box.pack_start(t_lbl, False, False, 0)

                    targets = rst.get("target_tasks", [])
                    if targets:
                        done_n = sum(1 for item in targets if bool(item.get("completed", False)))
                        names = ", ".join(f"'{item.get('title', '')}'" for item in targets)
                        chal_lbl = Gtk.Label(
                            label=f"Challenge ({done_n}/{len(targets)} done): {names}"
                        )
                        chal_lbl.set_line_wrap(True)
                        chal_lbl.set_xalign(0.0)
                        chal_lbl.get_style_context().add_class("backlog-hdr")
                        msg_box.pack_start(chal_lbl, False, False, 2)

                    r_body.pack_start(msg_box, False, False, 2)

                    cta_lbl = (
                        "Cooking roast…"
                        if self._roast_busy
                        else ("🔥 Redemption Challenge" if r_status == "failed" else "🔥 Roast Me & Challenge")
                    )
                    cta_btn = Gtk.Button(label=cta_lbl)
                    cta_btn.set_sensitive(not self._roast_busy)
                    cta_btn.get_style_context().add_class("agenda-bucket-pill")
                    cta_btn.connect("clicked", self._on_inline_roast_generate)
                    r_body.pack_start(cta_btn, False, False, 2)

                    add_section("roast", r_hdr, r_body)

                elif mod_name in snap.get("plugins", {}):
                    p_card = snap["plugins"][mod_name]
                    p_hdr = self._make_header(
                        str(p_card.get("title", mod_name.upper())),
                        str(p_card.get("status", "")),
                        actions_here,
                        section_key=mod_name,
                    )
                    p_body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
                    for item in p_card.get("items", []):
                        r = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                        l1 = Gtk.Label(label=str(item.get("label", "")))
                        l1.set_xalign(0.0)
                        l1.get_style_context().add_class("item-text")
                        l2 = Gtk.Label(label=str(item.get("value", "")))
                        l2.set_xalign(1.0)
                        l2.get_style_context().add_class("item-muted")
                        r.pack_start(l1, True, True, 0)
                        r.pack_end(l2, False, False, 0)
                        p_body.pack_start(r, False, False, 2)
                    add_section(mod_name, p_hdr, p_body)

                elif mod_name == "agent":
                    # On-Demand Multi-CLI Agent Launcher (NEVER auto-launches CLIs or OmniRoute!)
                    stop_btn = Gtk.Button(label="⏻ OFF")
                    stop_btn.set_tooltip_text("Stop active agents")
                    stop_btn.get_style_context().add_class("icon-btn")
                    stop_btn.get_style_context().add_class("agent-pwr-off")
                    stop_btn.connect("clicked", lambda *_: _spawn_bin("dashboard-agent-stop"))
                    self._agent_pwr_btn = stop_btn
                    self._agent_pwr_last_on = None

                    ag_ctrl_hdr = self._make_header(
                        "AGENT", "", [stop_btn] + (actions_here or []), section_key="agent"
                    )

                    ag_wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
                    clis = get_configured_clis(self.config, only_enabled=True)
                    row_box: Gtk.Box | None = None
                    for idx, cli in enumerate(clis):
                        if idx % 4 == 0:
                            row_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                            ag_wrap.pack_start(row_box, False, False, 0)
                        cid = cli["id"]
                        btn = Gtk.Button(label=cli["name"])
                        mode = "+ OmniRoute" if cli.get("needs_omniroute") else "Direct"
                        btn.set_tooltip_text(f"Launch `{cli['command']}` ({mode})")
                        btn.get_style_context().add_class("icon-btn")
                        btn.connect("clicked", lambda _b, c=cid: _spawn_bin("dashboard-agent", "--cli", c))
                        if row_box is not None:
                            row_box.pack_start(btn, False, False, 0)
                    add_section("agent", ag_ctrl_hdr, ag_wrap, body_pad=2)

            # Audio-Reactive Visualizer (selectable: Prism Perimeter Aura / Bottom Strip / Off)
            vis_style = self._get_vis_style()
            if vis_style == "bottom_strip" and self._audio_vis_engine.available:
                self._stop_perimeter_timer()
                self._audio_vis_engine.start()
                vis_w = _create_audio_vis_widget(
                    self._audio_vis_engine,
                    is_paused_fn=lambda: self._collapsed or self._fullscreen_paused,
                    Gtk=Gtk,
                    GLib=GLib,
                    cairo=cairo,
                )
                self.content_box.pack_start(vis_w, False, False, 2)
            elif vis_style == "prism_perimeter" and self._audio_vis_engine.available:
                self._audio_vis_engine.start()
                self._schedule_perimeter_timer(fast=False)
            else:
                self._stop_perimeter_timer()
                self._audio_vis_engine.set_paused(True)

            # Footer
            f_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            f_row.set_margin_top(6)
            f_row.get_style_context().add_class("footer-row")
            drag_hint = "Unlocked · Drag/Resize" if self.config.get("layout", {}).get("unlocked_drag") else "Open-Meteo (CC BY 4.0)"
            attr = Gtk.Label(label=drag_hint)
            attr.set_xalign(0.0)
            attr.get_style_context().add_class("footer-text")
            upd = Gtk.Label(label=f"Updated {snap.get('updated_at', '--:--')}")
            upd.set_xalign(1.0)
            upd.get_style_context().add_class("footer-text")
            f_row.pack_start(attr, True, True, 0)
            f_row.pack_end(upd, False, False, 0)
            self.content_box.pack_start(f_row, False, False, 0)

            if self._collapsed:
                self.content_box.hide()
                self.collapsed_box.show_all()
            else:
                self.collapsed_box.hide()
                self.content_box.show_all()
            GLib.idle_add(self._fit_window_size)
            if animate:
                self._start_animation()
            if play_sound:
                play_event_sound(paths, self.config, "refresh")
            GLib.idle_add(lambda: (_trim_memory(), False)[1])


        def _sync_collapsed_visibility(self, *, animate: bool) -> None:
            if self._collapsed:
                self._sysmon_sampler.set_active(False)
                self._audio_vis_engine.set_paused(True)
                self._sync_aura_window()
                self.content_box.hide()
                self.collapsed_box.show_all()
                self.set_size_request(36, -1)
            else:
                self._sysmon_sampler.set_active(
                    "sysmon" in self.config.get("enabled_modules", [])
                    and "sysmon" not in self._collapsed_sections
                )
                self.collapsed_box.hide()
                self.content_box.show_all()
                w = int(self.config.get("layout", {}).get("width", 340)) + 2 * self._bloom_margin
                self.set_size_request(w, -1)
            GLib.idle_add(self._fit_window_size)
            if animate:
                self._start_animation()


        def _is_fullscreen_active(self) -> bool:
            try:
                screen = Gdk.Screen.get_default()
                if screen is None:
                    return False
                active = screen.get_active_window()
                if active is None or active == self.get_window():
                    return False
                hint = active.get_type_hint()
                if hint in (Gdk.WindowTypeHint.DESKTOP, Gdk.WindowTypeHint.DOCK):
                    return False
                st = active.get_state()
                return bool(st & (Gdk.WindowState.FULLSCREEN | Gdk.WindowState.MAXIMIZED))
            except Exception:  # noqa: BLE001
                return False

        def _tick_live_sysmon(self) -> bool:
            if self._collapsed:
                self._sysmon_sampler.set_active(False)
                return True
            fs_now = self._is_fullscreen_active()
            if fs_now != self._fullscreen_paused:
                self._fullscreen_paused = fs_now
                if fs_now:
                    self._sysmon_sampler.set_active(False)
                    self._audio_vis_engine.set_paused(True)
            if self._fullscreen_paused:
                return True
            self._live_tick_count += 1

            sysmon_enabled = "sysmon" in self.config.get("enabled_modules", [])
            if sysmon_enabled and self._sysmon_val_labels:
                sysmon_expanded = "sysmon" not in self._collapsed_sections
                sm = self._sysmon_sampler.sample(include_details=sysmon_expanded)
                if self._sysmon_meta_lbl is not None:
                    new_status = str(sm.get("status", ""))
                    if self._sysmon_meta_lbl.get_text() != new_status:
                        self._sysmon_meta_lbl.set_text(new_status)
                if sysmon_expanded:
                    for item in sm.get("items", []):
                        key = str(item.get("label", ""))
                        lbl = self._sysmon_val_labels.get(key)
                        if lbl is not None:
                            new_val = str(item.get("value", ""))
                            if lbl.get_text() != new_val:
                                lbl.set_text(new_val)
                                pb = self._sysmon_bars.get(key)
                                if pb is not None:
                                    pct = _parse_sysmon_pct(new_val)
                                    if pct is not None:
                                        pb.set_fraction(pct)
                                        pctx = pb.get_style_context()
                                        for c in ("sysmon-ok", "sysmon-warn", "sysmon-hot"):
                                            pctx.remove_class(c)
                                        pctx.add_class(
                                            "sysmon-hot" if pct >= 0.85 else ("sysmon-warn" if pct >= 0.60 else "sysmon-ok")
                                        )
            else:
                self._sysmon_sampler.set_active(False)

            # Check OmniRoute port every 6s (or on first tick) and only touch GTK CSS when state flips
            if self._agent_pwr_btn is not None and (
                self._agent_pwr_last_on is None or (self._live_tick_count % 3) == 1
            ):
                is_on = False
                try:
                    with socket.create_connection(('127.0.0.1', 20128), timeout=0.03):
                        is_on = True
                except OSError:
                    pass
                if not is_on:
                    lock_p = paths.runtime_dir / "agent_widget.lock"
                    if lock_p.exists():
                        try:
                            with open(lock_p, "r+") as _lf:
                                try:
                                    fcntl.flock(_lf.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                                    fcntl.flock(_lf.fileno(), fcntl.LOCK_UN)
                                except BlockingIOError:
                                    is_on = True
                        except OSError:
                            pass
                if is_on != self._agent_pwr_last_on:
                    self._agent_pwr_last_on = is_on
                    ctx = self._agent_pwr_btn.get_style_context()
                    if is_on:
                        self._agent_pwr_btn.set_label('⏻ ON')
                        ctx.remove_class('agent-pwr-off')
                        ctx.add_class('agent-pwr-on')
                    else:
                        self._agent_pwr_btn.set_label('⏻ OFF')
                        ctx.remove_class('agent-pwr-on')
                        ctx.add_class('agent-pwr-off')
            return True

        def _on_widget_destroy(self, *_args: Any) -> None:
            if getattr(self, "_fx_timer_id", None) is not None:
                GLib.source_remove(self._fx_timer_id)
                self._fx_timer_id = None
            if getattr(self, "_fx_media", None) is not None:
                self._fx_media.stop()
            self._sysmon_sampler.set_active(False)
            self._audio_vis_engine.stop()
            if getattr(self, "_aura_win", None) is not None:
                try:
                    self._aura_win.destroy()
                except Exception:  # noqa: BLE001
                    pass
                self._aura_win = None
            for attr in (
                "_sysmon_timer_id",
                "_anim_timer_id",
                "_cfg_reload_timer_id",
                "_upd_no_update_timer_id",
                "_upd_success_timer_id",
                "_upd_check_fallback_timer_id",
                "_refresh_fallback_timer_id",
                "_perim_timer_id",
                "_section_anim_timer_id",
            ):
                tid = getattr(self, attr, None)
                if tid is not None:
                    GLib.source_remove(tid)
                    setattr(self, attr, None)
            Gtk.main_quit()

        def _on_update_state_changed(self, _m: Any, f: Any, other: Any, ev: Any) -> None:
            target = paths.update_state_file.name
            fn = f.get_basename() if f is not None else ""
            on = other.get_basename() if other is not None else ""
            if fn == target or on == target:
                if ev in (
                    Gio.FileMonitorEvent.CHANGED,
                    Gio.FileMonitorEvent.CREATED,
                    Gio.FileMonitorEvent.CHANGES_DONE_HINT,
                    Gio.FileMonitorEvent.MOVED_IN,
                    Gio.FileMonitorEvent.RENAMED,
                ):
                    GLib.idle_add(self._refresh_update_buttons)

        def _build_update_header_strip(self) -> Gtk.Box:
            strip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            strip.set_halign(Gtk.Align.END)
            strip.set_no_show_all(True)
            self._upd_strip = strip

            upd_btn = Gtk.Button()
            upd_btn.set_relief(Gtk.ReliefStyle.NONE)
            upd_btn.get_style_context().add_class("upd-pill")
            upd_inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            upd_spin = Gtk.Spinner()
            upd_spin.set_size_request(11, 11)
            upd_spin.set_no_show_all(True)
            upd_spin.hide()
            upd_lbl = Gtk.Label(label="Check for Updates")
            upd_inner.pack_start(upd_spin, False, False, 0)
            upd_inner.pack_start(upd_lbl, False, False, 0)
            upd_btn.add(upd_inner)
            upd_btn.connect("clicked", self._on_update_btn_clicked)
            self._upd_btn = upd_btn
            self._upd_btn_lbl = upd_lbl
            self._upd_spinner = upd_spin

            rb_btn = Gtk.Button(label="No Previous Version")
            rb_btn.set_relief(Gtk.ReliefStyle.NONE)
            rb_btn.get_style_context().add_class("upd-pill")
            rb_btn.connect("clicked", self._on_rollback_btn_clicked)
            self._rollback_btn = rb_btn

            strip.pack_end(rb_btn, False, False, 0)
            strip.pack_end(upd_btn, False, False, 0)
            self._refresh_update_buttons()
            return strip

        def _set_upd_btn_visual(self, text: str, *, spinning: bool = False) -> None:
            if self._upd_btn_lbl is not None:
                self._upd_btn_lbl.set_text(text)
            if self._upd_spinner is not None:
                if spinning:
                    self._upd_spinner.show()
                    self._upd_spinner.start()
                else:
                    self._upd_spinner.stop()
                    self._upd_spinner.hide()

        def _reset_no_update_btn(self) -> bool:
            self._upd_no_update_timer_id = None
            self._upd_no_update_expired = True
            self._refresh_update_buttons()
            return False

        def _reset_success_btn(self) -> bool:
            self._upd_success_timer_id = None
            self._upd_success_expired = True
            self._refresh_update_buttons()
            return False

        def _reset_local_check_fallback(self) -> bool:
            self._upd_check_fallback_timer_id = None
            if self._upd_checking_local:
                self._upd_checking_local = False
                self._refresh_update_buttons()
            return False

        def _refresh_update_buttons(self) -> bool:
            st = read_json_safe(paths.update_state_file, {})
            if not isinstance(st, dict):
                st = {}
            self._upd_state_cache = st

            if self._upd_btn is not None:
                ctx = self._upd_btn.get_style_context()
                for cls in ("upd-pill-avail", "upd-pill-busy", "upd-pill-muted", "upd-pill-err"):
                    ctx.remove_class(cls)

                op = str(st.get("operation_status", "idle"))
                chk = str(st.get("check_status", "idle"))
                last_chk_epoch = float(st.get("last_checked_epoch", 0.0) or 0.0)
                if last_chk_epoch and last_chk_epoch != self._upd_last_checked_seen:
                    self._upd_last_checked_seen = last_chk_epoch
                    self._upd_no_update_expired = False

                # Clear local optimistic checking state once backend finishes check or starts an operation
                if self._upd_checking_local:
                    if op in ("downloading", "verifying", "preparing", "installing", "restarting", "error") or (
                        chk in ("update_available", "up_to_date", "error")
                        and (last_chk_epoch > self._upd_check_start_epoch or chk == "error")
                    ):
                        self._upd_checking_local = False
                        if self._upd_check_fallback_timer_id is not None:
                            GLib.source_remove(self._upd_check_fallback_timer_id)
                            self._upd_check_fallback_timer_id = None

                success_sig = f"{st.get('installed_commit', '')}:{st.get('progress_message', '')}"
                if op == "success" and success_sig != self._upd_success_seen_sig:
                    self._upd_success_seen_sig = success_sig
                    self._upd_success_expired = False

                if op in ("downloading", "verifying", "preparing", "installing", "restarting"):
                    lbl_map = {
                        "downloading": "Downloading...",
                        "verifying": "Verifying...",
                        "preparing": "Preparing...",
                        "installing": "Installing...",
                        "restarting": "Restarting...",
                    }
                    self._set_upd_btn_visual(lbl_map.get(op, "Updating..."), spinning=True)
                    self._upd_btn.set_sensitive(False)
                    ctx.add_class("upd-pill-busy")
                    self._upd_btn.set_tooltip_text(str(st.get("progress_message", "Update in progress")))
                elif chk == "checking" or self._upd_checking_local:
                    self._set_upd_btn_visual("Checking for Updates", spinning=True)
                    self._upd_btn.set_sensitive(False)
                    ctx.add_class("upd-pill-busy")
                    self._upd_btn.set_tooltip_text("Checking GitHub for new commits...")
                elif bool(st.get("update_available", False)):
                    l_ver = str(st.get("latest_version", "")).strip().lstrip("v")
                    cur_ver = str(st.get("installed_version", "")).strip().lstrip("v")
                    btn_lbl = f"Update to v{l_ver}" if (l_ver and l_ver != cur_ver) else "Update"
                    self._set_upd_btn_visual(btn_lbl, spinning=False)
                    self._upd_btn.set_sensitive(True)
                    ctx.add_class("upd-pill-avail")
                    l_sha = str(st.get("latest_commit", ""))[:7]
                    self._upd_btn.set_tooltip_text(f"Click to install update ({l_sha or 'latest'}) from GitHub")
                elif op == "error":
                    self._set_upd_btn_visual("Update Failed – Retry", spinning=False)
                    self._upd_btn.set_sensitive(True)
                    ctx.add_class("upd-pill-err")
                    self._upd_btn.set_tooltip_text(str(st.get("last_error", "Update failed")))
                elif chk == "error":
                    self._set_upd_btn_visual("Connection Error – Retry", spinning=False)
                    self._upd_btn.set_sensitive(True)
                    ctx.add_class("upd-pill-err")
                    self._upd_btn.set_tooltip_text(str(st.get("last_error", "GitHub unavailable")))
                elif op == "success" and not self._upd_success_expired:
                    self._set_upd_btn_visual("Updated Successfully", spinning=False)
                    self._upd_btn.set_sensitive(True)
                    ctx.add_class("upd-pill-avail")
                    self._upd_btn.set_tooltip_text(str(st.get("progress_message", "Updated")))
                    if self._upd_success_timer_id is None:
                        self._upd_success_timer_id = GLib.timeout_add_seconds(6, self._reset_success_btn)
                elif chk == "up_to_date" and not self._upd_no_update_expired:
                    self._set_upd_btn_visual("No Updates Available", spinning=False)
                    self._upd_btn.set_sensitive(False)
                    ctx.add_class("upd-pill-muted")
                    self._upd_btn.set_tooltip_text("Up to date")
                    if self._upd_no_update_timer_id is None:
                        self._upd_no_update_timer_id = GLib.timeout_add_seconds(8, self._reset_no_update_btn)
                else:
                    self._set_upd_btn_visual("Check for Updates", spinning=False)
                    self._upd_btn.set_sensitive(True)
                    self._upd_btn.set_tooltip_text("Check for updates")

            if self._rollback_btn is not None:
                rctx = self._rollback_btn.get_style_context()
                for cls in ("upd-pill-rollback", "upd-pill-muted"):
                    rctx.remove_class(cls)
                prev_sha = str(st.get("previous_commit", "")).strip()
                prev_ver = str(st.get("previous_version", "")).strip().lstrip("v")
                cur_ver = str(st.get("installed_version", "")).strip().lstrip("v")
                rolled = bool(st.get("is_rolled_back", False))
                op_busy = str(st.get("operation_status", "idle")) in (
                    "downloading", "verifying", "preparing", "installing", "restarting"
                )
                if not prev_sha:
                    self._rollback_btn.set_label("No Previous Version")
                    self._rollback_btn.set_sensitive(False)
                    rctx.add_class("upd-pill-muted")
                    self._rollback_btn.set_tooltip_text("No alternate version preserved yet")
                elif rolled:
                    self._rollback_btn.set_label("Restore Latest Version")
                    self._rollback_btn.set_sensitive(not op_busy)
                    rctx.add_class("upd-pill-rollback")
                    self._rollback_btn.set_tooltip_text(f"Current: v{cur_ver} · Restore: v{prev_ver} ({prev_sha[:7]})")
                else:
                    self._rollback_btn.set_label("Revert to Previous Version")
                    self._rollback_btn.set_sensitive(not op_busy)
                    rctx.add_class("upd-pill-rollback")
                    self._rollback_btn.set_tooltip_text(f"Current: v{cur_ver} · Previous: v{prev_ver} ({prev_sha[:7]})")

            if self._upd_strip is not None:
                op_now = str(st.get("operation_status", "idle"))
                chk_now = str(st.get("check_status", "idle"))
                show_strip = bool(
                    st.get("update_available", False)
                    or st.get("is_rolled_back", False)
                    or self._upd_checking_local
                    or chk_now in ("checking", "error")
                    or (chk_now == "up_to_date" and not self._upd_no_update_expired)
                    or op_now in ("downloading", "verifying", "preparing", "installing", "restarting", "error")
                    or (op_now == "success" and not self._upd_success_expired)
                )
                self._upd_strip.set_no_show_all(False)
                if show_strip:
                    self._upd_strip.show_all()
                    if self._upd_spinner is not None and not (
                        chk_now == "checking"
                        or self._upd_checking_local
                        or op_now in ("downloading", "verifying", "preparing", "installing", "restarting")
                    ):
                        self._upd_spinner.hide()
                else:
                    self._upd_strip.hide()
                self._upd_strip.set_no_show_all(True)
            return False

        def _on_update_btn_clicked(self, *_args: Any) -> None:
            st = self._upd_state_cache or read_json_safe(paths.update_state_file, {})
            if self._upd_no_update_timer_id is not None:
                GLib.source_remove(self._upd_no_update_timer_id)
                self._upd_no_update_timer_id = None
            if self._upd_success_timer_id is not None:
                GLib.source_remove(self._upd_success_timer_id)
                self._upd_success_timer_id = None
            self._upd_no_update_expired = False
            self._upd_success_expired = True

            if self._upd_btn is not None:
                ctx = self._upd_btn.get_style_context()
                for cls in ("upd-pill-avail", "upd-pill-busy", "upd-pill-muted", "upd-pill-err"):
                    ctx.remove_class(cls)
                ctx.add_class("upd-pill-busy")
                self._upd_btn.set_sensitive(False)

            if bool(st.get("update_available", False)):
                self._set_upd_btn_visual("Downloading...", spinning=True)
                _spawn_bin("dashboard-updater", "install")
            else:
                self._upd_checking_local = True
                self._upd_check_start_epoch = float(st.get("last_checked_epoch", 0.0) or 0.0)
                if self._upd_check_fallback_timer_id is not None:
                    GLib.source_remove(self._upd_check_fallback_timer_id)
                self._upd_check_fallback_timer_id = GLib.timeout_add_seconds(25, self._reset_local_check_fallback)
                self._set_upd_btn_visual("Checking for Updates", spinning=True)
                _spawn_bin("dashboard-updater", "check")

        def _on_rollback_btn_clicked(self, *_args: Any) -> None:
            st = self._upd_state_cache or read_json_safe(paths.update_state_file, {})
            prev_sha = str(st.get("previous_commit", "")).strip()
            if not prev_sha:
                return
            cur_ver = str(st.get("installed_version", "?")).strip().lstrip("v")
            cur_sha = str(st.get("installed_commit", ""))[:7]
            prev_ver = str(st.get("previous_version", "?")).strip().lstrip("v")
            rolled = bool(st.get("is_rolled_back", False))
            title = "Restore Latest Version?" if rolled else "Revert to Previous Version?"
            msg = (
                f"Current: v{cur_ver} ({cur_sha or 'local'})\n"
                f"{'Latest' if rolled else 'Previous'}: v{prev_ver} ({prev_sha[:7]})\n\n"
                f"Switch to v{prev_ver} ({prev_sha[:7]})?\n"
                "Your config, API keys, plugins, and agenda data will not be modified."
            )
            dlg = Gtk.MessageDialog(
                transient_for=self,
                flags=0,
                message_type=Gtk.MessageType.QUESTION,
                buttons=Gtk.ButtonsType.YES_NO,
                text=title,
            )
            dlg.format_secondary_text(msg)
            resp = dlg.run()
            dlg.destroy()
            if resp == Gtk.ResponseType.YES:
                _spawn_bin("dashboard-updater", "switch")

        def _on_toggle_collapse(self, *_args: Any) -> None:
            self._collapsed = not self._collapsed
            self.config.setdefault("layout", {})["collapsed"] = self._collapsed
            # O(1) instant UI swap first — zero widget destruction, zero disk wait!
            self._sync_collapsed_visibility(animate=True)
            self._last_self_cfg_write = time.monotonic()
            GLib.idle_add(lambda: (save_config(paths, self.config, fsync=False), False)[1])
            if not self._collapsed:
                GLib.idle_add(lambda: (self._reload_snapshot_if_new(animate=False, play_sound=False), self._tick_live_sysmon(), False)[2])
                GLib.idle_add(lambda: (self._poll_snapshot_and_staleness(), False)[1])

        def _set_all_sections_collapsed(self, collapsed: bool) -> None:
            if collapsed:
                self._collapsed_sections = set(self._section_order)
            else:
                self._collapsed_sections.clear()
            for sec_key, body in self._section_bodies.items():
                self._set_collapsible_visible(body, not collapsed)
                btn = self._section_toggle_btns.get(sec_key)
                if btn is not None:
                    btn.set_label("▸" if collapsed else "▾")
            self._sysmon_sampler.set_active(
                not collapsed
                and not self._collapsed
                and "sysmon" in self.config.get("enabled_modules", [])
            )
            self.config.setdefault("layout", {})["collapsed_sections"] = sorted(self._collapsed_sections)
            self._last_self_cfg_write = time.monotonic()
            GLib.idle_add(lambda: (save_config(paths, self.config, fsync=False), False)[1])
            GLib.idle_add(self._fit_window_size)

        def _on_reset_section_order(self, *_args: Any) -> None:
            self.config.setdefault("layout", {})["section_order"] = []
            self._last_self_cfg_write = time.monotonic()
            GLib.idle_add(lambda: (save_config(paths, self.config, fsync=False), False)[1])
            self._load_and_render(animate=False, play_sound=False)

        def _get_vis_style(self) -> str:
            eff = self.config.get("effects", {})
            if not eff.get("audio_visualizer", True):
                return "off"
            style = str(eff.get("audio_visualizer_style", "prism_perimeter")).strip().lower()
            if style in ("prism_perimeter", "bottom_strip", "off"):
                return style
            return "prism_perimeter"

        def _stop_perimeter_timer(self) -> None:
            if self._perim_timer_id is not None:
                GLib.source_remove(self._perim_timer_id)
                self._perim_timer_id = None
            self._perim_fast_mode = False
            if self._perim_blend > 0.0:
                self._perim_blend = 0.0
                self._request_bg_redraw()

        def _queue_border_redraw(self) -> None:
            """Invalidate only the 4 outer border bands so GTK skips re-rasterizing inner text & charts."""
            alloc = self.get_allocation()
            w, h = int(alloc.width), int(alloc.height)
            if w <= 0 or h <= 0:
                return
            band = self._bloom_margin + 14
            self.queue_draw_area(0, 0, w, min(h, band))
            self.queue_draw_area(0, max(0, h - band), w, min(h, band))
            mid_h = max(0, h - 2 * band)
            if mid_h > 0:
                self.queue_draw_area(0, band, min(w, band), mid_h)
                self.queue_draw_area(max(0, w - band), band, min(w, band), mid_h)

        def _schedule_perimeter_timer(self, *, fast: bool) -> None:
            if self._perim_timer_id is not None:
                GLib.source_remove(self._perim_timer_id)
            self._perim_fast_mode = fast
            self._perim_timer_id = (
                GLib.timeout_add(55, self._tick_perimeter_vis)
                if fast
                else GLib.timeout_add_seconds(1, self._tick_perimeter_vis)
            )

        def _tick_perimeter_vis(self) -> bool:
            if self._get_vis_style() != "prism_perimeter" or not self._audio_vis_engine.available:
                self._perim_timer_id = None
                return False
            if self._collapsed or self._fullscreen_paused:
                self._audio_vis_engine.set_paused(True)
                if self._perim_fast_mode:
                    self._schedule_perimeter_timer(fast=False)
                return True
            self._audio_vis_engine.set_paused(False)
            active, bands, energy = self._audio_vis_engine.poll()
            self._perim_bands = bands
            self._perim_energy = energy
            if active:
                self._perim_blend = min(1.0, self._perim_blend + 0.24)
                if not self._perim_fast_mode:
                    self._schedule_perimeter_timer(fast=True)
                self._request_aura_redraw()
            elif self._perim_blend > 0.01:
                self._perim_blend = max(0.0, self._perim_blend - 0.14)
                self._request_aura_redraw()
            elif self._perim_fast_mode:
                self._schedule_perimeter_timer(fast=False)
            return True

        def _on_set_vis_style(self, style: str) -> None:
            eff = self.config.setdefault("effects", {})
            eff["audio_visualizer_style"] = style
            eff["audio_visualizer"] = (style != "off")
            if style == "off":
                self._stop_perimeter_timer()
                self._audio_vis_engine.set_paused(True)
            self._last_self_cfg_write = time.monotonic()
            GLib.idle_add(lambda: (save_config(paths, self.config, fsync=False), False)[1])
            self._load_and_render(animate=False, play_sound=False)

        def _show_context_menu(self, event: Any) -> None:
            menu = Gtk.Menu()
            m_col = Gtk.MenuItem(label="Expand Widget" if self._collapsed else "Collapse Widget")
            m_col.connect("activate", self._on_toggle_collapse)
            m_exp_all = Gtk.MenuItem(label="Expand All Services")
            m_exp_all.connect("activate", lambda *_: self._set_all_sections_collapsed(False))
            m_col_all = Gtk.MenuItem(label="Collapse All Services")
            m_col_all.connect("activate", lambda *_: self._set_all_sections_collapsed(True))
            m_rst_ord = Gtk.MenuItem(label="Reset Section Order")
            m_rst_ord.connect("activate", self._on_reset_section_order)
            cur_vis = self._get_vis_style()
            m_vis = Gtk.MenuItem(label="Audio Visualizer")
            vis_sub = Gtk.Menu()
            for v_key, v_label in (
                ("prism_perimeter", "Perimeter Aura"),
                ("bottom_strip", "Bottom Strip"),
                ("off", "Off"),
            ):
                prefix = "● " if cur_vis == v_key else "○ "
                mi = Gtk.MenuItem(label=f"{prefix}{v_label}")
                mi.connect("activate", lambda _w, k=v_key: self._on_set_vis_style(k))
                vis_sub.append(mi)
            m_vis.set_submenu(vis_sub)
            m_ref = Gtk.MenuItem(label="Refresh All Data")
            m_ref.connect("activate", self._on_manual_refresh)
            m_upd = Gtk.MenuItem(label="Check for Updates")
            m_upd.connect("activate", self._on_update_btn_clicked)
            st_now = self._upd_state_cache or read_json_safe(paths.update_state_file, {})
            rb_lbl = "Restore Latest Version" if bool(st_now.get("is_rolled_back", False)) else "Revert to Previous Version"
            m_rb = Gtk.MenuItem(label=rb_lbl)
            m_rb.set_sensitive(bool(str(st_now.get("previous_commit", "")).strip()))
            m_rb.connect("activate", self._on_rollback_btn_clicked)
            m_diary = Gtk.MenuItem(label="Obsidian Diary & Agenda…")
            m_diary.connect("activate", lambda *_: _spawn_bin("dashboard-diary"))
            m_study = Gtk.MenuItem(label="Study Timer & Focus…")
            m_study.connect("activate", lambda *_: _spawn_bin("dashboard-study"))
            m_roast = Gtk.MenuItem(label="AI Roast & 1-Day Challenge…")
            m_roast.connect("activate", lambda *_: _spawn_bin("dashboard-roast"))
            m_set = Gtk.MenuItem(label="Velpane Settings…")
            m_set.connect("activate", self._on_open_settings)
            m_dis = Gtk.MenuItem(label="Disable Widget Completely")
            m_dis.connect("activate", lambda *_: set_widget_enabled(paths, False))
            for item in (
                m_col,
                Gtk.SeparatorMenuItem(),
                m_exp_all,
                m_col_all,
                m_rst_ord,
                m_vis,
                Gtk.SeparatorMenuItem(),
                m_ref,
                m_upd,
                m_rb,
                m_diary,
                m_study,
                *(
                    (m_roast,)
                    if bool(self.config.get("roast_agent", {}).get("enabled", False))
                    else ()
                ),
                m_set,
                Gtk.SeparatorMenuItem(),
                m_dis,
            ):
                menu.append(item)
            menu.show_all()
            menu.popup_at_pointer(event)

        def _on_open_url(self, _btn: Any, url: str) -> None:
            subprocess.Popen(['xdg-open', url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


        def _on_open_news_popover(self, anchor_btn: Gtk.Button) -> None:
            pop = Gtk.Popover.new(anchor_btn)
            pop.set_position(Gtk.PositionType.BOTTOM)
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            box.set_border_width(10)

            news_cfg = self.config.setdefault("news", {})
            cur_count = int(news_cfg.get("max_stories", 8))
            cur_topics = set(news_cfg.get("selected_topics", ["Tech", "AI", "Science", "Space", "World", "Gaming"]))
            cur_custom = news_cfg.get("custom_topics", [])
            custom_str = ", ".join(cur_custom) if isinstance(cur_custom, list) else str(cur_custom)

            cnt_lbl = Gtk.Label(label=f"News Count: {cur_count}")
            cnt_lbl.set_xalign(0.0)
            slider = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 3, 15, 1)
            slider.set_digits(0)
            slider.set_value(cur_count)
            slider.set_size_request(210, -1)
            slider.connect("value-changed", lambda s: cnt_lbl.set_text(f"News Count: {int(s.get_value())}"))

            box.pack_start(cnt_lbl, False, False, 0)
            box.pack_start(slider, False, False, 0)

            t_grid = Gtk.Grid(column_spacing=8, row_spacing=2)
            checks: dict[str, Gtk.CheckButton] = {}
            all_topics = ("Tech", "AI", "Science", "Space", "World", "Business", "Gaming")
            for idx, topic in enumerate(all_topics):
                cb = Gtk.CheckButton(label=topic)
                cb.set_active(topic in cur_topics)
                checks[topic] = cb
                t_grid.attach(cb, idx % 2, idx // 2, 1, 1)
            box.pack_start(t_grid, False, False, 2)

            c_lbl = Gtk.Label(label="Custom Topics (comma-separated):")
            c_lbl.set_xalign(0.0)
            c_entry = Gtk.Entry()
            c_entry.set_placeholder_text("e.g. Linux, Godot, Motorcycles")
            c_entry.set_text(custom_str)
            box.pack_start(c_lbl, False, False, 0)
            box.pack_start(c_entry, False, False, 0)

            apply_btn = Gtk.Button(label="Apply & Refresh News")

            def on_apply(*_a: Any) -> None:
                chosen = [t for t, cb in checks.items() if cb.get_active()]
                custom_list = [x.strip() for x in c_entry.get_text().split(",") if x.strip()]
                if not chosen and not custom_list:
                    chosen = ["Tech", "AI"]
                self.config.setdefault("news", {})["max_stories"] = int(slider.get_value())
                self.config["news"]["selected_topics"] = chosen
                self.config["news"]["custom_topics"] = custom_list
                self._last_self_cfg_write = time.monotonic()
                save_config(paths, self.config, fsync=False)
                pop.popdown()
                _spawn_bin("dashboard-news", "--refresh")

            apply_btn.connect("clicked", on_apply)
            box.pack_start(apply_btn, False, False, 2)
            pop.add(box)
            pop.show_all()
            pop.popup()

        def _on_open_settings(self, *_args: Any) -> None:
            subprocess.Popen(
                [sys.executable, "-m", "dashboard.settings_app"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

        def _apply_refresh_btn_visual(self) -> None:
            if self._refresh_btn is not None:
                self._refresh_btn.set_sensitive(not self._refresh_busy)
                self._refresh_btn.set_tooltip_text("Refreshing..." if self._refresh_busy else "Refresh now")
            if self._refresh_lbl is not None:
                if self._refresh_busy:
                    self._refresh_lbl.hide()
                else:
                    self._refresh_lbl.show()
            if self._refresh_spinner is not None:
                if self._refresh_busy:
                    self._refresh_spinner.show()
                    self._refresh_spinner.start()
                else:
                    self._refresh_spinner.stop()
                    self._refresh_spinner.hide()

        def _set_refresh_busy(self, busy: bool) -> None:
            self._refresh_busy = busy
            if not busy and self._refresh_fallback_timer_id is not None:
                GLib.source_remove(self._refresh_fallback_timer_id)
                self._refresh_fallback_timer_id = None
            self._apply_refresh_btn_visual()

        def _reset_refresh_fallback(self) -> bool:
            self._refresh_fallback_timer_id = None
            self._set_refresh_busy(False)
            return False

        def _on_manual_refresh(self, *_args: Any) -> None:
            self._set_refresh_busy(True)
            if self._refresh_fallback_timer_id is not None:
                GLib.source_remove(self._refresh_fallback_timer_id)
            self._refresh_fallback_timer_id = GLib.timeout_add_seconds(30, self._reset_refresh_fallback)
            subprocess.Popen(
                [sys.executable, "-m", "dashboard.runner", "--force"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )


        def _on_toggle_hw_entry(self, *_args: Any) -> None:
            self._hw_replace_id = None
            self._show_hw_entry = not self._show_hw_entry
            if self._show_hw_entry and "hardware" in self._collapsed_sections:
                self._collapsed_sections.discard("hardware")
                self.config.setdefault("layout", {})["collapsed_sections"] = sorted(self._collapsed_sections)
                self._last_self_cfg_write = time.monotonic()
                GLib.idle_add(lambda: (save_config(paths, self.config, fsync=False), False)[1])
            self._load_and_render(animate=False, play_sound=False)

        def _on_edit_hw_part(self, _btn: Any, part_id: int) -> None:
            self._hw_replace_id = part_id
            self._show_hw_entry = True
            if "hardware" in self._collapsed_sections:
                self._collapsed_sections.discard("hardware")
                self.config.setdefault("layout", {})["collapsed_sections"] = sorted(self._collapsed_sections)
                self._last_self_cfg_write = time.monotonic()
                GLib.idle_add(lambda: (save_config(paths, self.config, fsync=False), False)[1])
            self._load_and_render(animate=False, play_sound=False)

        def _on_submit_hw_part(self, entry: Gtk.Entry, cat_combo: Gtk.ComboBoxText) -> None:
            query = entry.get_text().strip()
            if not query:
                return
            category = cat_combo.get_active_text() or "OTHER"
            rep_id = self._hw_replace_id
            self._show_hw_entry = False
            self._hw_replace_id = None
            play_event_sound(paths, self.config, "add")
            if rep_id is not None:
                _spawn_bin("dashboard-hw", "--overwrite", str(rep_id), category, query)
            else:
                _spawn_bin("dashboard-hw", "--add", category, query)

        def _on_toggle_hw_global(self, _btn: Any, enable: bool) -> None:
            _spawn_bin("dashboard-hw", "--resume" if enable else "--pause")
            if enable:
                _spawn_bin("dashboard-hw", "--hunt")

        def _on_clear_hw(self, *_args: Any) -> None:
            self._show_hw_entry = False
            _spawn_bin("dashboard-hw", "--clear")

        def _on_toggle_hw_part(self, _btn: Any, part_id: int) -> None:
            _spawn_bin("dashboard-hw", "--toggle", str(part_id))

        def _on_remove_hw_part(self, _btn: Any, part_id: int) -> None:
            _spawn_bin("dashboard-hw", "--remove", str(part_id))

        def _configure_wrap_check(self, chk: Gtk.CheckButton) -> None:
            lbl = chk.get_child()
            if isinstance(lbl, Gtk.Label):
                lbl.set_line_wrap(True)
                lbl.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
                lbl.set_xalign(0.0)
                lbl.set_yalign(0.0)
                w_px = int(self.config.get("layout", {}).get("width", 355))
                lbl.set_max_width_chars(max(20, int((w_px - 95) / 8.2)))

        def _has_open_inline_input(self) -> bool:
            return bool(self._show_add_entry or self._show_hw_entry or self._editing_task_id is not None)

        def _has_active_inline_popup(self) -> bool:
            for gw in self._inline_group_widgets:
                if isinstance(gw, Gtk.ComboBox):
                    try:
                        if bool(gw.get_property("popup-shown")):
                            return True
                    except Exception:
                        pass
            return False

        def _on_cancel_inline_inputs(self, *_args: Any) -> bool:
            if not self._has_open_inline_input():
                return False
            self._show_add_entry = False
            self._show_hw_entry = False
            self._hw_replace_id = None
            self._editing_task_id = None
            self._inline_group_widgets = []
            self._load_and_render(animate=False, play_sound=False)
            return False

        def _wire_inline_cancel(self, entry: Gtk.Entry, group_widgets: list[Gtk.Widget]) -> None:
            self._inline_group_widgets = list(group_widgets)

            def _on_key(_w: Gtk.Widget, ev: Any) -> bool:
                if ev.keyval == Gdk.KEY_Escape:
                    self._on_cancel_inline_inputs()
                    return True
                return False

            def _check_focus_lost() -> bool:
                if not self._has_open_inline_input():
                    return False
                if self._has_active_inline_popup():
                    return False
                if not self.is_active():
                    self._on_cancel_inline_inputs()
                    return False
                foc = self.get_focus()
                if foc is None:
                    self._on_cancel_inline_inputs()
                    return False
                for gw in self._inline_group_widgets:
                    if foc is gw or (isinstance(gw, Gtk.Container) and foc.is_ancestor(gw)):
                        return False
                self._on_cancel_inline_inputs()
                return False

            def _on_focus_out(_w: Gtk.Widget, _ev: Any) -> bool:
                GLib.timeout_add(140, _check_focus_lost)
                return False

            def _grab_end() -> bool:
                if entry.get_mapped():
                    entry.grab_focus()
                    entry.set_position(-1)
                return False

            def _on_popup_toggled(combo: Gtk.ComboBox, _pspec: Any) -> None:
                try:
                    if not bool(combo.get_property("popup-shown")):
                        GLib.idle_add(_grab_end)
                except Exception:
                    pass

            for gw in group_widgets:
                if isinstance(gw, Gtk.ComboBox):
                    gw.connect("notify::popup-shown", _on_popup_toggled)

            entry.connect("key-press-event", _on_key)
            entry.connect("focus-out-event", _on_focus_out)
            GLib.idle_add(_grab_end)

        def _on_toggle_agenda_sub(
            self,
            btn: Gtk.Button,
            sub_key: str,
            label_prefix: str,
            sub_body: Gtk.Widget,
            task_count: int,
        ) -> None:
            attr_map = {
                "today": "_today_expanded",
                "tomorrow": "_tomorrow_expanded",
                "backlog": "_backlog_expanded",
                "projects": "_projects_expanded",
            }
            attr = attr_map.get(sub_key, "_backlog_expanded")
            new_val = not bool(getattr(self, attr, True))
            setattr(self, attr, new_val)
            arrow = "▾" if new_val else "▸"
            btn.set_label(f"{arrow} {label_prefix} ({task_count})")
            self._set_collapsible_visible(sub_body, new_val)
            GLib.idle_add(self._fit_window_size)

        def _on_open_add_for_bucket(self, _btn: Gtk.Button, bucket: str) -> None:
            self._add_task_bucket = bucket if bucket in ("today", "tomorrow", "backlog", "projects") else "today"
            self._show_add_entry = True
            if "agenda" in self._collapsed_sections:
                self._collapsed_sections.discard("agenda")
                self.config.setdefault("layout", {})["collapsed_sections"] = sorted(self._collapsed_sections)
                self._last_self_cfg_write = time.monotonic()
                GLib.idle_add(lambda: (save_config(paths, self.config, fsync=False), False)[1])
            self._load_and_render(animate=False, play_sound=False)

        def _on_cycle_add_bucket(self, btn: Gtk.Button, entry: Gtk.Entry) -> None:
            order = ("today", "tomorrow", "backlog", "projects")
            labels = {"today": "Today", "tomorrow": "Tomorrow", "backlog": "Backlog", "projects": "Projects"}
            cur = self._add_task_bucket if self._add_task_bucket in order else "today"
            nxt = order[(order.index(cur) + 1) % len(order)]
            self._add_task_bucket = nxt
            lbl = labels[nxt]
            btn.set_label(lbl)
            entry.set_placeholder_text(f"Add to {lbl}… Enter")
            entry.grab_focus()

        def _on_start_edit_task(self, _btn: Gtk.Button, task_id: int) -> None:
            self._show_add_entry = False
            self._show_hw_entry = False
            self._hw_replace_id = None
            self._editing_task_id = task_id
            self._load_and_render(animate=False, play_sound=False)

        def _on_submit_edit_task(self, entry: Gtk.Entry, task_id: int) -> None:
            text = entry.get_text().strip()
            self._editing_task_id = None
            if text:
                from .modules.agenda import edit_task as _edit_task
                carry = bool(self.config.get("agenda", {}).get("carry_over_unfinished", True))
                _edit_task(paths, task_id, text, carry_over_unfinished=carry)
                play_event_sound(paths, self.config, "add")
                self._trigger_agenda_refresh()
            else:
                self._load_and_render(animate=False, play_sound=False)

        def _trigger_agenda_refresh(self) -> None:
            _spawn_bin("dashboard-update", "--render-only")
            self._load_and_render(animate=False, play_sound=False)

        def _on_toggle_add_entry(self, *_args: Any) -> None:
            self._show_add_entry = not self._show_add_entry
            if self._show_add_entry and "agenda" in self._collapsed_sections:
                self._collapsed_sections.discard("agenda")
                self.config.setdefault("layout", {})["collapsed_sections"] = sorted(self._collapsed_sections)
                self._last_self_cfg_write = time.monotonic()
                GLib.idle_add(lambda: (save_config(paths, self.config, fsync=False), False)[1])
            self._load_and_render(animate=False, play_sound=False)

        def _on_inline_add(self, entry: Gtk.Entry) -> None:
            text = entry.get_text().strip()
            if text:
                carry = bool(self.config.get("agenda", {}).get("carry_over_unfinished", True))
                add_task(paths, text, carry_over_unfinished=carry, bucket=self._add_task_bucket)
                self._show_add_entry = False
                play_event_sound(paths, self.config, "add")
                _spawn_bin("dashboard-update", "--render-only")

        def _on_inline_roast_generate(self, *_args: Any) -> None:
            if self._roast_busy:
                return
            self._roast_busy = True
            self._load_and_render(animate=False, play_sound=False)

            def _worker() -> None:
                try:
                    from .modules.roast_agent import generate_roast_and_challenge

                    generate_roast_and_challenge(paths, self.config, use_ai=True)
                except Exception:
                    pass
                GLib.idle_add(self._on_inline_roast_done)

            threading.Thread(target=_worker, daemon=True).start()

        def _on_inline_roast_verify(self, *_args: Any) -> None:
            if self._roast_busy:
                return
            self._roast_busy = True
            self._load_and_render(animate=False, play_sound=False)

            def _worker() -> None:
                try:
                    from .modules.roast_agent import evaluate_active_challenge

                    evaluate_active_challenge(paths, self.config, use_ai_on_fail=True)
                except Exception:
                    pass
                GLib.idle_add(self._on_inline_roast_done)

            threading.Thread(target=_worker, daemon=True).start()

        def _on_inline_roast_done(self) -> bool:
            self._roast_busy = False
            self._load_and_render(animate=False, play_sound=False)
            return False

        def _schedule_rp_audit(self) -> None:
            """Debounce batched RP grading (~5s) so rapid task entry triggers only 1 tiny call."""
            if self._rp_audit_busy or not bool(self.config.get("rank", {}).get("enabled", False)):
                return
            if self._rp_audit_timer_id:
                try:
                    GLib.source_remove(self._rp_audit_timer_id)
                except Exception:
                    pass
                self._rp_audit_timer_id = 0
            self._rp_audit_timer_id = GLib.timeout_add(5000, self._run_debounced_rp_audit)

        def _run_debounced_rp_audit(self) -> bool:
            self._rp_audit_timer_id = 0
            if self._rp_audit_busy or not bool(self.config.get("rank", {}).get("enabled", False)):
                return False
            self._rp_audit_busy = True

            def _worker() -> None:
                updated = False
                try:
                    from .modules.rp_auditor import audit_ungraded_tasks

                    grades = audit_ungraded_tasks(paths, self.config)
                    updated = bool(grades)
                except Exception:
                    updated = False
                GLib.idle_add(self._on_rp_audit_done, updated)

            threading.Thread(target=_worker, daemon=True).start()
            return False

        def _on_rp_audit_done(self, updated: bool) -> bool:
            self._rp_audit_busy = False
            if updated:
                _spawn_bin("dashboard-update", "--render-only")
            return False

        def _on_inline_roast_task_toggled(self, btn: Gtk.CheckButton, task_id: int, bucket: str) -> None:
            carry = bool(self.config.get("agenda", {}).get("carry_over_unfinished", True))
            task_rp = None
            try:
                from .modules.agenda import load_agenda

                _day, tasks = load_agenda(paths, carry_over_unfinished=carry)
                for t in tasks:
                    if t.task_id == task_id:
                        task_rp = t.rp
                        break
            except Exception:
                pass
            toggle_task(paths, task_id, carry_over_unfinished=carry)
            if bool(self.config.get("rank", {}).get("enabled", False)):
                try:
                    from .modules.task_rank import record_task_completion

                    record_task_completion(
                        paths,
                        task_id,
                        bucket=bucket,
                        completed=btn.get_active(),
                        base_rp=task_rp,
                    )
                except Exception:
                    pass
            try:
                from .modules.roast_agent import evaluate_active_challenge

                evaluate_active_challenge(paths, self.config, use_ai_on_fail=False)
            except Exception:
                pass
            play_event_sound(paths, self.config, "check")
            self._trigger_agenda_refresh()

        def _on_task_toggled(self, btn: Gtk.CheckButton, task_id: int) -> None:
            carry = bool(self.config.get("agenda", {}).get("carry_over_unfinished", True))
            bucket = "today"
            task_rp = None
            try:
                from .modules.agenda import load_agenda

                _day, tasks = load_agenda(paths, carry_over_unfinished=carry)
                for t in tasks:
                    if t.task_id == task_id:
                        bucket = t.bucket
                        task_rp = t.rp
                        break
            except Exception:
                pass
            toggle_task(paths, task_id, carry_over_unfinished=carry)
            if bool(self.config.get("rank", {}).get("enabled", False)):
                try:
                    from .modules.task_rank import record_task_completion

                    record_task_completion(
                        paths,
                        task_id,
                        bucket=bucket,
                        completed=btn.get_active(),
                        base_rp=task_rp,
                    )
                except Exception:
                    pass
            play_event_sound(paths, self.config, "check")
            _spawn_bin("dashboard-update", "--render-only")

        def _on_task_deleted(self, _btn: Gtk.Button, task_id: int) -> None:
            carry = bool(self.config.get("agenda", {}).get("carry_over_unfinished", True))
            remove_task(paths, task_id, carry_over_unfinished=carry)
            _spawn_bin("dashboard-update", "--render-only")

    win = DashboardWidget()
    win.show_all()
    win._sync_collapsed_visibility(animate=False)
    Gtk.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
