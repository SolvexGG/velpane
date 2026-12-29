"""Unit tests for Long-Term Projects, Tactical Rank System, and AI Roast & Challenge Agent."""

from __future__ import annotations

import copy
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from dashboard.config import DEFAULT_CONFIG, AppPaths
from dashboard.modules.agenda import add_task, build_agenda_snapshot, load_agenda, toggle_task
from dashboard.modules.roast_agent import (
    CHALLENGE_FAIL_RP,
    CHALLENGE_WIN_RP,
    evaluate_active_challenge,
    generate_roast_and_challenge,
    sanitize_challenge_taunt,
)
from dashboard.modules.task_rank import (
    APEX_THRESHOLD_RP,
    build_rank_snapshot,
    compute_rank_info,
    record_task_completion,
    streak_multiplier,
)


class ProjectsRoastRankTests(unittest.TestCase):
    def test_long_term_projects_never_roll_into_backlog(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = AppPaths.detect(base_override=Path(tmp))
            paths.ensure_dirs()
            add_task(paths, "Daily homework", bucket="today")
            add_task(paths, "Build Stellar Smasher v1.0", bucket="projects")

            # Simulate next-day rollover
            next_day = (date.today() + timedelta(days=2)).isoformat()
            _day, tasks = load_agenda(paths, carry_over_unfinished=True, today_str=next_day)

            buckets = {t.title: t.bucket for t in tasks}
            self.assertEqual(buckets["Daily homework"], "backlog")
            self.assertEqual(buckets["Build Stellar Smasher v1.0"], "projects")

            snap = build_agenda_snapshot(paths, DEFAULT_CONFIG)
            self.assertEqual(snap["projects_total_count"], 1)
            self.assertEqual(snap["projects_tasks"][0]["title"], "Build Stellar Smasher v1.0")

    def test_tactical_rank_ladder_and_anti_farm_dedup(self) -> None:
        self.assertEqual(compute_rank_info(0).label, "Drifter I")
        self.assertEqual(compute_rank_info(300).label, "Initiate I")
        self.assertEqual(compute_rank_info(600).label, "Vanguard I")
        self.assertEqual(compute_rank_info(1500).label, "Phantom I")
        self.assertEqual(compute_rank_info(APEX_THRESHOLD_RP).label, "Apex")
        self.assertTrue(compute_rank_info(APEX_THRESHOLD_RP + 250).is_apex)

        self.assertEqual(streak_multiplier(1), 1.0)
        self.assertGreater(streak_multiplier(5), 1.5)
        self.assertEqual(streak_multiplier(12), 2.0)

        with tempfile.TemporaryDirectory() as tmp:
            paths = AppPaths.detect(base_override=Path(tmp))
            paths.ensure_dirs()
            d1 = "2026-12-28"
            d2 = "2026-12-29"

            delta1, snap1 = record_task_completion(paths, 1, bucket="today", completed=True, day_str=d1)
            self.assertEqual(delta1, 20)
            self.assertEqual(snap1["rp"], 20)
            self.assertEqual(snap1["current_streak"], 1)

            # Toggling same task ID again on same day cannot farm extra RP
            delta_dup, snap_dup = record_task_completion(paths, 1, bucket="today", completed=True, day_str=d1)
            self.assertEqual(delta_dup, 0)
            self.assertEqual(snap_dup["rp"], 20)

            # Next day backlog clear gets streak multiplier (round(30 * 1.15) = 34 RP)
            delta2, snap2 = record_task_completion(paths, 2, bucket="backlog", completed=True, day_str=d2)
            self.assertEqual(delta2, 34)
            self.assertEqual(snap2["rp"], 54)
            self.assertEqual(snap2["current_streak"], 2)

    def test_roast_challenge_excludes_projects_and_handles_win_and_fail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = AppPaths.detect(base_override=Path(tmp))
            paths.ensure_dirs()
            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["roast_agent"]["enabled"] = True
            cfg["rank"]["enabled"] = True

            t_back = add_task(paths, "Finish Physics rotational PYQs", bucket="backlog")
            t_today = add_task(paths, "Review Chemistry notes", bucket="today")
            add_task(paths, "Ambitious Tomorrow task", bucket="tomorrow")
            add_task(paths, "Long-term Godot game project", bucket="projects")

            t0 = 1_700_000_000.0
            state = generate_roast_and_challenge(paths, cfg, intensity="brutal", now_epoch=t0, use_ai=False)
            self.assertEqual(state["status"], "active")
            target_titles = [t["title"] for t in state["target_tasks"]]
            self.assertIn("Finish Physics rotational PYQs", target_titles)
            self.assertIn("Review Chemistry notes", target_titles)
            self.assertNotIn("Ambitious Tomorrow task", target_titles)
            self.assertNotIn("Long-term Godot game project", target_titles)

            # Even if an LLM leaks a Tomorrow task into the challenge dare, the guard replaces it
            sanitized = sanitize_challenge_taunt(
                "Finish Ambitious Tomorrow task right now or lose -40 RP!",
                ["Ambitious Tomorrow task"],
                state["target_tasks"],
            )
            self.assertNotIn("Ambitious Tomorrow task", sanitized)
            self.assertIn("Review Chemistry notes", sanitized)

            # Fail after 25 hours -> brutal failure roast + loss recorded
            failed = evaluate_active_challenge(paths, cfg, now_epoch=t0 + 25 * 3600, use_ai_on_fail=False)
            self.assertEqual(failed["status"], "failed")
            self.assertEqual(failed["losses"], 1)
            self.assertIn("Physics", failed["failure_roast"])

            # Start redemption challenge, complete all targets within 2 hours -> win + +50 RP
            redemption = generate_roast_and_challenge(paths, cfg, intensity="savage", now_epoch=t0 + 26 * 3600, use_ai=False)
            self.assertEqual(redemption["status"], "active")
            toggle_task(paths, t_back.task_id)
            toggle_task(paths, t_today.task_id)

            won = evaluate_active_challenge(paths, cfg, now_epoch=t0 + 28 * 3600, use_ai_on_fail=False)
            self.assertEqual(won["status"], "won")
            self.assertEqual(won["wins"], 1)
            self.assertEqual(won["challenge_streak"], 1)
            rank = build_rank_snapshot(paths)
            self.assertEqual(rank["rp"], max(0, CHALLENGE_FAIL_RP) + CHALLENGE_WIN_RP)


if __name__ == "__main__":
    unittest.main()
