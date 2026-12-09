"""Phase 3: Open-Meteo Weather module (stdlib-only, offline-resilient, CC BY 4.0)."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from typing import Any

from ..config import AppPaths, read_json_safe, write_json_atomic

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"

WMO_CODES: dict[int, tuple[str, str]] = {
    0: ("Clear sky", "☀"),
    1: ("Mainly clear", "🌤"),
    2: ("Partly cloudy", "⛅"),
    3: ("Overcast", "☁"),
    45: ("Foggy", "🌫"),
    48: ("Rime fog", "🌫"),
    51: ("Light drizzle", "🌦"),
    53: ("Drizzle", "🌦"),
    55: ("Dense drizzle", "🌧"),
    61: ("Light rain", "🌦"),
    63: ("Moderate rain", "🌧"),
    65: ("Heavy rain", "🌧"),
    71: ("Light snow", "🌨"),
    73: ("Snow", "🌨"),
    75: ("Heavy snow", "❄"),
    80: ("Rain showers", "🌦"),
    81: ("Heavy showers", "🌧"),
    82: ("Violent showers", "⛈"),
    95: ("Thunderstorm", "⛈"),
    96: ("Storm with hail", "⛈"),
    99: ("Severe storm", "⛈"),
}


def decode_wmo(code: int) -> tuple[str, str]:
    return WMO_CODES.get(code, ("Unknown", "☁"))


def parse_open_meteo_response(payload: dict[str, Any], city: str) -> dict[str, Any]:
    current = payload.get("current", {})
    hourly = payload.get("hourly", {})

    temp_c = float(current.get("temperature_2m", 0.0))
    feels_c = float(current.get("apparent_temperature", temp_c))
    humidity = int(round(float(current.get("relative_humidity_2m", 0))))
    wind_kmh = float(current.get("wind_speed_10m", 0.0))
    wmo_code = int(current.get("weather_code", -1))
    condition, icon = decode_wmo(wmo_code)

    rain_prob = 0
    probs = hourly.get("precipitation_probability", [])
    if isinstance(probs, list) and probs:
        try:
            rain_prob = int(round(float(probs[0])))
        except (TypeError, ValueError):
            rain_prob = 0

    return {
        "city": city,
        "temp_c": round(temp_c, 1),
        "feels_like_c": round(feels_c, 1),
        "humidity_pct": humidity,
        "rain_prob_pct": rain_prob,
        "wind_kmh": round(wind_kmh, 1),
        "condition": condition,
        "icon": icon,
        "updated_at": datetime.now().strftime("%I:%M %p"),
        "stale": False,
        "attribution": "Open-Meteo (CC BY 4.0)",
    }


def fetch_weather(paths: AppPaths, config: dict[str, Any], timeout_sec: float = 8.0) -> dict[str, Any]:
    loc = config.get("location", {})
    city = str(loc.get("city", "London"))
    lat = float(loc.get("latitude", 51.5072))
    lon = float(loc.get("longitude", -0.1276))
    tz = str(config.get("timezone", "UTC"))

    params = urllib.parse.urlencode(
        {
            "latitude": lat,
            "longitude": lon,
            "current": "temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m",
            "hourly": "precipitation_probability",
            "forecast_hours": 1,
            "timezone": tz,
        }
    )
    req = urllib.request.Request(
        f"{OPEN_METEO_URL}?{params}",
        headers={"User-Agent": "xfce-desktop-dashboard/3.5"},
    )

    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
        normalized = parse_open_meteo_response(raw, city=city)
        write_json_atomic(paths.weather_file, normalized)
        return normalized
    except (OSError, urllib.error.URLError, json.JSONDecodeError, ValueError):
        cached = load_weather(paths, config)
        cached["stale"] = True
        return cached


def load_weather(paths: AppPaths, config: dict[str, Any]) -> dict[str, Any]:
    city = str(config.get("location", {}).get("city", "Jamugurihat"))
    default: dict[str, Any] = {
        "city": city,
        "temp_c": None,
        "feels_like_c": None,
        "humidity_pct": None,
        "rain_prob_pct": None,
        "wind_kmh": None,
        "condition": "Waiting for refresh…",
        "icon": "☁",
        "updated_at": "--:--",
        "stale": True,
        "attribution": "Open-Meteo (CC BY 4.0)",
    }
    return read_json_safe(paths.weather_file, default)
