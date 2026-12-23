"""Control helpers for Velpane's optional Study Mode Intermission Video plugin.

Pure stdlib: manages local break-start / break-end clip installation, volume,
preview playback, and the optional systemd --user service (0% overhead when OFF).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

SERVICE_NAME = "velpane-intermission.service"
CLIP_FILENAMES = {
    "start": "velpane_break_start.mp4",
    "end": "velpane_break_end.mp4",
}


def default_intermission_dir() -> Path:
    return Path.home() / ".config" / "desktop-dashboard" / "intermission"


def default_systemd_user_dir() -> Path:
    return Path.home() / ".config" / "systemd" / "user"


def clamp_volume(volume: int | float | str) -> int:
    try:
        val = int(round(float(volume)))
    except (TypeError, ValueError):
        val = 125
    return max(0, min(200, val))


def detect_video_player() -> str | None:
    for candidate in ("mpv", "vlc", "ffplay"):
        if shutil.which(candidate):
            return candidate
    return None


def _find_bundled_daemon() -> Path | None:
    """Locate velpane_intermission_daemon.py in the repo checkout if available."""
    here = Path(__file__).resolve()
    for parent in here.parents:
        cand = parent / "plugins" / "intermission" / "velpane_intermission_daemon.py"
        if cand.is_file():
            return cand
    return None


def _systemctl_check(args: list[str]) -> bool:
    if shutil.which("systemctl") is None:
        return False
    try:
        res = subprocess.run(
            ["systemctl", "--user", *args],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def get_intermission_status(
    *,
    install_dir: Path | None = None,
) -> dict[str, Any]:
    idir = install_dir or default_intermission_dir()
    daemon = idir / "velpane_intermission_daemon.py"
    start_clip = idir / CLIP_FILENAMES["start"]
    end_clip = idir / CLIP_FILENAMES["end"]
    return {
        "install_dir": str(idir),
        "daemon_installed": daemon.is_file(),
        "start_clip_ready": start_clip.is_file(),
        "end_clip_ready": end_clip.is_file(),
        "start_clip_path": str(start_clip),
        "end_clip_path": str(end_clip),
        "player": detect_video_player(),
        "service_active": _systemctl_check(["is-active", "--quiet", SERVICE_NAME]),
        "service_enabled": _systemctl_check(["is-enabled", "--quiet", SERVICE_NAME]),
    }


def install_clip_file(
    src_path: str | Path,
    kind: str,
    *,
    install_dir: Path | None = None,
) -> dict[str, Any]:
    """Copy a user-selected video clip into the local intermission directory."""
    if kind not in CLIP_FILENAMES:
        return {"ok": False, "error": f"Unknown clip kind: {kind}"}
    src = Path(src_path).expanduser()
    if not src.is_file():
        return {"ok": False, "error": f"Selected file does not exist: {src}"}
    idir = install_dir or default_intermission_dir()
    idir.mkdir(parents=True, exist_ok=True)
    dest = idir / CLIP_FILENAMES[kind]
    if src.resolve() == dest.resolve():
        return {"ok": True, "dest": str(dest)}
    tmp = dest.with_suffix(".mp4.tmp")
    try:
        shutil.copy2(src, tmp)
        os.replace(tmp, dest)
        return {"ok": True, "dest": str(dest)}
    except OSError as exc:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return {"ok": False, "error": f"Failed to copy clip: {exc}"}


def render_systemd_unit(install_dir: Path, volume: int, display: str = ":0") -> str:
    vol = clamp_volume(volume)
    return (
        "[Unit]\n"
        "Description=Velpane Study Mode Intermission Overlay\n"
        "After=graphical-session.target\n\n"
        "[Service]\n"
        "Type=simple\n"
        f"Environment=DISPLAY={display}\n"
        f"Environment=VELPANE_INTERMISSION_DIR={install_dir}\n"
        f"Environment=VELPANE_INTERMISSION_VOLUME={vol}\n"
        f"ExecStart=/usr/bin/env python3 {install_dir / 'velpane_intermission_daemon.py'}\n"
        "Restart=on-failure\n"
        "RestartSec=3\n\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )


def set_intermission_enabled(
    enabled: bool,
    *,
    volume: int = 125,
    install_dir: Path | None = None,
    systemd_dir: Path | None = None,
    run_systemctl: bool = True,
) -> dict[str, Any]:
    """Enable or disable the optional Study Mode intermission daemon service."""
    idir = install_dir or default_intermission_dir()
    sdir = systemd_dir or default_systemd_user_dir()
    unit_file = sdir / SERVICE_NAME
    daemon_dst = idir / "velpane_intermission_daemon.py"

    if not enabled:
        if run_systemctl and shutil.which("systemctl") is not None:
            _systemctl_check(["disable", "--now", SERVICE_NAME])
        return {"ok": True, "enabled": False, "message": "Intermission plugin disabled (0% idle overhead)."}

    idir.mkdir(parents=True, exist_ok=True)
    if not daemon_dst.is_file():
        bundled = _find_bundled_daemon()
        if bundled is not None:
            try:
                shutil.copy2(bundled, daemon_dst)
                daemon_dst.chmod(0o755)
            except OSError as exc:
                return {"ok": False, "error": f"Could not install daemon: {exc}"}
        else:
            return {
                "ok": False,
                "error": f"Daemon not found at {daemon_dst}. Run plugins/intermission/install.sh first.",
            }

    sdir.mkdir(parents=True, exist_ok=True)
    display = os.environ.get("DISPLAY", ":0") or ":0"
    try:
        unit_file.write_text(render_systemd_unit(idir, volume, display=display), encoding="utf-8")
    except OSError as exc:
        return {"ok": False, "error": f"Failed writing systemd unit: {exc}"}

    if run_systemctl and shutil.which("systemctl") is not None:
        _systemctl_check(["import-environment", "DISPLAY", "XAUTHORITY", "PULSE_SERVER", "XDG_RUNTIME_DIR"])
        _systemctl_check(["daemon-reload"])
        ok = _systemctl_check(["enable", "--now", SERVICE_NAME])
        if not ok:
            return {"ok": False, "error": f"Failed to start {SERVICE_NAME} via systemctl --user."}

    return {"ok": True, "enabled": True, "unit_file": str(unit_file), "message": "Intermission plugin enabled."}


def preview_intermission_clip(
    kind: str,
    *,
    volume: int = 125,
    install_dir: Path | None = None,
) -> dict[str, Any]:
    """Preview the break-start or break-end clip fullscreen immediately (non-blocking)."""
    if kind not in CLIP_FILENAMES:
        return {"ok": False, "error": f"Unknown clip kind: {kind}"}
    idir = install_dir or default_intermission_dir()
    clip = idir / CLIP_FILENAMES[kind]
    if not clip.is_file():
        return {"ok": False, "error": f"No {kind} clip set yet ({clip.name})."}
    daemon = idir / "velpane_intermission_daemon.py"
    if not daemon.is_file():
        bundled = _find_bundled_daemon()
        if bundled is None:
            return {"ok": False, "error": "Intermission daemon script not installed."}
        daemon = bundled

    flag = "--test-start" if kind == "start" else "--test-end"
    env = os.environ.copy()
    env["VELPANE_INTERMISSION_DIR"] = str(idir)
    env["VELPANE_INTERMISSION_VOLUME"] = str(clamp_volume(volume))
    try:
        subprocess.Popen(
            [sys.executable, str(daemon), flag],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return {"ok": True, "clip": str(clip)}
    except OSError as exc:
        return {"ok": False, "error": f"Failed to preview clip: {exc}"}
