"""XDG paths, theme presets, deep-merged config, and atomic hash-checked I/O."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .themes import THEME_PRESETS

DEFAULT_CONFIG: dict[str, Any] = {
    "widget_enabled": True,
    "timezone": "UTC",
    "location": {"city": "London", "latitude": 51.5072, "longitude": -0.1276},
    "enabled_modules": ["weather", "news", "aa_index", "hardware", "agenda"],
    "agenda": {"carry_over_unfinished": True, "max_visible_tasks": 6},
    "aa_index": {"cyclic_names": True, "cycle_sec": 3, "top_n": 10},
    "ai_routing_mode": "auto_best_free",
    "ai_providers": [
        {"id": "gemini", "name": "Google Gemini", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions", "model": "gemini-3.5-flash-lite", "secret_key": "GEMINI_API_KEY", "enabled": True},
        {"id": "nvidia_nim", "name": "NVIDIA NIM", "base_url": "https://integrate.api.nvidia.com/v1/chat/completions", "model": "meta/llama-3.3-70b-instruct", "secret_key": "NVIDIA_API_KEY", "enabled": True},
        {"id": "opencode_zen", "name": "OpenCode Zen", "base_url": "https://opencode.ai/zen/v1/chat/completions", "model": "nemotron-3.5-lightning-free", "secret_key": "OPENCODE_API_KEY", "enabled": True},
        {"id": "openrouter", "name": "OpenRouter", "base_url": "https://openrouter.ai/api/v1/chat/completions", "model": "openrouter/free", "secret_key": "OPENROUTER_API_KEY", "enabled": True}
    ],
    "news": {
        "gemini_model": "gemini-3.5-flash-lite",
        "min_new_articles": 2,
        "max_stories": 5,
        "feeds": [
            {"name": "Ars Technica", "category": "Tech", "url": "https://feeds.arstechnica.com/arstechnica/technology-lab"},
            {"name": "The Verge AI", "category": "AI", "url": "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml"},
            {"name": "ScienceDaily", "category": "Science", "url": "https://www.sciencedaily.com/rss/top/technology.xml"},
            {"name": "NASA Breaking", "category": "Space", "url": "https://www.nasa.gov/rss/dyn/breaking_news.rss"}
        ],
    },
    "intervals_sec": {
        "weather": 1800,
        "news": 1800,
        "hardware": 21600,
        "agenda": 0,
        "sysmon": 60,
        "aa_index": 86400,
    },
    "theme": {
        "preset": "Neon Cyber",
        "bg_color": "#0F131C",
        "accent_primary": "#38BDF8",
        "accent_secondary": "#A855F7",
        "border_color": "#94A3B8",
        "text_color": "#E2E8F0",
        "opacity": 0.86,
        "corner_radius": 16,
        "border_width": 1.2,
        "font_scale": 1.0,
    },
    "layout": {
        "width": 340,
        "padding": 16,
        "anchor": "top_right",
        "monitor_index": None,
        "margin_x": 16,
        "margin_y": 16,
        "custom_x": None,
        "custom_y": None,
        "snap_to_edges": True,
        "snap_distance_px": 22,
        "unlocked_drag": False,
        "collapsed": False,
        "collapsed_sections": [],
        "section_order": [],
    },
    "effects": {
        "easing": "s_curve",
        "anim_style": "fade_slide",
        "animate_ms": 450,
        "neon_sweep": True,
        "border_glow": True,
        "glass_sheen": True,
        "cursor_spotlight": True,
        "audio_visualizer": True,
        "audio_visualizer_style": "prism_perimeter",
    },
    "sounds": {
        "enabled": True,
        "pack": "glass",
        "volume": 0.65,
        "alarm_volume": 1.0,
        "alarm_repeats": 3,
        "on_refresh": True,
        "on_task_check": True,
        "on_task_add": True,
    },
    "updates": {
        "auto_check": True,
        "check_interval_min": 15,
        "repo_url": "https://github.com/SolvexGG/velpane.git",
        "branch": "main",
    },
    "diary": {
        "vault_dir": "",
        "vault_dirs": [],
        "active_vault_dir": "",
        "anchor": "right",
        "width": 420,
        "height": 260,
        "magnetic_snap": True,
        "pos_rx": 1.0,
        "pos_ry": 0.5,
        "agenda_expanded": True,
    },
    "study": {
        "timer_minutes": 45,
        "timer_seconds": 0,
        "focus_manual_active": False,
        "schedule_enabled": True,
        "timetable": {
            "mon": [{"start": "14:00", "end": "20:00"}],
            "tue": [{"start": "16:00", "end": "22:00"}],
            "wed": [{"start": "17:00", "end": "21:00"}],
            "thu": [{"start": "16:00", "end": "22:00"}],
            "fri": [{"start": "16:00", "end": "22:00"}],
            "sat": [{"start": "14:00", "end": "22:00"}],
            "sun": [{"start": "10:00", "end": "20:00"}],
        },
        "allowed_apps": [
            "obsidian",
            "brave",
            "brave-browser",
            "brave-browser-stable",
            "spotify",
            "thunar",
        ],
        "youtube_whitelist": [
            "study", "lecture", "tutorial", "course", "revision", "syllabus",
            "math", "mathematics", "calculus", "algebra", "linear algebra", "geometry",
            "physics", "chemistry", "biology", "science",
            "programming", "computer science", "algorithms", "data structures",
            "engineering", "economics", "history", "documentation",
        ],
        "sync_port": 17420,
        "grace_period_sec": 300,
        "agenda_expanded": True,
        "width": 460,
        "height": 470,
        "magnetic_snap": True,
        "pos_rx": 0.5,
        "pos_ry": 0.5,
        "coaching": {
            "enabled": False,
            "mcp_port": 17421,
            "mcp_auth_token": "",
            "tunnel_provider": "ngrok",
            "tunnel_custom_cmd": "",
            "tunnel_public_url": "",
            "pyq_folder_permission": "ask",
            "pyq_folder_path": "",
            "markdown_output_dir": "",
            "capture_send_mode": "auto",
            "max_daily_review_blocks": 3,
            "weekly_test_day": "sun",
            "weekly_level_up_pct": 80,
            "weekly_remediate_pct": 65,
            "preferred_channels": [],
        },
        "intermission": {
            "enabled": False,
            "volume": 125,
        },
    },
    "customization": {
        "performance_profile": "low_spec",  # low_spec | balanced | high_end
        "fps_cap": 30,
        "auto_pause_fullscreen": True,
        "tilt_3d": {
            "enabled": False,
            "mode": "cursor_tilt",  # cursor_tilt | ambient_float | fixed_angle
            "max_tilt_deg": 14.0,
            "depth_px": 10.0,
            "shadow_elevation": 14.0,
            "specular_glare": True,
            "glare_intensity": 0.22,
            "smoothing": 0.18,
            "float_speed": 0.8,
            "fixed_yaw": -0.45,
            "fixed_pitch": 0.25,
        },
        "jelly_physics": {
            "enabled": False,
            "stiffness": 240.0,
            "damping": 9.5,
            "amplitude": 0.12,
            "ripple_rings": True,
        },
        "water_ripples": {
            "enabled": False,
            "ripple_strength": 0.75,
            "wave_speed": 1.0,
            "damping": 1.0,
            "wake_density": 1.0,
            "caustics": False,
            "tint_color": "",
        },
        "backdrop_fx": {
            "type": "none",  # none | starfield | matrix_rain | aurora_waves | plasma_mesh | floating_particles | cyber_grid | sakura_snow
            "speed": 1.0,
            "opacity": 0.55,
            "density": 0.8,
            "custom_color": "",
        },
        "media_backdrop": {
            "enabled": False,
            "path": "",
            "fit_mode": "cover",  # cover | contain | stretch
            "opacity": 0.55,
            "parallax_px": 0.0,
            "video_fps": 24,
        },
        "sticker_overlay": {
            "enabled": False,
            "path": "",
            "x_pct": 0.85,
            "y_pct": 0.12,
            "scale": 0.35,
            "opacity": 0.90,
            "float_anim": True,
        },
        "curves": {
            "custom_1": {"type": "bezier", "p1": [0.18, 0.89], "p2": [0.32, 1.28]},
            "custom_spring": {"type": "spring", "mass": 1.0, "stiffness": 210.0, "damping": 12.0},
        },
        "element_animations": {
            "entrance": {"curve": "s_curve", "duration_ms": 450, "style": "fade_slide"},
            "section_toggle": {"curve": "expo_out", "duration_ms": 260, "style": "fade"},
            "hover": {"curve": "liquid_glide", "duration_ms": 180, "style": "fade"},
            "jelly_click": {"curve": "jelly_spring", "duration_ms": 520, "style": "bounce_drop"},
            "card_3d": {"curve": "liquid_glide", "duration_ms": 300, "style": "flip_in"},
            "progress_bars": {"curve": "expo_out", "duration_ms": 400, "style": "slide_left"},
            "agenda_check": {"curve": "bouncy_spring", "duration_ms": 320, "style": "zoom_pop"},
        },
        "section_styles": {
            "weather": {"enabled": False, "bg_color": "#0F131C", "bg_opacity": 0.45, "accent_color": "#38BDF8", "text_color": "#E2E8F0", "border_color": "#38BDF8", "border_width": 1.0, "corner_radius": 10, "font_scale": 1.0, "padding": 8, "entry_anim": "inherit", "idle_anim": "none", "curve": "s_curve", "duration_ms": 400},
            "news": {"enabled": False, "bg_color": "#0F131C", "bg_opacity": 0.45, "accent_color": "#A855F7", "text_color": "#E2E8F0", "border_color": "#A855F7", "border_width": 1.0, "corner_radius": 10, "font_scale": 1.0, "padding": 8, "entry_anim": "inherit", "idle_anim": "none", "curve": "s_curve", "duration_ms": 400},
            "hardware": {"enabled": False, "bg_color": "#0F131C", "bg_opacity": 0.45, "accent_color": "#22C55E", "text_color": "#E2E8F0", "border_color": "#22C55E", "border_width": 1.0, "corner_radius": 10, "font_scale": 1.0, "padding": 8, "entry_anim": "inherit", "idle_anim": "none", "curve": "s_curve", "duration_ms": 400},
            "agenda": {"enabled": False, "bg_color": "#0F131C", "bg_opacity": 0.45, "accent_color": "#F59E0B", "text_color": "#E2E8F0", "border_color": "#F59E0B", "border_width": 1.0, "corner_radius": 10, "font_scale": 1.0, "padding": 8, "entry_anim": "inherit", "idle_anim": "none", "curve": "s_curve", "duration_ms": 400},
            "sysmon": {"enabled": False, "bg_color": "#0F131C", "bg_opacity": 0.45, "accent_color": "#38BDF8", "text_color": "#E2E8F0", "border_color": "#38BDF8", "border_width": 1.0, "corner_radius": 10, "font_scale": 1.0, "padding": 8, "entry_anim": "inherit", "idle_anim": "none", "curve": "s_curve", "duration_ms": 400},
            "aa_index": {"enabled": False, "bg_color": "#0F131C", "bg_opacity": 0.45, "accent_color": "#EC4899", "text_color": "#E2E8F0", "border_color": "#EC4899", "border_width": 1.0, "corner_radius": 10, "font_scale": 1.0, "padding": 8, "entry_anim": "inherit", "idle_anim": "none", "curve": "s_curve", "duration_ms": 400},
            "agent": {"enabled": False, "bg_color": "#0F131C", "bg_opacity": 0.45, "accent_color": "#06B6D4", "text_color": "#E2E8F0", "border_color": "#06B6D4", "border_width": 1.0, "corner_radius": 10, "font_scale": 1.0, "padding": 8, "entry_anim": "inherit", "idle_anim": "none", "curve": "s_curve", "duration_ms": 400},
        },
    },
    "roast_agent": {
        "enabled": False,
        "intensity": "savage",
        "challenge_hours": 24,
    },
    "rank": {
        "enabled": False,
        "show_corner_badge": True,
        "ai_dynamic_rp": True,
    },
}


@dataclass(frozen=True)
class AppPaths:
    config_dir: Path
    data_dir: Path
    cache_dir: Path
    runtime_dir: Path
    state_dir: Path | None = None
    app_home: Path | None = None

    def __post_init__(self) -> None:
        if self.state_dir is None:
            xdg_state = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state"))
            object.__setattr__(self, "state_dir", xdg_state / "desktop-dashboard")
        if self.app_home is None:
            xdg_data = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
            object.__setattr__(self, "app_home", xdg_data / "desktop-dashboard-app")

    @classmethod
    def detect(cls, base_override: Path | None = None) -> "AppPaths":
        if base_override is not None:
            return cls(
                config_dir=base_override / "config",
                data_dir=base_override / "data",
                cache_dir=base_override / "cache",
                runtime_dir=base_override / "runtime",
                state_dir=base_override / "state",
                app_home=base_override / "app",
            )

        home = Path.home()
        xdg_config = Path(os.environ.get("XDG_CONFIG_HOME", home / ".config"))
        xdg_data = Path(os.environ.get("XDG_DATA_HOME", home / ".local/share"))
        xdg_cache = Path(os.environ.get("XDG_CACHE_HOME", home / ".cache"))
        xdg_state = Path(os.environ.get("XDG_STATE_HOME", home / ".local/state"))
        xdg_runtime_raw = os.environ.get("XDG_RUNTIME_DIR")
        runtime_base = Path(xdg_runtime_raw) if xdg_runtime_raw else xdg_cache

        return cls(
            config_dir=xdg_config / "desktop-dashboard",
            data_dir=xdg_data / "desktop-dashboard",
            cache_dir=xdg_cache / "desktop-dashboard",
            runtime_dir=runtime_base / "desktop-dashboard",
            state_dir=xdg_state / "desktop-dashboard",
            app_home=xdg_data / "desktop-dashboard-app",
        )

    def ensure_dirs(self) -> None:
        for directory in (
            self.config_dir,
            self.plugins_dir,
            self.data_dir,
            self.cache_dir,
            self.sounds_dir,
            self.runtime_dir,
            self.state_dir,
        ):
            if directory is not None:
                directory.mkdir(parents=True, exist_ok=True)

    @property
    def plugins_dir(self) -> Path:
        return self.config_dir / "plugins"

    @property
    def sounds_dir(self) -> Path:
        return self.cache_dir / "sounds"

    @property
    def config_file(self) -> Path:
        return self.config_dir / "config.json"

    @property
    def state_file(self) -> Path:
        return self.data_dir / "state.json"

    @property
    def weather_file(self) -> Path:
        return self.data_dir / "weather.json"

    @property
    def agenda_file(self) -> Path:
        return self.data_dir / "agenda.json"

    @property
    def study_timer_file(self) -> Path:
        return self.data_dir / "study_timer.json"

    @property
    def study_state_file(self) -> Path:
        return self.data_dir / "study_state.json"

    @property
    def runtime_snapshot_file(self) -> Path:
        return self.runtime_dir / "snapshot.json"

    @property
    def cache_snapshot_file(self) -> Path:
        return self.cache_dir / "snapshot.json"

    @property
    def preview_trigger_file(self) -> Path:
        return self.runtime_dir / "preview.trigger"

    @property
    def update_state_file(self) -> Path:
        assert self.state_dir is not None
        return self.state_dir / "update_state.json"

    @property
    def update_log_file(self) -> Path:
        return self.cache_dir / "update.log"

    @property
    def update_lock_file(self) -> Path:
        return self.runtime_dir / "updater_mgr.lock"


def hex_to_rgb(hex_color: str, fallback: tuple[float, float, float] = (0.06, 0.08, 0.11)) -> tuple[float, float, float]:
    """Convert '#RRGGBB' hex string to normalized (r, g, b) floats in [0.0, 1.0]."""
    cleaned = hex_color.strip().lstrip("#")
    if len(cleaned) != 6:
        return fallback
    try:
        r = int(cleaned[0:2], 16) / 255.0
        g = int(cleaned[2:4], 16) / 255.0
        b = int(cleaned[4:6], 16) / 255.0
        return (r, g, b)
    except ValueError:
        return fallback


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_if_changed_atomic(target: Path, content: str, *, fsync: bool = True) -> bool:
    encoded = content.encode("utf-8")
    target.parent.mkdir(parents=True, exist_ok=True)

    if target.exists():
        try:
            if _sha256_bytes(target.read_bytes()) == _sha256_bytes(encoded):
                return False
        except OSError:
            pass

    fd, tmp_path = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(encoded)
            handle.flush()
            if fsync:
                os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    except OSError:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
    return True


def read_json_safe(path: Path, default: dict[str, Any]) -> dict[str, Any]:
    if not path.exists():
        return copy.deepcopy(default)
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(parsed, dict):
            return parsed
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        pass
    return copy.deepcopy(default)


def write_json_atomic(path: Path, payload: dict[str, Any], *, fsync: bool = True) -> bool:
    serialized = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    return write_if_changed_atomic(path, serialized, fsync=fsync)


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def load_config(paths: AppPaths) -> dict[str, Any]:
    user_cfg = read_json_safe(paths.config_file, {})
    return _deep_merge(DEFAULT_CONFIG, user_cfg)


def save_config(paths: AppPaths, config: dict[str, Any], *, fsync: bool = True) -> bool:
    paths.ensure_dirs()
    return write_json_atomic(paths.config_file, config, fsync=fsync)
