"""Unit and integration tests for Velpane Coaching Mode Phase 3 (Hardened Concept Mode)."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from dashboard.config import AppPaths  # noqa: E402
from dashboard.modules.coaching_concept import (  # noqa: E402
    BoardChangeDetector,
    MpvLecturePlayer,
    evaluate_playback_wall,
    extract_youtube_video_id,
    parse_description_timestamps,
)
from dashboard.modules.coaching_engine import CoachingEngine, ensure_mcp_auth_token  # noqa: E402
from dashboard.modules.coaching_mcp import CoachingMcpServer  # noqa: E402


def _make_png(rgb: tuple[int, int, int], stripe_rgb: tuple[int, int, int] | None = None) -> bytes:
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (128, 72), rgb)
    if stripe_rgb is not None:
        draw = ImageDraw.Draw(img)
        draw.rectangle([10, 10, 118, 62], fill=stripe_rgb)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_paths(tmp: Path) -> AppPaths:
    dirs = [tmp / name for name in ("config", "data", "cache", "runtime")]
    for d in dirs:
        d.mkdir(parents=True, exist_ok=True)
    return AppPaths(config_dir=dirs[0], data_dir=dirs[1], cache_dir=dirs[2], runtime_dir=dirs[3])


class TestConceptModeLogic(unittest.TestCase):
    def test_extract_youtube_video_id(self) -> None:
        self.assertEqual(extract_youtube_video_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=42s"), "dQw4w9WgXcQ")
        self.assertEqual(extract_youtube_video_id("https://youtu.be/dQw4w9WgXcQ"), "dQw4w9WgXcQ")
        self.assertEqual(extract_youtube_video_id("https://www.youtube.com/shorts/dQw4w9WgXcQ"), "dQw4w9WgXcQ")
        self.assertEqual(extract_youtube_video_id("https://example.com/video"), "")

    def test_parse_description_timestamps_tier2_fallback(self) -> None:
        desc = """
        Rotational Motion One-Shot
        00:02:10 - Torque Basics
        15:40 - Moment of Inertia
        01:02:00 - Rolling Motion
        """
        segs = parse_description_timestamps(desc, total_duration_sec=5000)
        self.assertEqual(len(segs), 3)
        self.assertEqual(segs[0]["title"], "Torque Basics")
        self.assertEqual(segs[0]["start_sec"], 130.0)
        self.assertEqual(segs[0]["end_sec"], 940.0)
        self.assertTrue(segs[0]["skip_before"])
        self.assertEqual(segs[2]["start_sec"], 3720.0)
        self.assertEqual(segs[2]["end_sec"], 5000.0)

    def test_board_change_detector_filters_static_and_detects_slide_change(self) -> None:
        det = BoardChangeDetector(diff_threshold=0.08, min_interval_sec=10.0)
        board1 = _make_png((15, 20, 30))
        board2 = _make_png((15, 20, 30), stripe_rgb=(245, 245, 245))

        ok0, _ = det.should_capture(board1, now_ts=100.0)
        self.assertTrue(ok0)
        ok1, _ = det.should_capture(board2, now_ts=105.0)
        self.assertFalse(ok1)
        ok2, score2 = det.should_capture(board1, now_ts=115.0)
        self.assertFalse(ok2)
        self.assertLess(score2, 0.01)
        ok3, score3 = det.should_capture(board2, now_ts=120.0)
        self.assertTrue(ok3)
        self.assertGreaterEqual(score3, 0.08)

    def test_evaluate_playback_wall_skip_play_wall_and_clear(self) -> None:
        segs = [
            {"id": "seg_1", "title": "Torque", "start_sec": 60.0, "end_sec": 300.0, "skip_before": True},
            {"id": "seg_2", "title": "Angular Momentum", "start_sec": 300.0, "end_sec": 600.0, "skip_before": False},
        ]
        self.assertEqual(evaluate_playback_wall(segs, 5.0, [])["action"], "skip")
        self.assertEqual(evaluate_playback_wall(segs, 150.0, [])["action"], "play")
        d_wall = evaluate_playback_wall(segs, 300.2, [])
        self.assertEqual(d_wall["action"], "wall")
        self.assertEqual(d_wall["rewind_sec"], 60.0)
        d_next = evaluate_playback_wall(segs, 305.0, ["seg_1"])
        self.assertEqual(d_next["action"], "play")
        self.assertEqual(d_next["segment"]["id"], "seg_2")

    def test_mpv_requires_yt_dlp_for_youtube_urls(self) -> None:
        player = MpvLecturePlayer()
        with mock.patch("shutil.which", side_effect=lambda name: "/usr/bin/mpv" if name == "mpv" else None):
            res = player.start("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
            self.assertFalse(res["ok"])
            self.assertIn("yt-dlp", res["error"])


class TestConceptModeHttpCompanionSecurityAndFlow(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.paths = _make_paths(Path(self._tmp.name))
        self.engine = CoachingEngine(
            self.paths,
            study_status_fn=lambda _p: {"focus_active": True, "on_break": False},
        )
        self.token = ensure_mcp_auth_token(self.paths)
        self.server = CoachingMcpServer(self.engine, port=0, auth_token=self.token)
        self.server.start()
        self.base = f"http://127.0.0.1:{self.server.bound_port}"

    def tearDown(self) -> None:
        self.server.stop()
        self._tmp.cleanup()

    def _req(
        self,
        path: str,
        *,
        method: str = "POST",
        body: dict | None = None,
        origin: str | None = "https://www.youtube.com",
        content_type: str = "application/json",
    ) -> tuple[int, dict, dict]:
        headers: dict[str, str] = {}
        if origin is not None:
            headers["Origin"] = origin
        data = None
        if body is not None:
            headers["Content-Type"] = content_type
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=3.0) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, dict(resp.headers), json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8")
            return exc.code, dict(exc.headers), json.loads(raw) if raw else {}

    def test_negative_origin_and_csrf_content_type_rejected(self) -> None:
        # Missing Origin -> 403
        code, _, _ = self._req("/coaching/youtube-sync", body={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "current_sec": 1}, origin=None)
        self.assertEqual(code, 403)

        # Evil Origin -> 403 on POST and OPTIONS
        code, _, _ = self._req("/coaching/wall-action", body={"action": "clear_wall", "segment_id": "seg_1"}, origin="https://evil.example")
        self.assertEqual(code, 403)
        code_opt, _, _ = self._req("/coaching/wall-action", method="OPTIONS", origin="https://evil.example")
        self.assertEqual(code_opt, 403)

        # Simple text/plain CSRF POST even with YouTube origin -> 403
        code_ct, _, _ = self._req(
            "/coaching/wall-action",
            body={"action": "clear_wall", "segment_id": "seg_1"},
            origin="https://www.youtube.com",
            content_type="text/plain",
        )
        self.assertEqual(code_ct, 403)

    def test_wrong_video_does_not_overwrite_map_or_trigger_walls(self) -> None:
        configured = "https://www.youtube.com/watch?v=abc12345678"
        other_vid = "https://www.youtube.com/watch?v=zzz98765432"
        self.engine.set_lecture_segment_map(
            url=configured,
            segments=[{"id": "seg_1", "title": "Gauss Law", "start_sec": 30.0, "end_sec": 120.0, "skip_before": True}],
        )

        code, _, d_wrong = self._req(
            "/coaching/youtube-sync",
            body={"url": other_vid, "current_sec": 125.0, "paused": False},
        )
        self.assertEqual(code, 200)
        self.assertTrue(d_wrong["video_mismatch"])
        self.assertEqual(d_wrong["action"], "play")
        # Configured URL must remain intact
        self.assertEqual(self.engine.get_lecture_playback_state()["configured_url"], configured)

        # Returning to the configured video enforces the wall cleanly
        _, _, d_match = self._req(
            "/coaching/youtube-sync",
            body={"url": configured, "current_sec": 125.0, "paused": False},
        )
        self.assertFalse(d_match["video_mismatch"])
        self.assertEqual(d_match["action"], "wall")

    def test_wall_rewind_vs_clear_and_dynamic_port_xss_safe_userscript(self) -> None:
        url = "https://www.youtube.com/watch?v=abc12345678"
        self.engine.set_lecture_segment_map(
            url=url,
            segments=[
                {"id": "seg_1", "title": "<img src=x onerror=alert(1)>", "start_sec": 30.0, "end_sec": 120.0, "skip_before": True},
                {"id": "seg_2", "title": "Electric Flux", "start_sec": 120.0, "end_sec": 240.0, "skip_before": False},
            ],
        )

        # Hit wall
        _, _, d_wall = self._req("/coaching/youtube-sync", body={"url": url, "current_sec": 120.5})
        self.assertEqual(d_wall["action"], "wall")

        # Rewind keeps seg_1 uncleared -> hitting 120.5 again still triggers wall
        _, _, d_rew = self._req("/coaching/wall-action", body={"action": "rewind", "segment_id": "seg_1"})
        self.assertNotIn("seg_1", d_rew["cleared_ids"])
        _, _, d_wall2 = self._req("/coaching/youtube-sync", body={"url": url, "current_sec": 120.5})
        self.assertEqual(d_wall2["action"], "wall")

        # Clear wall -> seg_1 cleared, playback continues into seg_2
        _, _, d_clr = self._req("/coaching/wall-action", body={"action": "clear_wall", "segment_id": "seg_1"})
        self.assertIn("seg_1", d_clr["cleared_ids"])
        _, _, d_next = self._req("/coaching/youtube-sync", body={"url": url, "current_sec": 125.0})
        self.assertEqual(d_next["action"], "play")
        self.assertEqual(d_next["segment"]["id"], "seg_2")

        # Companion userscript injects exact bound port, has zero innerHTML, and requires explicit Connect gesture
        with urllib.request.urlopen(f"{self.base}/coaching/companion.user.js", timeout=3.0) as resp:
            js = resp.read().decode("utf-8")
            self.assertIn(f'RAW_PORT = "{self.server.bound_port}"', js)
            self.assertNotIn("innerHTML", js)
            self.assertIn("Connect Velpane", js)


if __name__ == "__main__":
    unittest.main()