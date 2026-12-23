"""Unit tests for the optional Study Mode Intermission Video plugin."""

from __future__ import annotations

import importlib.util
import os
import pathlib
import subprocess
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
PLUGIN_DIR = ROOT / "plugins" / "intermission"
DAEMON_PATH = PLUGIN_DIR / "velpane_intermission_daemon.py"
INSTALLER_PATH = PLUGIN_DIR / "install.sh"


def _load_daemon_module():
    spec = importlib.util.spec_from_file_location("velpane_intermission_daemon", DAEMON_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestIntermissionPlugin(unittest.TestCase):
    def test_installer_shell_syntax(self) -> None:
        res = subprocess.run(["bash", "-n", str(INSTALLER_PATH)], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, msg=res.stderr)

    def test_build_player_cmd_prefers_mpv_with_clamped_volume(self) -> None:
        mod = _load_daemon_module()
        clip = pathlib.Path("/tmp/velpane_break_start.mp4")
        with (
            mock.patch.dict(os.environ, {"VELPANE_INTERMISSION_VOLUME": "140", "VELPANE_VIDEO_PLAYER": ""}, clear=False),
            mock.patch.object(mod.shutil, "which", side_effect=lambda name: "/usr/bin/mpv" if name == "mpv" else None),
        ):
            cmd = mod._build_player_cmd(clip)
        self.assertIsNotNone(cmd)
        assert cmd is not None
        self.assertEqual(cmd[0], "mpv")
        self.assertIn("--audio-client-name=velpane-intermission", cmd)
        self.assertIn("--volume=140", cmd)
        self.assertEqual(cmd[-1], str(clip))

    def test_build_player_cmd_fallback_and_none(self) -> None:
        mod = _load_daemon_module()
        clip = pathlib.Path("/tmp/velpane_break_end.mp4")
        with (
            mock.patch.dict(os.environ, {"VELPANE_VIDEO_PLAYER": ""}, clear=False),
            mock.patch.object(mod.shutil, "which", side_effect=lambda name: "/usr/bin/ffplay" if name == "ffplay" else None),
        ):
            cmd = mod._build_player_cmd(clip)
        self.assertIsNotNone(cmd)
        assert cmd is not None
        self.assertEqual(cmd[0], "ffplay")

        with mock.patch.object(mod.shutil, "which", return_value=None):
            self.assertIsNone(mod._build_player_cmd(clip))

    def test_play_intermission_missing_file_returns_error(self) -> None:
        mod = _load_daemon_module()
        with tempfile.TemporaryDirectory() as tmp:
            missing = pathlib.Path(tmp) / "does_not_exist.mp4"
            self.assertEqual(mod.play_intermission(missing), 1)

    def test_intermission_ctl_install_enable_and_preview(self) -> None:
        import sys
        if str(ROOT / "src") not in sys.path:
            sys.path.insert(0, str(ROOT / "src"))
        from dashboard.modules.intermission_ctl import (
            clamp_volume,
            install_clip_file,
            preview_intermission_clip,
            set_intermission_enabled,
        )

        self.assertEqual(clamp_volume(250), 200)
        self.assertEqual(clamp_volume(-10), 0)
        self.assertEqual(clamp_volume("135"), 135)

        with tempfile.TemporaryDirectory() as tmp:
            tdir = pathlib.Path(tmp)
            idir = tdir / "intermission"
            sdir = tdir / "systemd"
            src_clip = tdir / "sample.mp4"
            src_clip.write_bytes(b"fake-mp4-bytes")

            res_copy = install_clip_file(src_clip, "start", install_dir=idir)
            self.assertTrue(res_copy["ok"])
            self.assertTrue((idir / "velpane_break_start.mp4").is_file())

            res_en = set_intermission_enabled(
                True,
                volume=140,
                install_dir=idir,
                systemd_dir=sdir,
                run_systemctl=False,
            )
            self.assertTrue(res_en["ok"])
            unit_txt = (sdir / "velpane-intermission.service").read_text(encoding="utf-8")
            self.assertIn("VELPANE_INTERMISSION_VOLUME=140", unit_txt)
            self.assertTrue((idir / "velpane_intermission_daemon.py").is_file())

            with mock.patch("dashboard.modules.intermission_ctl.subprocess.Popen") as popen_mock:
                res_prev = preview_intermission_clip("start", volume=140, install_dir=idir)
                self.assertTrue(res_prev["ok"])
                self.assertIn("--test-start", popen_mock.call_args[0][0])

            res_dis = set_intermission_enabled(False, install_dir=idir, systemd_dir=sdir, run_systemctl=False)
            self.assertTrue(res_dis["ok"])


if __name__ == "__main__":
    unittest.main()
