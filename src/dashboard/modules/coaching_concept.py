"""Concept Mode (Active-Recall YouTube Lecture Gatekeeper) logic for Velpane Coaching Mode.

Provides:
  - extract_youtube_video_id(): Canonical 11-char YouTube video ID parser for safe
    segment-map matching across watch/shorts/youtu.be URLs.
  - parse_description_timestamps(): Tier-2 fallback parsing MM:SS / HH:MM:SS chapter
    markers from YouTube video descriptions when auto-captions are garbled or missing.
  - BoardChangeDetector: Tier-3 low-CPU pixel-diff detector (~64x36 grayscale MAD) that
    only captures board/slide keyframes on genuine visual changes (~80-90% fewer tokens).
  - evaluate_playback_wall(): Deterministic Topic Wall & intro-skip state machine shared
    by both the Brave companion userscript and the low-RAM mpv IPC player.
  - MpvLecturePlayer: Zero-extension fallback streaming YouTube lectures in mpv over a
    local Unix IPC socket with exact seeks, Topic Wall pauses, and IPC frame capture.
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any

TIMESTAMP_LINE_RE = re.compile(
    r"^\s*(?:[-*•]\s*)?(?P<ts>(?:\d{1,2}:)?\d{1,2}:\d{2})\s*[-–—:|.)]*\s*(?P<title>.+?)\s*$"
)
YT_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{11}$")
YOUTUBE_WATCH_HOSTS = frozenset({"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"})
YOUTUBE_SHORT_HOSTS = frozenset({"youtu.be", "www.youtu.be"})


def extract_youtube_video_id(url: str) -> str:
    """Extract canonical YouTube video ID from watch, youtu.be, shorts, or embed URLs."""
    raw = str(url or "").strip()
    if not raw:
        return ""
    if YT_ID_RE.match(raw):
        return raw
    try:
        parsed = urllib.parse.urlparse(raw)
        port = parsed.port
    except ValueError:
        return ""

    if parsed.scheme not in ("http", "https") or parsed.username or parsed.password:
        return ""
    if port not in (None, 80, 443):
        return ""
    host = (parsed.hostname or "").lower()
    path_parts = [p for p in parsed.path.split("/") if p]
    if host in YOUTUBE_SHORT_HOSTS and path_parts:
        cand = path_parts[0]
        return cand if YT_ID_RE.match(cand) else ""
    if host in YOUTUBE_WATCH_HOSTS:
        qs = urllib.parse.parse_qs(parsed.query)
        if "v" in qs and qs["v"]:
            cand = qs["v"][0]
            return cand if YT_ID_RE.match(cand) else ""
        if len(path_parts) >= 2 and path_parts[0] in ("shorts", "embed", "live"):
            cand = path_parts[1]
            return cand if YT_ID_RE.match(cand) else ""
    return ""


def _ts_to_seconds(ts: str) -> float:
    parts = [int(p) for p in ts.strip().split(":")]
    if len(parts) == 2:
        return float(parts[0] * 60 + parts[1])
    if len(parts) == 3:
        return float(parts[0] * 3600 + parts[1] * 60 + parts[2])
    return 0.0


def parse_description_timestamps(
    description: str,
    *,
    total_duration_sec: float = 0.0,
) -> list[dict[str, Any]]:
    """Parse timestamped chapter lines from a YouTube video description into ordered segments."""
    raw_marks: list[tuple[float, str]] = []
    for line in str(description or "").splitlines():
        match = TIMESTAMP_LINE_RE.match(line)
        if not match:
            continue
        sec = _ts_to_seconds(match.group("ts"))
        title = match.group("title").strip(" -–—:|")
        if title:
            raw_marks.append((sec, title))

    if not raw_marks:
        return []

    raw_marks.sort(key=lambda pair: pair[0])
    deduped: list[tuple[float, str]] = []
    for sec, title in raw_marks:
        if deduped and abs(deduped[-1][0] - sec) < 1.0:
            continue
        deduped.append((sec, title))

    segments: list[dict[str, Any]] = []
    for idx, (start_sec, title) in enumerate(deduped):
        if idx + 1 < len(deduped):
            end_sec = deduped[idx + 1][0]
        elif total_duration_sec > start_sec + 5.0:
            end_sec = float(total_duration_sec)
        else:
            end_sec = start_sec + 300.0
        if end_sec <= start_sec + 1.0:
            continue
        segments.append(
            {
                "id": f"seg_{idx + 1}",
                "title": title,
                "start_sec": start_sec,
                "end_sec": end_sec,
                "skip_before": idx == 0 and start_sec >= 15.0,
            }
        )
    return segments


def evaluate_playback_wall(
    segments: list[dict[str, Any]],
    current_sec: float,
    cleared_ids: set[str] | list[str] | None = None,
) -> dict[str, Any]:
    """Evaluate whether playback should play normally, auto-skip filler, or pause at a Topic Wall."""
    cleared = set(cleared_ids or ())
    if not segments:
        return {"action": "play", "segment": None, "target_sec": None}

    cur = max(0.0, float(current_sec))
    ordered = sorted(segments, key=lambda s: float(s.get("start_sec", 0.0)))

    for seg in ordered:
        seg_id = str(seg.get("id", ""))
        if seg_id in cleared:
            continue
        start_s = float(seg.get("start_sec", 0.0))
        end_s = float(seg.get("end_sec", start_s + 60.0))

        if cur < start_s - 1.5 and bool(seg.get("skip_before", False)):
            return {
                "action": "skip",
                "target_sec": start_s,
                "segment": seg,
            }

        if cur >= end_s - 0.4:
            return {
                "action": "wall",
                "segment": seg,
                "rewind_sec": start_s,
                "target_sec": end_s,
            }

        return {
            "action": "play",
            "segment": seg,
            "target_sec": None,
            "remaining_sec": round(max(0.0, end_s - cur), 1),
        }

    return {"action": "play", "segment": None, "target_sec": None, "all_cleared": True}


class BoardChangeDetector:
    """Low-CPU grayscale thumbnail diff detector for smart keyframe capture on broken transcripts."""

    def __init__(
        self,
        *,
        diff_threshold: float = 0.08,
        min_interval_sec: float = 12.0,
    ) -> None:
        self.diff_threshold = max(0.01, float(diff_threshold))
        self.min_interval_sec = max(0.0, float(min_interval_sec))
        self._last_thumb: bytes | None = None
        self._last_capture_ts: float = 0.0

    @staticmethod
    def _to_tiny_gray(png_bytes: bytes) -> bytes | None:
        try:
            from PIL import Image
        except ImportError:
            return None
        try:
            img = Image.open(io.BytesIO(png_bytes)).convert("L").resize((64, 36))
            return img.tobytes()
        except Exception:  # noqa: BLE001
            return None

    def should_capture(self, png_bytes: bytes, *, now_ts: float | None = None) -> tuple[bool, float]:
        """Return (is_significant_change, normalized_diff_score)."""
        if not png_bytes:
            return False, 0.0
        ts = time.monotonic() if now_ts is None else float(now_ts)
        thumb = self._to_tiny_gray(png_bytes)
        if thumb is None:
            return False, 0.0

        if self._last_thumb is None:
            self._last_thumb = thumb
            self._last_capture_ts = ts
            return True, 1.0

        if (ts - self._last_capture_ts) < self.min_interval_sec:
            return False, 0.0

        total_diff = sum(abs(a - b) for a, b in zip(thumb, self._last_thumb))
        score = total_diff / (len(thumb) * 255.0)
        if score >= self.diff_threshold:
            self._last_thumb = thumb
            self._last_capture_ts = ts
            return True, round(score, 4)
        return False, round(score, 4)


class MpvLecturePlayer:
    """Zero-extension, low-RAM YouTube lecture player driven via mpv JSON IPC socket."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._sock_path: Path | None = None
        self._url: str = ""

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def start(self, url: str) -> dict[str, Any]:
        self.stop()
        mpv_bin = shutil.which("mpv")
        if not mpv_bin:
            return {"ok": False, "error": "mpv is not installed (sudo apt install mpv)."}
        url_clean = str(url or "").strip()
        video_id = extract_youtube_video_id(url_clean)
        if not video_id:
            return {"ok": False, "error": "Provide a valid YouTube video URL."}
        if url_clean == video_id:
            url_clean = f"https://www.youtube.com/watch?v={video_id}"

        # YouTube streaming in mpv requires yt-dlp (or youtube-dl)
        if not (
            shutil.which("yt-dlp") or shutil.which("youtube-dl")
        ):
            return {
                "ok": False,
                "error": "yt-dlp is required by mpv to stream YouTube lectures (install with: sudo apt install yt-dlp).",
            }

        sock = Path(tempfile.gettempdir()) / f"velpane_mpv_concept_{os.getpid()}.sock"
        sock.unlink(missing_ok=True)
        try:
            proc = subprocess.Popen(
                [
                    mpv_bin,
                    f"--input-ipc-server={sock}",
                    "--force-window=immediate",
                    "--keep-open=yes",
                    "--title=Velpane Concept Lecture",
                    url_clean,
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError as exc:
            return {"ok": False, "error": f"Failed to launch mpv: {exc}"}

        with self._lock:
            self._proc = proc
            self._sock_path = sock
            self._url = url_clean
        return {"ok": True, "url": url_clean, "ipc_socket": str(sock)}

    def _ipc_cmd(self, command: list[Any], timeout: float = 0.8) -> dict[str, Any] | None:
        with self._lock:
            sock_path = self._sock_path
            if sock_path is None or not sock_path.exists():
                return None
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.settimeout(timeout)
                client.connect(str(sock_path))
                client.sendall((json.dumps({"command": command}) + "\n").encode("utf-8"))
                raw = client.recv(4096).decode("utf-8", errors="ignore").splitlines()
                if raw:
                    return json.loads(raw[0])
        except Exception:  # noqa: BLE001
            return None
        return None

    def get_time_pos(self) -> float | None:
        resp = self._ipc_cmd(["get_property", "time-pos"])
        if resp and resp.get("error") == "success" and resp.get("data") is not None:
            return float(resp["data"])
        return None

    def set_paused(self, paused: bool) -> bool:
        resp = self._ipc_cmd(["set_property", "pause", bool(paused)])
        return bool(resp and resp.get("error") == "success")

    def seek_to(self, seconds: float) -> bool:
        resp = self._ipc_cmd(["seek", max(0.0, float(seconds)), "absolute"])
        return bool(resp and resp.get("error") == "success")

    def capture_frame_png(self) -> bytes | None:
        """Capture the current video frame directly via mpv IPC screenshot-to-file."""
        if not self.is_running:
            return None
        with tempfile.NamedTemporaryFile(prefix="velpane_board_", suffix=".png", delete=False) as tf:
            tmp_path = Path(tf.name)
        try:
            tmp_path.unlink(missing_ok=True)
            resp = self._ipc_cmd(["screenshot-to-file", str(tmp_path), "video"], timeout=1.5)
            if not resp or resp.get("error") != "success":
                return None
            if tmp_path.is_file() and tmp_path.stat().st_size > 0:
                return tmp_path.read_bytes()
            return None
        except OSError:
            return None
        finally:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass

    def stop(self) -> None:
        with self._lock:
            proc = self._proc
            sock = self._sock_path
            self._proc = None
            self._sock_path = None
            self._url = ""
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except Exception:  # noqa: BLE001
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001
                    pass
        if sock is not None:
            try:
                sock.unlink(missing_ok=True)
            except OSError:
                pass