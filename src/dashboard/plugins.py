"""Dynamic plugin discovery for user-installed modular services."""

from __future__ import annotations

import importlib.util
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .config import AppPaths


@dataclass(frozen=True)
class DiscoveredPlugin:
    plugin_id: str
    title: str
    subtitle: str
    path: Path
    fetch_fn: Callable[[dict[str, Any]], dict[str, Any]]


def discover_plugins(paths: AppPaths) -> list[DiscoveredPlugin]:
    """Load user Python service plugins from ~/.config/desktop-dashboard/plugins/*.py safely."""
    plugins: list[DiscoveredPlugin] = []
    if not paths.plugins_dir.exists():
        return plugins

    for py_file in sorted(paths.plugins_dir.glob("*.py")):
        if py_file.name.startswith("_"):
            continue
        try:
            spec = importlib.util.spec_from_file_location(f"dash_plugin_{py_file.stem}", py_file)
            if spec is None or spec.loader is None:
                continue
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            fetch_fn = getattr(mod, "fetch", None)
            if not callable(fetch_fn):
                continue
            plugin_id = str(getattr(mod, "PLUGIN_ID", py_file.stem))
            title = str(getattr(mod, "PLUGIN_TITLE", plugin_id.upper().replace("_", " ")))
            subtitle = str(getattr(mod, "PLUGIN_SUBTITLE", "Plugin"))
            plugins.append(
                DiscoveredPlugin(
                    plugin_id=plugin_id,
                    title=title,
                    subtitle=subtitle,
                    path=py_file,
                    fetch_fn=fetch_fn,
                )
            )
        except Exception:  # noqa: BLE001 - isolate broken user plugins
            continue
    return plugins
