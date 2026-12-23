"""Tests for Diary+Agenda merge, 12h AM/PM timetable, loud alarm, anti-exploit breaks, AI quiz gate & urgent backlog exit."""

from __future__ import annotations

import json
import tempfile
import time
import unittest
import urllib.request
import wave
from datetime import datetime
from pathlib import Path

from dashboard.config import AppPaths, load_config
from dashboard.modules.agenda import load_agenda
from dashboard.modules.study import (
    add_study_break,
    check_timer_finished,
    extend_focus_slot,
    format_time_12h,
    generate_study_quiz,
    get_current_focus_slot_key,
    grade_study_quiz,
    hhmm_to_12h_parts,
    is_process_allowed,
    is_quiz_locked_for_slot,
    is_slot_early_finished,
    is_study_focus_active,
    load_study_state,
    load_timer_state,
    mark_slot_early_finished,
    mark_slot_quiz_failed,
    parse_time_str,
    parts_12h_to_hhmm,
    pause_timer,
    remaining_break_minutes_today,
    remove_study_break,
    render_latex_to_pango,
    reset_focus_guard_session,
    reset_timer,
    resume_early_finished_slot,
    save_timer_state,
    start_study_sync_server,
    start_timer,
    total_break_minutes_today,
    urgent_exit_to_backlog,
)
from dashboard.sound import ensure_sound_file


class TestStudyAndDiaryMerge(unittest.TestCase):
    def test_diary_agenda_expanded_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            paths = AppPaths.detect(Path(td))
            cfg = load_config(paths)
            self.assertTrue(cfg["diary"]["agenda_expanded"])
            self.assertTrue(cfg["study"]["agenda_expanded"])
            self.assertEqual(cfg["study"]["grace_period_sec"], 300)
            self.assertEqual(cfg["study"]["sync_port"], 17420)
            self.assertEqual(cfg["sounds"]["alarm_volume"], 1.0)
            self.assertEqual(cfg["sounds"]["alarm_repeats"], 3)

    def test_12h_ampm_parsing_and_formatting(self) -> None:
        self.assertEqual(hhmm_to_12h_parts("14:00"), ("2:00", "PM"))
        self.assertEqual(hhmm_to_12h_parts("00:30"), ("12:30", "AM"))
        self.assertEqual(hhmm_to_12h_parts("12:15"), ("12:15", "PM"))
        self.assertEqual(parts_12h_to_hhmm("2:00", "PM"), "14:00")
        self.assertEqual(parts_12h_to_hhmm("12:00", "AM"), "00:00")
        self.assertEqual(parts_12h_to_hhmm("12:00", "PM"), "12:00")
        self.assertEqual(parts_12h_to_hhmm("9:45", "AM"), "09:45")
        self.assertIsNone(parts_12h_to_hhmm("13:00", "PM"))
        self.assertEqual(parse_time_str("2 pm"), "14:00")
        self.assertEqual(format_time_12h("14:00"), "2:00 PM")

    def test_weekly_timetable_schedule_and_overnight(self) -> None:
        study_cfg = {
            "focus_manual_active": False,
            "schedule_enabled": True,
            "timetable": {
                "mon": [{"start": "14:00", "end": "20:00"}],
                "wed": [{"start": "17:00", "end": "21:00"}],
                "fri": [{"start": "22:00", "end": "02:00"}],
            },
        }
        active, reason, end = is_study_focus_active(study_cfg, datetime(2026, 12, 7, 15, 30))
        self.assertTrue(active)
        self.assertEqual(end, "20:00")
        self.assertIn("Mon", reason)

        active2, _, _ = is_study_focus_active(study_cfg, datetime(2026, 12, 7, 20, 30))
        self.assertFalse(active2)

        active3, _, end3 = is_study_focus_active(study_cfg, datetime(2026, 12, 9, 18, 0))
        self.assertTrue(active3)
        self.assertEqual(end3, "21:00")

        active4, _, _ = is_study_focus_active(study_cfg, datetime(2026, 12, 12, 1, 0))
        self.assertTrue(active4)

    def test_breaks_anti_exploit_quotas_and_focus_pause(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            paths = AppPaths.detect(Path(td))
            paths.ensure_dirs()
            now_mon = datetime(2026, 12, 7, 15, 0)

            # Single break > 60m rejected
            ok, msg, _ = add_study_break(paths, "15:00", 61, now=now_mon)
            self.assertFalse(ok)
            self.assertIn("60", msg)

            # Add three 60m breaks -> reaches 180m daily max
            ok1, _, b1 = add_study_break(paths, "15:00", 60, now=now_mon)
            ok2, _, _ = add_study_break(paths, "16:30", 60, now=now_mon)
            ok3, _, _ = add_study_break(paths, "18:00", 60, now=now_mon)
            self.assertTrue(ok1 and ok2 and ok3)
            self.assertIsNotNone(b1)

            state = load_study_state(paths, today_str="2026-12-07")
            self.assertEqual(total_break_minutes_today(state), 180)
            self.assertEqual(remaining_break_minutes_today(state), 0)

            # 4th break of even 1 minute must be rejected
            ok4, msg4, _ = add_study_break(paths, "19:30", 1, now=now_mon)
            self.assertFalse(ok4)
            self.assertIn("180", msg4)

            # During active break (15:15), focus mode pauses automatically
            study_cfg = {
                "focus_manual_active": False,
                "schedule_enabled": True,
                "timetable": {"mon": [{"start": "14:00", "end": "20:00"}]},
            }
            active, reason, _ = is_study_focus_active(study_cfg, datetime(2026, 12, 7, 15, 15), study_state=state)
            self.assertFalse(active)
            self.assertIn("On Break", reason)

            # Cannot delete a completed break (at 16:05, b1 15:00-16:00 is past)
            assert b1 is not None
            rm_past, _ = remove_study_break(paths, b1["id"], now=datetime(2026, 12, 7, 16, 5))
            self.assertFalse(rm_past)

            # Ending an active break early (15:20 into 15:00-16:00) keeps 20m counted
            rm_early, _ = remove_study_break(paths, b1["id"], now=datetime(2026, 12, 7, 15, 20))
            self.assertTrue(rm_early)
            state_after = load_study_state(paths, today_str="2026-12-07")
            self.assertEqual(total_break_minutes_today(state_after), 140)  # 60 + 60 + 20 elapsed

    def test_ai_early_finish_quiz_and_urgent_backlog_exit(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            paths = AppPaths.detect(Path(td))
            paths.ensure_dirs()
            cfg = load_config(paths)
            cfg["study"]["timetable"] = {"mon": [{"start": "14:00", "end": "20:00"}]}
            (paths.config_dir / "secrets.env").write_text("GEMINI_API_KEY=fake-key\n", encoding="utf-8")

            fake_quiz = {
                "questions": [
                    {"q": "Q1?", "options": ["A) 1", "B) 2", "C) 3", "D) 4"], "correct": "A", "explanation": "ok"},
                    {"q": "Q2?", "options": ["A) 1", "B) 2", "C) 3", "D) 4"], "correct": "B", "explanation": "ok"},
                    {"q": "Q3?", "options": ["A) 1", "B) 2", "C) 3", "D) 4"], "correct": "C", "explanation": "ok"},
                ]
            }

            def _fake_poster(*_args, **_kwargs):
                return fake_quiz

            qs, _src = generate_study_quiz(paths, cfg, "Rotational Motion", poster_fn=_fake_poster)
            self.assertIsNotNone(qs)
            assert qs is not None
            self.assertEqual(len(qs), 3)

            # Failing >= 2 questions -> failed=2, passed=False
            c1, f1, p1 = grade_study_quiz(qs, ["A", "D", "D"])
            self.assertEqual((c1, f1, p1), (1, 2, False))

            # Passing (2/3) -> failed=1, passed=True
            c2, f2, p2 = grade_study_quiz(qs, ["A", "B", "D"])
            self.assertEqual((c2, f2, p2), (2, 1, True))

            mon_dt = datetime(2026, 12, 7, 15, 0)
            slot_key = get_current_focus_slot_key(cfg["study"], now=mon_dt)
            self.assertEqual(slot_key, "mon:14:00-20:00")

            # Quiz fail locks quiz for slot
            mark_slot_quiz_failed(paths, slot_key, today_str="2026-12-07")
            st_locked = load_study_state(paths, today_str="2026-12-07")
            self.assertTrue(is_quiz_locked_for_slot(st_locked, slot_key))

            # Urgent exit adds topic to Agenda Backlog and closes focus early
            title = urgent_exit_to_backlog(paths, cfg, "Rotational Motion", slot_key)
            self.assertEqual(title, "[Study] Rotational Motion")
            _day, tasks = load_agenda(paths)
            self.assertTrue(any(t.title == "[Study] Rotational Motion" and t.bucket == "backlog" for t in tasks))

            # Early finish deactivates focus for that slot
            mark_slot_early_finished(paths, slot_key, today_str="2026-12-07")
            st_done = load_study_state(paths, today_str="2026-12-07")
            active, reason, _ = is_study_focus_active(cfg["study"], now=mon_dt, study_state=st_done)
            self.assertFalse(active)
            self.assertIn("Finished Early", reason)

    def test_timer_lifecycle_and_longer_louder_alarm(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            paths = AppPaths.detect(Path(td))
            paths.ensure_dirs()
            st = start_timer(paths, duration_sec=2)
            self.assertTrue(st["running"])
            paused = pause_timer(paths)
            self.assertFalse(paused["running"])

            st["running"] = True
            st["end_epoch"] = time.time() - 1.0
            save_timer_state(paths, st)
            self.assertTrue(check_timer_finished(paths))
            self.assertFalse(check_timer_finished(paths))
            reset = reset_timer(paths, duration_sec=1500)
            self.assertEqual(reset["remaining_sec"], 1500)

            # Verify loud multi-cycle alarm WAV is > 5 seconds for default 3 cycles
            wav_p = ensure_sound_file(paths, "glass", "alarm", 1.0, alarm_repeats=3)
            self.assertTrue(wav_p.exists())
            with wave.open(str(wav_p), "rb") as wf:
                dur_sec = wf.getnframes() / float(wf.getframerate())
            self.assertGreater(dur_sec, 5.0)

    def test_process_whitelist_and_sync_server(self) -> None:
        self.assertTrue(is_process_allowed("obsidian", "/usr/bin/obsidian", "obsidian"))
        self.assertTrue(is_process_allowed("brave", "/opt/brave.com/brave/brave-browser", "brave-browser"))
        self.assertTrue(is_process_allowed("spotify", "/usr/share/spotify/spotify", "Spotify"))
        self.assertTrue(is_process_allowed("thunar", "thunar /home/user", "Thunar"))
        self.assertFalse(is_process_allowed("steam", "/usr/games/steam", "Steam"))

        with tempfile.TemporaryDirectory() as td:
            paths = AppPaths.detect(Path(td))
            paths.ensure_dirs()
            srv = start_study_sync_server(paths, port=0)
            self.assertIsNotNone(srv)
            assert srv is not None
            try:
                port = srv.server_address[1]
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/study-status", timeout=2.0) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                self.assertIn("breaks_today", payload)
                self.assertIn("early_finished_slots", payload)
                self.assertEqual(payload["break_quota_max_min"], 180)
            finally:
                srv.shutdown()
                srv.server_close()


    def test_essential_apps_and_screenshot_always_allowed(self) -> None:
        for comm, cmd, cls in (
            ("xfce4-screenshooter", "/usr/bin/xfce4-screenshooter", "xfce4-screenshooter"),
            ("flameshot", "/usr/bin/flameshot gui", "flameshot"),
            ("xreader", "/usr/bin/xreader jee_notes.pdf", "Xreader"),
            ("galculator", "/usr/bin/galculator", "Galculator"),
            ("pavucontrol", "/usr/bin/pavucontrol", "Pavucontrol"),
            ("xfce4-settings-manager", "xfce4-settings-manager", "Xfce4-settings-manager"),
            ("protonvpn-app", "/usr/bin/protonvpn-app", "protonvpn-app"),
        ):
            self.assertTrue(is_process_allowed(comm, cmd, cls), msg=f"Essential app should be allowed: {comm}")

    def test_latex_math_and_calculus_pango_rendering(self) -> None:
        expr = r"Evaluate $\int_0^1 \frac{x^2 + 1}{\sqrt{x}} dx$ and $\lim_{x \to \infty} \frac{\sin\theta}{\theta} \leq 1$ where $x < 5$ & $y > 0$."
        rendered = render_latex_to_pango(expr)
        self.assertIn("∫", rendered)
        self.assertIn("<sub>0</sub><sup>1</sup>", rendered)
        self.assertIn("√(x)", rendered)
        self.assertIn("→", rendered)
        self.assertIn("∞", rendered)
        self.assertIn("θ", rendered)
        self.assertIn("≤", rendered)
        self.assertIn("&lt;", rendered)
        self.assertIn("&amp;", rendered)
        # Validate through real GTK3 Pango parser
        import gi
        gi.require_version("Pango", "1.0")
        from gi.repository import Pango
        ok, _attrs, _txt, _accel = Pango.parse_markup(rendered, -1, "\x00")
        self.assertTrue(ok)


    def test_resume_after_urgent_exit_or_early_finish(self) -> None:
        """Urgently exiting or finishing early can be resumed while time remains in the block."""
        with tempfile.TemporaryDirectory() as td:
            paths = AppPaths.detect(Path(td))
            cfg = load_config(paths)
            cfg["study"]["timetable"]["wed"] = [{"start": "14:00", "end": "20:00"}]
            now_start = datetime(2026, 12, 9, 15, 0)    # Wed 3:00 PM
            now_return = datetime(2026, 12, 9, 17, 30)  # Wed 5:30 PM (returned 2.5h later)
            now_after = datetime(2026, 12, 9, 20, 5)    # Wed 8:05 PM (block ended)
            today_str = "2026-12-09"

            slot_key = get_current_focus_slot_key(cfg["study"], now=now_start)
            self.assertEqual(slot_key, "wed:14:00-20:00")

            # 1. Urgent exit adds topic to backlog & ends focus early
            urgent_exit_to_backlog(paths, cfg, "Electrostatics", slot_key, today_str=today_str)
            st = load_study_state(paths, today_str=today_str)
            active, reason, _ = is_study_focus_active(cfg["study"], now=now_return, study_state=st)
            self.assertFalse(active)
            self.assertIn("Finished Early", reason)

            # 2. Resumable while time remains in the scheduled slot
            can_res, res_slot, end_12h = is_slot_early_finished(cfg["study"], st, now=now_return)
            self.assertTrue(can_res)
            self.assertEqual(res_slot, "wed:14:00-20:00")
            self.assertEqual(end_12h, "8:00 PM")

            # 3. Not resumable after the scheduled slot ends
            can_res_after, _, _ = is_slot_early_finished(cfg["study"], st, now=now_after)
            self.assertFalse(can_res_after)

            # 4. Resume re-engages focus mode immediately for remaining time
            ok, _msg = resume_early_finished_slot(paths, res_slot, today_str=today_str)
            self.assertTrue(ok)
            st2 = load_study_state(paths, today_str=today_str)
            active2, reason2, ends2 = is_study_focus_active(cfg["study"], now=now_return, study_state=st2)
            self.assertTrue(active2)
            self.assertIn("Scheduled", reason2)
            self.assertEqual(ends2, "20:00")

            # 5. Can finish early a second time in the same block
            mark_slot_early_finished(paths, slot_key, config=cfg, today_str=today_str)
            st3 = load_study_state(paths, today_str=today_str)
            active3, _, _ = is_study_focus_active(cfg["study"], now=now_return, study_state=st3)
            self.assertFalse(active3)



    def test_extend_active_and_resumed_session_today_only(self) -> None:
        """Extending a scheduled block (while active or after resume) works today-only and blocks shortening."""
        with tempfile.TemporaryDirectory() as td:
            paths = AppPaths.detect(Path(td))
            cfg = load_config(paths)
            cfg["study"]["timetable"]["wed"] = [{"start": "14:00", "end": "21:00"}]
            today_str = "2026-12-09"
            now_mid = datetime(2026, 12, 9, 19, 30)   # 7:30 PM
            now_ext = datetime(2026, 12, 9, 22, 15)   # 10:15 PM (past original 9 PM, inside 11 PM ext)
            now_past = datetime(2026, 12, 9, 23, 5)   # 11:05 PM (past extended 11 PM)

            # 1. Urgent exit, then resume, then extend 9:00 PM -> 11:00 PM
            slot_key = get_current_focus_slot_key(cfg["study"], now=now_mid)
            self.assertEqual(slot_key, "wed:14:00-21:00")
            urgent_exit_to_backlog(paths, cfg, "Optics", slot_key, today_str=today_str)
            ok_res, _ = resume_early_finished_slot(paths, slot_key, today_str=today_str)
            self.assertTrue(ok_res)

            # Shortening to 8:00 PM must be rejected
            ok_short, _ = extend_focus_slot(paths, slot_key, target_end_hhmm="20:00", today_str=today_str)
            self.assertFalse(ok_short)

            # Extending to 11:00 PM succeeds
            ok_ext, msg_ext = extend_focus_slot(paths, slot_key, target_end_hhmm="23:00", today_str=today_str)
            self.assertTrue(ok_ext, msg_ext)
            self.assertIn("11:00 PM", msg_ext)

            # Weekly timetable in config stays untouched at 21:00
            self.assertEqual(cfg["study"]["timetable"]["wed"][0]["end"], "21:00")

            # Active at 10:15 PM, inactive at 11:05 PM
            st = load_study_state(paths, today_str=today_str)
            active_ext, reason_ext, ends_ext = is_study_focus_active(cfg["study"], now=now_ext, study_state=st)
            self.assertTrue(active_ext)
            self.assertEqual(ends_ext, "23:00")
            self.assertIn("+2h", reason_ext)
            self.assertEqual(get_current_focus_slot_key(cfg["study"], now=now_ext, study_state=st), slot_key)

            active_past, _, _ = is_study_focus_active(cfg["study"], now=now_past, study_state=st)
            self.assertFalse(active_past)

            # Quick +30m extends 11:00 PM -> 11:30 PM
            ok_q, msg_q = extend_focus_slot(paths, slot_key, add_minutes=30, today_str=today_str)
            self.assertTrue(ok_q, msg_q)
            self.assertIn("11:30 PM", msg_q)

            # EasyEffects & hardware monitors are whitelisted
            for util in ("easyeffects", "psensor", "cpu-x", "hardinfo", "missioncenter", "gnome-system-monitor"):
                self.assertTrue(is_process_allowed(util, util, util, cfg["study"]["allowed_apps"]), f"{util} should be allowed")
if __name__ == "__main__":
    unittest.main()
