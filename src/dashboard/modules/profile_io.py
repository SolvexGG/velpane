"""Privacy-scrubbed Theme & Layout Profile Export / Import for Velpane.

Uses a strict allowlist so only shareable visual, layout, motion, sound,
module, and public RSS feed settings are exported or imported. Secrets,
OAuth/MCP tokens, tunnel commands/URLs, personal filesystem paths (vaults,
PYQ folders, media backdrops, stickers), location coordinates, and
monitor-specific window coordinates are never exported and never overwritten
on import.
"""

from __future__ import annotations

import copy
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from ..config import write_json_atomic

PROFILE_FORMAT = "velpane_profile_v1"
MAX_PROFILE_BYTES = 512 * 1024  # 512 KiB safety cap for low-spec systems

_HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")

_THEME_KEYS: dict[str, type | tuple[type, ...]] = {
    "preset": str,
    "bg_color": str,
    "accent_primary": str,
    "accent_secondary": str,
    "border_color": str,
    "text_color": str,
    "opacity": (int, float),
    "corner_radius": (int, float),
    "border_width": (int, float),
    "font_scale": (int, float),
    "rgb_edge_glow": bool,
    "aura_palette": list,
}

_LAYOUT_KEYS: dict[str, type | tuple[type, ...]] = {
    "width": int,
    "padding": int,
    "anchor": str,
    "margin_x": int,
    "margin_y": int,
    "snap_to_edges": bool,
    "snap_distance_px": int,
    "collapsed_sections": list,
    "section_order": list,
}
_VALID_ANCHORS = {"top_right", "top_left", "bottom_right", "bottom_left"}

_EFFECTS_KEYS: dict[str, type | tuple[type, ...]] = {
    "easing": str,
    "anim_style": str,
    "animate_ms": int,
    "neon_sweep": bool,
    "border_glow": bool,
    "glass_sheen": bool,
    "cursor_spotlight": bool,
    "audio_visualizer": bool,
    "audio_visualizer_style": str,
}

_SOUNDS_KEYS: dict[str, type | tuple[type, ...]] = {
    "enabled": bool,
    "pack": str,
    "volume": (int, float),
    "alarm_volume": (int, float),
    "alarm_repeats": int,
    "on_refresh": bool,
    "on_task_check": bool,
    "on_task_add": bool,
}

_AGENDA_KEYS: dict[str, type | tuple[type, ...]] = {
    "carry_over_unfinished": bool,
    "max_visible_tasks": int,
}

_AA_INDEX_KEYS: dict[str, type | tuple[type, ...]] = {
    "cyclic_names": bool,
    "cycle_sec": int,
    "top_n": int,
}

_CUSTOMIZATION_TOP_SCALARS: dict[str, type | tuple[type, ...]] = {
    "performance_profile": str,
    "fps_cap": int,
    "auto_pause_fullscreen": bool,
}

_CUSTOMIZATION_SUBDICTS = (
    "tilt_3d",
    "jelly_physics",
    "water_ripples",
    "backdrop_fx",
    "curves",
    "element_animations",
    "section_styles",
)

# Defensive belt-and-suspenders filter inside nested customization dicts.
_FORBIDDEN_NESTED_KEY_TOKENS = (
    "path",
    "token",
    "secret",
    "password",
    "api_key",
    "auth",
    "vault",
    "dir",
    "tunnel",
)


def _is_valid_type(value: Any, expected: type | tuple[type, ...]) -> bool:
    if expected is int or (isinstance(expected, tuple) and int in expected and bool not in expected):
        if isinstance(value, bool):
            return False
    return isinstance(value, expected)


def _pick_typed(src: dict[str, Any], schema: dict[str, type | tuple[type, ...]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, expected in schema.items():
        if key not in src:
            continue
        val = src[key]
        if not _is_valid_type(val, expected):
            continue
        if isinstance(val, list):
            # Only allow short lists of strings (e.g. aura_palette, section_order)
            cleaned = [str(item) for item in val if isinstance(item, str) and len(item) <= 64]
            out[key] = cleaned[:32]
        else:
            out[key] = copy.deepcopy(val)
    return out


def _sanitize_nested_fx(obj: Any, depth: int = 0) -> Any:
    """Recursively sanitize customization FX sub-trees (primitives/lists/dicts only)."""
    if depth > 4:
        return None
    if isinstance(obj, bool):
        return obj
    if isinstance(obj, (int, float)):
        return obj
    if isinstance(obj, str):
        return obj[:128]
    if isinstance(obj, list):
        items = []
        for item in obj[:16]:
            s = _sanitize_nested_fx(item, depth + 1)
            if s is not None:
                items.append(s)
        return items
    if isinstance(obj, dict):
        clean_dict: dict[str, Any] = {}
        for k, v in obj.items():
            if not isinstance(k, str) or len(k) > 64:
                continue
            kl = k.lower()
            if any(tok in kl for tok in _FORBIDDEN_NESTED_KEY_TOKENS):
                continue
            sv = _sanitize_nested_fx(v, depth + 1)
            if sv is not None:
                clean_dict[k] = sv
        return clean_dict
    return None


def _sanitize_public_feed_url(url: str) -> str | None:
    raw = url.strip()
    if not raw or len(raw) > 512:
        return None
    try:
        parsed = urlparse(raw)
    except ValueError:
        return None
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return None
    if parsed.username or parsed.password:
        return None
    return raw


def _sanitize_news(raw_news: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if isinstance(raw_news.get("max_stories"), int) and not isinstance(raw_news.get("max_stories"), bool):
        out["max_stories"] = max(1, min(20, raw_news["max_stories"]))
    if isinstance(raw_news.get("min_new_articles"), int) and not isinstance(raw_news.get("min_new_articles"), bool):
        out["min_new_articles"] = max(0, min(20, raw_news["min_new_articles"]))
    raw_feeds = raw_news.get("feeds")
    if isinstance(raw_feeds, list):
        clean_feeds: list[dict[str, str]] = []
        for item in raw_feeds[:40]:
            if not isinstance(item, dict):
                continue
            url = _sanitize_public_feed_url(str(item.get("url", "")))
            if not url:
                continue
            name = str(item.get("name", "")).strip()[:80] or "Feed"
            category = str(item.get("category", "")).strip()[:40] or "General"
            clean_feeds.append({"name": name, "category": category, "url": url})
        out["feeds"] = clean_feeds
    return out


def sanitize_profile_settings(raw_settings: dict[str, Any]) -> dict[str, Any]:
    """Return a strictly allowlisted, privacy-scrubbed copy of shareable settings."""
    if not isinstance(raw_settings, dict):
        return {}

    clean: dict[str, Any] = {}

    # 1. Theme
    if isinstance(raw_settings.get("theme"), dict):
        theme = _pick_typed(raw_settings["theme"], _THEME_KEYS)
        if "aura_palette" in theme:
            theme["aura_palette"] = [c for c in theme["aura_palette"] if _HEX_RE.match(c)]
        if theme:
            clean["theme"] = theme

    # 2. Layout (excludes custom_x, custom_y, unlocked_drag, collapsed)
    if isinstance(raw_settings.get("layout"), dict):
        layout = _pick_typed(raw_settings["layout"], _LAYOUT_KEYS)
        if "anchor" in layout and layout["anchor"] not in _VALID_ANCHORS:
            layout.pop("anchor", None)
        if layout:
            clean["layout"] = layout

    # 3. Effects
    if isinstance(raw_settings.get("effects"), dict):
        effects = _pick_typed(raw_settings["effects"], _EFFECTS_KEYS)
        if effects:
            clean["effects"] = effects

    # 4. Sounds
    if isinstance(raw_settings.get("sounds"), dict):
        sounds = _pick_typed(raw_settings["sounds"], _SOUNDS_KEYS)
        if sounds:
            clean["sounds"] = sounds

    # 5. Customization (Motion/FX Studio; strictly excludes media_backdrop & sticker_overlay)
    if isinstance(raw_settings.get("customization"), dict):
        raw_cust = raw_settings["customization"]
        cust = _pick_typed(raw_cust, _CUSTOMIZATION_TOP_SCALARS)
        for sub_key in _CUSTOMIZATION_SUBDICTS:
            if isinstance(raw_cust.get(sub_key), dict):
                sanitized_sub = _sanitize_nested_fx(raw_cust[sub_key])
                if isinstance(sanitized_sub, dict) and sanitized_sub:
                    cust[sub_key] = sanitized_sub
        if cust:
            clean["customization"] = cust

    # 6. Enabled modules
    if isinstance(raw_settings.get("enabled_modules"), list):
        mods = [
            str(m).strip()
            for m in raw_settings["enabled_modules"]
            if isinstance(m, str) and m.strip() and len(m.strip()) <= 48
        ]
        if mods:
            clean["enabled_modules"] = mods[:32]

    # 7. Agenda display prefs
    if isinstance(raw_settings.get("agenda"), dict):
        agenda = _pick_typed(raw_settings["agenda"], _AGENDA_KEYS)
        if agenda:
            clean["agenda"] = agenda

    # 8. AI Index display prefs
    if isinstance(raw_settings.get("aa_index"), dict):
        aa = _pick_typed(raw_settings["aa_index"], _AA_INDEX_KEYS)
        if aa:
            clean["aa_index"] = aa

    # 9. Public RSS news feeds & display counts
    if isinstance(raw_settings.get("news"), dict):
        news = _sanitize_news(raw_settings["news"])
        if news:
            clean["news"] = news

    return clean


def extract_shareable_profile(
    config: dict[str, Any],
    *,
    name: str = "",
) -> dict[str, Any]:
    """Build a privacy-scrubbed, shareable Velpane profile document."""
    preset_name = ""
    if isinstance(config.get("theme"), dict):
        preset_name = str(config["theme"].get("preset", "")).strip()
    profile_name = name.strip() or preset_name or "Velpane Profile"
    settings = sanitize_profile_settings(config)
    return {
        "format": PROFILE_FORMAT,
        "name": profile_name[:80],
        "exported_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "settings": settings,
    }


def _deep_merge_into(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(base)
    for key, val in override.items():
        if isinstance(val, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge_into(result[key], val)
        else:
            result[key] = copy.deepcopy(val)
    return result


def apply_profile_to_config(
    current_config: dict[str, Any],
    profile_payload: dict[str, Any],
) -> tuple[dict[str, Any], str, list[str]]:
    """Validate and merge a profile payload into current_config safely.

    Returns (merged_config, profile_name, updated_section_names).
    Raises ValueError if the payload is not a valid Velpane profile.
    """
    if not isinstance(profile_payload, dict):
        raise ValueError("Profile file must contain a JSON object.")

    fmt = profile_payload.get("format")
    if fmt is not None and fmt != PROFILE_FORMAT:
        raise ValueError(f"Unsupported profile format: {fmt!r}")

    if isinstance(profile_payload.get("settings"), dict):
        raw_settings = profile_payload["settings"]
    else:
        # Allow direct section dict fallback (still strictly allowlisted)
        raw_settings = profile_payload

    clean_settings = sanitize_profile_settings(raw_settings)
    if not clean_settings:
        raise ValueError("No valid Velpane theme or layout settings found in profile.")

    merged = _deep_merge_into(current_config, clean_settings)
    profile_name = str(profile_payload.get("name", "")).strip()
    if not profile_name and isinstance(clean_settings.get("theme"), dict):
        profile_name = str(clean_settings["theme"].get("preset", "")).strip()
    profile_name = profile_name[:80] or "Imported Profile"

    return merged, profile_name, sorted(clean_settings.keys())


def export_profile_file(
    dest: Path,
    config: dict[str, Any],
    *,
    name: str = "",
) -> tuple[Path, list[str]]:
    """Atomically write a privacy-scrubbed Velpane profile JSON file."""
    out_path = dest if dest.suffix.lower() == ".json" else dest.with_suffix(".json")
    profile = extract_shareable_profile(config, name=name)
    write_json_atomic(out_path, profile)
    return out_path, sorted(profile["settings"].keys())


def import_profile_file(
    src: Path,
    current_config: dict[str, Any],
) -> tuple[dict[str, Any], str, list[str]]:
    """Read, validate, and safely merge a Velpane profile JSON file."""
    if not src.exists() or not src.is_file():
        raise ValueError(f"Profile file not found: {src}")
    if src.stat().st_size > MAX_PROFILE_BYTES:
        raise ValueError("Profile file is too large (limit 512 KB).")
    try:
        parsed = json.loads(src.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError(f"Invalid JSON profile: {exc}") from exc
    return apply_profile_to_config(current_config, parsed)
