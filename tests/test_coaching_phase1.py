"""Unit and integration tests for Velpane Coaching Mode Phase 1 (Engine, MCP Server, Tunnel)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from dashboard.config import AppPaths, load_config, save_config  # noqa: E402
from dashboard.modules.coaching_engine import CoachingEngine, ensure_mcp_auth_token  # noqa: E402
from dashboard.modules.coaching_mcp import MCP_TOOLS, CoachingMcpServer  # noqa: E402
from dashboard.modules.coaching_tunnel import CoachingTunnelManager  # noqa: E402


def _make_paths(tmp: Path) -> AppPaths:
    cfg_dir = tmp / "config"
    data_dir = tmp / "data"
    cache_dir = tmp / "cache"
    run_dir = tmp / "runtime"
    for d in (cfg_dir, data_dir, cache_dir, run_dir):
        d.mkdir(parents=True, exist_ok=True)
    return AppPaths(config_dir=cfg_dir, data_dir=data_dir, cache_dir=cache_dir, runtime_dir=run_dir)


def _rpc_post(url: str, payload: dict, token: str | None = None) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        return exc.code, json.loads(raw) if raw else {}


class TestCoachingEngine(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.paths = _make_paths(Path(self._tmp.name))
        self.engine = CoachingEngine(
            self.paths,
            study_status_fn=lambda _p: {"focus_active": True, "on_break": False},
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_1357_schedule_and_anti_pileup(self) -> None:
        self.engine.start_coaching_session(
            mode="pyq",
            chapter="Rotational Motion",
            stage="first_time",
            scope="entire_chapter",
        )
        res = self.engine.record_session_result(
            chapter="Rotational Motion",
            total_q=5,
            correct_q=4,
            session_date="2026-12-10",
        )
        self.assertTrue(res["ok"])
        self.assertEqual(len(res["adaptation"]["scheduled_tasks"]), 4)

        # Day 0 has 1 due review task
        day0 = self.engine.get_due_coaching_tasks("2026-12-10")
        self.assertEqual(len(day0["due_tasks"]), 1)
        self.assertEqual(day0["due_tasks"][0]["checkpoint"], "day_0_eod")

        # Day 7 sees all 4 uncompleted tasks -> anti-pileup caps at 3 and defers 1
        day7 = self.engine.get_due_coaching_tasks("2026-12-17")
        self.assertEqual(len(day7["due_tasks"]), 3)
        self.assertEqual(day7["deferred_count"], 1)

    def test_error_log_recurrence_and_markdown_mirror(self) -> None:
        r1 = self.engine.log_coaching_error(
            chapter="Electrostatics",
            subtopic="Gauss Law",
            question_ref="Q2",
            error_category="sign_or_unit_slip",
            user_mental_trace="Forgot negative sign on inward flux",
            fix_rule="Outward normal is positive; inward flux is negative.",
        )
        self.assertTrue(r1["ok"])
        self.assertEqual(r1["error_entry"]["recurrence_count"], 1)
        md_path = Path(r1["markdown_path"])
        self.assertTrue(md_path.is_file())
        self.assertIn("Gauss Law", md_path.read_text(encoding="utf-8"))

        # Same chapter + subtopic + category increments recurrence_count instead of duplicating
        r2 = self.engine.log_coaching_error(
            chapter="Electrostatics",
            subtopic="Gauss Law",
            question_ref="Q5",
            error_category="sign_or_unit_slip",
            user_mental_trace="Flipped inward flux sign again",
            fix_rule="Always draw outward dA vector first.",
        )
        self.assertEqual(r2["error_entry"]["recurrence_count"], 2)
        log = self.engine.get_error_log(chapter="Electrostatics")
        self.assertEqual(log["count"], 1)

    def test_weekly_test_level_up_and_remediation(self) -> None:
        # High score >= 80% bumps difficulty tier from 2 -> 3
        up = self.engine.record_session_result(
            chapter="Kinematics",
            total_q=10,
            correct_q=9,
            is_weekly_test=True,
            session_date="2026-12-13",
        )
        self.assertEqual(up["adaptation"]["action"], "level_up")
        self.assertEqual(up["adaptation"]["difficulty_tier"], 3)

        # Low score < 65% triggers error correlation + tight remediation schedule
        down = self.engine.record_session_result(
            chapter="Kinematics",
            total_q=10,
            correct_q=4,
            missed_subtopics=["Relative Motion"],
            is_weekly_test=True,
            session_date="2026-12-20",
        )
        self.assertEqual(down["adaptation"]["action"], "remediate_and_correlate")
        self.assertTrue(down["adaptation"]["needs_error_correlation"])
        self.assertEqual(down["adaptation"]["difficulty_tier"], 2)
        self.assertEqual(len(down["adaptation"]["scheduled_tasks"]), 4)

    def test_jailed_local_pyq_folder_search(self) -> None:
        # Permission defaults to "ask" -> must refuse
        denied = self.engine.search_local_pyq_folder("torque")
        self.assertFalse(denied["ok"])
        self.assertEqual(denied["error"], "permission_denied")

        pyq_dir = Path(self._tmp.name) / "pyq_pdfs"
        pyq_dir.mkdir()
        (pyq_dir / "rotational_torque.md").write_text("Find the torque about pivot O.", encoding="utf-8")

        cfg = load_config(self.paths)
        cfg["study"]["coaching"]["pyq_folder_permission"] = "allow"
        cfg["study"]["coaching"]["pyq_folder_path"] = str(pyq_dir)
        save_config(self.paths, cfg)

        found = self.engine.search_local_pyq_folder("torque")
        self.assertTrue(found["ok"])
        self.assertEqual(len(found["matches"]), 1)
        self.assertEqual(found["matches"][0]["relative_path"], "rotational_torque.md")

    def test_non_blocking_capture_and_text_only_mode(self) -> None:
        self.engine.show_pyq_capture_button("Open Rotational Motion PYQ")
        self.engine.submit_captured_pyq(
            text="",
            image_base64="iVBORw0KGgoAAAANSUhEUg==",
            local_ocr_text="Calculate moment of inertia of a solid sphere.",
            parts_count=2,
            source_mode="region_screenshot",
        )
        # Auto mode includes image_base64
        auto_res = self.engine.get_captured_pyq(fmt="auto", mark_consumed=False)
        self.assertTrue(auto_res["ok"])
        self.assertTrue(bool(auto_res["image_base64"]))
        self.assertEqual(auto_res["parts_count"], 2)

        # Text-only mode strips image_base64 and preserves local_ocr_text
        txt_res = self.engine.get_captured_pyq(fmt="text_only")
        self.assertTrue(txt_res["ok"])
        self.assertEqual(txt_res["image_base64"], "")
        self.assertIn("solid sphere", txt_res["local_ocr_text"])


class TestCoachingMcpServerAndTunnel(unittest.TestCase):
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

    def tearDown(self) -> None:
        self.server.stop()
        self._tmp.cleanup()

    def test_auth_required_and_tools_dispatch(self) -> None:
        url = self.server.local_endpoint

        # Missing token -> 401
        code, _ = _rpc_post(url, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, token=None)
        self.assertEqual(code, 401)

        # Wrong token -> 401
        code, _ = _rpc_post(url, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, token="wrong")
        self.assertEqual(code, 401)

        # Valid token -> initialize & tools/list returns all 14 tools
        code, init_resp = _rpc_post(url, {"jsonrpc": "2.0", "id": 3, "method": "initialize"}, token=self.token)
        self.assertEqual(code, 200)
        self.assertEqual(init_resp["result"]["serverInfo"]["name"], "velpane-coaching-mcp")

        code, list_resp = _rpc_post(url, {"jsonrpc": "2.0", "id": 4, "method": "tools/list"}, token=self.token)
        self.assertEqual(code, 200)
        self.assertEqual(len(list_resp["result"]["tools"]), len(MCP_TOOLS))
        self.assertEqual(len(MCP_TOOLS), 14)

        # End-to-end tool call: save_pyq_to_markdown
        code, call_resp = _rpc_post(
            url,
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {
                    "name": "save_pyq_to_markdown",
                    "arguments": {
                        "chapter": "Thermodynamics",
                        "question_id": "Q1",
                        "text": "An ideal gas expands isothermally...",
                    },
                },
            },
            token=self.token,
        )
        self.assertEqual(code, 200)
        self.assertFalse(call_resp["result"]["isError"])
        payload = json.loads(call_resp["result"]["content"][0]["text"])
        self.assertTrue(payload["ok"])
        self.assertTrue(Path(payload["path"]).is_file())

    def test_tunnel_manager_modes(self) -> None:
        mgr = CoachingTunnelManager()
        res_none = mgr.start(port=17421, provider="none")
        self.assertTrue(res_none["ok"])
        self.assertEqual(res_none["public_url"], "")

        res_static = mgr.start(
            port=17421,
            provider="custom",
            static_public_url="https://coach.example.com/",
        )
        self.assertTrue(res_static["ok"])
        self.assertEqual(res_static["mcp_endpoint"], "https://coach.example.com/mcp")
        mgr.stop()


if __name__ == "__main__":
    unittest.main()
