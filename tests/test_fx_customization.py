"""Tests for Ultra-Customization FX Studio (3D, Jelly, Water Ripples, Procedural Backdrops, Curves & Per-Section CSS)."""

from __future__ import annotations

import math
import tempfile
import unittest
from pathlib import Path

from dashboard.config import AppPaths, load_config
from dashboard.easing import evaluate_easing
from dashboard.fx_engine import (
    BackdropFXRenderer,
    JellyPhysicsEngine,
    PROCEDURAL_BACKDROPS,
    SECTION_STYLE_KEYS,
    Tilt3DEngine,
    WaterRippleEngine,
    build_section_override_css,
    evaluate_cubic_bezier,
    evaluate_custom_curve,
    evaluate_spring_curve,
)


def _dummy_rounded_rect(cr, x: float, y: float, w: float, h: float, r: float) -> None:
    r = max(0.0, min(r, w * 0.5, h * 0.5))
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi * 0.5, 0.0)
    cr.arc(x + w - r, y + h - r, r, 0.0, math.pi * 0.5)
    cr.arc(x + r, y + h - r, r, math.pi * 0.5, math.pi)
    cr.arc(x + r, y + r, r, math.pi, math.pi * 1.5)
    cr.close_path()


class TestFXCustomizationStudio(unittest.TestCase):
    def test_all_heavy_fx_disabled_by_default_for_low_spec(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            paths = AppPaths.detect(Path(td))
            cfg = load_config(paths)
            cust = cfg["customization"]
            self.assertEqual(cust["performance_profile"], "low_spec")
            self.assertFalse(cust["tilt_3d"]["enabled"])
            self.assertFalse(cust["jelly_physics"]["enabled"])
            self.assertFalse(cust["water_ripples"]["enabled"])
            self.assertEqual(cust["backdrop_fx"]["type"], "none")
            self.assertFalse(cust["media_backdrop"]["enabled"])
            self.assertFalse(cust["sticker_overlay"]["enabled"])
            for key, _lbl in SECTION_STYLE_KEYS:
                self.assertIn(key, cust["section_styles"])
                self.assertFalse(cust["section_styles"][key]["enabled"])

    def test_custom_bezier_and_spring_curves(self) -> None:
        self.assertAlmostEqual(evaluate_cubic_bezier(0.0, 0.0, 1.0, 1.0, 0.5), 0.5, places=3)
        # Overshoot curve exceeds 1.0 before settling at 1.0
        peak = max(evaluate_cubic_bezier(0.18, 0.89, 0.32, 1.35, i / 40.0) for i in range(41))
        self.assertGreater(peak, 1.02)
        self.assertEqual(evaluate_cubic_bezier(0.18, 0.89, 0.32, 1.35, 1.0), 1.0)

        # Underdamped spring overshoots 1.0
        sp_peak = max(evaluate_spring_curve(1.0, 220.0, 8.0, i / 50.0) for i in range(51))
        self.assertGreater(sp_peak, 1.05)

        # Easing delegation supports user-defined custom curves
        custom = {"my_curve": {"type": "bezier", "p1": [0.1, 0.9], "p2": [0.2, 1.2]}}
        val = evaluate_easing("my_curve", 0.5, custom_curves=custom)
        self.assertAlmostEqual(val, evaluate_custom_curve(custom["my_curve"], 0.5), places=5)

    def test_jelly_and_water_physics_auto_sleep(self) -> None:
        jelly = JellyPhysicsEngine()
        j_cfg = {"enabled": True, "stiffness": 240.0, "damping": 12.0, "amplitude": 0.14, "ripple_rings": True}
        self.assertFalse(jelly.is_active())
        jelly.impulse(0.6, 0.4, j_cfg)
        self.assertTrue(jelly.is_active())
        # Step until settled -> must auto-sleep (0% idle CPU)
        for _ in range(240):
            if not jelly.step(j_cfg, 0.016):
                break
        self.assertFalse(jelly.is_active())

        water = WaterRippleEngine()
        w_cfg = {"enabled": True, "ripple_strength": 0.8, "wave_speed": 1.2, "damping": 1.2, "caustics": False}
        self.assertFalse(water.is_active(w_cfg))
        water.spawn_ripple(100.0, 120.0, strength=1.0)
        self.assertTrue(water.is_active(w_cfg))
        for _ in range(120):
            if not water.step(w_cfg, 0.02):
                break
        self.assertFalse(water.is_active(w_cfg))

    def test_cairo_rendering_all_7_backdrops_3d_and_water(self) -> None:
        import cairo

        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 360, 480)
        cr = cairo.Context(surf)

        # 3D tilt + extruded depth + specular glare
        tilt = Tilt3DEngine()
        t_cfg = {"enabled": True, "mode": "cursor_tilt", "max_tilt_deg": 18.0, "depth_px": 12.0, "shadow_elevation": 14.0, "specular_glare": True}
        tilt.set_pointer(0.7, -0.5)
        tilt.step(t_cfg, 0.032)
        sx, sy, skx, sky = tilt.get_cairo_matrix_params(t_cfg)
        self.assertLessEqual(sx, 1.0)
        self.assertNotEqual(skx, 0.0)
        tilt.draw_extruded_depth(cr, _dummy_rounded_rect, 20.0, 320.0, 440.0, 16.0, t_cfg, (0.22, 0.74, 0.97), (0.06, 0.07, 0.11))
        tilt.draw_specular_glare(cr, cairo, _dummy_rounded_rect, 20.0, 320.0, 440.0, 16.0, t_cfg)

        # All 7 procedural backdrops render cleanly
        bg = BackdropFXRenderer()
        for fx_key, _lbl in PROCEDURAL_BACKDROPS:
            cfg_fx = {"type": fx_key, "speed": 1.2, "opacity": 0.6, "density": 0.8}
            bg.step(cfg_fx, 0.032)
            bg.draw(cr, cairo, _dummy_rounded_rect, 20.0, 320.0, 440.0, 16.0, cfg_fx, (0.22, 0.74, 0.97), (0.66, 0.33, 0.97))

        # Water ripples + caustics render cleanly
        water = WaterRippleEngine()
        w_cfg = {"enabled": True, "caustics": True, "wave_speed": 1.0, "damping": 1.0}
        water.spawn_ripple(180.0, 220.0, strength=1.0)
        water.step(w_cfg, 0.032)
        water.draw(cr, cairo, _dummy_rounded_rect, 20.0, 320.0, 440.0, 16.0, w_cfg, (0.22, 0.74, 0.97))

    def test_per_section_override_css_valid_gtk3(self) -> None:
        import gi
        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk

        with tempfile.TemporaryDirectory() as td:
            paths = AppPaths.detect(Path(td))
            cfg = load_config(paths)
            for key, _lbl in SECTION_STYLE_KEYS:
                cfg["customization"]["section_styles"][key]["enabled"] = True
            css_str = build_section_override_css(cfg)
            for key, _lbl in SECTION_STYLE_KEYS:
                self.assertIn(f".sec-card-{key}", css_str)
            prov = Gtk.CssProvider()
            parse_errors: list[str] = []
            prov.connect("parsing-error", lambda _p, _sec, err: parse_errors.append(str(err)))
            prov.load_from_data(css_str.encode("utf-8"))
            self.assertEqual(parse_errors, [])


if __name__ == "__main__":
    unittest.main()