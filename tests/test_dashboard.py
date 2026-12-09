"""Unit tests for Desktop Dashboard v8.9 core, atomic writes, agenda backlog, and hardware spec-gate."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from dashboard.config import AppPaths, write_if_changed_atomic  # noqa: E402
from dashboard.modules.agenda import (  # noqa: E402
    add_task,
    clear_completed,
    edit_task,
    load_agenda,
    remove_task,
    toggle_task,
)
from dashboard.modules.hardware import filter_strict_spec_matches  # noqa: E402
import math
from dashboard.modules.audiovis import AudioVisEngine  # noqa: E402
from dashboard.runner import run_update  # noqa: E402


class TestDesktopDashboard(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.paths = AppPaths.detect(Path(self._tmp.name))
        self.paths.ensure_dirs()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_atomic_write_skips_identical_content(self) -> None:
        target = self.paths.runtime_snapshot_file
        self.assertTrue(write_if_changed_atomic(target, "hello\n"))
        self.assertFalse(write_if_changed_atomic(target, "hello\n"))
        self.assertTrue(write_if_changed_atomic(target, "hello world\n"))

    def test_agenda_crud_edit_and_backlog_rollover(self) -> None:
        t1 = add_task(self.paths, "Physics revision")
        t2 = add_task(self.paths, "Blender sedan topology")
        self.assertTrue(edit_task(self.paths, t2.task_id, "Blender sedan Sub-D"))
        self.assertTrue(toggle_task(self.paths, t1.task_id))

        day_str, tasks = load_agenda(self.paths, carry_over_unfinished=True, today_str="2099-01-01")
        self.assertEqual(day_str, "2099-01-01")
        self.assertEqual([t.title for t in tasks], ["Blender sedan Sub-D"])
        self.assertTrue(tasks[0].is_backlog)

        self.assertTrue(remove_task(self.paths, t2.task_id))
        _, after_del = load_agenda(self.paths, today_str="2099-01-01")
        self.assertEqual(after_del, [])

    def test_tomorrow_flush_and_direct_backlog_add(self) -> None:
        t_today = add_task(self.paths, "Today unfinished")
        t_tmrw = add_task(self.paths, "Tomorrow plan", bucket="tomorrow")
        t_back = add_task(self.paths, "Direct backlog item", bucket="backlog")
        self.assertEqual(t_today.bucket, "today")
        self.assertEqual(t_tmrw.bucket, "tomorrow")
        self.assertEqual(t_back.bucket, "backlog")

        # Simulate midnight rollover to next day
        _, rolled = load_agenda(self.paths, carry_over_unfinished=True, today_str="2099-01-02")
        by_title = {t.title: t for t in rolled}
        self.assertEqual(by_title["Tomorrow plan"].bucket, "today")
        self.assertFalse(by_title["Tomorrow plan"].is_backlog)
        self.assertEqual(by_title["Today unfinished"].bucket, "backlog")
        self.assertEqual(by_title["Direct backlog item"].bucket, "backlog")
        self.assertEqual([t for t in rolled if t.bucket == "tomorrow"], [])

    def test_corrupt_agenda_file_recovers_cleanly(self) -> None:
        self.paths.agenda_file.write_text("{corrupt json!!!", encoding="utf-8")
        _, tasks = load_agenda(self.paths)
        self.assertEqual(tasks, [])

    def test_render_only_snapshot_and_hardware_spec_gate(self) -> None:
        t1 = add_task(self.paths, "Chemistry practice")
        toggle_task(self.paths, t1.task_id)
        snap = run_update(self.paths, render_only=True, force=False)
        self.assertIn("agenda", snap)
        self.assertTrue(self.paths.runtime_snapshot_file.exists())
        self.assertEqual(clear_completed(self.paths), 1)

        cands = [
            {"title": "Corsair Vengeance 32GB (2x16GB) DDR4 3200MHz Desktop RAM", "price": 6200},
            {"title": "Crucial 32GB DDR5 4800MHz Laptop SODIMM", "price": 7100},
        ]
        matched = filter_strict_spec_matches("RAM", "32gb ddr4 ram", cands)
        self.assertEqual(len(matched), 1)
        self.assertIn("DDR4", matched[0]["title"])

    def test_native_c_audiovis_fft_and_silence_gate(self) -> None:
        eng = AudioVisEngine(self.paths)
        if not eng.available:
            self.skipTest("gcc not available")
        # Synthesize 100 Hz bass + 4000 Hz treble sine wave at 22.05 kHz
        pcm = [
            0.5 * math.sin(2.0 * math.pi * 100.0 * i / 22050.0)
            + 0.35 * math.sin(2.0 * math.pi * 4000.0 * i / 22050.0)
            for i in range(512)
        ]
        eng.process_pcm(pcm)
        active, bands, (bass, _mid, high) = eng.poll()
        self.assertTrue(active)
        self.assertEqual(len(bands), 24)
        self.assertGreater(bass, 0.05)
        self.assertGreater(high, 0.05)

        # Feed silence frames until silence gate closes
        zeros = [0.0] * 1024
        for _ in range(50):
            eng.process_pcm(zeros)
        active_after, _, _ = eng.poll()
        self.assertFalse(active_after)

    def test_sysmon_includes_gpu_row(self) -> None:
        from dashboard.modules.sysmon import LiveSystemSampler
        sm = LiveSystemSampler().sample(include_details=True)
        labels = [item["label"] for item in sm.get("items", [])]
        self.assertIn("CPU", labels)
        self.assertIn("GPU", labels)


    def test_aura_surface_cache_builds_four_layers(self) -> None:
        import cairo
        from dashboard.modules.aura_bg import build_aura_surface_cache

        cache = build_aura_surface_cache(
            cairo,
            180,
            240,
            14.0,
            14.0,
            (0.96, 0.25, 0.37),
            (0.22, 0.74, 0.97),
            True,
        )
        self.assertEqual(set(cache.keys()), {"base_rim", "zones"})
        self.assertEqual((cache["base_rim"].get_width(), cache["base_rim"].get_height()), (180, 240))
        self.assertEqual(len(cache["zones"]), 12)
        for y0, strip in cache["zones"]:
            self.assertGreaterEqual(y0, 0)
            self.assertEqual(strip.get_width(), 180)
            self.assertLess(strip.get_height(), 240)

    def test_diary_append_creates_frontmatter_once_and_appends(self) -> None:
        from datetime import datetime
        from dashboard.modules.diary import append_diary_entry

        with tempfile.TemporaryDirectory() as tmp:
            t1 = datetime(2026, 12, 8, 9, 15)
            t2 = datetime(2026, 12, 8, 14, 42)
            ok1, path1, err1 = append_diary_entry(tmp, "First raw thought", now=t1)
            self.assertTrue(ok1, err1)
            self.assertIsNotNone(path1)
            self.assertEqual(path1.name, "2026-12-08.md")

            ok2, path2, err2 = append_diary_entry(tmp, "Second thought\nline two", now=t2)
            self.assertTrue(ok2, err2)
            self.assertEqual(path1, path2)

            content = path1.read_text(encoding="utf-8")
            self.assertEqual(content.count("date: 2026-12-08"), 1)
            self.assertEqual(content.count("# 2026-12-08"), 1)
            self.assertIn("### 09:15\nFirst raw thought\n", content)
            self.assertIn("### 14:42\nSecond thought\nline two\n", content)

    def test_diary_empty_submission_is_noop(self) -> None:
        from dashboard.modules.diary import append_diary_entry

        with tempfile.TemporaryDirectory() as tmp:
            ok, path, err = append_diary_entry(tmp, "   \n\t  ")
            self.assertTrue(ok)
            self.assertIsNone(path)
            self.assertEqual(err, "")
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_diary_missing_directory_returns_error_without_creating_mount(self) -> None:
        from dashboard.modules.diary import append_diary_entry

        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "unmounted_ntfs" / "Diary"
            ok, path, err = append_diary_entry(missing, "Do not lose this thought")
            self.assertFalse(ok)
            self.assertIsNone(path)
            self.assertIn("unavailable", err.lower())
            self.assertFalse(missing.exists())


    def test_diary_8_zone_ratio_snap_and_resolution_scaling(self) -> None:
        from dashboard.modules.diary import (
            get_configured_vault_dirs,
            ratios_to_screen_pos,
            screen_pos_to_ratios,
            snap_to_nearest_zone,
        )

        # All 8 screen zones resolve cleanly
        self.assertEqual(snap_to_nearest_zone(0.05, 0.08)[0], "top_left")
        self.assertEqual(snap_to_nearest_zone(0.52, 0.05)[0], "top_center")
        self.assertEqual(snap_to_nearest_zone(0.95, 0.10)[0], "top_right")
        self.assertEqual(snap_to_nearest_zone(0.04, 0.48)[0], "middle_left")
        self.assertEqual(snap_to_nearest_zone(0.96, 0.52)[0], "middle_right")
        self.assertEqual(snap_to_nearest_zone(0.05, 0.94)[0], "bottom_left")
        self.assertEqual(snap_to_nearest_zone(0.49, 0.96)[0], "bottom_center")
        self.assertEqual(snap_to_nearest_zone(0.94, 0.92)[0], "bottom_right")

        # Resolution scaling preserves exact ratios between 1366x768 and 1920x1080
        x1, y1 = ratios_to_screen_pos(1.0, 0.5, 0, 0, 1366, 736, 420, 260, margin=20)
        rx, ry = screen_pos_to_ratios(x1, y1, 0, 0, 1366, 736, 420, 260, margin=20)
        x2, y2 = ratios_to_screen_pos(rx, ry, 0, 0, 1920, 1040, 420, 260, margin=20)
        self.assertEqual(x2, 1920 - 420 - 20)
        self.assertEqual(y2, (1040 - 260) // 2)

        # Multi-folder deduplication + legacy migration
        dirs = get_configured_vault_dirs({"vault_dir": "/a/Daily", "vault_dirs": ["/b/Ideas", "/a/Daily"]})
        self.assertEqual(dirs, ["/b/Ideas", "/a/Daily"])

    def test_diary_list_rename_and_full_file_edit(self) -> None:
        from dashboard.modules.diary import (
            append_diary_entry,
            list_folder_md_files,
            read_diary_file,
            rename_diary_file,
            write_diary_full_file,
        )

        with tempfile.TemporaryDirectory() as tmp:
            ok, p1, _ = append_diary_entry(tmp, "Initial line", file_stem="sermon")
            self.assertTrue(ok)
            self.assertIsNotNone(p1)
            self.assertEqual(list_folder_md_files(tmp), ["sermon"])

            # Sequential rename: sermon -> bars
            ok_r, stem_r, err_r = rename_diary_file(tmp, "sermon", "bars")
            self.assertTrue(ok_r, err_r)
            self.assertEqual(stem_r, "bars")
            self.assertEqual(list_folder_md_files(tmp), ["bars"])

            # Collision guard preserves last committed stem ("bars")
            append_diary_entry(tmp, "Other note", file_stem="facts")
            ok_c, stem_c, err_c = rename_diary_file(tmp, "bars", "facts")
            self.assertFalse(ok_c)
            self.assertEqual(stem_c, "bars")
            self.assertIn("already exists", err_c.lower())

            # Open existing file and save full edit
            ok_rd, content, _ = read_diary_file(tmp, "bars")
            self.assertTrue(ok_rd)
            self.assertIn("Initial line", content)
            ok_wr, _p, err_wr = write_diary_full_file(tmp, "bars", content + "Edited full line\n")
            self.assertTrue(ok_wr, err_wr)
            self.assertIn("Edited full line", (Path(tmp) / "bars.md").read_text(encoding="utf-8"))

if __name__ == "__main__":
    unittest.main()
