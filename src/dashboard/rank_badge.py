"""Inline Tactical Rank Crest Widget for the Velpane top chrome bar.

Pure Cairo `Gtk.DrawingArea` integrated directly inside the top bar of the
Velpane main window (no separate floating window; 0 MB extra RAM when disabled).
Uses crisp custom Cairo vector icons (flame & shield) instead of bitmap emoji
so glyphs never degrade to tofu boxes on minimal Linux font stacks.
"""

from __future__ import annotations

import math
from typing import Any

from .config import AppPaths, hex_to_rgb
from .modules.task_rank import build_rank_snapshot


def _draw_vector_flame(cr: Any, cx: float, cy: float, size: float = 4.6) -> None:
    """Draw a crisp minimalist vector flame centered around (cx, cy)."""
    cr.save()
    s = size
    cr.new_sub_path()
    cr.move_to(cx, cy - s * 1.15)
    cr.curve_to(cx + s * 0.95, cy - s * 0.35, cx + s * 0.95, cy + s * 0.70, cx, cy + s * 1.05)
    cr.curve_to(cx - s * 0.95, cy + s * 0.70, cx - s * 0.95, cy - s * 0.35, cx, cy - s * 1.15)
    cr.close_path()
    cr.set_source_rgba(0.96, 0.62, 0.04, 0.95)  # Warm amber
    cr.fill()

    # Inner bright core
    cr.new_sub_path()
    cr.move_to(cx, cy - s * 0.35)
    cr.curve_to(cx + s * 0.42, cy + s * 0.15, cx + s * 0.38, cy + s * 0.68, cx, cy + s * 0.85)
    cr.curve_to(cx - s * 0.38, cy + s * 0.68, cx - s * 0.42, cy + s * 0.15, cx, cy - s * 0.35)
    cr.close_path()
    cr.set_source_rgba(0.99, 0.90, 0.54, 0.95)
    cr.fill()
    cr.restore()


def _draw_vector_shield(cr: Any, cx: float, cy: float, size: float = 4.2) -> None:
    """Draw a crisp minimalist vector shield centered around (cx, cy)."""
    cr.save()
    s = size
    cr.new_sub_path()
    cr.move_to(cx, cy - s)
    cr.line_to(cx + s * 0.85, cy - s * 0.65)
    cr.line_to(cx + s * 0.75, cy + s * 0.25)
    cr.curve_to(cx + s * 0.55, cy + s * 0.75, cx + s * 0.20, cy + s * 0.95, cx, cy + s * 1.05)
    cr.curve_to(cx - s * 0.20, cy + s * 0.95, cx - s * 0.55, cy + s * 0.75, cx - s * 0.75, cy + s * 0.25)
    cr.line_to(cx - s * 0.85, cy - s * 0.65)
    cr.close_path()
    cr.set_source_rgba(0.22, 0.74, 0.97, 0.92)  # Cyber cyan
    cr.fill_preserve()
    cr.set_line_width(0.8)
    cr.set_source_rgba(0.88, 0.96, 1.0, 0.70)
    cr.stroke()
    cr.restore()


def create_inline_rank_widget(paths: AppPaths, config: dict[str, Any]) -> Any:
    """Return a compact Cairo DrawingArea showing the user's Tactical Rank inside the top bar."""
    import cairo
    import gi

    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk

    snap = build_rank_snapshot(paths)
    da = Gtk.DrawingArea()
    # Low minimum width so the Settings width slider (270-520 px) can shrink the widget freely;
    # hexpand=True lets the pill grow smoothly up to 214 px whenever room is available.
    da.set_size_request(96, 34)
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

        # Centered-to-right pill cleanly sized for the top bar
        pill_w = min(w - 2.0, 214.0)
        pill_h = min(h - 2.0, 32.0)
        rx = max(1.0, (w - pill_w) / 2.0)
        ry = (h - pill_h) / 2.0
        rad = pill_h / 2.0

        cr.new_sub_path()
        cr.arc(rx + pill_w - rad, ry + rad, rad, -0.5 * math.pi, 0.0)
        cr.arc(rx + pill_w - rad, ry + pill_h - rad, rad, 0.0, 0.5 * math.pi)
        cr.arc(rx + rad, ry + pill_h - rad, rad, 0.5 * math.pi, math.pi)
        cr.arc(rx + rad, ry + rad, rad, math.pi, 1.5 * math.pi)
        cr.close_path()
        cr.set_source_rgba(bg_r, bg_g, bg_b, 0.58)
        cr.fill_preserve()
        cr.set_line_width(1.0)
        cr.set_source_rgba(c1_r, c1_g, c1_b, 0.52)
        cr.stroke()

        # Hexagonal tactical crest inside left side of pill
        cx = rx + 19.0
        cy = ry + pill_h / 2.0
        cr_r = 11.5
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
        cr.set_line_width(0.9)
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.45)
        cr.stroke()

        emblem = "★" if snap.get("is_apex") else str(snap.get("division", "I"))
        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(8.8 if not snap.get("is_apex") else 10.5)
        ext = cr.text_extents(emblem)
        cr.set_source_rgba(0.06, 0.08, 0.12, 0.95)
        cr.move_to(cx - ext.width / 2.0 - ext.x_bearing, cy + ext.height / 2.0)
        cr.show_text(emblem)

        # Rank title on top-left inside pill
        tx = rx + 36.0
        label = str(snap.get("label", "Drifter I")).upper()
        cr.set_font_size(8.8 if pill_w >= 160.0 else 8.0)
        cr.set_source_rgba(c1_r, c1_g, c1_b, 0.98)
        cr.move_to(tx, ry + 14.0)
        cr.show_text(label)
        lbl_end_x = tx + cr.text_extents(label).width + 6.0

        # Right-aligned vector meta: RP + vector flame streak + optional vector shield
        streak = int(snap.get("current_streak", 0))
        rp = int(snap.get("rp", 0))
        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
        cr.set_font_size(8.0)

        cursor_x = rx + pill_w - 10.0
        text_y = ry + 14.0

        if shields > 0 and cursor_x - 24.0 > lbl_end_x:
            sh_txt = str(shields)
            sh_ext = cr.text_extents(sh_txt)
            cursor_x -= sh_ext.width
            cr.set_source_rgba(0.86, 0.91, 0.96, 0.85)
            cr.move_to(cursor_x, text_y)
            cr.show_text(sh_txt)
            cursor_x -= 6.5
            _draw_vector_shield(cr, cursor_x, text_y - 3.0, size=3.6)
            cursor_x -= 8.0

        if streak > 0 and cursor_x - 28.0 > lbl_end_x:
            st_txt = f"{streak}d"
            st_ext = cr.text_extents(st_txt)
            cursor_x -= st_ext.width
            cr.set_source_rgba(0.86, 0.91, 0.96, 0.85)
            cr.move_to(cursor_x, text_y)
            cr.show_text(st_txt)
            cursor_x -= 6.5
            _draw_vector_flame(cr, cursor_x, text_y - 3.2, size=3.8)
            cursor_x -= 7.5
            if cursor_x - 36.0 > lbl_end_x:
                dot_txt = "·"
                dot_ext = cr.text_extents(dot_txt)
                cursor_x -= dot_ext.width + 2.0
                cr.set_source_rgba(0.58, 0.64, 0.72, 0.85)
                cr.move_to(cursor_x, text_y)
                cr.show_text(dot_txt)
                cursor_x -= 3.0

        rp_txt = f"{rp} RP" if pill_w >= 175.0 else f"{rp}"
        rp_ext = cr.text_extents(rp_txt)
        if cursor_x - rp_ext.width > lbl_end_x:
            cursor_x -= rp_ext.width
            cr.set_source_rgba(0.86, 0.91, 0.96, 0.85)
            cr.move_to(cursor_x, text_y)
            cr.show_text(rp_txt)

        # Slim rounded RP progress bar
        bar_x = tx
        bar_y = ry + 21.5
        bar_w = max(20.0, (rx + pill_w - 10.0) - bar_x)
        bar_h = 3.6
        bar_r = bar_h / 2.0

        def _pill_bar(x0: float, y0: float, bw: float, bh: float) -> None:
            r0 = min(bh / 2.0, bw / 2.0)
            cr.new_sub_path()
            cr.arc(x0 + bw - r0, y0 + r0, r0, -0.5 * math.pi, 0.5 * math.pi)
            cr.arc(x0 + r0, y0 + r0, r0, 0.5 * math.pi, 1.5 * math.pi)
            cr.close_path()

        _pill_bar(bar_x, bar_y, bar_w, bar_h)
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.14)
        cr.fill()
        prog = max(0.0, min(1.0, float(snap.get("progress", 0.0))))
        if prog > 0:
            _pill_bar(bar_x, bar_y, max(4.0, bar_w * prog), bar_h)
            cr.set_source_rgba(c1_r, c1_g, c1_b, 0.94)
            cr.fill()

        return False

    da.connect("draw", _on_draw)
    return da
