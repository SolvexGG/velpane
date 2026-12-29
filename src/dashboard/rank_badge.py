"""Lightweight optional Top-Right Corner Tactical Rank Badge for Velpane.

Drawn purely with Cairo on a transparent RGBA GTK3 window — instantiated ONLY
when both `config["rank"]["enabled"]` and `config["rank"]["show_corner_badge"]`
are True (0 MB RAM when disabled).
"""

from __future__ import annotations

import math
from typing import Any

from .config import AppPaths, hex_to_rgb
from .modules.desktop_shortcuts import select_monitor_workarea
from .modules.task_rank import build_rank_snapshot


def create_rank_badge_window(paths: AppPaths, config: dict[str, Any]) -> Any:
    """Create and return a floating top-right tactical rank crest window."""
    import cairo
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, Gtk

    class RankBadgeWindow(Gtk.Window):
        def __init__(self) -> None:
            super().__init__(type=Gtk.WindowType.TOPLEVEL)
            self.set_title("VelpaneRankBadge")
            self.set_decorated(False)
            self.set_skip_taskbar_hint(True)
            self.set_skip_pager_hint(True)
            self.set_accept_focus(False)
            self.set_keep_below(True)
            self.set_type_hint(Gdk.WindowTypeHint.DESKTOP)
            self.set_app_paintable(True)
            self.set_resizable(False)
            self.set_size_request(192, 62)

            screen = self.get_screen()
            visual = screen.get_rgba_visual()
            if visual is not None:
                self.set_visual(visual)

            self._config = config
            self._snap: dict[str, Any] = build_rank_snapshot(paths)

            self.da = Gtk.DrawingArea()
            self.da.set_size_request(192, 62)
            self.da.connect("draw", self._on_draw)
            self.add(self.da)
            self.connect("realize", lambda *_: self.reposition())

        def refresh(self, new_config: dict[str, Any] | None = None) -> None:
            if new_config is not None:
                self._config = new_config
            self._snap = build_rank_snapshot(paths)
            self.reposition()
            self.da.queue_draw()

        def reposition(self) -> None:
            display = Gdk.Display.get_default()
            if display is None:
                return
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
            req_idx = self._config.get("layout", {}).get("monitor_index")
            wx, wy, ww, _wh = select_monitor_workarea(monitors, req_idx, primary_index=primary_idx)
            badge_w = 192
            margin = 14
            # If main widget is anchored top_right, place badge neatly to its left so they never collide
            layout = self._config.get("layout", {})
            anchor = str(layout.get("anchor", "top_right"))
            if anchor == "top_right" and layout.get("custom_x") is None:
                widget_w = int(layout.get("width", 340) or 340)
                mx = int(layout.get("margin_x", 16) or 16)
                tx = max(wx + margin, wx + ww - widget_w - mx - badge_w - 12)
            else:
                tx = wx + ww - badge_w - margin
            ty = wy + margin
            self.move(int(tx), int(ty))

        def _on_draw(self, widget: Gtk.DrawingArea, cr: cairo.Context) -> bool:
            alloc = widget.get_allocation()
            w = max(1.0, float(alloc.width))
            h = max(1.0, float(alloc.height))
            snap = self._snap

            # Clear to full transparency
            cr.set_operator(cairo.OPERATOR_SOURCE)
            cr.set_source_rgba(0, 0, 0, 0)
            cr.paint()
            cr.set_operator(cairo.OPERATOR_OVER)

            c1_r, c1_g, c1_b = hex_to_rgb(str(snap.get("color_hex", "#94A3B8")))
            c2_r, c2_g, c2_b = hex_to_rgb(str(snap.get("accent_hex", "#475569")))
            bg_r, bg_g, bg_b = hex_to_rgb(str(self._config.get("theme", {}).get("bg_color", "#0D111C")))

            # Rounded dark glass pill
            pad = 2.0
            rad = 13.0
            rx, ry, rw, rh = pad, pad, w - pad * 2, h - pad * 2
            cr.new_sub_path()
            cr.arc(rx + rw - rad, ry + rad, rad, -0.5 * math.pi, 0.0)
            cr.arc(rx + rw - rad, ry + rh - rad, rad, 0.0, 0.5 * math.pi)
            cr.arc(rx + rad, ry + rh - rad, rad, 0.5 * math.pi, math.pi)
            cr.arc(rx + rad, ry + rad, rad, math.pi, 1.5 * math.pi)
            cr.close_path()
            cr.set_source_rgba(bg_r, bg_g, bg_b, 0.86)
            cr.fill_preserve()
            cr.set_line_width(1.3)
            cr.set_source_rgba(c1_r, c1_g, c1_b, 0.72)
            cr.stroke()

            # Hexagonal tactical rank crest on the left
            cx, cy, cr_r = 28.0, h / 2.0, 17.0
            cr.new_sub_path()
            for i in range(6):
                ang = math.radians(60 * i - 30)
                px = cx + cr_r * math.cos(ang)
                py = cy + cr_r * math.sin(ang)
                if i == 0:
                    cr.move_to(px, py)
                else:
                    cr.line_to(px, py)
            cr.close_path()
            grad = cairo.LinearGradient(cx, cy - cr_r, cx, cy + cr_r)
            grad.add_color_stop_rgba(0.0, c1_r, c1_g, c1_b, 0.95)
            grad.add_color_stop_rgba(1.0, c2_r, c2_g, c2_b, 0.88)
            cr.set_source(grad)
            cr.fill_preserve()
            cr.set_line_width(1.2)
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.45)
            cr.stroke()

            # Division numeral or star inside crest
            emblem = "★" if snap.get("is_apex") else str(snap.get("division", "I"))
            cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            cr.set_font_size(11.0 if not snap.get("is_apex") else 13.0)
            ext = cr.text_extents(emblem)
            cr.set_source_rgba(0.06, 0.08, 0.12, 0.95)
            cr.move_to(cx - ext.width / 2.0 - ext.x_bearing, cy + ext.height / 2.0)
            cr.show_text(emblem)

            # Rank title (e.g. VANGUARD II)
            tx = 53.0
            label = str(snap.get("label", "Drifter I")).upper()
            cr.set_font_size(11.0)
            cr.set_source_rgba(c1_r, c1_g, c1_b, 0.98)
            cr.move_to(tx, 22.0)
            cr.show_text(label)

            # RP + Streak subtitle
            rp = int(snap.get("rp", 0))
            streak = int(snap.get("current_streak", 0))
            sub = f"{rp} RP · {streak}d streak" if streak > 0 else f"{rp} RP · 0d streak"
            cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
            cr.set_font_size(9.0)
            cr.set_source_rgba(0.85, 0.90, 0.96, 0.80)
            cr.move_to(tx, 36.0)
            cr.show_text(sub)

            # Slim RP progress bar
            bar_x, bar_y, bar_w, bar_h = tx, 44.0, w - tx - 14.0, 5.0
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.14)
            cr.rectangle(bar_x, bar_y, bar_w, bar_h)
            cr.fill()
            prog = max(0.0, min(1.0, float(snap.get("progress", 0.0))))
            if prog > 0:
                cr.set_source_rgba(c1_r, c1_g, c1_b, 0.92)
                cr.rectangle(bar_x, bar_y, max(3.0, bar_w * prog), bar_h)
                cr.fill()

            return False

    return RankBadgeWindow()
