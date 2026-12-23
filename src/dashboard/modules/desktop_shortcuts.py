"""Multi-monitor selection helper and Global Xfce Keyboard Shortcuts manager.

Pure Python stdlib (uses `xfconf-query` on Xfce desktops; degrades gracefully
on non-Xfce desktops).
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence


@dataclass(frozen=True)
class ShortcutSpec:
    label: str
    xfce_accel: str
    display_keys: str
    command_name: str
    args: str = ""


RECOMMENDED_XFCE_SHORTCUTS: tuple[ShortcutSpec, ...] = (
    ShortcutSpec("Study Mode Overlay", "<Primary><Shift>s", "Ctrl+Shift+S", "dashboard-study", "--toggle"),
    ShortcutSpec("Quick Diary Overlay", "<Primary><Shift>d", "Ctrl+Shift+D", "dashboard-diary", "--toggle"),
    ShortcutSpec("CLI Agent Drawer", "<Primary><Shift>a", "Ctrl+Shift+A", "dashboard-agent", "--toggle"),
    ShortcutSpec("Velpane Settings", "<Primary><Shift>v", "Ctrl+Shift+V", "dashboard-settings", ""),
)

XFCE_SHORTCUTS_CHANNEL = "xfce4-keyboard-shortcuts"
XFCE_CUSTOM_PREFIX = "/commands/custom"


def xfconf_property_path(accel: str) -> str:
    return f"{XFCE_CUSTOM_PREFIX}/{accel}"


def resolve_launcher_command(spec: ShortcutSpec, bin_dir: Path | None = None) -> str:
    """Resolve full command string, preferring ~/.local/bin/<cmd> when installed."""
    base_dir = bin_dir if bin_dir is not None else (Path.home() / ".local" / "bin")
    candidate = base_dir / spec.command_name
    exe = str(candidate) if candidate.exists() else spec.command_name
    return f"{exe} {spec.args}".strip() if spec.args else exe


def is_xfconf_available() -> bool:
    return shutil.which("xfconf-query") is not None


def parse_xfconf_shortcuts_output(stdout: str) -> dict[str, str]:
    """Parse `xfconf-query -c xfce4-keyboard-shortcuts -p /commands/custom -lv` output."""
    bindings: dict[str, str] = {}
    for line in stdout.splitlines():
        stripped = line.strip()
        if not stripped.startswith(f"{XFCE_CUSTOM_PREFIX}/"):
            continue
        parts = stripped.split(None, 1)
        if len(parts) == 2:
            bindings[parts[0]] = parts[1].strip()
    return bindings


def read_xfce_shortcuts(
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> dict[str, str]:
    """Return mapping of `/commands/custom/<accel>` -> command string."""
    if runner is None and not is_xfconf_available():
        return {}
    run_fn = runner or subprocess.run
    try:
        proc = run_fn(
            ["xfconf-query", "-c", XFCE_SHORTCUTS_CHANNEL, "-p", XFCE_CUSTOM_PREFIX, "-lv"],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    if proc.returncode != 0:
        return {}
    return parse_xfconf_shortcuts_output(proc.stdout or "")


def apply_xfce_shortcuts(
    *,
    bin_dir: Path | None = None,
    specs: Sequence[ShortcutSpec] = RECOMMENDED_XFCE_SHORTCUTS,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> tuple[bool, str, int]:
    """Register recommended Velpane global shortcuts in Xfce via xfconf-query."""
    if runner is None and not is_xfconf_available():
        return False, "xfconf-query not found (Xfce desktop required).", 0

    run_fn = runner or subprocess.run
    applied = 0
    errors: list[str] = []
    for spec in specs:
        prop = xfconf_property_path(spec.xfce_accel)
        cmd_str = resolve_launcher_command(spec, bin_dir=bin_dir)
        try:
            proc = run_fn(
                [
                    "xfconf-query",
                    "-c",
                    XFCE_SHORTCUTS_CHANNEL,
                    "-p",
                    prop,
                    "-n",
                    "-t",
                    "string",
                    "-s",
                    cmd_str,
                ],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if proc.returncode == 0:
                applied += 1
            else:
                err = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
                errors.append(f"{spec.display_keys}: {err}")
        except (OSError, subprocess.SubprocessError) as exc:
            errors.append(f"{spec.display_keys}: {exc}")

    if applied == len(specs):
        return True, f"Applied {applied} Xfce global shortcuts cleanly.", applied
    if applied > 0:
        return False, f"Applied {applied}/{len(specs)} shortcuts ({'; '.join(errors[:2])}).", applied
    return False, f"Failed to apply shortcuts ({'; '.join(errors[:2])}).", 0


def select_monitor_workarea(
    monitors: Sequence[tuple[int, int, int, int]],
    monitor_index: int | None,
    *,
    primary_index: int = 0,
    fallback: tuple[int, int, int, int] = (0, 0, 1366, 768),
) -> tuple[int, int, int, int]:
    """Select the target monitor workarea cleanly with safe out-of-range fallback."""
    if not monitors:
        return fallback
    if isinstance(monitor_index, int) and not isinstance(monitor_index, bool):
        if 0 <= monitor_index < len(monitors):
            return monitors[monitor_index]
    if 0 <= primary_index < len(monitors):
        return monitors[primary_index]
    return monitors[0]
