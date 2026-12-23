#!/usr/bin/env python3
"""Optional Velpane Study Mode intermission video daemon.

Polls Velpane's local Study Mode status endpoint (http://127.0.0.1:17420/study-status)
and plays fullscreen, borderless, always-on-top intermission videos with audio when
a study break starts and when a break ends.

Zero core dependencies and 0% idle overhead when disabled. Place your own clips at:
  ~/.config/desktop-dashboard/intermission/velpane_break_start.mp4
  ~/.config/desktop-dashboard/intermission/velpane_break_end.mp4
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

STATUS_URL = os.environ.get("VELPANE_STATUS_URL", "http://127.0.0.1:17420/study-status")
POLL_INTERVAL_SEC = float(os.environ.get("VELPANE_INTERMISSION_POLL", "1.0"))
HTTP_TIMEOUT_SEC = 1.5
ASSET_DIR = Path(
    os.environ.get(
        "VELPANE_INTERMISSION_DIR",
        str(Path.home() / ".config" / "desktop-dashboard" / "intermission"),
    )
)
BREAK_START_VIDEO = ASSET_DIR / "velpane_break_start.mp4"
BREAK_END_VIDEO = ASSET_DIR / "velpane_break_end.mp4"

_RUNNING = True
_ACTIVE_PROC: subprocess.Popen[bytes] | None = None


def _handle_signal(signum: int, _frame: object) -> None:
    global _RUNNING
    _RUNNING = False
    proc = _ACTIVE_PROC
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
        except OSError:
            pass


def _parse_volume() -> int:
    raw = os.environ.get("VELPANE_INTERMISSION_VOLUME", "125").strip()
    try:
        vol = int(raw)
    except ValueError:
        vol = 125
    return max(0, min(200, vol))


def _build_player_cmd(video_path: Path) -> list[str] | None:
    """Select the lightest available fullscreen overlay video player."""
    forced = os.environ.get("VELPANE_VIDEO_PLAYER", "").strip().lower()
    candidates = [forced] if forced else ["mpv", "vlc", "ffplay"]
    volume = _parse_volume()

    for player in candidates:
        if not player or shutil.which(player) is None:
            continue
        if player == "mpv":
            return [
                "mpv",
                "--fs",
                "--audio-client-name=velpane-intermission",
                "--volume-max=200",
                f"--volume={volume}",
                "--ontop",
                "--no-border",
                "--no-osc",
                "--no-osd-bar",
                "--really-quiet",
                "--keep-open=no",
                "--force-window=immediate",
                str(video_path),
            ]
        if player == "vlc":
            return [
                "vlc",
                "--fullscreen",
                "--video-on-top",
                "--no-video-title-show",
                "--play-and-exit",
                "--no-osd",
                "--quiet",
                str(video_path),
            ]
        if player == "ffplay":
            return [
                "ffplay",
                "-fs",
                "-alwaysontop",
                "-autoexit",
                "-noborder",
                "-loglevel",
                "quiet",
                str(video_path),
            ]
    return None


def play_intermission(video_path: Path) -> int:
    """Play the intermission clip fullscreen with audio and wait for completion."""
    global _ACTIVE_PROC

    if not video_path.is_file():
        print(f"[velpane-intermission] Missing video file: {video_path}", file=sys.stderr, flush=True)
        return 1

    cmd = _build_player_cmd(video_path)
    if cmd is None:
        print(
            "[velpane-intermission] No supported player found (install mpv, vlc, or ffmpeg/ffplay).",
            file=sys.stderr,
            flush=True,
        )
        return 1

    env = os.environ.copy()
    env.setdefault("DISPLAY", ":0")

    try:
        proc = subprocess.Popen(
            cmd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _ACTIVE_PROC = proc
        return proc.wait()
    except OSError as exc:
        print(f"[velpane-intermission] Failed to launch {cmd[0]}: {exc}", file=sys.stderr, flush=True)
        return 1
    finally:
        _ACTIVE_PROC = None


def fetch_study_status() -> dict[str, object] | None:
    """Fetch JSON status from Velpane's local sync server."""
    req = urllib.request.Request(STATUS_URL, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_SEC) as resp:
            if resp.status != 200:
                return None
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            return data if isinstance(data, dict) else None
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return None


def check_setup() -> int:
    """Print detected player and clip availability; return 0 if ready, 1 otherwise."""
    cmd = _build_player_cmd(BREAK_START_VIDEO)
    player = cmd[0] if cmd else "NONE"
    start_ok = BREAK_START_VIDEO.is_file()
    end_ok = BREAK_END_VIDEO.is_file()
    print(f"Asset dir:   {ASSET_DIR}")
    print(f"Player:      {player}")
    print(f"Break start: {BREAK_START_VIDEO} ({'OK' if start_ok else 'MISSING'})")
    print(f"Break end:   {BREAK_END_VIDEO} ({'OK' if end_ok else 'MISSING'})")
    return 0 if (cmd is not None and start_ok and end_ok) else 1


def run_daemon() -> int:
    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    prev_on_break: bool | None = None

    while _RUNNING:
        status = fetch_study_status()
        if status is not None:
            on_break = bool(status.get("on_break", False))
            if prev_on_break is None:
                # Seed initial state without firing a spurious clip on daemon startup.
                prev_on_break = on_break
            elif not prev_on_break and on_break:
                prev_on_break = True
                play_intermission(BREAK_START_VIDEO)
            elif prev_on_break and not on_break:
                prev_on_break = False
                play_intermission(BREAK_END_VIDEO)

        # Sleep in short increments so SIGTERM exits promptly.
        deadline = time.monotonic() + POLL_INTERVAL_SEC
        while _RUNNING and time.monotonic() < deadline:
            time.sleep(min(0.25, max(0.0, deadline - time.monotonic())))

    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Velpane optional Study Mode intermission daemon")
    parser.add_argument(
        "--test-start",
        action="store_true",
        help="Preview the break-start intermission clip fullscreen immediately",
    )
    parser.add_argument(
        "--test-end",
        action="store_true",
        help="Preview the break-end intermission clip fullscreen immediately",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Check player and clip availability without playing anything",
    )
    args = parser.parse_args(argv)

    if args.check:
        return check_setup()
    if args.test_start:
        return play_intermission(BREAK_START_VIDEO)
    if args.test_end:
        return play_intermission(BREAK_END_VIDEO)
    return run_daemon()


if __name__ == "__main__":
    raise SystemExit(main())
