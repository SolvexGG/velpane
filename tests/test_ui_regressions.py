"""Regression tests for UI bugs found in the widget/settings/overlays audit.

These cover the headlessly-testable paths: CSS generation for the widget and
per-section FX overrides (GTK imports in those modules are lazy), plus the
module-level imports used by click handlers in the agent/settings windows.
"""

from __future__ import annotations

import copy
import shutil
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from dashboard.config import DEFAULT_CONFIG  # noqa: E402
from dashboard.fx_engine import build_section_override_css  # noqa: E402
from dashboard.widget import _build_css, build_draw_cache  # noqa: E402


def _bad_config() -> dict:
    return {
        "theme": {
            "accent_primary": "red; } .evil { color: blue",
            "accent_secondary": "#A855F7",
            "text_color": "not-a-color",
            "font_scale": "abc",
            "corner_radius": "zz",
            "opacity": None,
            "border_width": [],
            "preset": "P",
        },
        "layout": {"padding": "xyz"},
        "effects": {"animate_ms": "soon"},
        "customization": {
            "section_styles": {
                "weather": {
                    "enabled": True,
                    "bg_color": "#0F131C",
                    "border_color": "bad;}evil{",
                    "accent_color": "#12",
                    "text_color": "",
                    "bg_opacity": "abc",
                    "border_width": "wide",
                    "corner_radius": "round",
                    "padding": None,
                    "font_scale": "big",
                }
            }
        },
    }


class TestSectionOverrideCssWiring(unittest.TestCase):
    def test_widget_css_includes_enabled_section_overrides(self) -> None:
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["customization"]["section_styles"]["weather"]["enabled"] = True
        cfg["customization"]["section_styles"]["weather"]["accent_color"] = "#FF0000"
        css = _build_css(cfg).decode("utf-8")
        self.assertIn(".sec-card-weather", css)
        self.assertIn("#FF0000", css)
        # Disabled sections must not emit rules.
        self.assertNotIn(".sec-card-news", css)

    def test_widget_css_omits_overrides_when_all_disabled(self) -> None:
        css = _build_css(copy.deepcopy(DEFAULT_CONFIG)).decode("utf-8")
        self.assertNotIn(".sec-card-", css)

    def test_malformed_config_does_not_crash_or_inject_css(self) -> None:
        css = _build_css(_bad_config()).decode("utf-8")
        self.assertNotIn("evil", css)
        self.assertIn(".sec-card-weather", css)
        cache = build_draw_cache(_bad_config())
        self.assertEqual(cache["radius"], 16.0)
        self.assertEqual(cache["animate_ms"], 450)

    def test_override_css_sanitizes_values(self) -> None:
        out = build_section_override_css(_bad_config())
        self.assertNotIn("evil", out)
        # Fallbacks applied for invalid hex / numbers.
        self.assertIn("#38BDF8", out)
        self.assertIn("#E2E8F0", out)
        self.assertIn(".sec-card-weather", out)


class TestHandlerImportRegressions(unittest.TestCase):
    def test_agent_widget_imports_path_for_power_off(self) -> None:
        import dashboard.agent_widget as agent_widget

        self.assertIs(agent_widget.Path, Path)

    def test_settings_app_imports_shutil_for_xfce_shortcut_bind(self) -> None:
        import dashboard.settings_app as settings_app

        self.assertIs(settings_app.shutil, shutil)


if __name__ == "__main__":
    unittest.main()
