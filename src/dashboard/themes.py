"""Unified Dynamic Theme Engine & Community Preset Manager.

Powers Main Widget, Audio-Reactive Edge Glow, Settings Studio, Daily Diary Overlay,
and Prism CLI Agent from one shared palette + user/community JSON presets.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

THEME_SCHEMA = "desktop-dashboard-theme-v1"
_HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_MAX_THEME_BYTES = 128 * 1024  # 128 KB safety cap for imported/downloaded JSON

THEME_PRESETS: dict[str, dict[str, Any]] = {
    "Prism Fracture": {
        "bg_color": "#111116",
        "accent_primary": "#F43F5E",
        "accent_secondary": "#38BDF8",
        "border_color": "#52525B",
        "text_color": "#E2E8F0",
        "opacity": 0.87,
        "corner_radius": 16,
        "border_width": 1.3,
        "rgb_edge_glow": True,
        "aura_palette": ["#F43F5E", "#A855F7", "#38BDF8", "#34D399", "#FB923C"],
    },
    "Neon Cyber": {
        "bg_color": "#0F131C",
        "accent_primary": "#38BDF8",
        "accent_secondary": "#A855F7",
        "border_color": "#94A3B8",
        "text_color": "#E2E8F0",
        "opacity": 0.86,
        "corner_radius": 16,
        "border_width": 1.2,
        "rgb_edge_glow": False,
        "aura_palette": ["#38BDF8", "#6366F1", "#A855F7", "#EC4899", "#22D3EE"],
    },
    "Catppuccin Mocha": {
        "bg_color": "#1E1E2E",
        "accent_primary": "#CBA6F7",
        "accent_secondary": "#89B4FA",
        "border_color": "#45475A",
        "text_color": "#CDD6F4",
        "opacity": 0.90,
        "corner_radius": 16,
        "border_width": 1.2,
        "rgb_edge_glow": False,
        "aura_palette": ["#F38BA8", "#CBA6F7", "#89B4FA", "#94E2D5", "#FAB387"],
    },
    "Tokyo Night": {
        "bg_color": "#1A1B26",
        "accent_primary": "#7AA2F7",
        "accent_secondary": "#BB9AF7",
        "border_color": "#414868",
        "text_color": "#C0CAF5",
        "opacity": 0.90,
        "corner_radius": 16,
        "border_width": 1.2,
        "rgb_edge_glow": False,
        "aura_palette": ["#F7768E", "#BB9AF7", "#7AA2F7", "#7DCFFF", "#73DACA"],
    },
    "Nord Frost": {
        "bg_color": "#2E3440",
        "accent_primary": "#88C0D0",
        "accent_secondary": "#81A1C1",
        "border_color": "#4C566A",
        "text_color": "#ECEFF4",
        "opacity": 0.88,
        "corner_radius": 14,
        "border_width": 1.0,
        "rgb_edge_glow": False,
        "aura_palette": ["#8FBCBB", "#88C0D0", "#81A1C1", "#5E81AC", "#B48EAD"],
    },
    "Dracula": {
        "bg_color": "#282A36",
        "accent_primary": "#BD93F9",
        "accent_secondary": "#FF79C6",
        "border_color": "#44475A",
        "text_color": "#F8F8F2",
        "opacity": 0.90,
        "corner_radius": 16,
        "border_width": 1.2,
        "rgb_edge_glow": False,
        "aura_palette": ["#FF79C6", "#BD93F9", "#8BE9FD", "#50FA7B", "#FFB86C"],
    },
    "Gruvbox Dark": {
        "bg_color": "#1D2021",
        "accent_primary": "#FABD2F",
        "accent_secondary": "#FE8019",
        "border_color": "#504945",
        "text_color": "#EBDBB2",
        "opacity": 0.91,
        "corner_radius": 14,
        "border_width": 1.2,
        "rgb_edge_glow": False,
        "aura_palette": ["#FB4934", "#FE8019", "#FABD2F", "#B8BB26", "#8EC07C"],
    },
    "Rosé Pine Moon": {
        "bg_color": "#232136",
        "accent_primary": "#EB6F92",
        "accent_secondary": "#9CCFD8",
        "border_color": "#393552",
        "text_color": "#E0DEF4",
        "opacity": 0.90,
        "corner_radius": 16,
        "border_width": 1.2,
        "rgb_edge_glow": False,
        "aura_palette": ["#EB6F92", "#C4A7E7", "#9CCFD8", "#3E8FB0", "#F6C177"],
    },
    "Obsidian Gold": {
        "bg_color": "#121110",
        "accent_primary": "#F59E0B",
        "accent_secondary": "#FB7185",
        "border_color": "#78716C",
        "text_color": "#FAFAF9",
        "opacity": 0.90,
        "corner_radius": 18,
        "border_width": 1.2,
        "rgb_edge_glow": False,
        "aura_palette": ["#F59E0B", "#FB923C", "#FB7185", "#FBBF24", "#D97706"],
    },
    "Emerald Mint": {
        "bg_color": "#0B1614",
        "accent_primary": "#34D399",
        "accent_secondary": "#2DD4BF",
        "border_color": "#475569",
        "text_color": "#ECFDF5",
        "opacity": 0.85,
        "corner_radius": 16,
        "border_width": 1.0,
        "rgb_edge_glow": False,
        "aura_palette": ["#10B981", "#34D399", "#2DD4BF", "#22D3EE", "#A7F3D0"],
    },
}


def _clean_hex(val: Any, fallback: str) -> str:
    s = str(val or "").strip()
    if s and not s.startswith("#") and len(s) == 6:
        s = "#" + s
    return s.upper() if _HEX_RE.match(s) else fallback.upper()


def _hex_to_rgb255(hex_str: str) -> tuple[int, int, int]:
    h = _clean_hex(hex_str, "#111116").lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _hex_to_rgb01(hex_str: str) -> tuple[float, float, float]:
    r, g, b = _hex_to_rgb255(hex_str)
    return (r / 255.0, g / 255.0, b / 255.0)


def _mix_hex(hex_a: str, hex_b: str, t: float) -> str:
    ra, ga, ba = _hex_to_rgb255(hex_a)
    rb, gb, bb = _hex_to_rgb255(hex_b)
    t = max(0.0, min(1.0, float(t)))
    r = int(round(ra + (rb - ra) * t))
    g = int(round(ga + (gb - ga) * t))
    b = int(round(ba + (bb - ba) * t))
    return f"#{r:02X}{g:02X}{b:02X}"


def rgba_css(hex_str: str, alpha: float) -> str:
    r, g, b = _hex_to_rgb255(hex_str)
    a = max(0.0, min(1.0, float(alpha)))
    return f"rgba({r}, {g}, {b}, {a:.2f})"


def sanitize_theme_dict(raw: dict[str, Any]) -> dict[str, Any]:
    bg = _clean_hex(raw.get("bg_color"), "#0F131C")
    a1 = _clean_hex(raw.get("accent_primary"), "#38BDF8")
    a2 = _clean_hex(raw.get("accent_secondary"), "#A855F7")
    bd = _clean_hex(raw.get("border_color"), "#64748B")
    tx = _clean_hex(raw.get("text_color"), "#E2E8F0")

    def _clamp(v: Any, lo: float, hi: float, default: float) -> float:
        try:
            return max(lo, min(hi, float(v)))
        except (TypeError, ValueError):
            return default

    raw_pal = raw.get("aura_palette")
    palette: list[str] = []
    if isinstance(raw_pal, list):
        for item in raw_pal[:6]:
            s = str(item or "").strip()
            if s and not s.startswith("#") and len(s) == 6:
                s = "#" + s
            if _HEX_RE.match(s):
                palette.append(s.upper())
    if len(palette) < 2:
        mid = _mix_hex(a1, a2, 0.5)
        palette = [a1, mid, a2]

    return {
        "bg_color": bg,
        "accent_primary": a1,
        "accent_secondary": a2,
        "border_color": bd,
        "text_color": tx,
        "opacity": round(_clamp(raw.get("opacity"), 0.25, 1.0, 0.88), 2),
        "corner_radius": int(round(_clamp(raw.get("corner_radius"), 0, 28, 16))),
        "border_width": round(_clamp(raw.get("border_width"), 0.0, 3.0, 1.2), 1),
        "rgb_edge_glow": bool(raw.get("rgb_edge_glow", False)),
        "aura_palette": palette,
    }


def get_aura_stops(theme: dict[str, Any]) -> list[tuple[float, float, float, float]]:
    """Return normalized (pos, r, g, b) color stops for the active theme's audio-reactive glow."""
    raw_pal = theme.get("aura_palette")
    hexes: list[str] = []
    if isinstance(raw_pal, list):
        for item in raw_pal:
            s = str(item or "").strip()
            if _HEX_RE.match(s):
                hexes.append(s.upper())
    if len(hexes) < 2:
        preset_name = str(theme.get("preset", ""))
        if preset_name in THEME_PRESETS and isinstance(THEME_PRESETS[preset_name].get("aura_palette"), list):
            hexes = list(THEME_PRESETS[preset_name]["aura_palette"])
        else:
            a1 = _clean_hex(theme.get("accent_primary"), "#38BDF8")
            a2 = _clean_hex(theme.get("accent_secondary"), "#A855F7")
            hexes = [a1, _mix_hex(a1, a2, 0.5), a2]

    n = len(hexes)
    stops: list[tuple[float, float, float, float]] = []
    for i, hx in enumerate(hexes):
        pos = i / float(max(1, n - 1))
        r, g, b = _hex_to_rgb01(hx)
        stops.append((pos, r, g, b))
    return stops


def derive_surface_colors(theme: dict[str, Any]) -> dict[str, Any]:
    """Derive cohesive UI surfaces for Settings Studio, Daily Diary, and Prism CLI from any theme."""
    bg = _clean_hex(theme.get("bg_color"), "#0F131C")
    a1 = _clean_hex(theme.get("accent_primary"), "#38BDF8")
    a2 = _clean_hex(theme.get("accent_secondary"), "#A855F7")
    bd = _clean_hex(theme.get("border_color"), "#64748B")
    tx = _clean_hex(theme.get("text_color"), "#E2E8F0")

    return {
        "bg": bg,
        "window_bg": _mix_hex(bg, "#000000", 0.22),
        "sidebar_bg": _mix_hex(bg, "#000000", 0.10),
        "card_bg": _mix_hex(bg, "#FFFFFF", 0.05),
        "input_bg": _mix_hex(bg, "#000000", 0.16),
        "btn_bg": _mix_hex(bg, "#FFFFFF", 0.09),
        "btn_hover": _mix_hex(bg, "#FFFFFF", 0.15),
        "trough_bg": _mix_hex(bg, "#FFFFFF", 0.13),
        "accent1": a1,
        "accent2": a2,
        "border": bd,
        "text": tx,
        "muted": _mix_hex(tx, bg, 0.45),
        "bg_rgb": _hex_to_rgb01(bg),
        "a1_rgb": _hex_to_rgb01(a1),
        "a2_rgb": _hex_to_rgb01(a2),
        "bd_rgb": _hex_to_rgb01(bd),
    }


def themes_dir(paths: Any) -> Path:
    d = Path(paths.config_dir) / "themes"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _slugify_theme_name(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    return slug or "custom-theme"


def list_user_presets(paths: Any) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    tdir = Path(paths.config_dir) / "themes"
    if not tdir.is_dir():
        return out
    for fp in sorted(tdir.glob("*.json")):
        try:
            data = json.loads(fp.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                continue
            name = str(data.get("name", "")).strip() or fp.stem.replace("-", " ").title()
            raw_theme = data.get("theme") if isinstance(data.get("theme"), dict) else data
            out[name] = sanitize_theme_dict(raw_theme)
        except (OSError, json.JSONDecodeError, ValueError):
            continue
    return out


def list_all_presets(paths: Any) -> dict[str, dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    for k, v in THEME_PRESETS.items():
        merged[k] = sanitize_theme_dict(v)
    for k, v in list_user_presets(paths).items():
        merged[k] = v
    return merged


def build_theme_payload(name: str, theme: dict[str, Any], author: str = "") -> dict[str, Any]:
    return {
        "schema": THEME_SCHEMA,
        "name": name.strip() or "Custom Theme",
        "author": author.strip() or "User",
        "theme": sanitize_theme_dict(theme),
    }


def save_user_preset(paths: Any, name: str, theme: dict[str, Any], author: str = "") -> Path:
    clean_name = name.strip() or "Custom Theme"
    dest = themes_dir(paths) / f"{_slugify_theme_name(clean_name)}.json"
    payload = build_theme_payload(clean_name, theme, author=author)
    dest.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return dest


def delete_user_preset(paths: Any, name: str) -> bool:
    if name in THEME_PRESETS:
        return False
    tdir = Path(paths.config_dir) / "themes"
    if not tdir.is_dir():
        return False
    target = tdir / f"{_slugify_theme_name(name)}.json"
    if target.exists():
        target.unlink()
        return True
    for fp in tdir.glob("*.json"):
        try:
            data = json.loads(fp.read_text(encoding="utf-8"))
            if isinstance(data, dict) and str(data.get("name", "")).strip() == name:
                fp.unlink()
                return True
        except (OSError, json.JSONDecodeError):
            continue
    return False


def export_theme_preset(dest_path: Path, name: str, theme: dict[str, Any], author: str = "") -> Path:
    dest = Path(dest_path)
    if dest.suffix.lower() != ".json":
        dest = dest.with_suffix(".json")
    payload = build_theme_payload(name, theme, author=author)
    dest.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return dest


def parse_theme_json_bytes(raw_bytes: bytes, fallback_name: str = "Imported Theme") -> tuple[str, dict[str, Any], str]:
    if len(raw_bytes) > _MAX_THEME_BYTES:
        raise ValueError("Theme file exceeds 128 KB size limit.")
    data = json.loads(raw_bytes.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Theme JSON must be an object.")
    raw_theme = data.get("theme") if isinstance(data.get("theme"), dict) else data
    if not any(k in raw_theme for k in ("bg_color", "accent_primary", "accent_secondary", "aura_palette")):
        raise ValueError("JSON does not contain valid desktop-dashboard theme color fields.")
    name = str(data.get("name", "")).strip() or fallback_name
    author = str(data.get("author", "")).strip() or "Community"
    return name, sanitize_theme_dict(raw_theme), author


def import_theme_preset(paths: Any, src_path: Path) -> tuple[str, dict[str, Any]]:
    fp = Path(src_path)
    raw_bytes = fp.read_bytes()
    name, clean_theme, author = parse_theme_json_bytes(raw_bytes, fallback_name=fp.stem.replace("-", " ").title())
    save_user_preset(paths, name, clean_theme, author=author)
    return name, clean_theme


def download_theme_preset(paths: Any, url: str) -> tuple[str, dict[str, Any]]:
    clean_url = url.strip()
    parsed = urllib.parse.urlparse(clean_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("Enter a valid http:// or https:// URL to a theme .json file.")
    req = urllib.request.Request(clean_url, headers={"User-Agent": "DesktopDashboard-ThemeInstaller/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=10.0) as resp:
            raw_bytes = resp.read(_MAX_THEME_BYTES + 1)
    except (urllib.error.URLError, OSError) as exc:
        raise ValueError(f"Download failed: {exc}") from exc
    fallback = Path(parsed.path).stem.replace("-", " ").title() or "Downloaded Theme"
    name, clean_theme, author = parse_theme_json_bytes(raw_bytes, fallback_name=fallback)
    save_user_preset(paths, name, clean_theme, author=author)
    return name, clean_theme
