"""Automated lifecycle tests for Desktop Dashboard Update Manager & Version Rollback."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from dashboard.config import AppPaths, load_config, save_config  # noqa: E402
from dashboard.updater import (  # noqa: E402
    bootstrap_current_version,
    check_for_updates,
    install_update,
    load_update_state,
    switch_version,
)


def _git(args: list[str], cwd: Path) -> str:
    res = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )
    return res.stdout.strip()


class TestUpdateManagerLifecycle(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.paths = AppPaths.detect(self.base / "xdg")
        self.paths.ensure_dirs()

        # Create a local bare remote repo + developer working copy (simulating GitHub + ~/projects/velpane)
        self.remote = self.base / "remote.git"
        self.remote.mkdir()
        _git(["init", "--bare", "-b", "main"], self.remote)

        self.dev_work = self.base / "dev_checkout"
        self.dev_work.mkdir()
        _git(["init", "-b", "main"], self.dev_work)
        _git(["config", "user.name", "Test User"], self.dev_work)
        _git(["config", "user.email", "test@example.com"], self.dev_work)

        shutil.copytree(REPO_ROOT / "src", self.dev_work / "src")
        _git(["add", "."], self.dev_work)
        _git(["commit", "-m", "Initial v9.0 release"], self.dev_work)
        _git(["remote", "add", "origin", str(self.remote)], self.dev_work)
        _git(["push", "-u", "origin", "main"], self.dev_work)
        self.sha_v90 = _git(["rev-parse", "HEAD"], self.dev_work)

        # Simulate initial flat installation at app_home/dashboard and migrate it
        shutil.copytree(REPO_ROOT / "src/dashboard", self.paths.app_home / "dashboard")
        bootstrap_current_version(self.paths, commit_sha=self.sha_v90, version="9.0")

        # Seed user personal data that must NEVER be touched by updates/rollbacks
        save_config(self.paths, load_config(self.paths))
        (self.paths.config_dir / "secrets.env").write_text("GEMINI_API_KEY=keep_me\n", encoding="utf-8")
        (self.paths.plugins_dir / "custom_plugin.py").write_text("PLUGIN_ID = 'custom'\n", encoding="utf-8")
        self.paths.agenda_file.write_text(json.dumps({"date": "2026-12-07", "tasks": [{"id": 1, "title": "Review notes"}]}), encoding="utf-8")
        (self.paths.data_dir / "hardware.json").write_text('{"items": [{"id": 1, "query": "RTX 5060 Ti"}]}', encoding="utf-8")
        self.paths.weather_file.write_text('{"city": "London", "temp_c": 20}', encoding="utf-8")
        (self.paths.data_dir / "articles.json").write_text('{"articles": []}', encoding="utf-8")

        # Leave an uncommitted edit in dev_work to prove updater NEVER touches local dev checkout
        (self.dev_work / "LOCAL_WIP.txt").write_text("do not touch me\n", encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _push_new_commit(self, version_str: str, msg: str, break_syntax: bool = False) -> str:
        # Push from a separate temporary clone so self.dev_work stays untouched
        pusher = self.base / f"pusher_{version_str}_{break_syntax}"
        if pusher.exists():
            shutil.rmtree(pusher)
        _git(["clone", "-b", "main", str(self.remote), str(pusher)], self.base)
        _git(["config", "user.name", "Release Bot"], pusher)
        _git(["config", "user.email", "bot@example.com"], pusher)
        init_py = pusher / "src/dashboard/__init__.py"
        if break_syntax:
            init_py.write_text('def broken(:\n    pass\n', encoding="utf-8")
        else:
            init_py.write_text(f'"""Dashboard."""\n__all__ = ["__version__"]\n__version__ = "{version_str}"\n', encoding="utf-8")
        _git(["add", "."], pusher)
        _git(["commit", "-m", msg], pusher)
        _git(["push", "origin", "main"], pusher)
        return _git(["rev-parse", "HEAD"], pusher)

    def _assert_personal_data_intact(self) -> None:
        self.assertEqual((self.paths.config_dir / "secrets.env").read_text(), "GEMINI_API_KEY=keep_me\n")
        self.assertTrue((self.paths.plugins_dir / "custom_plugin.py").is_file())
        self.assertIn("Review notes", self.paths.agenda_file.read_text())
        self.assertIn("RTX 5060 Ti", (self.paths.data_dir / "hardware.json").read_text())
        self.assertIn("London", self.paths.weather_file.read_text())
        self.assertEqual((self.dev_work / "LOCAL_WIP.txt").read_text(), "do not touch me\n")

    def test_check_install_rollback_restore_and_data_integrity(self) -> None:
        # 1. Up-to-date check
        st = check_for_updates(self.paths, repo_url_override=str(self.remote), branch_override="main")
        self.assertEqual(st["check_status"], "up_to_date")
        self.assertFalse(st["update_available"])

        # 2. Network/unreachable error never fakes up-to-date
        st_err = check_for_updates(self.paths, repo_url_override=str(self.base / "nonexistent.git"), branch_override="main")
        self.assertEqual(st_err["check_status"], "error")
        self.assertTrue(bool(st_err["last_error"]))

        # 3. Advance remote to v9.1 and check again
        sha_v91 = self._push_new_commit("9.1", "Release v9.1 with updater polish")
        st2 = check_for_updates(self.paths, repo_url_override=str(self.remote), branch_override="main")
        self.assertEqual(st2["check_status"], "update_available")
        self.assertTrue(st2["update_available"])
        self.assertEqual(st2["latest_version"], "9.1")
        self.assertEqual(st2["latest_commit"], sha_v91)
        self.assertTrue(any("Release v9.1" in line for line in st2["commit_summary"]))

        # 4. Atomic staged installation of v9.1
        ok, st_inst = install_update(
            self.paths,
            repo_url_override=str(self.remote),
            branch_override="main",
            skip_process_control=True,
        )
        self.assertTrue(ok, st_inst.get("last_error"))
        self.assertEqual(st_inst["installed_version"], "9.1")
        self.assertEqual(st_inst["installed_commit"], sha_v91)
        self.assertEqual(st_inst["previous_version"], "9.0")
        self.assertEqual(st_inst["previous_commit"], self.sha_v90)
        self.assertFalse(st_inst["is_rolled_back"])
        self._assert_personal_data_intact()

        # 5. Reversible rollback: v9.1 -> v9.0
        ok_rb, st_rb = switch_version(self.paths, skip_process_control=True)
        self.assertTrue(ok_rb)
        self.assertEqual(st_rb["installed_version"], "9.0")
        self.assertEqual(st_rb["previous_version"], "9.1")
        self.assertTrue(st_rb["is_rolled_back"])
        self._assert_personal_data_intact()

        # 6. Restore latest: v9.0 -> v9.1
        ok_rs, st_rs = switch_version(self.paths, skip_process_control=True)
        self.assertTrue(ok_rs)
        self.assertEqual(st_rs["installed_version"], "9.1")
        self.assertEqual(st_rs["previous_version"], "9.0")
        self.assertFalse(st_rs["is_rolled_back"])
        self._assert_personal_data_intact()

    def test_corrupt_update_rejected_and_failed_switch_auto_recovers(self) -> None:
        # Push a broken commit with syntax error
        self._push_new_commit("9.2", "Broken syntax commit", break_syntax=True)
        ok, st = install_update(
            self.paths,
            repo_url_override=str(self.remote),
            branch_override="main",
            skip_process_control=True,
        )
        self.assertFalse(ok)
        self.assertEqual(st["operation_status"], "error")
        self.assertEqual(load_update_state(self.paths)["installed_version"], "9.0")

        # Push valid v9.3, install it, then simulate a failing restart during switch_version()
        self._push_new_commit("9.3", "Valid v9.3")
        ok2, _ = install_update(
            self.paths,
            repo_url_override=str(self.remote),
            branch_override="main",
            skip_process_control=True,
        )
        self.assertTrue(ok2)

        ok_fail, st_fail = switch_version(
            self.paths,
            skip_process_control=True,
            restart_hook=lambda: (False, "Simulated widget crash on restart"),
        )
        self.assertFalse(ok_fail)
        # Must auto-recover back to v9.3!
        recovered = load_update_state(self.paths)
        self.assertEqual(recovered["installed_version"], "9.3")
        self.assertEqual(recovered["previous_version"], "9.0")

    def test_scheduled_check_respects_disabled_setting_and_widget_stays_slim(self) -> None:
        cfg = load_config(self.paths)
        cfg.setdefault("updates", {})["auto_check"] = False
        save_config(self.paths, cfg)
        st = check_for_updates(self.paths, scheduled=True, repo_url_override=str(self.remote), branch_override="main")
        self.assertEqual(st["check_status"], "idle")

        # Verify widget.py stays strictly free of network/SSL/XML/Vte imports
        w_txt = (REPO_ROOT / "src/dashboard/widget.py").read_text(encoding="utf-8")
        for banned in ("import urllib", "import ssl", "http.client", "xml.etree", "Vte", "concurrent.futures"):
            self.assertNotIn(banned, w_txt)


if __name__ == "__main__":
    unittest.main()
