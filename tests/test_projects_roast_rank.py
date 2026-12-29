"""Unit tests for Long-Term Projects, Tactical Rank System, and AI Roast & Challenge Agent."""

from __future__ import annotations

import copy
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from dashboard.config import DEFAULT_CONFIG, AppPaths
from dashboard.modules.agenda import add_task, build_agenda_snapshot, edit_task, load_agenda, toggle_task
from dashboard.modules.roast_agent import (
    CHALLENGE_FAIL_RP,
    CHALLENGE_WIN_RP,
    evaluate_active_challenge,
    generate_roast_and_challenge,
    sanitize_challenge_taunt,
)
from dashboard.modules.rp_auditor import (
    audit_ungraded_tasks,
    clamp_rp_for_bucket,
    estimate_task_rp_local,
)
from dashboard.modules.task_rank import (
    APEX_THRESHOLD_RP,
    BASE_RP_PER_DIVISION,
    build_rank_snapshot,
    compute_dynamic_apex_target,
    compute_rank_info,
    daily_diminishing_multiplier,
    get_season_info,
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
        self.assertEqual(BASE_RP_PER_DIVISION, 300)
        self.assertEqual(APEX_THRESHOLD_RP, 7200)
        self.assertEqual(compute_rank_info(0).label, "Drifter I")
        self.assertEqual(compute_rank_info(900).label, "Initiate I")
        self.assertEqual(compute_rank_info(1800).label, "Vanguard I")
        self.assertEqual(compute_rank_info(4500).label, "Phantom I")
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
            self.assertEqual(delta1, 25)
            self.assertEqual(snap1["rp"], 25)
            self.assertEqual(snap1["current_streak"], 1)

            # Toggling same task ID again on same day cannot farm extra RP
            delta_dup, snap_dup = record_task_completion(paths, 1, bucket="today", completed=True, day_str=d1)
            self.assertEqual(delta_dup, 0)
            self.assertEqual(snap_dup["rp"], 25)

            # Next day backlog clear gets streak multiplier (round(35 * 1.15) = 40 RP)
            delta2, snap2 = record_task_completion(paths, 2, bucket="backlog", completed=True, day_str=d2)
            self.assertEqual(delta2, 40)
            self.assertEqual(snap2["rp"], 65)
            self.assertEqual(snap2["current_streak"], 2)

    def test_soft_capped_rubber_banding_and_sovereign_lock_in(self) -> None:
        # Baseline 120 RP/day -> 1.00x = 7,200 RP
        apex_base, scale_base, locked_base = compute_dynamic_apex_target({"2026-11-01": 120})
        self.assertEqual(apex_base, 7200)
        self.assertEqual(scale_base, 1.0)
        self.assertFalse(locked_base)

        # 240 RP/day (2x baseline) -> 1.35x = 9,720 RP (405/div)
        apex_mid, scale_mid, _ = compute_dynamic_apex_target({"2026-11-01": 240, "2026-11-02": 240})
        self.assertEqual(apex_mid, 9720)
        self.assertEqual(scale_mid, 1.35)

        # Extreme 600 RP/day -> hard capped at 1.50x = 10,800 RP (450/div)
        apex_cap, scale_cap, _ = compute_dynamic_apex_target({"2026-11-01": 600})
        self.assertEqual(apex_cap, 10800)
        self.assertEqual(scale_cap, 1.5)

        # Sovereign Lock-In at 80% freezes finish line permanently
        with tempfile.TemporaryDirectory() as tmp:
            paths = AppPaths.detect(base_override=Path(tmp))
            paths.ensure_dirs()
            # Push past 80% of 7,200 (5,760 RP) via massive feats (which don't inflate pace)
            record_task_completion(paths, 1, bucket="projects", base_rp=3000, day_str="2026-11-01")
            _, snap = record_task_completion(paths, 2, bucket="projects", base_rp=2800, day_str="2026-11-01")
            self.assertTrue(snap["apex_locked"])
            self.assertEqual(snap["apex_threshold"], 7200)

            # Even a massive daily grind afterward cannot push the locked finish line up
            for tid in range(10, 16):
                record_task_completion(paths, tid, bucket="today", base_rp=100, day_str="2026-11-02")
            snap_after = build_rank_snapshot(paths, today=date(2026, 11, 2))
            self.assertTrue(snap_after["apex_locked"])
            self.assertEqual(snap_after["apex_threshold"], 7200)

    def test_bimonthly_season_rollover_and_peak_history(self) -> None:
        s_dec = get_season_info(date(2026, 12, 29))
        self.assertEqual(s_dec["season_id"], "2026-S6")
        self.assertEqual(s_dec["days_remaining"], 3)

        with tempfile.TemporaryDirectory() as tmp:
            paths = AppPaths.detect(base_override=Path(tmp))
            paths.ensure_dirs()
            record_task_completion(paths, 1, bucket="projects", base_rp=1200, day_str="2026-12-30")
            snap_s6 = build_rank_snapshot(paths, today=date(2026, 12, 31))
            self.assertEqual(snap_s6["season_id"], "2026-S6")
            self.assertEqual(snap_s6["rp"], 1200)

            # Cross into Jan 1 (2027-S1) -> resets seasonal RP, archives 2026-S6 Peak Rank, preserves streak
            snap_s1 = build_rank_snapshot(paths, today=date(2027, 1, 1))
            self.assertEqual(snap_s1["season_id"], "2027-S1")
            self.assertEqual(snap_s1["rp"], 0)
            self.assertEqual(len(snap_s1["season_history"]), 1)
            self.assertEqual(snap_s1["season_history"][0]["season_id"], "2026-S6")
            self.assertEqual(snap_s1["season_history"][0]["peak_rp"], 1200)

    def test_streak_shields_and_anti_spam_dimmer(self) -> None:
        self.assertEqual(daily_diminishing_multiplier(1), 1.0)
        self.assertEqual(daily_diminishing_multiplier(6), 1.0)
        self.assertEqual(daily_diminishing_multiplier(7), 0.60)
        self.assertEqual(daily_diminishing_multiplier(11), 0.25)

        with tempfile.TemporaryDirectory() as tmp:
            paths = AppPaths.detect(base_override=Path(tmp))
            paths.ensure_dirs()
            # 5 consecutive active days -> earns 1 Streak Shield
            for i in range(5):
                d = (date(2026, 11, 1) + timedelta(days=i)).isoformat()
                _, snap = record_task_completion(paths, 100 + i, bucket="today", base_rp=20, day_str=d)
            self.assertEqual(snap["current_streak"], 5)
            self.assertEqual(snap["streak_shields"], 1)

            # Skip Nov 6 (rest day), resume Nov 7 -> shield auto-consumed, streak preserved!
            _, snap_resume = record_task_completion(paths, 200, bucket="today", base_rp=20, day_str="2026-11-07")
            self.assertEqual(snap_resume["streak_shields"], 0)
            self.assertEqual(snap_resume["current_streak"], 6)

            # Anti-spam dimming on Nov 8: tasks 1-6 full, task 7 dimmed to 60%, massive feat pays full flat 500
            for idx in range(1, 8):
                delta, _ = record_task_completion(paths, 300 + idx, bucket="today", base_rp=20, day_str="2026-11-08")
                if idx == 6:
                    d6 = delta
                if idx == 7:
                    d7 = delta
            self.assertLess(d7, d6)
            feat_delta, _ = record_task_completion(paths, 400, bucket="backlog", base_rp=500, day_str="2026-11-08")
            self.assertEqual(feat_delta, 500)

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

    def test_rp_auditor_local_batched_caching_and_rollover(self) -> None:
        # Local zero-API heuristic tiers
        rp_triv, diff_triv = estimate_task_rp_local("Drink water", "today")
        self.assertLessEqual(rp_triv, 10)
        self.assertEqual(diff_triv, "Trivial")

        rp_gym, diff_gym = estimate_task_rp_local("Build a homemade gym", "backlog")
        self.assertGreaterEqual(rp_gym, 350)
        self.assertEqual(diff_gym, "Monumental")

        rp_steam, diff_steam = estimate_task_rp_local("Finish full game and release on Steam", "projects")
        self.assertGreaterEqual(rp_steam, 1800)
        self.assertEqual(diff_steam, "Mythic")

        # Bucket clamping
        self.assertEqual(clamp_rp_for_bucket(9999, "today"), 600)
        self.assertEqual(clamp_rp_for_bucket(9999, "projects"), 3000)

        with tempfile.TemporaryDirectory() as tmp:
            paths = AppPaths.detect(base_override=Path(tmp))
            paths.ensure_dirs()
            t1 = add_task(paths, "Drink water", bucket="today")
            t2 = add_task(paths, "Build a homemade gym", bucket="backlog")
            t3 = add_task(paths, "Finish full game and release on Steam", bucket="projects")

            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["ai_providers"] = [
                {
                    "name": "Mock",
                    "base_url": "https://opencode.ai/zen/v1/chat/completions",
                    "secret_key": "",
                    "models": ["mock-model"],
                    "enabled": True,
                }
            ]

            calls = {"count": 0}

            def fake_poster(endpoint, api_key, model_id, sys_p, user_p, max_tokens=450):
                calls["count"] += 1
                return {
                    "grades": [
                        {"id": t1.task_id, "rp": 8, "difficulty": "Trivial"},
                        {"id": t2.task_id, "rp": 520, "difficulty": "Monumental"},
                        {"id": t3.task_id, "rp": 4500, "difficulty": "Mythic"},  # should clamp to 3000
                    ]
                }

            grades = audit_ungraded_tasks(paths, cfg, use_ai=True, poster_fn=fake_poster)
            self.assertEqual(calls["count"], 1)
            self.assertEqual(grades[t1.task_id], (8, "Trivial"))
            self.assertEqual(grades[t2.task_id], (520, "Monumental"))
            self.assertEqual(grades[t3.task_id], (3000, "Mythic"))

            # Second audit run makes ZERO calls because all tasks are cached
            grades_again = audit_ungraded_tasks(paths, cfg, use_ai=True, poster_fn=fake_poster)
            self.assertEqual(grades_again, {})
            self.assertEqual(calls["count"], 1)

            # Midnight rollover preserves cached RP grades
            next_day = (date.today() + timedelta(days=2)).isoformat()
            _day, rolled = load_agenda(paths, carry_over_unfinished=True, today_str=next_day)
            by_id = {t.task_id: t for t in rolled}
            self.assertTrue(by_id[t1.task_id].rp_audited)
            self.assertEqual(by_id[t1.task_id].rp, 8)
            self.assertEqual(by_id[t3.task_id].rp, 3000)

            # Editing a task title invalidates cache so it can be re-graded once
            edit_task(paths, t1.task_id, "Solve 40 JEE Rotational Mechanics PYQs")
            _day, after_edit = load_agenda(paths, carry_over_unfinished=True)
            edited = next(t for t in after_edit if t.task_id == t1.task_id)
            self.assertFalse(edited.rp_audited)
            self.assertIsNone(edited.rp)


if __name__ == "__main__":
    unittest.main()
