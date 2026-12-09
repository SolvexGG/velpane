import tempfile
import unittest
from pathlib import Path

from dashboard.config import AppPaths
from dashboard.themes import (
    THEME_PRESETS,
    delete_user_preset,
    derive_surface_colors,
    download_theme_preset,
    export_theme_preset,
    get_aura_stops,
    import_theme_preset,
    list_all_presets,
    save_user_preset,
)


class TestThemes(unittest.TestCase):
    def test_curated_presets_and_aura_stops(self) -> None:
        for expected in ("Prism Fracture", "Catppuccin Mocha", "Tokyo Night", "Nord Frost", "Dracula", "Gruvbox Dark", "Rosé Pine Moon"):
            self.assertIn(expected, THEME_PRESETS)
            stops = get_aura_stops(THEME_PRESETS[expected])
            self.assertGreaterEqual(len(stops), 3)
            surf = derive_surface_colors(THEME_PRESETS[expected])
            self.assertTrue(surf["window_bg"].startswith("#"))

    def test_custom_color_aura_stops_without_prism_fallback(self) -> None:
        stops = get_aura_stops({"preset": "Custom", "accent_primary": "#112233", "accent_secondary": "#445566"})
        self.assertEqual(len(stops), 3)
        self.assertAlmostEqual(stops[0][1], 0x11 / 255.0, places=3)
        self.assertAlmostEqual(stops[-1][3], 0x66 / 255.0, places=3)

    def test_save_export_import_delete_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            paths = AppPaths(config_dir=p / "cfg", data_dir=p / "data", cache_dir=p / "cache", runtime_dir=p / "run")
            paths.ensure_dirs()
            custom = {
                "bg_color": "#101418",
                "accent_primary": "#FF66AA",
                "accent_secondary": "#22CCFF",
                "border_color": "#334455",
                "text_color": "#EEEEEE",
                "opacity": 0.9,
                "corner_radius": 14,
                "border_width": 1.2,
                "aura_palette": ["#FF66AA", "#AA44FF", "#22CCFF"],
            }
            save_user_preset(paths, "Midnight Neon", custom, author="Tester")
            all_p = list_all_presets(paths)
            self.assertIn("Midnight Neon", all_p)
            self.assertEqual(all_p["Midnight Neon"]["accent_primary"], "#FF66AA")

            exported = export_theme_preset(p / "shared.json", "Shared Glow", custom, author="Community")
            name, imported = import_theme_preset(paths, exported)
            self.assertEqual(name, "Shared Glow")
            self.assertEqual(imported["aura_palette"], ["#FF66AA", "#AA44FF", "#22CCFF"])

            self.assertTrue(delete_user_preset(paths, "Midnight Neon"))
            self.assertFalse(delete_user_preset(paths, "Tokyo Night"))

    def test_download_rejects_bad_scheme(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            paths = AppPaths(config_dir=p / "cfg", data_dir=p / "data", cache_dir=p / "cache", runtime_dir=p / "run")
            with self.assertRaises(ValueError):
                download_theme_preset(paths, "file:///etc/passwd")


if __name__ == "__main__":
    unittest.main()
