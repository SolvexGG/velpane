"""Unit tests for Velpane Study/Diary minimize QoL, persistent PYQ folder link, and Localhost agent launcher."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from dashboard.agent_backend import (  # noqa: E402
    configure_local_agent_mcp,
    find_desktop_app_launcher,
    launch_local_agent_target,
    list_local_agent_targets,
)
from dashboard.coaching_overlay import open_folder_in_file_manager  # noqa: E402
from dashboard.diary_overlay import snap_mini_to_edge as diary_snap_mini_to_edge  # noqa: E402
from dashboard.study_overlay import snap_mini_to_edge as study_snap_mini_to_edge  # noqa: E402


class TestCoachingAndOverlayQoL(unittest.TestCase):
    def test_list_local_agent_targets_merges_configured_and_core_presets(self):
        cfg = {
            "agent": {
                "clis": [
                    {
                        "id": "custom-buddy",
                        "name": "Custom Buddy",
                        "command": "buddy --chat",
                        "desktop_app": "/usr/bin/buddy-app",
                        "enabled": True,
                    },
                    {
                        "id": "pi",
                        "name": "Pi",
                        "command": "pi",
                        "enabled": True,
                    },
                ]
            }
        }
        targets = list_local_agent_targets(cfg)
        ids = [t["id"] for t in targets]
        self.assertIn("custom-buddy", ids)
        self.assertIn("pi", ids)
        self.assertIn("hermes", ids)
        self.assertIn("goose", ids)
        self.assertIn("opencode", ids)
        custom = next(t for t in targets if t["id"] == "custom-buddy")
        self.assertEqual(custom["desktop_app"], "/usr/bin/buddy-app")
        self.assertTrue(custom["configured"])

    def test_launch_local_agent_terminal_passes_mcp_env_not_argv(self):
        target = {
            "id": "hermes",
            "name": "Hermes",
            "command": "hermes --tui",
            "configured": True,
            "env": {"CUSTOM_FLAG": "1"},
        }
        with mock.patch("dashboard.agent_backend.subprocess.Popen") as popen_mock:
            res = launch_local_agent_target(
                target,
                launch_mode="terminal",
                mcp_endpoint="http://127.0.0.1:17421/mcp",
                auth_token="secret-tok-123",
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["mode"], "terminal")
            args, kwargs = popen_mock.call_args
            argv = args[0]
            self.assertIn("dashboard.agent_widget", argv)
            self.assertIn("--cli", argv)
            self.assertIn("hermes", argv)
            self.assertNotIn("secret-tok-123", " ".join(argv))
            self.assertEqual(kwargs["env"]["VELPANE_MCP_URL"], "http://127.0.0.1:17421/mcp")
            self.assertEqual(kwargs["env"]["VELPANE_MCP_TOKEN"], "secret-tok-123")
            self.assertEqual(kwargs["env"]["CUSTOM_FLAG"], "1")

    def test_launch_local_agent_desktop_app_and_missing_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_app = Path(tmp) / "goose-desktop"
            fake_app.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            os.chmod(fake_app, 0o755)

            target = {
                "id": "goose",
                "name": "Goose",
                "command": "goose session",
                "desktop_app": str(fake_app),
                "configured": True,
            }
            self.assertEqual(find_desktop_app_launcher(target), [str(fake_app)])
            with mock.patch("dashboard.agent_backend.subprocess.Popen") as popen_mock:
                res = launch_local_agent_target(
                    target,
                    launch_mode="desktop",
                    mcp_endpoint="http://127.0.0.1:17421/mcp",
                    auth_token="tok-xyz",
                )
                self.assertTrue(res["ok"])
                self.assertEqual(res["mode"], "desktop")
                self.assertEqual(popen_mock.call_args[0][0], [str(fake_app)])
            missing_target = {"id": "unknown-agent", "name": "Unknown", "command": "unknown", "desktop_app": ""}
            res_missing = launch_local_agent_target(missing_target, launch_mode="desktop")
            self.assertFalse(res_missing["ok"])
            self.assertIn("No desktop app found", res_missing["error"])

    def test_open_folder_in_file_manager_prefers_thunar(self):
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch("dashboard.coaching_overlay.shutil.which", side_effect=lambda b: "/usr/bin/thunar" if b == "thunar" else None),
                mock.patch("dashboard.coaching_overlay.subprocess.Popen") as popen_mock,
            ):
                res = open_folder_in_file_manager(tmp)
                self.assertTrue(res["ok"])
                self.assertEqual(popen_mock.call_args[0][0], ["/usr/bin/thunar", tmp])

            res_bad = open_folder_in_file_manager(str(Path(tmp) / "does-not-exist"))
            self.assertFalse(res_bad["ok"])

    def test_overlay_css_and_minimize_markers_present(self):
        diary_src = (ROOT / "src/dashboard/diary_overlay.py").read_text(encoding="utf-8")
        study_src = (ROOT / "src/dashboard/study_overlay.py").read_text(encoding="utf-8")
        self.assertIn(".diary-mini-btn", diary_src)
        self.assertIn("def _on_toggle_minimize", diary_src)
        self.assertIn(".study-mini-btn", study_src)
        self.assertIn(".coach-folder-selected", study_src)
        self.assertIn("1px dotted", study_src)
        self.assertIn("def _on_toggle_minimize", study_src)
        self.assertNotIn("self.set_size_request(-1, -1)", diary_src)
        self.assertNotIn("self.set_size_request(-1, -1)", study_src)
        self.assertIn("self.set_size_request(tw, th)", diary_src)
        self.assertIn("self.set_size_request(tw, th)", study_src)


    def test_snap_mini_to_edge_all_four_edges(self):
        for fn in (diary_snap_mini_to_edge, study_snap_mini_to_edge):
            # Near right edge -> '<'
            rx, ry, r_arrow = fn(1300, 350, 44, 0, 0, 1366, 768)
            self.assertEqual((rx, ry, r_arrow), (1366 - 44 - 6, 350, "<"))
            # Near left edge -> '>'
            lx, ly, l_arrow = fn(30, 350, 44, 0, 0, 1366, 768)
            self.assertEqual((lx, ly, l_arrow), (6, 350, ">"))
            # Near top edge -> '∨'
            tx, ty, t_arrow = fn(650, 20, 44, 0, 0, 1366, 768)
            self.assertEqual((tx, ty, t_arrow), (650, 6, "∨"))
            # Near bottom edge -> '∧'
            bx, by, b_arrow = fn(650, 710, 44, 0, 0, 1366, 768)
            self.assertEqual((bx, by, b_arrow), (650, 768 - 44 - 6, "∧"))

    def test_configure_local_agent_mcp_opencode_goose_hermes_and_pi(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)

            # OpenCode v2 merge (preserves existing servers, uses env-var auth, mode 0600)
            oc = tdir / "opencode.json"
            oc.write_text(json.dumps({"mcp": {"servers": {"browse": {"type": "local"}}}}), encoding="utf-8")
            res_oc = configure_local_agent_mcp("opencode", "http://127.0.0.1:17421/mcp", config_path=oc)
            self.assertTrue(res_oc["ok"])
            oc_data = json.loads(oc.read_text(encoding="utf-8"))
            self.assertIn("browse", oc_data["mcp"]["servers"])
            vel = oc_data["mcp"]["servers"]["velpane"]
            self.assertEqual(vel["url"], "http://127.0.0.1:17421/mcp")
            self.assertFalse(vel["oauth"])
            self.assertEqual(vel["headers"]["Authorization"], "Bearer {env:VELPANE_MCP_TOKEN}")
            self.assertEqual(oc.stat().st_mode & 0o777, 0o600)

            # Goose YAML upsert under extensions:
            goose = tdir / "goose.yaml"
            goose.write_text("extensions:\n  developer:\n    enabled: true\n", encoding="utf-8")
            res_g = configure_local_agent_mcp("goose", "http://127.0.0.1:17421/mcp", config_path=goose)
            self.assertTrue(res_g["ok"])
            g_txt = goose.read_text(encoding="utf-8")
            self.assertIn("developer:", g_txt)
            self.assertIn("  velpane:", g_txt)
            self.assertIn("uri: http://127.0.0.1:17421/mcp", g_txt)
            self.assertIn("${VELPANE_MCP_TOKEN}", g_txt)

            # Hermes YAML upsert under mcp_servers:
            hermes = tdir / "hermes.yaml"
            hermes.write_text("# comment\nmodel: test\n", encoding="utf-8")
            res_h = configure_local_agent_mcp("hermes", "http://127.0.0.1:17421/mcp", config_path=hermes)
            self.assertTrue(res_h["ok"])
            h_txt = hermes.read_text(encoding="utf-8")
            self.assertIn("mcp_servers:", h_txt)
            self.assertIn("  velpane:", h_txt)
            self.assertIn("url: http://127.0.0.1:17421/mcp", h_txt)

            # Pi fallback (env-injected)
            res_pi = configure_local_agent_mcp("pi", "http://127.0.0.1:17421/mcp")
            self.assertTrue(res_pi["ok"])
            self.assertIn("VELPANE_MCP_TOKEN", res_pi["message"])

if __name__ == "__main__":
    unittest.main()
