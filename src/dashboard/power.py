"""Complete Enable / Disable controller for the Desktop Dashboard Widget (Settings + Global Shortcut)."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

from .config import AppPaths, load_config, save_config

AUTOSTART_PATH = Path.home() / ".config/autostart/desktop-dashboard.desktop"


def is_widget_running() -> bool:
    try:
        res = subprocess.run(
            ["pgrep", "-f", r"dashboard\.widget"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2,
            check=False,
        )
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def set_autostart_enabled(enabled: bool, autostart_file: Path = AUTOSTART_PATH) -> None:
    if not autostart_file.exists():
        return
    try:
        lines = autostart_file.read_text(encoding="utf-8").splitlines()
        out: list[str] = []
        found = False
        target_val = "true" if enabled else "false"
        for line in lines:
            if line.startswith("X-GNOME-Autostart-enabled="):
                out.append(f"X-GNOME-Autostart-enabled={target_val}")
                found = True
            else:
                out.append(line)
        if not found:
            out.append(f"X-GNOME-Autostart-enabled={target_val}")
        autostart_file.write_text("\n".join(out) + "\n", encoding="utf-8")
    except OSError:
        pass


def set_widget_enabled(
    paths: AppPaths,
    enabled: bool,
    *,
    manage_process: bool = True,
    autostart_file: Path = AUTOSTART_PATH,
) -> bool:
    """Completely enable or disable the widget (config + autostart + process + systemd timer)."""
    cfg = load_config(paths)
    cfg["widget_enabled"] = bool(enabled)
    save_config(paths, cfg)
    set_autostart_enabled(bool(enabled), autostart_file=autostart_file)

    if not manage_process:
        return bool(enabled)

    if enabled:
        subprocess.run(
            ["systemctl", "--user", "enable", "--now", "desktop-dashboard.timer"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=4,
        )
        if not is_widget_running():
            bin_widget = Path.home() / ".local/bin/dashboard-widget"
            cmd = [str(bin_widget)] if bin_widget.exists() else [sys.executable, "-m", "dashboard.widget"]
            subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                env=os.environ.copy(),
            )
    else:
        subprocess.run(
            ["pkill", "-f", r"dashboard\.widget"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=3,
        )
        subprocess.run(
            ["systemctl", "--user", "stop", "desktop-dashboard.timer"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=4,
        )

    return bool(enabled)


def toggle_widget(paths: AppPaths) -> bool:
    """Toggle widget ON <-> OFF for global keyboard shortcut (dashboard-toggle)."""
    running = is_widget_running()
    return set_widget_enabled(paths, not running, manage_process=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Enable, disable, or toggle the Desktop Dashboard Widget.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--enable", action="store_true", help="Enable and launch the widget.")
    group.add_argument("--disable", action="store_true", help="Disable and stop the widget.")
    group.add_argument("--status", action="store_true", help="Print current enabled/running status.")
    args = parser.parse_args(argv)

    paths = AppPaths.detect()
    paths.ensure_dirs()

    if args.status:
        cfg = load_config(paths)
        print(f"Enabled: {cfg.get('widget_enabled', True)} | Running: {is_widget_running()}")
        return 0
    if args.enable:
        set_widget_enabled(paths, True)
        print("Desktop Dashboard Widget ENABLED.")
        return 0
    if args.disable:
        set_widget_enabled(paths, False)
        print("Desktop Dashboard Widget DISABLED.")
        return 0

    new_state = toggle_widget(paths)
    print(f"Desktop Dashboard Widget {'ENABLED' if new_state else 'DISABLED'}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
