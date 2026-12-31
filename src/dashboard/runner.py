"""Short-lived background updater producing unified RAM-backed snapshot.json."""

from __future__ import annotations

import argparse
import concurrent.futures
import fcntl
import logging
from logging.handlers import RotatingFileHandler
import socket
import sys
import time
from datetime import datetime
from typing import Any

from .config import AppPaths, load_config, read_json_safe, write_json_atomic
from .modules.aa_index import fetch_aa_index, load_aa_index
from .modules.agenda import build_agenda_snapshot
from .modules.hardware import build_hardware_snapshot, fetch_hardware_prices
from .modules.news import fetch_news, load_news
from .modules.sysmon import read_system_stats
from .modules.weather import fetch_weather, load_weather
from .plugins import discover_plugins


def _configure_logging(paths: AppPaths) -> logging.Logger:
    logger = logging.getLogger("desktop_dashboard")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    handler = RotatingFileHandler(
        paths.cache_dir / "updater.log",
        maxBytes=256_000,
        backupCount=2,
        encoding="utf-8",
    )
    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    logger.addHandler(handler)
    return logger



def is_online(timeout_sec: float = 2.0) -> bool:
    """Fast TCP reachability check (no ICMP/ping needed) so offline runs exit in milliseconds."""
    for host, port in (("1.1.1.1", 443), ("8.8.8.8", 443)):
        try:
            with socket.create_connection((host, port), timeout=timeout_sec):
                return True
        except OSError:
            continue
    return False

def run_update(
    paths: AppPaths | None = None,
    *,
    render_only: bool = False,
    force: bool = False,
    weather_only: bool = False,
) -> dict[str, Any]:
    resolved = paths or AppPaths.detect()
    resolved.ensure_dirs()
    _lock_fh = open(resolved.runtime_dir / 'updater.lock', 'w', encoding='utf-8')
    try:
        fcntl.flock(_lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        _lock_fh.close()
        return read_json_safe(resolved.runtime_snapshot_file, {})
    logger = _configure_logging(resolved)
    config = load_config(resolved)
    state = read_json_safe(resolved.state_file, {"last_updated": {}})
    last_updated: dict[str, float] = dict(state.get("last_updated", {}))
    intervals = config.get("intervals_sec", {})
    enabled = set(config.get("enabled_modules", []))
    now = time.time()
    state_changed = False
    online = True if render_only else is_online()
    if not render_only and not online:
        logger.info('Offline detected — serving cached data without network retries.')
        render_only = True

    if weather_only:
        weather_due = "weather" in enabled and not render_only
        news_due = False
        hw_due = False
        aa_due = False
    else:
        weather_due = "weather" in enabled and not render_only and (
            force or (now - float(last_updated.get("weather", 0.0))) >= int(intervals.get("weather", 1800))
        )
        news_due = "news" in enabled and not render_only and (
            force or (now - float(last_updated.get("news", 0.0))) >= int(intervals.get("news", 1800))
        )
        hw_due = "hardware" in enabled and not render_only and (
            force or (now - float(last_updated.get("hardware", 0.0))) >= int(intervals.get("hardware", 21600))
        )
        aa_due = "aa_index" in enabled and not render_only and (
            force or (now - float(last_updated.get("aa_index", 0.0))) >= int(intervals.get("aa_index", 86400))
        )

    due_tasks: dict[str, Any] = {}
    if weather_due:
        due_tasks["weather"] = lambda: fetch_weather(resolved, config)
    if news_due:
        due_tasks["news"] = lambda: fetch_news(resolved, config, force_ai=force)
    if hw_due:
        due_tasks["hardware"] = lambda: fetch_hardware_prices(resolved, config)
    if aa_due:
        due_tasks["aa_index"] = lambda: fetch_aa_index(resolved, config)

    fetched: dict[str, Any] = {}
    if due_tasks:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(due_tasks))) as pool:
            fut_map = {pool.submit(fn): name for name, fn in due_tasks.items()}
            for fut in concurrent.futures.as_completed(fut_map):
                name = fut_map[fut]
                try:
                    fetched[name] = fut.result()
                except Exception as exc:  # noqa: BLE001
                    logger.warning("%s update failed: %s", name.title(), exc)

    if "weather" in fetched:
        weather_data = fetched["weather"]
        if not weather_data.get("stale", False):
            last_updated["weather"] = now
            state_changed = True
    else:
        weather_data = load_weather(resolved, config)

    if "news" in fetched:
        news_data = fetched["news"]
        if not news_data.get("stale", False):
            last_updated["news"] = now
            state_changed = True
    else:
        news_data = load_news(resolved)

    if "hardware" in fetched:
        last_updated["hardware"] = now
        state_changed = True
    hw_data = build_hardware_snapshot(resolved)

    if "aa_index" in fetched:
        aa_data = fetched["aa_index"]
        if not aa_data.get("stale", False):
            last_updated["aa_index"] = now
            state_changed = True
    else:
        aa_data = load_aa_index(resolved)

    agenda_data = build_agenda_snapshot(resolved, config)
    sysmon_data = read_system_stats(include_details=False) if "sysmon" in enabled else {}

    plugin_cards: dict[str, dict[str, Any]] = {}
    for plugin in discover_plugins(resolved):
        if plugin.plugin_id not in enabled:
            continue
        try:
            res = plugin.fetch_fn(config)
            if isinstance(res, dict):
                plugin_cards[plugin.plugin_id] = {
                    "title": plugin.title,
                    "status": str(res.get("status", plugin.subtitle)),
                    "items": list(res.get("items", []))[:5],
                }
        except Exception as exc:  # noqa: BLE001
            logger.warning("Plugin '%s' failed: %s", plugin.plugin_id, exc)
            plugin_cards[plugin.plugin_id] = {
                "title": plugin.title,
                "status": "error",
                "items": [{"label": "Plugin error", "value": str(exc)[:32]}],
            }

    if state_changed:
        state["last_updated"] = last_updated
        write_json_atomic(resolved.state_file, state)

    snapshot: dict[str, Any] = {
        "updated_at": datetime.now().strftime("%I:%M %p"),
        "updated_epoch": round(now, 3),
        "weather": weather_data,
        "news": news_data,
        "aa_index": aa_data,
        "hardware": hw_data,
        "sysmon": sysmon_data,
        "agenda": agenda_data,
        "plugins": plugin_cards,
    }

    write_json_atomic(resolved.runtime_snapshot_file, snapshot)
    write_json_atomic(resolved.cache_snapshot_file, snapshot)
    _lock_fh.close()
    return snapshot


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Update Desktop Dashboard snapshot.")
    parser.add_argument("--render-only", action="store_true", help="Skip network fetches.")
    parser.add_argument("--force", action="store_true", help="Force refresh all modules.")
    parser.add_argument("--weather-only", action="store_true", help="Refresh only weather data.")
    args = parser.parse_args(argv)
    run_update(render_only=args.render_only, force=args.force, weather_only=args.weather_only)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
