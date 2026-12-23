"""Unit tests for Multi-Monitor Picker and Global Xfce Shortcuts helper."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from dashboard.modules.desktop_shortcuts import (
    RECOMMENDED_XFCE_SHORTCUTS,
    ShortcutSpec,
    apply_xfce_shortcuts,
    parse_xfconf_shortcuts_output,
    read_xfce_shortcuts,
    resolve_launcher_command,
    select_monitor_workarea,
    xfconf_property_path,
)


class DesktopShortcutsTests(unittest.TestCase):
    def test_select_monitor_workarea(self) -> None:
        monitors = [(0, 0, 1366, 727), (1366, 0, 1920, 1080)]
        self.assertEqual(select_monitor_workarea(monitors, None, primary_index=0), (0, 0, 1366, 727))
        self.assertEqual(select_monitor_workarea(monitors, None, primary_index=1), (1366, 0, 1920, 1080))
        self.assertEqual(select_monitor_workarea(monitors, 1, primary_index=0), (1366, 0, 1920, 1080))
        # Out-of-range index falls back to primary safely
        self.assertEqual(select_monitor_workarea(monitors, 5, primary_index=0), (0, 0, 1366, 727))
        self.assertEqual(select_monitor_workarea([], 0), (0, 0, 1366, 768))

    def test_resolve_launcher_command_prefers_local_bin(self) -> None:
        spec = ShortcutSpec("Study", "<Primary><Shift>s", "Ctrl+Shift+S", "dashboard-study", "--toggle")
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = Path(tmp)
            # Not installed yet -> bare command
            self.assertEqual(resolve_launcher_command(spec, bin_dir=bin_dir), "dashboard-study --toggle")
            # Installed -> absolute path
            exe = bin_dir / "dashboard-study"
            exe.write_text("#!/bin/sh\n", encoding="utf-8")
            self.assertEqual(resolve_launcher_command(spec, bin_dir=bin_dir), f"{exe} --toggle")

    def test_parse_and_read_xfconf_output(self) -> None:
        sample = (
            "/commands/custom/<Primary><Shift>s   /home/user/.local/bin/dashboard-study --toggle\n"
            "/commands/custom/<Primary><Shift>d   dashboard-diary --toggle\n"
            "/commands/custom/override            true\n"
            "ignored header line\n"
        )
        parsed = parse_xfconf_shortcuts_output(sample)
        self.assertEqual(
            parsed["/commands/custom/<Primary><Shift>s"],
            "/home/user/.local/bin/dashboard-study --toggle",
        )
        self.assertEqual(parsed["/commands/custom/<Primary><Shift>d"], "dashboard-diary --toggle")

        def fake_runner(cmd, **kwargs):
            return subprocess.CompletedProcess(cmd, 0, stdout=sample, stderr="")

        loaded = read_xfce_shortcuts(runner=fake_runner)
        self.assertEqual(len(loaded), 3)

    def test_apply_xfce_shortcuts_calls_xfconf_for_each_spec(self) -> None:
        recorded: list[list[str]] = []

        def fake_runner(cmd, **kwargs):
            recorded.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        with tempfile.TemporaryDirectory() as tmp:
            ok, msg, count = apply_xfce_shortcuts(bin_dir=Path(tmp), runner=fake_runner)

        self.assertTrue(ok)
        self.assertEqual(count, len(RECOMMENDED_XFCE_SHORTCUTS))
        self.assertIn("Applied 4", msg)
        self.assertEqual(len(recorded), len(RECOMMENDED_XFCE_SHORTCUTS))
        self.assertIn(xfconf_property_path("<Primary><Shift>s"), recorded[0])
        self.assertIn("dashboard-study --toggle", recorded[0])


if __name__ == "__main__":
    unittest.main()
