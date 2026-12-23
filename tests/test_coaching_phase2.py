"""Unit and integration tests for Velpane Coaching Mode Phase 2 (Capture, + Add Part Stitching, Overlay Hooks)."""

from __future__ import annotations

import base64
import io
import json
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from dashboard.coaching_overlay import COACHING_EXTRA_CSS  # noqa: E402
from dashboard.config import AppPaths  # noqa: E402
from dashboard.modules.coaching_capture import (  # noqa: E402
    encode_png_base64,
    run_local_ocr,
    stitch_images_vertically,
)
from dashboard.modules.coaching_engine import CoachingEngine, ensure_mcp_auth_token  # noqa: E402
from dashboard.modules.coaching_mcp import CoachingMcpServer  # noqa: E402


def _make_solid_png(width: int, height: int, rgb: tuple[int, int, int]) -> bytes:
    from PIL import Image

    img = Image.new("RGB", (width, height), rgb)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_paths(tmp: Path) -> AppPaths:
    dirs = [tmp / name for name in ("config", "data", "cache", "runtime")]
    for d in dirs:
        d.mkdir(parents=True, exist_ok=True)
    return AppPaths(config_dir=dirs[0], data_dir=dirs[1], cache_dir=dirs[2], runtime_dir=dirs[3])


class TestCoachingCaptureAndStitching(unittest.TestCase):
    def test_stitch_single_part_passthrough(self) -> None:
        p1 = _make_solid_png(120, 40, (255, 255, 255))
        out = stitch_images_vertically([p1])
        self.assertEqual(out, p1)

    def test_stitch_multi_part_vertical_dimensions(self) -> None:
        from PIL import Image

        p1 = _make_solid_png(200, 50, (255, 255, 255))
        p2 = _make_solid_png(320, 80, (230, 230, 230))
        p3 = _make_solid_png(160, 40, (210, 210, 210))

        stitched = stitch_images_vertically([p1, p2, p3], divider_px=4)
        img = Image.open(io.BytesIO(stitched))
        self.assertEqual(img.width, 320)
        self.assertEqual(img.height, 50 + 4 + 80 + 4 + 40)

    def test_encode_png_base64_roundtrip(self) -> None:
        raw = _make_solid_png(32, 32, (16, 185, 129))
        b64 = encode_png_base64(raw)
        self.assertEqual(base64.b64decode(b64), raw)

    def test_local_ocr_handles_empty_gracefully(self) -> None:
        self.assertEqual(run_local_ocr(b""), "")

    def test_coaching_css_present(self) -> None:
        self.assertIn(".coach-check-win", COACHING_EXTRA_CSS)
        self.assertIn(".coach-live-badge", COACHING_EXTRA_CSS)


class TestCaptureOverlayMcpIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.paths = _make_paths(Path(self._tmp.name))
        self.overlay_events: list[dict] = []
        self.engine = CoachingEngine(
            self.paths,
            study_status_fn=lambda _p: {"focus_active": True, "on_break": False},
            on_capture_overlay_change=lambda st: self.overlay_events.append(st),
        )
        self.token = ensure_mcp_auth_token(self.paths)
        self.server = CoachingMcpServer(self.engine, port=0, auth_token=self.token)
        self.server.start()

    def tearDown(self) -> None:
        self.server.stop()
        self._tmp.cleanup()

    def _call(self, name: str, arguments: dict) -> dict:
        payload = json.dumps(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
        ).encode("utf-8")
        req = urllib.request.Request(
            self.server.local_endpoint,
            data=payload,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.token}"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def test_non_blocking_overlay_and_stitched_capture_flow(self) -> None:
        # 1. Agent spawns floating green checkmark
        r_show = self._call("show_pyq_capture_button", {"prompt": "Select Q4 + diagram"})
        self.assertFalse(r_show["result"]["isError"])
        self.assertEqual(len(self.overlay_events), 1)
        self.assertTrue(self.overlay_events[0]["visible"])
        self.assertEqual(self.overlay_events[0]["prompt"], "Select Q4 + diagram")

        # 2. User stitches 2 regions (+ Add Part) and clicks Send
        stitched = stitch_images_vertically(
            [_make_solid_png(100, 30, (255, 255, 255)), _make_solid_png(140, 40, (240, 240, 240))]
        )
        self.engine.submit_captured_pyq(
            text="",
            image_base64=encode_png_base64(stitched),
            local_ocr_text="Find angular acceleration alpha.",
            parts_count=2,
            source_mode="region_screenshot",
        )

        # 3. Agent fetches captured PYQ -> gets both JSON text block AND inline image/png block
        r_cap = self._call("get_captured_pyq", {"format": "auto"})
        blocks = r_cap["result"]["content"]
        self.assertEqual(len(blocks), 2)
        meta = json.loads(blocks[0]["text"])
        self.assertEqual(meta["parts_count"], 2)
        self.assertTrue(meta["has_image"])
        self.assertEqual(blocks[1]["type"], "image")
        self.assertEqual(blocks[1]["mimeType"], "image/png")

        # 4. Agent hides green checkmark when batch completes
        self._call("hide_pyq_capture_button", {})
        self.assertFalse(self.overlay_events[-1]["visible"])


if __name__ == "__main__":
    unittest.main()
