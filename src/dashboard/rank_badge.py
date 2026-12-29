"""Inline Tactical Rank Crest Widget for the Velpane main window.

Pure Cairo `Gtk.DrawingArea` integrated directly inside the top-right header
area of the Velpane main window (no separate floating window; 0 MB extra RAM
when disabled).
"""

from __future__ import annotations

import math
from typing import Any

from .config import AppPaths, hex_to_rgb
from .modules.task_rank import build_rank_snapshot


def create_inline_rank_widget(paths: AppPaths, config: dict[str, Any]) -> Any:
    """Return a compact, right-aligned Cairo DrawingArea showing the user's Tactical Rank."""
    import cairo
    import gi

    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk

    snap = build_rank_snapshot(paths)
    da = Gtk.DrawingArea()
    da.set_size_request(232, 36)
    da.set_hexpand(True)

    season_lbl = str(snap.get("season_label", ""))
    days_left = int(snap.get("season_days_remaining", 0))
    apex_target = int(snap.get("apex_threshold", 7200))
    pace_scale = float(snap.get("pace_scale", 1.0))
    lock_txt = " (Locked)" if snap.get("apex_locked") else f" ({pace_scale:.2f}x pace)"
    shields = int(snap.get("streak_shields", 0))
    shields_max = int(snap.get("streak_shields_max", 3))
    tip_lines = [
        f"Tactical Rank: {snap['label']} ({snap['rp']:,} / {apex_target:,} RP{lock_txt})",
        f"Streak: {snap['current_streak']}d ({snap['multiplier']}x RP) · Shields: {shields}/{shields_max}",
    ]
    if season_lbl:
        tip_lines.append(f"Season: {season_lbl} · {days_left}d left · Peak: {snap.get('peak_label', snap['label'])}")
    da.set_tooltip_text("\n".join(tip_lines))

    def _on_draw(widget: Gtk.DrawingArea, cr: cairo.Context) -> bool:
        alloc = widget.get_allocation()
        w = max(1.0, float(alloc.width))
        h = max(1.0, float(alloc.height))

        c1_r, c1_g, c1_b = hex_to_rgb(str(snap.get("color_hex", "#94A3B8")))
        c2_r, c2_g, c2_b = hex_to_rgb(str(snap.get("accent_hex", "#475569")))
        bg_r, bg_g, bg_b = hex_to_rgb(str(config.get("theme", {}).get("bg_color", "#0D111C")))

        # Right-aligned pill occupying up to 236px in the top-right corner of the main window
        pill_w = min(w - 2.0, 236.0)
        pill_h = min(h - 2.0, 34.0)
        rx = w - pill_w - 1.0
        ry = (h - pill_h) / 2.0
        rad = 9.0

        cr.new_sub_path()
        cr.arc(rx + pill_w - rad, ry + rad, rad, -0.5 * math.pi, 0.0)
        cr.arc(rx + pill_w - rad, ry + pill_h - rad, rad, 0.0, 0.5 * math.pi)
        cr.arc(rx + rad, ry + pill_h - rad, rad, 0.5 * math.pi, math.pi)
        cr.arc(rx + rad, ry + rad, rad, math.pi, 1.5 * math.pi)
        cr.close_path()
        cr.set_source_rgba(bg_r, bg_g, bg_b, 0.62)
        cr.fill_preserve()
        cr.set_line_width(1.1)
        cr.set_source_rgba(c1_r, c1_g, c1_b, 0.65)
        cr.stroke()

        # Hexagonal tactical crest inside left side of pill
        cx = rx + 21.0
        cy = ry + pill_h / 2.0
        cr_r = 13.0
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
        grad.add_color_stop_rgba(0.0, c1_r, c1_g, c1_b, 0.96)
        grad.add_color_stop_rgba(1.0, c2_r, c2_g, c2_b, 0.88)
        cr.set_source(grad)
        cr.fill_preserve()
        cr.set_line_width(1.0)
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.45)
        cr.stroke()

        emblem = "★" if snap.get("is_apex") else str(snap.get("division", "I"))
        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(9.5 if not snap.get("is_apex") else 11.5)
        ext = cr.text_extents(emblem)
        cr.set_source_rgba(0.06, 0.08, 0.12, 0.95)
        cr.move_to(cx - ext.width / 2.0 - ext.x_bearing, cy + ext.height / 2.0)
        cr.show_text(emblem)

        # Rank title + compact RP / streak / shield meta on top line
        tx = rx + 41.0
        label = str(snap.get("label", "Drifter I")).upper()
        cr.set_font_size(9.5)
        cr.set_source_rgba(c1_r, c1_g, c1_b, 0.98)
        cr.move_to(tx, ry + 15.0)
        cr.show_text(label)

        streak = int(snap.get("current_streak", 0))
        rp = int(snap.get("rp", 0))
        parts = [f"{rp} RP"]
        if streak > 0:
            parts.append(f"🔥{streak}d")
        if shields > 0:
            parts.append(f"🛡{shields}")
        meta = " · ".join(parts)
        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
        cr.set_font_size(8.2)
        m_ext = cr.text_extents(meta)
        cr.set_source_rgba(0.86, 0.91, 0.96, 0.82)
        cr.move_to(rx + pill_w - m_ext.width - 9.0, ry + 15.0)
        cr.show_text(meta)

        # Slim RP progress bar
        bar_x = tx
        bar_y = ry + 23.0
        bar_w = max(20.0, (rx + pill_w - 9.0) - bar_x)
        bar_h = 4.0
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.14)
        cr.rectangle(bar_x, bar_y, bar_w, bar_h)
        cr.fill()
        prog = max(0.0, min(1.0, float(snap.get("progress", 0.0))))
        if prog > 0:
            cr.set_source_rgba(c1_r, c1_g, c1_b, 0.92)
            cr.rectangle(bar_x, bar_y, max(3.0, bar_w * prog), bar_h)
            cr.fill()

        return False

    da.connect("draw", _on_draw)
    return da
