"""Ultra-Customization FX, Physics, Media Backdrop & Custom Animation Curve Engine.

All heavy effects default to disabled (0% idle CPU/RAM on low-spec hardware).
When enabled on higher-end systems, powers:
  - Custom Cubic Bezier (x1, y1, x2, y2) & Spring Physics (mass, stiffness, damping) curves
  - 3D perspective tilt, extruded depth rim, specular glare & parallax shadow
  - Click Jelly / Wobbly spring-and-friction physics (Compiz-inspired, auto-sleeps at rest)
  - Mouse Water Ripples & underwater caustic light webs (auto-sleeps at rest)
  - 7 procedural Cairo backdrop animations (starfield, matrix, aurora, plasma, particles, cyber grid, sakura)
  - Custom Image, Animated GIF (GdkPixbufAnimation), Looping Video (ffmpeg RGBA pipe) & Floating Sticker
  - Per-section independent CSS overrides & per-element animation bindings
"""

from __future__ import annotations

import math
import os
import random
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# 1. Custom Cubic Bezier and Spring Curve Evaluator
# ---------------------------------------------------------------------------

BUILTIN_CURVES: dict[str, dict[str, Any]] = {
    "s_curve": {"type": "bezier", "p1": [0.42, 0.0], "p2": [0.58, 1.0]},
    "expo_out": {"type": "bezier", "p1": [0.16, 1.0], "p2": [0.30, 1.0]},
    "overshoot": {"type": "bezier", "p1": [0.05, 0.90], "p2": [0.10, 1.15]},
    "back_out": {"type": "bezier", "p1": [0.34, 1.56], "p2": [0.64, 1.0]},
    "liquid_glide": {"type": "bezier", "p1": [0.22, 1.0], "p2": [0.36, 1.0]},
    "linear": {"type": "bezier", "p1": [0.0, 0.0], "p2": [1.0, 1.0]},
    "bouncy_spring": {"type": "spring", "mass": 1.0, "stiffness": 180.0, "damping": 12.0},
    "jelly_spring": {"type": "spring", "mass": 1.0, "stiffness": 260.0, "damping": 9.0},
    "snappy_spring": {"type": "spring", "mass": 1.0, "stiffness": 320.0, "damping": 26.0},
}

ELEMENT_ANIMATION_TARGETS: tuple[tuple[str, str], ...] = (
    ("entrance", "Widget Entrance / Refresh"),
    ("section_toggle", "Section Expand / Collapse"),
    ("hover", "Hover & Cursor Spotlight"),
    ("jelly_click", "Click Jelly Deformation"),
    ("card_3d", "3D Perspective Tilt"),
    ("progress_bars", "System & Progress Bars"),
    ("agenda_check", "Agenda Task Check"),
    ("weather", "Section: Weather"),
    ("news", "Section: News"),
    ("hardware", "Section: Hardware"),
    ("agenda", "Section: Tasks"),
    ("sysmon", "Section: System"),
    ("aa_index", "Section: AI Index"),
    ("agent", "Section: Agent"),
)

SECTION_STYLE_KEYS: tuple[tuple[str, str], ...] = (
    ("weather", "Weather"),
    ("news", "News"),
    ("hardware", "Hardware"),
    ("agenda", "Tasks"),
    ("sysmon", "System"),
    ("aa_index", "AI Index"),
    ("agent", "Agent"),
)

PROCEDURAL_BACKDROPS: tuple[tuple[str, str], ...] = (
    ("none", "None"),
    ("starfield", "Starfield"),
    ("matrix_rain", "Matrix Rain"),
    ("aurora_waves", "Aurora Waves"),
    ("plasma_mesh", "Plasma Mesh"),
    ("floating_particles", "Constellation"),
    ("cyber_grid", "Horizon Grid"),
    ("sakura_snow", "Drifting Petals"),
)

ENTRY_ANIMATION_STYLES: tuple[tuple[str, str], ...] = (
    ("inherit", "Inherit Global"),
    ("none", "None"),
    ("fade", "Fade In"),
    ("slide_left", "Slide From Left"),
    ("slide_right", "Slide From Right"),
    ("slide_up", "Slide Up"),
    ("zoom_pop", "Zoom Pop-In"),
    ("bounce_drop", "Bounce Drop"),
    ("flip_in", "3D Flip In"),
)

IDLE_ANIMATION_STYLES: tuple[tuple[str, str], ...] = (
    ("none", "None (Static)"),
    ("gentle_float", "Gentle Levitation Float"),
    ("pulse_glow", "Border Pulse Glow"),
    ("neon_breathe", "Neon Breathing"),
    ("shimmer_sweep", "Holographic Shimmer Sweep"),
)


def _clamp01(t: float) -> float:
    return 0.0 if t <= 0.0 else (1.0 if t >= 1.0 else float(t))


def _hex_to_rgb01(hex_color: str, fallback: tuple[float, float, float] = (0.22, 0.74, 0.97)) -> tuple[float, float, float]:
    s = str(hex_color or "").strip().lstrip("#")
    if len(s) == 6:
        try:
            return (
                int(s[0:2], 16) / 255.0,
                int(s[2:4], 16) / 255.0,
                int(s[4:6], 16) / 255.0,
            )
        except ValueError:
            pass
    return fallback


def evaluate_cubic_bezier(x1: float, y1: float, x2: float, y2: float, t: float) -> float:
    """Evaluate 1D cubic Bezier curve B_y(u) where B_x(u) = t in [0, 1].

    Supports overshoot (y > 1) and anticipation (y < 0).
    """
    x = _clamp01(t)
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    x1 = max(0.0, min(1.0, float(x1)))
    x2 = max(0.0, min(1.0, float(x2)))
    y1 = float(y1)
    y2 = float(y2)

    cx = 3.0 * x1
    bx = 3.0 * (x2 - x1) - cx
    ax = 1.0 - cx - bx

    cy = 3.0 * y1
    by = 3.0 * (y2 - y1) - cy
    ay = 1.0 - cy - by

    def sample_x(u: float) -> float:
        return ((ax * u + bx) * u + cx) * u

    def sample_dx(u: float) -> float:
        return (3.0 * ax * u + 2.0 * bx) * u + cx

    def sample_y(u: float) -> float:
        return ((ay * u + by) * u + cy) * u

    # Newton-Raphson with bisection fallback
    u = x
    for _ in range(8):
        err = sample_x(u) - x
        if abs(err) < 1e-6:
            return sample_y(u)
        dx = sample_dx(u)
        if abs(dx) < 1e-6:
            break
        u = max(0.0, min(1.0, u - err / dx))

    lo, hi = 0.0, 1.0
    u = x
    for _ in range(18):
        val = sample_x(u)
        if abs(val - x) < 1e-6:
            break
        if val < x:
            lo = u
        else:
            hi = u
        u = 0.5 * (lo + hi)
    return sample_y(u)


def evaluate_spring_curve(mass: float, stiffness: float, damping: float, t: float) -> float:
    """Evaluate analytical damped harmonic spring response from 0 -> 1 over normalized t in [0, 1]."""
    x = _clamp01(t)
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    m = max(0.1, float(mass))
    k = max(1.0, float(stiffness))
    c = max(0.1, float(damping))
    w0 = math.sqrt(k / m)
    zeta = c / (2.0 * math.sqrt(k * m))
    # Map normalized t in [0, 1] onto physical settling horizon (~1.2s)
    tau = x * 1.25
    if zeta < 0.999:
        wd = w0 * math.sqrt(max(1e-6, 1.0 - zeta * zeta))
        env = math.exp(-zeta * w0 * tau)
        val = 1.0 - env * (math.cos(wd * tau) + (zeta * w0 / wd) * math.sin(wd * tau))
    elif zeta <= 1.001:
        env = math.exp(-w0 * tau)
        val = 1.0 - env * (1.0 + w0 * tau)
    else:
        sq = math.sqrt(zeta * zeta - 1.0)
        r1 = -w0 * (zeta - sq)
        r2 = -w0 * (zeta + sq)
        val = 1.0 - (r2 * math.exp(r1 * tau) - r1 * math.exp(r2 * tau)) / (r2 - r1)
    return float(val)


def evaluate_custom_curve(curve_spec: dict[str, Any] | None, t: float) -> float:
    """Evaluate either a cubic Bezier or spring curve dict at normalized progress t."""
    if not isinstance(curve_spec, dict):
        return evaluate_cubic_bezier(0.42, 0.0, 0.58, 1.0, t)
    ctype = str(curve_spec.get("type", "bezier")).lower()
    if ctype == "spring":
        return evaluate_spring_curve(
            float(curve_spec.get("mass", 1.0)),
            float(curve_spec.get("stiffness", 180.0)),
            float(curve_spec.get("damping", 14.0)),
            t,
        )
    p1 = curve_spec.get("p1", [0.42, 0.0])
    p2 = curve_spec.get("p2", [0.58, 1.0])
    try:
        return evaluate_cubic_bezier(float(p1[0]), float(p1[1]), float(p2[0]), float(p2[1]), t)
    except (TypeError, ValueError, IndexError):
        return evaluate_cubic_bezier(0.42, 0.0, 0.58, 1.0, t)


def resolve_curve_spec(name: str, custom_curves: dict[str, Any] | None = None) -> dict[str, Any]:
    if isinstance(custom_curves, dict) and name in custom_curves and isinstance(custom_curves[name], dict):
        return custom_curves[name]
    if name in BUILTIN_CURVES:
        return BUILTIN_CURVES[name]
    return BUILTIN_CURVES["s_curve"]


# ---------------------------------------------------------------------------
# 2. 3D Perspective Tilt, Extruded Rim & Specular Glare Engine
# ---------------------------------------------------------------------------

class Tilt3DEngine:
    """Smooth 3D perspective tilt & extruded card depth renderer."""

    def __init__(self) -> None:
        self.rx: float = 0.0  # current pitch (-1..1)
        self.ry: float = 0.0  # current yaw (-1..1)
        self.target_rx: float = 0.0
        self.target_ry: float = 0.0
        self._t0: float = time.monotonic()

    def set_pointer(self, norm_x: float, norm_y: float) -> None:
        """Pointer normalized in [-1, 1] relative to card center."""
        self.target_ry = max(-1.0, min(1.0, float(norm_x)))
        self.target_rx = max(-1.0, min(1.0, float(-norm_y)))

    def clear_pointer(self) -> None:
        self.target_rx = 0.0
        self.target_ry = 0.0

    def step(self, cfg_3d: dict[str, Any], dt: float) -> bool:
        """Advance tilt state. Returns True if redraw is needed."""
        if not bool(cfg_3d.get("enabled", False)):
            if abs(self.rx) > 1e-4 or abs(self.ry) > 1e-4:
                self.rx = 0.0
                self.ry = 0.0
                return True
            return False

        mode = str(cfg_3d.get("mode", "cursor_tilt"))
        if mode == "ambient_float":
            elapsed = time.monotonic() - self._t0
            spd = max(0.1, float(cfg_3d.get("float_speed", 0.8)))
            self.target_ry = math.sin(elapsed * spd) * 0.65
            self.target_rx = math.cos(elapsed * spd * 0.73) * 0.55
        elif mode == "fixed_angle":
            self.target_ry = max(-1.0, min(1.0, float(cfg_3d.get("fixed_yaw", -0.45))))
            self.target_rx = max(-1.0, min(1.0, float(cfg_3d.get("fixed_pitch", 0.25))))

        smooth = max(0.05, min(0.95, float(cfg_3d.get("smoothing", 0.18))))
        alpha = 1.0 - math.pow(1.0 - smooth, max(0.1, dt * 60.0))
        prev_rx, prev_ry = self.rx, self.ry
        self.rx += (self.target_rx - self.rx) * alpha
        self.ry += (self.target_ry - self.ry) * alpha
        if mode == "ambient_float":
            return True
        return abs(self.rx - prev_rx) > 0.0008 or abs(self.ry - prev_ry) > 0.0008

    def get_cairo_matrix_params(self, cfg_3d: dict[str, Any]) -> tuple[float, float, float, float]:
        """Return (scale_x, scale_y, skew_x, skew_y) for Cairo affine 3D approximation."""
        if not bool(cfg_3d.get("enabled", False)):
            return (1.0, 1.0, 0.0, 0.0)
        max_deg = max(0.0, min(35.0, float(cfg_3d.get("max_tilt_deg", 14.0))))
        rad_y = math.radians(self.ry * max_deg)
        rad_x = math.radians(self.rx * max_deg)
        sx = max(0.75, math.cos(rad_y))
        sy = max(0.78, math.cos(rad_x))
        skew_x = math.sin(rad_x) * 0.14
        skew_y = math.sin(rad_y) * 0.14
        return (sx, sy, skew_x, skew_y)

    def draw_extruded_depth(
        self,
        cr: Any,
        rounded_rect_fn: Any,
        pad: float,
        cw: float,
        ch: float,
        radius: float,
        cfg_3d: dict[str, Any],
        accent_rgb: tuple[float, float, float],
        bg_rgb: tuple[float, float, float],
    ) -> None:
        """Draw multi-layer 3D extruded bevel rim & parallax shadow behind the card."""
        if not bool(cfg_3d.get("enabled", False)):
            return
        depth = max(0.0, min(28.0, float(cfg_3d.get("depth_px", 10.0))))
        if depth <= 0.5:
            return
        # Parallax drop shadow
        shadow_elev = max(0.0, min(30.0, float(cfg_3d.get("shadow_elevation", 14.0))))
        if shadow_elev > 0.5:
            sh_dx = -self.ry * shadow_elev
            sh_dy = self.rx * shadow_elev + shadow_elev * 0.35
            cr.save()
            rounded_rect_fn(cr, pad + sh_dx, pad + sh_dy, cw, ch, radius)
            cr.set_source_rgba(0.0, 0.0, 0.0, 0.28)
            cr.fill()
            cr.restore()

        steps = max(2, min(10, int(depth // 1.5)))
        dx_step = (-self.ry * depth) / steps
        dy_step = (self.rx * depth) / steps
        ar, ag, ab = accent_rgb
        br, bg, bb = bg_rgb
        cr.save()
        for i in range(steps, 0, -1):
            frac = i / float(steps)
            ox = dx_step * i
            oy = dy_step * i
            rounded_rect_fn(cr, pad + ox, pad + oy, cw, ch, radius)
            mix = 0.28 * (1.0 - frac) + 0.08
            cr.set_source_rgba(
                br * (1.0 - mix) + ar * mix,
                bg * (1.0 - mix) + ag * mix,
                bb * (1.0 - mix) + ab * mix,
                0.35 * (1.0 - frac * 0.5),
            )
            cr.fill()
        cr.restore()

    def draw_specular_glare(
        self,
        cr: Any,
        cairo_mod: Any,
        rounded_rect_fn: Any,
        pad: float,
        cw: float,
        ch: float,
        radius: float,
        cfg_3d: dict[str, Any],
    ) -> None:
        """Draw moving holographic specular glare across the 3D-tilted glass surface."""
        if not bool(cfg_3d.get("enabled", False)) or not bool(cfg_3d.get("specular_glare", True)):
            return
        intensity = max(0.0, min(1.0, float(cfg_3d.get("glare_intensity", 0.22))))
        if intensity <= 0.01:
            return
        gx = pad + cw * (0.5 + self.ry * 0.45)
        gy = pad + ch * (0.5 - self.rx * 0.45)
        cr.save()
        rounded_rect_fn(cr, pad, pad, cw, ch, radius)
        cr.clip()
        rad = max(cw, ch) * 0.65
        grad = cairo_mod.RadialGradient(gx, gy, 4.0, gx, gy, rad)
        grad.add_color_stop_rgba(0.0, 1.0, 1.0, 1.0, intensity)
        grad.add_color_stop_rgba(0.45, 0.85, 0.94, 1.0, intensity * 0.35)
        grad.add_color_stop_rgba(1.0, 1.0, 1.0, 1.0, 0.0)
        cr.set_source(grad)
        cr.paint()
        cr.restore()


# ---------------------------------------------------------------------------
# 3. Click Jelly Spring Physics Engine
# ---------------------------------------------------------------------------

class JellyPhysicsEngine:
    """Damped spring squash-and-stretch + click wobble deformation. Auto-sleeps at rest."""

    def __init__(self) -> None:
        self.disp_x: float = 0.0
        self.disp_y: float = 0.0
        self.vel_x: float = 0.0
        self.vel_y: float = 0.0
        self.origin_x: float = 0.5
        self.origin_y: float = 0.5
        self.rings: list[dict[str, float]] = []

    def is_active(self) -> bool:
        energy = abs(self.disp_x) + abs(self.disp_y) + abs(self.vel_x) + abs(self.vel_y)
        return energy > 0.002 or bool(self.rings)

    def impulse(self, norm_x: float, norm_y: float, cfg_jelly: dict[str, Any]) -> None:
        if not bool(cfg_jelly.get("enabled", False)):
            return
        amp = max(0.02, min(0.35, float(cfg_jelly.get("amplitude", 0.12))))
        self.origin_x = max(0.0, min(1.0, float(norm_x)))
        self.origin_y = max(0.0, min(1.0, float(norm_y)))
        # Squash inward on click, rebound outward with spring overshoot
        self.vel_x += amp * 9.5 * (1.0 if self.origin_x >= 0.5 else -1.0)
        self.vel_y -= amp * 10.5
        if bool(cfg_jelly.get("ripple_rings", True)):
            self.rings.append({"x": self.origin_x, "y": self.origin_y, "t": 0.0})
            if len(self.rings) > 6:
                self.rings = self.rings[-6:]

    def step(self, cfg_jelly: dict[str, Any], dt: float) -> bool:
        if not bool(cfg_jelly.get("enabled", False)):
            self.disp_x = self.disp_y = self.vel_x = self.vel_y = 0.0
            self.rings.clear()
            return False
        if not self.is_active():
            return False

        dt_c = min(0.05, max(0.004, dt))
        k = max(40.0, min(600.0, float(cfg_jelly.get("stiffness", 240.0))))
        damping = max(2.0, min(40.0, float(cfg_jelly.get("damping", 9.5))))

        # Semi-implicit Euler spring integration
        ax = -k * self.disp_x - damping * self.vel_x
        ay = -k * self.disp_y - damping * self.vel_y
        self.vel_x += ax * dt_c
        self.vel_y += ay * dt_c
        self.disp_x += self.vel_x * dt_c
        self.disp_y += self.vel_y * dt_c

        if abs(self.disp_x) + abs(self.vel_x) < 0.0015:
            self.disp_x = self.vel_x = 0.0
        if abs(self.disp_y) + abs(self.vel_y) < 0.0015:
            self.disp_y = self.vel_y = 0.0

        next_rings: list[dict[str, float]] = []
        for r in self.rings:
            r["t"] += dt_c * 2.2
            if r["t"] < 1.0:
                next_rings.append(r)
        self.rings = next_rings
        return True

    def get_scale_shear(self) -> tuple[float, float, float]:
        """Return (scale_x, scale_y, shear_x) for jelly squash-and-stretch."""
        sx = max(0.86, min(1.14, 1.0 - self.disp_y * 0.45 + abs(self.disp_x) * 0.20))
        sy = max(0.86, min(1.14, 1.0 + self.disp_y * 0.55))
        shear = max(-0.12, min(0.12, self.disp_x * 0.35))
        return (sx, sy, shear)

    def draw_rings(
        self,
        cr: Any,
        rounded_rect_fn: Any,
        pad: float,
        cw: float,
        ch: float,
        radius: float,
        accent_rgb: tuple[float, float, float],
    ) -> None:
        if not self.rings:
            return
        ar, ag, ab = accent_rgb
        cr.save()
        rounded_rect_fn(cr, pad, pad, cw, ch, radius)
        cr.clip()
        max_r = math.hypot(cw, ch) * 0.48
        for r in self.rings:
            p = r["t"]
            rad = 8.0 + max_r * (1.0 - (1.0 - p) ** 2.4)
            alpha = (1.0 - p) * 0.42
            cx = pad + r["x"] * cw
            cy = pad + r["y"] * ch
            cr.arc(cx, cy, rad, 0.0, math.tau)
            cr.set_source_rgba(ar, ag, ab, alpha)
            cr.set_line_width(max(1.0, 3.2 * (1.0 - p)))
            cr.stroke()
        cr.restore()


# ---------------------------------------------------------------------------
# 4. Interactive Mouse Water Ripple & Caustics Engine
# ---------------------------------------------------------------------------

class WaterRippleEngine:
    """Mouse-driven expanding concentric water wave ripples + optional caustics."""

    def __init__(self) -> None:
        self.ripples: list[dict[str, float]] = []
        self._last_spawn_x: float = -999.0
        self._last_spawn_y: float = -999.0
        self._last_spawn_t: float = 0.0
        self._phase: float = 0.0

    def is_active(self, cfg_water: dict[str, Any]) -> bool:
        if not bool(cfg_water.get("enabled", False)):
            return False
        return bool(self.ripples) or bool(cfg_water.get("caustics", False))

    def spawn_ripple(self, x: float, y: float, strength: float = 1.0) -> None:
        self.ripples.append(
            {
                "x": float(x),
                "y": float(y),
                "age": 0.0,
                "strength": max(0.2, min(2.0, float(strength))),
            }
        )
        if len(self.ripples) > 18:
            self.ripples = self.ripples[-18:]

    def on_move(self, x: float, y: float, cfg_water: dict[str, Any]) -> None:
        if not bool(cfg_water.get("enabled", False)):
            return
        now = time.monotonic()
        dist = math.hypot(x - self._last_spawn_x, y - self._last_spawn_y)
        density = max(0.3, min(2.5, float(cfg_water.get("wake_density", 1.0))))
        min_dist = 24.0 / density
        if dist >= min_dist and (now - self._last_spawn_t) >= 0.045:
            self._last_spawn_x = x
            self._last_spawn_y = y
            self._last_spawn_t = now
            self.spawn_ripple(x, y, strength=float(cfg_water.get("ripple_strength", 0.75)))

    def step(self, cfg_water: dict[str, Any], dt: float) -> bool:
        if not bool(cfg_water.get("enabled", False)):
            self.ripples.clear()
            return False
        has_caustics = bool(cfg_water.get("caustics", False))
        if not self.ripples and not has_caustics:
            return False
        dt_c = min(0.05, max(0.004, dt))
        speed = max(0.3, min(3.0, float(cfg_water.get("wave_speed", 1.0))))
        damping = max(0.4, min(2.5, float(cfg_water.get("damping", 1.0))))
        self._phase += dt_c * speed * 1.6
        next_ripples: list[dict[str, float]] = []
        for r in self.ripples:
            r["age"] += dt_c * damping * 0.85
            if r["age"] < 1.0:
                next_ripples.append(r)
        self.ripples = next_ripples
        return True

    def draw(
        self,
        cr: Any,
        cairo_mod: Any,
        rounded_rect_fn: Any,
        pad: float,
        cw: float,
        ch: float,
        radius: float,
        cfg_water: dict[str, Any],
        accent_rgb: tuple[float, float, float],
    ) -> None:
        if not bool(cfg_water.get("enabled", False)):
            return
        has_caustics = bool(cfg_water.get("caustics", False))
        if not self.ripples and not has_caustics:
            return

        tint_hex = str(cfg_water.get("tint_color", "") or "")
        tr, tg, tb = _hex_to_rgb01(tint_hex, fallback=accent_rgb) if tint_hex else accent_rgb
        speed = max(0.3, min(3.0, float(cfg_water.get("wave_speed", 1.0))))

        cr.save()
        rounded_rect_fn(cr, pad, pad, cw, ch, radius)
        cr.clip()

        # Optional subtle underwater caustic light webs
        if has_caustics:
            ph = self._phase
            for idx in range(4):
                cx = pad + cw * (0.2 + 0.22 * idx + 0.08 * math.sin(ph + idx * 1.7))
                cy = pad + ch * (0.25 + 0.18 * (idx % 3) + 0.10 * math.cos(ph * 0.8 + idx * 2.1))
                rad = 55.0 + 25.0 * math.sin(ph * 1.1 + idx)
                g = cairo_mod.RadialGradient(cx, cy, 2.0, cx, cy, rad)
                g.add_color_stop_rgba(0.0, tr, tg, tb, 0.09)
                g.add_color_stop_rgba(0.6, 1.0, 1.0, 1.0, 0.04)
                g.add_color_stop_rgba(1.0, tr, tg, tb, 0.0)
                cr.set_source(g)
                cr.arc(cx, cy, rad, 0.0, math.tau)
                cr.fill()

        # Expanding refractive concentric ripples
        for r in self.ripples:
            age = r["age"]
            s = r["strength"]
            base_r = 6.0 + age * 115.0 * speed
            fade = (1.0 - age) ** 1.6 * min(1.0, s)
            # Outer crest + inner secondary harmonic ring
            for ring_mul, w_mul, a_mul, white_mix in (
                (1.00, 2.2, 0.38, 0.45),
                (0.72, 1.3, 0.22, 0.15),
            ):
                rr = base_r * ring_mul
                if rr < 3.0:
                    continue
                cr.arc(r["x"], r["y"], rr, 0.0, math.tau)
                cr.set_source_rgba(
                    tr * (1.0 - white_mix) + white_mix,
                    tg * (1.0 - white_mix) + white_mix,
                    tb * (1.0 - white_mix) + white_mix,
                    fade * a_mul,
                )
                cr.set_line_width(max(0.7, w_mul * (1.0 - age * 0.55)))
                cr.stroke()

        cr.restore()


# ---------------------------------------------------------------------------
# 5. Procedural Backdrop Effects Renderer (7 Built-In Live Shaders)
# ---------------------------------------------------------------------------

class BackdropFXRenderer:
    """Procedural Cairo animations rendered behind the frosted glass card."""

    def __init__(self) -> None:
        self._t: float = 0.0
        self._ptr_x: float = 0.5
        self._ptr_y: float = 0.5
        rng = random.Random(42)
        self._stars = [
            [rng.uniform(-1.0, 1.0), rng.uniform(-1.0, 1.0), rng.uniform(0.1, 1.0)]
            for _ in range(55)
        ]
        self._particles = [
            [rng.uniform(0.0, 1.0), rng.uniform(0.0, 1.0), rng.uniform(-0.08, 0.08), rng.uniform(-0.08, 0.08), rng.uniform(1.5, 3.6)]
            for _ in range(28)
        ]
        self._drops = [rng.uniform(0.0, 1.0) for _ in range(22)]
        self._petals = [
            [rng.uniform(0.0, 1.0), rng.uniform(0.0, 1.0), rng.uniform(0.05, 0.14), rng.uniform(0.0, math.tau), rng.uniform(3.0, 6.5)]
            for _ in range(24)
        ]

    def set_pointer(self, nx: float, ny: float) -> None:
        self._ptr_x = max(0.0, min(1.0, float(nx)))
        self._ptr_y = max(0.0, min(1.0, float(ny)))

    def is_enabled(self, cfg_fx: dict[str, Any]) -> bool:
        return str(cfg_fx.get("type", "none") or "none").lower() != "none"

    def step(self, cfg_fx: dict[str, Any], dt: float) -> bool:
        if not self.is_enabled(cfg_fx):
            return False
        speed = max(0.1, min(4.0, float(cfg_fx.get("speed", 1.0))))
        dt_s = min(0.06, max(0.004, dt)) * speed
        self._t += dt_s
        fx_type = str(cfg_fx.get("type", "none")).lower()
        if fx_type == "starfield":
            for st in self._stars:
                st[2] -= dt_s * 0.35
                if st[2] <= 0.05:
                    st[2] = 1.0
        elif fx_type == "floating_particles":
            for pt in self._particles:
                pt[0] = (pt[0] + pt[2] * dt_s) % 1.0
                pt[1] = (pt[1] + pt[3] * dt_s) % 1.0
        elif fx_type == "matrix_rain":
            for i in range(len(self._drops)):
                self._drops[i] = (self._drops[i] + dt_s * (0.28 + (i % 5) * 0.07)) % 1.15
        elif fx_type == "sakura_snow":
            for pe in self._petals:
                pe[1] = (pe[1] + pe[2] * dt_s) % 1.05
                pe[0] = (pe[0] + math.sin(self._t * 1.4 + pe[3]) * 0.03 * dt_s) % 1.0
        return True

    def draw(
        self,
        cr: Any,
        cairo_mod: Any,
        rounded_rect_fn: Any,
        pad: float,
        cw: float,
        ch: float,
        radius: float,
        cfg_fx: dict[str, Any],
        a1_rgb: tuple[float, float, float],
        a2_rgb: tuple[float, float, float],
    ) -> None:
        fx_type = str(cfg_fx.get("type", "none") or "none").lower()
        if fx_type == "none":
            return
        opacity = max(0.05, min(1.0, float(cfg_fx.get("opacity", 0.55))))
        density = max(0.3, min(1.0, float(cfg_fx.get("density", 0.8))))
        custom_col = str(cfg_fx.get("custom_color", "") or "")
        c1 = _hex_to_rgb01(custom_col, fallback=a1_rgb) if custom_col else a1_rgb
        c2 = a2_rgb

        cr.save()
        rounded_rect_fn(cr, pad, pad, cw, ch, radius)
        cr.clip()

        if fx_type == "starfield":
            count = max(12, int(len(self._stars) * density))
            cx, cy = pad + cw * (0.5 + (self._ptr_x - 0.5) * 0.15), pad + ch * (0.5 + (self._ptr_y - 0.5) * 0.15)
            for sx, sy, sz in self._stars[:count]:
                px = cx + (sx / sz) * cw * 0.45
                py = cy + (sy / sz) * ch * 0.45
                r = max(0.6, (1.0 - sz) * 2.6)
                a = opacity * (1.0 - sz * 0.7)
                cr.arc(px, py, r, 0.0, math.tau)
                cr.set_source_rgba(0.85 * c1[0] + 0.15, 0.85 * c1[1] + 0.15, 0.85 * c1[2] + 0.15, a)
                cr.fill()

        elif fx_type == "matrix_rain":
            cols = max(8, int(len(self._drops) * density))
            col_w = cw / float(cols)
            glyphs = "01アイウエオカキクケコ7F9A"
            cr.select_font_face("monospace", 0, 0)
            cr.set_font_size(11.0)
            for i in range(cols):
                head_y = pad + self._drops[i] * ch
                x = pad + i * col_w + 3.0
                for trail in range(6):
                    ty = head_y - trail * 13.0
                    if pad <= ty <= pad + ch:
                        a = opacity * max(0.05, 1.0 - trail * 0.16)
                        if trail == 0:
                            cr.set_source_rgba(0.85, 1.0, 0.90, a)
                        else:
                            cr.set_source_rgba(c1[0], c1[1], c1[2], a * 0.8)
                        ch_sym = glyphs[(i * 7 + trail + int(self._t * 6)) % len(glyphs)]
                        cr.move_to(x, ty)
                        cr.show_text(ch_sym)

        elif fx_type == "aurora_waves":
            for band in range(3):
                grad = cairo_mod.LinearGradient(pad, pad, pad + cw, pad + ch)
                col = c1 if band % 2 == 0 else c2
                grad.add_color_stop_rgba(0.0, col[0], col[1], col[2], 0.0)
                grad.add_color_stop_rgba(0.5, col[0], col[1], col[2], opacity * 0.34)
                grad.add_color_stop_rgba(1.0, c2[0], c2[1], c2[2], 0.0)
                cr.set_source(grad)
                base_y = pad + ch * (0.22 + band * 0.25)
                cr.move_to(pad, base_y)
                steps = 16
                for s in range(steps + 1):
                    fx = s / float(steps)
                    x = pad + fx * cw
                    y = base_y + math.sin(fx * 5.0 + self._t * (0.9 + band * 0.3) + band) * 32.0
                    cr.line_to(x, y)
                cr.line_to(pad + cw, pad + ch)
                cr.line_to(pad, pad + ch)
                cr.close_path()
                cr.fill()

        elif fx_type == "plasma_mesh":
            for idx in range(3):
                bx = pad + cw * (0.5 + 0.35 * math.sin(self._t * (0.6 + idx * 0.25) + idx * 2.1))
                by = pad + ch * (0.5 + 0.35 * math.cos(self._t * (0.5 + idx * 0.22) + idx * 1.4))
                col = c1 if idx != 1 else c2
                rad = max(cw, ch) * 0.45
                g = cairo_mod.RadialGradient(bx, by, 4.0, bx, by, rad)
                g.add_color_stop_rgba(0.0, col[0], col[1], col[2], opacity * 0.42)
                g.add_color_stop_rgba(1.0, col[0], col[1], col[2], 0.0)
                cr.set_source(g)
                cr.arc(bx, by, rad, 0.0, math.tau)
                cr.fill()

        elif fx_type == "floating_particles":
            count = max(10, int(len(self._particles) * density))
            pts = [(pad + p[0] * cw, pad + p[1] * ch, p[4]) for p in self._particles[:count]]
            # Constellation connecting lines
            cr.set_line_width(0.8)
            for i in range(len(pts)):
                x1, y1, _ = pts[i]
                for j in range(i + 1, len(pts)):
                    x2, y2, _ = pts[j]
                    d = math.hypot(x2 - x1, y2 - y1)
                    if d < 78.0:
                        cr.set_source_rgba(c1[0], c1[1], c1[2], opacity * 0.32 * (1.0 - d / 78.0))
                        cr.move_to(x1, y1)
                        cr.line_to(x2, y2)
                        cr.stroke()
            for x1, y1, r in pts:
                cr.arc(x1, y1, r, 0.0, math.tau)
                cr.set_source_rgba(c2[0], c2[1], c2[2], opacity * 0.72)
                cr.fill()

        elif fx_type == "cyber_grid":
            horizon_y = pad + ch * 0.42
            cr.set_line_width(1.0)
            # Horizontal perspective lines scrolling toward viewer
            scroll = (self._t * 0.65) % 1.0
            for i in range(10):
                p = ((i + scroll) / 10.0) ** 2.1
                y = horizon_y + p * (pad + ch - horizon_y)
                cr.set_source_rgba(c1[0], c1[1], c1[2], opacity * (0.15 + 0.55 * p))
                cr.move_to(pad, y)
                cr.line_to(pad + cw, y)
                cr.stroke()
            # Converging perspective verticals
            vp_x = pad + cw * 0.5
            for i in range(-5, 6):
                cr.set_source_rgba(c2[0], c2[1], c2[2], opacity * 0.42)
                cr.move_to(vp_x + i * 14.0, horizon_y)
                cr.line_to(vp_x + i * 68.0, pad + ch)
                cr.stroke()

        elif fx_type == "sakura_snow":
            count = max(10, int(len(self._petals) * density))
            for px_n, py_n, _spd, ph, sz in self._petals[:count]:
                x = pad + px_n * cw
                y = pad + py_n * ch
                cr.save()
                cr.translate(x, y)
                cr.rotate(self._t * 0.9 + ph)
                cr.scale(1.0, 0.55)
                cr.arc(0.0, 0.0, sz, 0.0, math.tau)
                cr.set_source_rgba(c1[0], c1[1], c1[2], opacity * 0.68)
                cr.fill()
                cr.restore()

        cr.restore()


# ---------------------------------------------------------------------------
# 6. Custom Media Backdrop (Static Image, Animated GIF, Looping Video) & Sticker
# ---------------------------------------------------------------------------

class MediaBackdropEngine:
    """Renders custom static images, animated GIFs, looping videos (ffmpeg), and floating stickers."""

    def __init__(self) -> None:
        self._loaded_path: str = ""
        self._kind: str = "none"  # none | image | gif | video
        self._static_pixbuf: Any = None
        self._gif_iter: Any = None
        self._gif_next_t: float = 0.0
        self._video_proc: subprocess.Popen[bytes] | None = None
        self._video_thread: threading.Thread | None = None
        self._video_stop = threading.Event()
        self._video_lock = threading.Lock()
        self._video_frame_bytes: bytes | None = None
        self._video_size: tuple[int, int] = (0, 0)
        self._ptr_x: float = 0.5
        self._ptr_y: float = 0.5
        # Sticker state
        self._sticker_path: str = ""
        self._sticker_pixbuf: Any = None
        self._sticker_gif_iter: Any = None
        self._sticker_next_t: float = 0.0
        self._t0: float = time.monotonic()

    def set_pointer(self, nx: float, ny: float) -> None:
        self._ptr_x = max(0.0, min(1.0, float(nx)))
        self._ptr_y = max(0.0, min(1.0, float(ny)))

    def stop(self) -> None:
        """Stop any background ffmpeg video decoder cleanly."""
        self._video_stop.set()
        proc = self._video_proc
        self._video_proc = None
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=0.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        self._video_thread = None
        with self._video_lock:
            self._video_frame_bytes = None
        self._loaded_path = ""
        self._kind = "none"
        self._static_pixbuf = None
        self._gif_iter = None

    def _start_video_pipe(self, path: str, width: int, height: int, fps: int) -> None:
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            return
        w = max(120, min(640, int(width)))
        h = max(120, min(960, int(height)))
        w -= w % 2
        h -= h % 2
        self._video_stop.clear()
        self._video_size = (w, h)
        cmd = [
            ffmpeg,
            "-loglevel", "error",
            "-stream_loop", "-1",
            "-re",
            "-i", path,
            "-an",
            "-vf", f"fps={max(10, min(30, int(fps)))},scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}",
            "-pix_fmt", "bgra",
            "-f", "rawvideo",
            "pipe:1",
        ]
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except OSError:
            return
        self._video_proc = proc
        frame_len = w * h * 4

        def _reader() -> None:
            stdout = proc.stdout
            if stdout is None:
                return
            while not self._video_stop.is_set():
                buf = stdout.read(frame_len)
                if not buf or len(buf) < frame_len:
                    break
                with self._video_lock:
                    self._video_frame_bytes = buf

        th = threading.Thread(target=_reader, daemon=True, name="dashboard-video-fx")
        self._video_thread = th
        th.start()

    def sync_config(self, media_cfg: dict[str, Any], sticker_cfg: dict[str, Any], card_w: int, card_h: int) -> None:
        """Load/unload media & sticker assets only when path or enabled state changes."""
        enabled = bool(media_cfg.get("enabled", False))
        path = str(media_cfg.get("path", "") or "").strip()
        if not enabled or not path or not os.path.isfile(path):
            if self._loaded_path:
                self.stop()
        elif path != self._loaded_path:
            self.stop()
            ext = Path(path).suffix.lower()
            self._loaded_path = path
            if ext in (".mp4", ".webm", ".mkv", ".mov", ".avi"):
                self._kind = "video"
                self._start_video_pipe(path, card_w, card_h, int(media_cfg.get("video_fps", 24)))
            else:
                try:
                    import gi
                    gi.require_version("GdkPixbuf", "2.0")
                    from gi.repository import GdkPixbuf
                    if ext in (".gif", ".webp"):
                        anim = GdkPixbuf.PixbufAnimation.new_from_file(path)
                        if anim.is_static_image():
                            self._kind = "image"
                            self._static_pixbuf = anim.get_static_image()
                        else:
                            self._kind = "gif"
                            self._gif_iter = anim.get_iter(None)
                            self._gif_next_t = time.monotonic() + max(0.03, self._gif_iter.get_delay_time() / 1000.0)
                    else:
                        self._kind = "image"
                        self._static_pixbuf = GdkPixbuf.Pixbuf.new_from_file(path)
                except Exception:
                    self._kind = "none"

        # Sticker sync
        st_enabled = bool(sticker_cfg.get("enabled", False))
        st_path = str(sticker_cfg.get("path", "") or "").strip()
        if not st_enabled or not st_path or not os.path.isfile(st_path):
            self._sticker_path = ""
            self._sticker_pixbuf = None
            self._sticker_gif_iter = None
        elif st_path != self._sticker_path:
            self._sticker_path = st_path
            self._sticker_pixbuf = None
            self._sticker_gif_iter = None
            try:
                import gi
                gi.require_version("GdkPixbuf", "2.0")
                from gi.repository import GdkPixbuf
                if Path(st_path).suffix.lower() in (".gif", ".webp"):
                    anim = GdkPixbuf.PixbufAnimation.new_from_file(st_path)
                    if anim.is_static_image():
                        self._sticker_pixbuf = anim.get_static_image()
                    else:
                        self._sticker_gif_iter = anim.get_iter(None)
                        self._sticker_next_t = time.monotonic() + max(0.03, self._sticker_gif_iter.get_delay_time() / 1000.0)
                else:
                    self._sticker_pixbuf = GdkPixbuf.Pixbuf.new_from_file(st_path)
            except Exception:
                self._sticker_path = ""

    def needs_animation_tick(self, media_cfg: dict[str, Any], sticker_cfg: dict[str, Any]) -> bool:
        if bool(media_cfg.get("enabled", False)) and self._kind in ("gif", "video"):
            return True
        if bool(sticker_cfg.get("enabled", False)) and (
            self._sticker_gif_iter is not None or bool(sticker_cfg.get("float_anim", False))
        ):
            return True
        return False

    def step(self) -> bool:
        changed = False
        now = time.monotonic()
        if self._kind == "gif" and self._gif_iter is not None and now >= self._gif_next_t:
            self._gif_iter.advance(None)
            delay_ms = self._gif_iter.get_delay_time()
            self._gif_next_t = now + max(0.03, (delay_ms if delay_ms > 0 else 80) / 1000.0)
            changed = True
        if self._kind == "video" and self._video_frame_bytes is not None:
            changed = True
        if self._sticker_gif_iter is not None and now >= self._sticker_next_t:
            self._sticker_gif_iter.advance(None)
            delay_ms = self._sticker_gif_iter.get_delay_time()
            self._sticker_next_t = now + max(0.03, (delay_ms if delay_ms > 0 else 80) / 1000.0)
            changed = True
        return changed

    def draw_backdrop(
        self,
        cr: Any,
        cairo_mod: Any,
        gdk_mod: Any,
        rounded_rect_fn: Any,
        pad: float,
        cw: float,
        ch: float,
        radius: float,
        media_cfg: dict[str, Any],
    ) -> None:
        if not bool(media_cfg.get("enabled", False)) or self._kind == "none":
            return
        opacity = max(0.05, min(1.0, float(media_cfg.get("opacity", 0.55))))
        parallax = max(0.0, min(24.0, float(media_cfg.get("parallax_px", 0.0))))
        px_off = (0.5 - self._ptr_x) * parallax
        py_off = (0.5 - self._ptr_y) * parallax

        cr.save()
        rounded_rect_fn(cr, pad, pad, cw, ch, radius)
        cr.clip()

        if self._kind == "video":
            with self._video_lock:
                frame = self._video_frame_bytes
                vw, vh = self._video_size
            if frame and vw > 0 and vh > 0:
                try:
                    buf = bytearray(frame)
                    surf = cairo_mod.ImageSurface.create_for_data(buf, cairo_mod.FORMAT_ARGB32, vw, vh, vw * 4)
                    sx = (cw + parallax * 2.0) / float(vw)
                    sy = (ch + parallax * 2.0) / float(vh)
                    sc = max(sx, sy)
                    cr.translate(pad + px_off - parallax, pad + py_off - parallax)
                    cr.scale(sc, sc)
                    cr.set_source_surface(surf, 0.0, 0.0)
                    cr.paint_with_alpha(opacity)
                except Exception:
                    pass
        else:
            pb = self._gif_iter.get_pixbuf() if (self._kind == "gif" and self._gif_iter is not None) else self._static_pixbuf
            if pb is not None:
                pw, ph = float(pb.get_width()), float(pb.get_height())
                if pw > 0 and ph > 0:
                    fit = str(media_cfg.get("fit_mode", "cover"))
                    if fit == "contain":
                        sc = min(cw / pw, ch / ph)
                        dx = pad + (cw - pw * sc) * 0.5 + px_off
                        dy = pad + (ch - ph * sc) * 0.5 + py_off
                        cr.translate(dx, dy)
                        cr.scale(sc, sc)
                    elif fit == "stretch":
                        cr.translate(pad + px_off, pad + py_off)
                        cr.scale(cw / pw, ch / ph)
                    else:  # cover
                        sc = max((cw + parallax * 2.0) / pw, (ch + parallax * 2.0) / ph)
                        dx = pad + (cw - pw * sc) * 0.5 + px_off
                        dy = pad + (ch - ph * sc) * 0.5 + py_off
                        cr.translate(dx, dy)
                        cr.scale(sc, sc)
                    gdk_mod.cairo_set_source_pixbuf(cr, pb, 0.0, 0.0)
                    cr.paint_with_alpha(opacity)
        cr.restore()

    def draw_sticker(
        self,
        cr: Any,
        gdk_mod: Any,
        rounded_rect_fn: Any,
        pad: float,
        cw: float,
        ch: float,
        radius: float,
        sticker_cfg: dict[str, Any],
    ) -> None:
        if not bool(sticker_cfg.get("enabled", False)):
            return
        pb = self._sticker_gif_iter.get_pixbuf() if self._sticker_gif_iter is not None else self._sticker_pixbuf
        if pb is None:
            return
        pw, ph = float(pb.get_width()), float(pb.get_height())
        if pw <= 0 or ph <= 0:
            return
        scale = max(0.05, min(2.0, float(sticker_cfg.get("scale", 0.35))))
        opacity = max(0.05, min(1.0, float(sticker_cfg.get("opacity", 0.90))))
        x_pct = max(0.0, min(1.0, float(sticker_cfg.get("x_pct", 0.85))))
        y_pct = max(0.0, min(1.0, float(sticker_cfg.get("y_pct", 0.12))))
        float_y = math.sin((time.monotonic() - self._t0) * 2.2) * 5.0 if bool(sticker_cfg.get("float_anim", True)) else 0.0

        draw_w = pw * scale
        draw_h = ph * scale
        dx = pad + x_pct * max(0.0, cw - draw_w)
        dy = pad + y_pct * max(0.0, ch - draw_h) + float_y

        cr.save()
        rounded_rect_fn(cr, pad, pad, cw, ch, radius)
        cr.clip()
        cr.translate(dx, dy)
        cr.scale(scale, scale)
        gdk_mod.cairo_set_source_pixbuf(cr, pb, 0.0, 0.0)
        cr.paint_with_alpha(opacity)
        cr.restore()


# ---------------------------------------------------------------------------
# 7. Per-Section CSS Generator
# ---------------------------------------------------------------------------

def _safe_section_float(val: Any, default: float) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _safe_section_int(val: Any, default: int) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        try:
            return int(float(val))
        except (TypeError, ValueError):
            return default


def _clean_css_hex(val: Any, fallback: str) -> str:
    """Return a safe ``#RRGGBB`` string for CSS interpolation, else *fallback*.

    Section colors are typed into free-text entries in Settings, so intermediate
    strings like ``"#"`` or ``"#12"`` (and any hand-edited config values) must
    never reach the CSS text verbatim.
    """
    s = str(val or "").strip()
    if s and not s.startswith("#") and len(s) == 6:
        s = "#" + s
    if len(s) == 7 and s.startswith("#"):
        try:
            int(s[1:], 16)
            return s.upper()
        except ValueError:
            pass
    return fallback


def build_section_override_css(config: dict[str, Any]) -> str:
    """Generate GTK3-valid CSS overrides for each section with custom styling enabled."""
    if not isinstance(config, dict):
        return ""
    cust = config.get("customization", {})
    if not isinstance(cust, dict):
        return ""
    sec_styles = cust.get("section_styles", {})
    if not isinstance(sec_styles, dict):
        return ""

    blocks: list[str] = []
    for key, _label in SECTION_STYLE_KEYS:
        st = sec_styles.get(key)
        if not isinstance(st, dict) or not bool(st.get("enabled", False)):
            continue
        bg_hex = _clean_css_hex(st.get("bg_color"), "#0F131C")
        bg_op = max(0.0, min(1.0, _safe_section_float(st.get("bg_opacity"), 0.45)))
        br, bg, bb = _hex_to_rgb01(bg_hex, fallback=(0.06, 0.07, 0.11))
        border_hex = _clean_css_hex(st.get("border_color"), "#38BDF8")
        border_w = max(0.0, min(4.0, _safe_section_float(st.get("border_width"), 1.0)))
        radius = max(0, min(24, _safe_section_int(st.get("corner_radius"), 10)))
        pad_px = max(0, min(24, _safe_section_int(st.get("padding"), 8)))
        accent_hex = _clean_css_hex(st.get("accent_color"), "#38BDF8")
        text_hex = _clean_css_hex(st.get("text_color"), "#E2E8F0")
        font_scale = max(0.75, min(1.5, _safe_section_float(st.get("font_scale"), 1.0)))
        base_fs = round(11.0 * font_scale, 1)

        cls = f".sec-card-{key}"
        blocks.append(
            f"""
    {cls} {{
        background-color: rgba({int(br*255)}, {int(bg*255)}, {int(bb*255)}, {bg_op:.2f});
        border: {border_w:.1f}px solid {border_hex};
        border-radius: {radius}px;
        padding: {pad_px}px;
        margin-top: 2px;
        margin-bottom: 2px;
    }}
    {cls} .section-badge {{
        color: {accent_hex};
    }}
    {cls} label {{
        color: {text_hex};
        font-size: {base_fs}px;
    }}"""
        )
    return "\n".join(blocks)
