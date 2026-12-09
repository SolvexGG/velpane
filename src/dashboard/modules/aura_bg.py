"""Click-through backing window with 12-zone strip-cropped spectral-contrast & onset-bloom cache.

Decouples the animated Neon Outer Bloom and audio-reactive Prism Perimeter Aura
onto a separate widget-free X11/GTK3 backing window behind DashboardWidget so
that 24 FPS audio reactivity never invalidates or repaints the 50+ foreground
GTK3 widgets (labels, buttons, AABarChart).

Performance & Visual DSP design:
- 1 pre-baked base rim surface (~3.2 px crisp perimeter line = ~2/3 of cursor glow)
  shown subtly while audio is active and fading cleanly to 0 on silence.
- 1 master 14-shell outward-bloom surface sliced into 12 cropped horizontal band
  sub-surfaces (each ~1/6 window height) — giving 12 crisp, independent frequency
  zones (2 FFT bands per zone) while using ~3x LESS RAM and blitting ~3x FEWER
  pixels per frame than full-window zone layers.
- Real-time lateral inhibition (cross-band mean subtraction), spectral dynamics
  expansion, and per-zone spectral-flux onset envelopes so kicks, snares, vocals,
  synths, and hi-hats burst outward independently with zero flat saturation.
"""

from __future__ import annotations

import math
from typing import Any, Callable

NUM_ZONES = 12


def _rounded_rect(cr: Any, x: float, y: float, w: float, h: float, r: float) -> None:
    r = max(0.0, min(r, w / 2.0, h / 2.0))
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2.0, 0.0)
    cr.arc(x + w - r, y + h - r, r, 0.0, math.pi / 2.0)
    cr.arc(x + r, y + h - r, r, math.pi / 2.0, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3.0 * math.pi / 2.0)
    cr.close_path()


def _bake_base_rim_surface(
    cairo: Any,
    w: int,
    h: int,
    pad: float,
    radius: float,
    stops: list[tuple[float, float, float, float]],
) -> Any:
    """Pre-render a sleek ~3.2 px crisp Prism perimeter rim (zero outward bloom)."""
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, max(1, w), max(1, h))
    cr = cairo.Context(surf)
    cr.set_operator(cairo.OPERATOR_SOURCE)
    cr.set_source_rgba(0.0, 0.0, 0.0, 0.0)
    cr.paint()
    cr.set_operator(cairo.OPERATOR_OVER)

    cw = max(20.0, float(w) - 2.0 * pad)
    ch = max(20.0, float(h) - 2.0 * pad)

    core_grad = cairo.LinearGradient(pad, pad + ch, pad, pad)
    for pos, r_c, g_c, b_c in stops:
        core_grad.add_color_stop_rgba(pos, r_c, g_c, b_c, 0.92)
    _rounded_rect(cr, pad - 1.6, pad - 1.6, cw + 3.2, ch + 3.2, radius + 1.0)
    cr.set_line_width(3.2)
    cr.set_source(core_grad)
    cr.stroke()
    return surf


def _bake_master_bloom_surface(
    cairo: Any,
    w: int,
    h: int,
    pad: float,
    radius: float,
    stops: list[tuple[float, float, float, float]],
) -> Any:
    """Pre-render one master 14-shell outward exponential bloom + bright core + hotspots."""
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, max(1, w), max(1, h))
    cr = cairo.Context(surf)
    cr.set_operator(cairo.OPERATOR_SOURCE)
    cr.set_source_rgba(0.0, 0.0, 0.0, 0.0)
    cr.paint()
    cr.set_operator(cairo.OPERATOR_OVER)

    cw = max(20.0, float(w) - 2.0 * pad)
    ch = max(20.0, float(h) - 2.0 * pad)
    max_reach = max(4.0, pad - 3.6)

    # 14 smooth exponential-falloff outer bloom shells strictly inside the 20 px margin
    num_shells = 14
    for k in range(num_shells):
        frac = k / float(num_shells - 1)
        off = 0.8 + frac * (max_reach - 0.8)
        edge_fade = max(0.0, 1.0 - frac) ** 2.1
        falloff = math.exp(-off * 0.17) * edge_fade * 0.60
        if falloff < 0.002:
            continue
        grad = cairo.LinearGradient(pad, pad + ch, pad, pad)
        for pos, r_c, g_c, b_c in stops:
            grad.add_color_stop_rgba(pos, r_c, g_c, b_c, min(1.0, falloff))
        _rounded_rect(
            cr,
            pad - off,
            pad - off,
            cw + 2.0 * off,
            ch + 2.0 * off,
            radius + off * 0.65,
        )
        cr.set_line_width(2.0 + frac * 4.4)
        cr.set_source(grad)
        cr.stroke()

    # Bright core highlight right outside the card edge (~3.6 px visible)
    core_grad = cairo.LinearGradient(pad, pad + ch, pad, pad)
    for pos, r_c, g_c, b_c in stops:
        core_grad.add_color_stop_rgba(pos, r_c, g_c, b_c, 0.98)
    _rounded_rect(cr, pad - 1.8, pad - 1.8, cw + 3.6, ch + 3.6, radius + 1.2)
    cr.set_line_width(3.6)
    cr.set_source(core_grad)
    cr.stroke()

    # Bottom (Sub-Bass/Kick) & Top (Treble/Hi-Hat) radial hotspots
    cx = float(w) * 0.5
    hrad = max(72.0, float(w) * 0.46)
    for hx, hy, rad_px, (hr, hg, hb) in (
        (cx, float(h) - pad, hrad, (0.98, 0.32, 0.46)),
        (cx, pad, hrad * 0.92, (0.99, 0.64, 0.30)),
    ):
        cr.save()
        cr.set_operator(cairo.OPERATOR_ADD)
        rad = cairo.RadialGradient(hx, hy, 2.0, hx, hy, max(24.0, rad_px))
        rad.add_color_stop_rgba(0.0, hr, hg, hb, 0.42)
        rad.add_color_stop_rgba(0.45, hr, hg, hb, 0.16)
        rad.add_color_stop_rgba(1.0, hr, hg, hb, 0.0)
        _rounded_rect(cr, pad - 2.6, pad - 2.6, cw + 5.2, ch + 5.2, radius + 1.8)
        cr.set_line_width(5.6)
        cr.set_source(rad)
        cr.stroke()
        cr.restore()

    return surf


def _slice_zone_surface(
    cairo: Any,
    master_surf: Any,
    w: int,
    h: int,
    zone_idx: int,
    num_zones: int,
) -> tuple[int, Any]:
    """Extract a cropped horizontal strip for zone_idx (0=bottom sub-bass, N-1=top treble)."""
    # Map zone_idx 0 -> bottom (y=h), num_zones-1 -> top (y=0)
    frac_from_bottom = zone_idx / float(max(1, num_zones - 1))
    cy = float(h) * (1.0 - frac_from_bottom)
    half_h = max(24.0, float(h) / float(num_zones - 1) * 1.15)
    y0 = max(0, int(math.floor(cy - half_h)))
    y1 = min(h, int(math.ceil(cy + half_h)))
    sh = max(1, y1 - y0)

    strip = cairo.ImageSurface(cairo.FORMAT_ARGB32, max(1, w), sh)
    cr = cairo.Context(strip)
    cr.set_operator(cairo.OPERATOR_SOURCE)
    cr.set_source_surface(master_surf, 0.0, float(-y0))
    cr.paint()

    # Smooth vertical bell fade inside the cropped strip (pinned at 1.0 on outer top/bottom edges)
    cr.set_operator(cairo.OPERATOR_DEST_IN)
    mgrad = cairo.LinearGradient(0.0, 0.0, 0.0, float(sh))
    peak_pos = max(0.0, min(1.0, (cy - float(y0)) / float(sh)))
    if zone_idx == num_zones - 1:
        # Topmost zone (Treble): full brightness right up to y=0, smooth fade downward
        mgrad.add_color_stop_rgba(0.0, 1.0, 1.0, 1.0, 1.0)
        mgrad.add_color_stop_rgba(0.45, 1.0, 1.0, 1.0, 0.92)
        mgrad.add_color_stop_rgba(1.0, 1.0, 1.0, 1.0, 0.0)
    elif zone_idx == 0:
        # Bottommost zone (Sub-Bass): smooth fade from top of strip, full brightness down to y=h
        mgrad.add_color_stop_rgba(0.0, 1.0, 1.0, 1.0, 0.0)
        mgrad.add_color_stop_rgba(0.55, 1.0, 1.0, 1.0, 0.92)
        mgrad.add_color_stop_rgba(1.0, 1.0, 1.0, 1.0, 1.0)
    else:
        mgrad.add_color_stop_rgba(0.0, 1.0, 1.0, 1.0, 0.0)
        mgrad.add_color_stop_rgba(max(0.05, peak_pos * 0.5), 1.0, 1.0, 1.0, 0.45)
        mgrad.add_color_stop_rgba(peak_pos, 1.0, 1.0, 1.0, 1.0)
        mgrad.add_color_stop_rgba(min(0.95, peak_pos + (1.0 - peak_pos) * 0.5), 1.0, 1.0, 1.0, 0.45)
        mgrad.add_color_stop_rgba(1.0, 1.0, 1.0, 1.0, 0.0)
    cr.set_source(mgrad)
    cr.rectangle(0.0, 0.0, float(w), float(sh))
    cr.fill()
    return (y0, strip)


def build_hollow_border_region(cairo: Any, w: int, h: int, band: int) -> Any:
    """Build a cairo.Region covering ONLY the 4 outer border strips (skipping the hollow interior)."""
    w = max(1, int(w))
    h = max(1, int(h))
    b = max(1, min(int(band), w // 2, h // 2))
    reg = cairo.Region()
    reg.union(cairo.RectangleInt(0, 0, w, b))  # top strip
    reg.union(cairo.RectangleInt(0, max(0, h - b), w, b))  # bottom strip
    mid_h = max(0, h - 2 * b)
    if mid_h > 0:
        reg.union(cairo.RectangleInt(0, b, b, mid_h))  # left strip
        reg.union(cairo.RectangleInt(max(0, w - b), b, b, mid_h))  # right strip
    return reg


def build_aura_surface_cache(
    cairo: Any,
    w: int,
    h: int,
    pad: float,
    radius: float,
    a1_rgb: tuple[float, float, float],
    a2_rgb: tuple[float, float, float],
    rgb_edge_glow: bool,
    aura_stops: list[tuple[float, float, float, float]] | None = None,
) -> dict[str, Any]:
    """Build 1 base rim + 12 strip-cropped frequency-zone bloom surfaces once per resize."""
    if aura_stops and len(aura_stops) >= 2:
        stops = list(aura_stops)
    elif rgb_edge_glow:
        stops = [
            (0.00, 0.96, 0.25, 0.37),
            (0.25, 0.66, 0.33, 0.97),
            (0.50, 0.22, 0.74, 0.97),
            (0.75, 0.20, 0.83, 0.60),
            (1.00, 0.98, 0.57, 0.24),
        ]
    else:
        stops = [
            (0.0, a1_rgb[0], a1_rgb[1], a1_rgb[2]),
            (1.0, a2_rgb[0], a2_rgb[1], a2_rgb[2]),
        ]

    base_rim = _bake_base_rim_surface(cairo, w, h, pad, radius, stops)
    master = _bake_master_bloom_surface(cairo, w, h, pad, radius, stops)
    zones = [_slice_zone_surface(cairo, master, w, h, i, NUM_ZONES) for i in range(NUM_ZONES)]
    return {
        "base_rim": base_rim,
        "zones": zones,
    }


def create_aura_backing_window(
    Gtk: Any,
    Gdk: Any,
    cairo: Any,
    state_provider: Callable[[], dict[str, Any]],
) -> Any:
    """Create a click-through, widget-free backing Gtk.Window for 24 FPS bloom compositing."""

    class AuraBackingWindow(Gtk.Window):
        def __init__(self) -> None:
            super().__init__(type=Gtk.WindowType.TOPLEVEL)
            self.set_title("DesktopDashboardAura")
            self.set_decorated(False)
            self.set_resizable(False)
            self.set_skip_taskbar_hint(True)
            self.set_skip_pager_hint(True)
            self.set_keep_below(True)
            self.set_accept_focus(False)
            self.set_focus_on_map(False)
            self.stick()
            self.set_app_paintable(True)

            screen = self.get_screen()
            visual = screen.get_rgba_visual()
            if visual is not None and screen.is_composited():
                self.set_visual(visual)

            self._cache_key: tuple[Any, ...] | None = None
            self._surfaces: dict[str, Any] = {}
            self._last_geom: tuple[int, int, int, int] | None = None
            self._shown: bool = False
            self._prev_zones: list[float] = [0.0] * NUM_ZONES
            self._flux_env: list[float] = [0.0] * NUM_ZONES
            self._last_drawn_alphas: list[float] = [0.0] * NUM_ZONES
            self._hollow_region_key: tuple[int, int, int] | None = None
            self._hollow_region: Any = None
            self._last_drawn_blend: float = 0.0

            self.connect("realize", self._apply_click_through)
            self.connect("map", self._apply_click_through)
            self.connect("size-allocate", self._apply_click_through)
            self.connect("draw", self._on_draw)

        def _apply_click_through(self, *_args: Any) -> None:
            try:
                self.input_shape_combine_region(cairo.Region())
            except Exception:  # noqa: BLE001
                pass

        def sync_with_main(
            self,
            main_win: Any,
            x: int,
            y: int,
            w: int,
            h: int,
            *,
            visible: bool,
        ) -> None:
            if not visible or w < 24 or h < 24:
                if self._shown:
                    self.hide()
                    self._shown = False
                return
            geom = (int(x), int(y), int(w), int(h))
            if geom != self._last_geom:
                self._last_geom = geom
                self.set_size_request(geom[2], geom[3])
                self.resize(geom[2], geom[3])
                self.move(geom[0], geom[1])
            if not self._shown:
                self.show()
                self._shown = True
                self._apply_click_through()
            main_gw = main_win.get_window()
            aura_gw = self.get_window()
            if main_gw is not None and aura_gw is not None:
                try:
                    aura_gw.restack(main_gw, False)
                except Exception:  # noqa: BLE001
                    pass

        def _ensure_cache(self, w: int, h: int, st: dict[str, Any]) -> None:
            raw_stops = st.get("aura_stops")
            stops_key = tuple(raw_stops) if raw_stops else None
            key = (
                w,
                h,
                round(float(st["pad"]), 1),
                round(float(st["radius"]), 1),
                st["a1_rgb"],
                st["a2_rgb"],
                bool(st["rgb_edge_glow"]),
                stops_key,
            )
            if key == self._cache_key and self._surfaces:
                return
            self._cache_key = key
            self._surfaces = build_aura_surface_cache(
                cairo,
                w,
                h,
                float(st["pad"]),
                float(st["radius"]),
                st["a1_rgb"],
                st["a2_rgb"],
                bool(st["rgb_edge_glow"]),
                aura_stops=list(raw_stops) if raw_stops else None,
            )

        def queue_hollow_redraw(self) -> None:
            """Invalidate ONLY the 4 outer border strips via XDamage/queue_draw_region (~80% less compositor work)."""
            alloc = self.get_allocation()
            w, h = int(alloc.width), int(alloc.height)
            if w < 24 or h < 24:
                return
            st = state_provider()
            band = max(16, int(round(float(st["pad"]) + 6.0)))
            rkey = (w, h, band)
            if rkey != self._hollow_region_key or self._hollow_region is None:
                self._hollow_region_key = rkey
                self._hollow_region = build_hollow_border_region(cairo, w, h, band)
            self.queue_draw_region(self._hollow_region)

        def should_redraw(self) -> bool:
            """Fast pre-check before queuing an X11 redraw: skip if visual delta is imperceptible."""
            st = state_provider()
            perim_active = bool(st["perim_active"])
            if not perim_active:
                if self._last_drawn_blend > 0.005:
                    self._last_drawn_blend = 0.0
                    self._last_drawn_alphas = [0.0] * NUM_ZONES
                    return True
                return False
            blend = max(0.0, min(1.0, float(st["perim_blend"])))
            if abs(blend - self._last_drawn_blend) >= 0.015:
                return True
            bands = st["bands"]
            n = len(bands)
            for i in range(NUM_ZONES):
                b0 = i * 2
                val = ((bands[b0] + bands[b0 + 1]) * 0.5) if n >= b0 + 2 else (bands[b0] if n > b0 else 0.0)
                if abs(val - self._prev_zones[i]) >= 0.012 or self._flux_env[i] >= 0.03:
                    return True
            return False

        def _on_draw(self, widget: Any, cr: Any) -> bool:
            alloc = widget.get_allocation()
            w, h = int(alloc.width), int(alloc.height)
            if w < 24 or h < 24:
                return False

            st = state_provider()
            perim_active = bool(st["perim_active"])
            if not perim_active:
                cr.set_operator(cairo.OPERATOR_SOURCE)
                cr.set_source_rgba(0.0, 0.0, 0.0, 0.0)
                cr.paint()
                self._prev_zones = [0.0] * NUM_ZONES
                self._flux_env = [0.0] * NUM_ZONES
                self._last_drawn_blend = 0.0
                self._last_drawn_alphas = [0.0] * NUM_ZONES
                return False

            self._ensure_cache(w, h, st)
            surfs = self._surfaces
            if not surfs:
                return False

            # Clip strictly to the 4 outer border strips (skips ~80% invisible center pixels behind DashboardWidget)
            band = min(int(float(st["pad"]) + 6.0), min(w, h) // 2)
            cr.new_path()
            cr.rectangle(0.0, 0.0, float(w), float(band))
            cr.rectangle(0.0, float(h - band), float(w), float(band))
            mid_h = max(0.0, float(h - 2 * band))
            if mid_h > 0.0:
                cr.rectangle(0.0, float(band), float(band), mid_h)
                cr.rectangle(float(w - band), float(band), float(band), mid_h)
            cr.clip()

            cr.set_operator(cairo.OPERATOR_SOURCE)
            cr.set_source_rgba(0.0, 0.0, 0.0, 0.0)
            cr.paint()

            blend = max(0.0, min(1.0, float(st["perim_blend"])))
            bands = st["bands"]
            n = len(bands)

            # Map 24 log-spaced FFT bands cleanly onto 12 independent zones (2 bands per zone)
            raw: list[float] = []
            for i in range(NUM_ZONES):
                b0 = i * 2
                b1 = b0 + 2
                if n >= b1:
                    raw.append((bands[b0] + bands[b0 + 1]) * 0.5)
                elif n > b0:
                    raw.append(bands[b0])
                else:
                    raw.append(0.0)

            mean_e = sum(raw) / float(NUM_ZONES)
            max_e = max(max(raw), 0.08)

            # Layer A: Sleek ~3.2 px minimum Prism rim while audio plays (fizzles to 0 on silence)
            cr.set_operator(cairo.OPERATOR_OVER)
            cr.set_source_surface(surfs["base_rim"], 0.0, 0.0)
            cr.paint_with_alpha(0.22 * blend)

            # Layer B: 12 strip-cropped outward-bloom zones with lateral inhibition + onset flux
            cr.set_operator(cairo.OPERATOR_ADD)
            zones = surfs["zones"]
            for idx in range(NUM_ZONES):
                val = raw[idx]
                flux = max(0.0, val - self._prev_zones[idx])
                self._prev_zones[idx] = self._prev_zones[idx] * 0.70 + val * 0.30
                self._flux_env[idx] = max(self._flux_env[idx] * 0.74, min(1.0, flux * 4.2))

                # Spectral dynamics expansion + lateral inhibition keeps all 12 zones sharply separated
                rel = (val / max_e) ** 2.0
                sharpened = max(0.0, val - 0.50 * mean_e) * 1.55
                alpha = min(1.0, (sharpened * 0.60 + rel * val * 0.58 + self._flux_env[idx] * 0.90) * blend)
                self._last_drawn_alphas[idx] = alpha
                if alpha > 0.02:
                    y0, strip_surf = zones[idx]
                    cr.set_source_surface(strip_surf, 0.0, float(y0))
                    cr.paint_with_alpha(alpha)
            self._last_drawn_blend = blend

            return False

    return AuraBackingWindow()
