"""Unit tests for Study Streak & Weekly Hours tracking and aggregation."""

from __future__ import annotations

import tempfile
import time
import unittest
from datetime import date, timedelta
from pathlib import Path

from dashboard.config import AppPaths
from dashboard.modules.study import check_timer_finished, save_timer_state
from dashboard.modules.study_stats import (
    build_weekly_stats,
    compute_study_streak,
    format_duration_short,
    load_study_history,
    record_study_minutes,
)


class StudyStatsTests(unittest.TestCase):
    def test_record_and_weekly_stats_aggregation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = AppPaths.detect(base_override=Path(tmp))
            paths.ensure_dirs()
            today = date(2026, 12, 24)

            record_study_minutes(paths, 45.0, day_str=(today - timedelta(days=2)).isoformat())
            record_study_minutes(paths, 90.0, day_str=(today - timedelta(days=1)).isoformat())
            record_study_minutes(paths, 30.0, day_str=today.isoformat())
            record_study_minutes(paths, 30.0, day_str=today.isoformat())

            stats = build_weekly_stats(paths, today=today)
            self.assertEqual(len(stats["days"]), 7)
            self.assertEqual(stats["days"][-1]["date"], "2026-12-24")
            self.assertTrue(stats["days"][-1]["is_today"])
            self.assertEqual(stats["today_minutes"], 60.0)
            self.assertEqual(stats["total_minutes"], 195.0)
            self.assertEqual(stats["total_hours"], 3.2)
            self.assertEqual(stats["current_streak"], 3)
            self.assertEqual(stats["best_streak"], 3)
            self.assertEqual(stats["scale_max_minutes"], 90.0)

    def test_streak_preserves_yesterday_when_today_not_yet_logged(self) -> None:
        today = date(2026, 12, 24)
        history = {
            "2026-12-10": 60.0,
            "2026-12-11": 60.0,
            "2026-12-12": 60.0,
            "2026-12-13": 60.0,
            # gap
            "2026-12-22": 45.0,
            "2026-12-23": 30.0,
        }
        cur, best = compute_study_streak(history, today=today)
        self.assertEqual(cur, 2)
        self.assertEqual(best, 4)

    def test_streak_breaks_after_two_day_gap(self) -> None:
        today = date(2026, 12, 24)
        history = {"2026-12-21": 60.0, "2026-12-22": 45.0}
        cur, best = compute_study_streak(history, today=today)
        self.assertEqual(cur, 0)
        self.assertEqual(best, 2)

    def test_prunes_entries_older_than_365_days(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = AppPaths.detect(base_override=Path(tmp))
            paths.ensure_dirs()
            record_study_minutes(paths, 50.0, day_str="2024-01-01")
            record_study_minutes(paths, 40.0, day_str="2026-12-24")
            hist = load_study_history(paths)
            self.assertNotIn("2024-01-01", hist)
            self.assertEqual(hist.get("2026-12-24"), 40.0)

    def test_check_timer_finished_auto_logs_completed_minutes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = AppPaths.detect(base_override=Path(tmp))
            paths.ensure_dirs()
            save_timer_state(
                paths,
                {
                    "running": True,
                    "duration_sec": 2700,
                    "remaining_sec": 0,
                    "end_epoch": time.time() - 1.0,
                    "alarm_ringing": False,
                },
            )
            self.assertTrue(check_timer_finished(paths))
            stats = build_weekly_stats(paths)
            self.assertEqual(stats["today_minutes"], 45.0)
            self.assertEqual(stats["current_streak"], 1)

    def test_format_duration_short(self) -> None:
        self.assertEqual(format_duration_short(0), "0m")
        self.assertEqual(format_duration_short(45), "45m")
        self.assertEqual(format_duration_short(60), "1h")
        self.assertEqual(format_duration_short(90), "1.5h")


if __name__ == "__main__":
    unittest.main()
