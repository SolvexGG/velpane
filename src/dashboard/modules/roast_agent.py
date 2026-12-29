"""Optional AI Roast & 1-Day Challenge Accountability Engine for Velpane.

Reads pending Backlog, Today, and Tomorrow tasks (never Long-Term Projects),
uses Velpane's configured AI provider & API key via `chat_json_failover`
(with a sharp offline fallback), locks in a 24-hour challenge, and delivers
either a brutal failure roast or victory RP credit when evaluated.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from ..config import AppPaths, read_json_safe, write_json_atomic
from ..llm import chat_json_failover
from .agenda import build_agenda_snapshot
from .task_rank import apply_challenge_rp, build_rank_snapshot

CHALLENGE_WIN_RP = 50
CHALLENGE_FAIL_RP = -40
VALID_INTENSITIES: tuple[str, ...] = ("playful", "savage", "brutal")


def roast_state_file(paths: AppPaths) -> Path:
    return paths.data_dir / "roast_challenge.json"


def load_roast_state(paths: AppPaths) -> dict[str, Any]:
    raw = read_json_safe(roast_state_file(paths), {})
    return {
        "status": str(raw.get("status", "idle")),  # idle | active | won | failed
        "created_epoch": float(raw.get("created_epoch", 0.0) or 0.0),
        "deadline_epoch": float(raw.get("deadline_epoch", 0.0) or 0.0),
        "intensity": str(raw.get("intensity", "savage")),
        "model_label": str(raw.get("model_label", "")),
        "roast": str(raw.get("roast", "")),
        "challenge_headline": str(raw.get("challenge_headline", "")),
        "taunt": str(raw.get("taunt", "")),
        "failure_roast": str(raw.get("failure_roast", "")),
        "target_tasks": raw.get("target_tasks", []) if isinstance(raw.get("target_tasks"), list) else [],
        "missed_tasks": raw.get("missed_tasks", []) if isinstance(raw.get("missed_tasks"), list) else [],
        "challenge_streak": max(0, int(raw.get("challenge_streak", 0) or 0)),
        "wins": max(0, int(raw.get("wins", 0) or 0)),
        "losses": max(0, int(raw.get("losses", 0) or 0)),
        "rp_settled": bool(raw.get("rp_settled", False)),
    }


def save_roast_state(paths: AppPaths, state: dict[str, Any]) -> bool:
    return write_json_atomic(roast_state_file(paths), state, fsync=False)


def _pick_challenge_tasks(ag: dict[str, Any], limit: int = 4) -> list[dict[str, Any]]:
    """Pick a balanced mix of pending tasks across Backlog, Today, and Tomorrow (excludes Projects)."""
    buckets = {
        "backlog": [t for t in ag.get("backlog_tasks", []) if not bool(t.get("completed", False))],
        "today": [t for t in ag.get("today_tasks", []) if not bool(t.get("completed", False))],
        "tomorrow": [t for t in ag.get("tomorrow_tasks", []) if not bool(t.get("completed", False))],
    }
    picked: list[dict[str, Any]] = []
    seen: set[int] = set()

    def _take(task: dict[str, Any], default_bucket: str) -> bool:
        tid = int(task.get("id", 0))
        if tid <= 0 or tid in seen:
            return False
        seen.add(tid)
        picked.append(
            {
                "id": tid,
                "title": str(task.get("title", "")).strip(),
                "bucket": str(task.get("bucket", default_bucket)),
                "age_label": str(task.get("age_label", "")),
            }
        )
        return True

    # Round-robin across backlog -> today -> tomorrow so all three get represented
    idx = 0
    while len(picked) < limit:
        added_any = False
        for key in ("backlog", "today", "tomorrow"):
            lst = buckets[key]
            if idx < len(lst) and len(picked) < limit:
                if _take(lst[idx], key):
                    added_any = True
        if not added_any:
            break
        idx += 1
    return picked


def _offline_roast_fallback(
    picked: list[dict[str, Any]],
    backlog_titles: list[str],
    today_titles: list[str],
    tomorrow_titles: list[str],
    rank_label: str,
    intensity: str,
) -> dict[str, str]:
    if not picked:
        return {
            "roast": f"Empty list at {rank_label}? Either you're actually locked in or you're hiding your tasks from me.",
            "challenge_headline": "Add at least one real task before trying to flex.",
            "taunt": "No tasks, no RP. Put something on Today, Tomorrow, or Backlog.",
        }

    parts: list[str] = []
    if backlog_titles:
        parts.append(
            f"{len(backlog_titles)} rotting backlog task(s) (like '{backlog_titles[0]}')"
        )
    if today_titles:
        parts.append(
            f"{len(today_titles)} unfinished Today task(s) ('{today_titles[0]}')"
        )
    if tomorrow_titles:
        parts.append(
            f"and you're already daydreaming about '{tomorrow_titles[0]}' for Tomorrow"
        )
    evidence = ", ".join(parts) if parts else f"'{picked[0]['title']}'"

    if intensity == "brutal":
        roast = (
            f"Sitting in {rank_label} with {evidence}? Peak big-dreamer delusion — writing ambitious "
            f"Today and Tomorrow wishlists doesn't count as actually finishing them."
        )
        taunt = "Prove you're not all talk: clear every task below in 24 hours or eat a brutal roast and -40 RP."
    elif intensity == "playful":
        roast = (
            f"Big dreamer alert, {rank_label}! You've got {evidence} — love the ambition, "
            f"now let's see if Today-you can actually keep up with Tomorrow-you's wishlist."
        )
        taunt = "Knock these out within 24 hours for +50 bonus RP."
    else:
        roast = (
            f"Hardstuck {rank_label} acting like a superhero planner with {evidence}. "
            f"Stop stacking ambitious Tomorrow tasks when you haven't even survived Today."
        )
        taunt = "24 hours on the clock. Clear every task below or take the L (-40 RP)."
    return {
        "roast": roast,
        "challenge_headline": f"24-Hour Reality Check ({len(picked)} tasks)",
        "taunt": taunt,
    }


def _offline_failure_roast(missed: list[dict[str, Any]], rank_label: str, intensity: str) -> str:
    titles = ", ".join(f"'{m.get('title', 'task')}'" for m in missed[:3])
    if intensity == "playful":
        return (
            f"Time's up, {rank_label}! You left {len(missed)} challenged task(s) unfinished ({titles}). "
            f"Shaking off -40 RP — hit Redemption and bounce back."
        )
    if intensity == "brutal":
        return (
            f"24 whole hours and you STILL ducked {titles}. "
            f"Absolute disasterclass for a {rank_label}. -40 RP deducted and your challenge streak is wiped to zero. "
            f"Stop making excuses and run the redemption challenge."
        )
    return (
        f"You failed the 1-day challenge, {rank_label}. Missed: {titles}. "
        f"That's -40 RP and a broken streak — prove you're not all talk on the next run."
    )


def _generate_failure_roast_llm(
    paths: AppPaths,
    config: dict[str, Any],
    missed: list[dict[str, Any]],
    rank_label: str,
    intensity: str,
) -> tuple[str, str]:
    sys_prompt = (
        f"You are Velpane's {intensity} AI accountability coach. "
        "The user FAILED their 24-hour task challenge. Roast them hard (sharp, witty, motivating, "
        "no slurs or self-harm) citing the exact missed tasks and their current rank. "
        'Return ONLY valid JSON: {"failure_roast":"2-3 punchy sentences"}'
    )
    user_prompt = json.dumps(
        {"rank": rank_label, "missed_tasks": [m.get("title", "") for m in missed]},
        ensure_ascii=False,
    )
    parsed, label = chat_json_failover(paths, config, sys_prompt, user_prompt, max_tokens=260)
    if parsed and isinstance(parsed.get("failure_roast"), str) and parsed["failure_roast"].strip():
        return parsed["failure_roast"].strip(), label
    return _offline_failure_roast(missed, rank_label, intensity), f"{label} (Offline)"


def evaluate_active_challenge(
    paths: AppPaths,
    config: dict[str, Any],
    *,
    now_epoch: float | None = None,
    use_ai_on_fail: bool = True,
) -> dict[str, Any]:
    """Check whether the active 1-day challenge was won, failed, or still in progress."""
    now = float(now_epoch if now_epoch is not None else time.time())
    state = load_roast_state(paths)
    if state["status"] != "active" or not state["target_tasks"]:
        return state

    ag = build_agenda_snapshot(paths, config)
    all_by_id: dict[int, dict[str, Any]] = {
        int(t.get("id", 0)): t
        for t in (ag.get("today_tasks", []) + ag.get("tomorrow_tasks", []) + ag.get("backlog_tasks", []))
    }

    updated_targets: list[dict[str, Any]] = []
    unfinished: list[dict[str, Any]] = []
    for item in state["target_tasks"]:
        tid = int(item.get("id", 0))
        live = all_by_id.get(tid)
        # If task was checked off OR deleted/cleared after completion, treat as completed
        is_done = True if live is None else bool(live.get("completed", False))
        entry = dict(item)
        entry["completed"] = is_done
        updated_targets.append(entry)
        if not is_done:
            unfinished.append(entry)

    state["target_tasks"] = updated_targets
    rank_snap = build_rank_snapshot(paths)
    rank_label = str(rank_snap.get("label", "Drifter I"))

    if not unfinished:
        state["status"] = "won"
        state["missed_tasks"] = []
        if not state.get("rp_settled", False):
            state["wins"] = state.get("wins", 0) + 1
            state["challenge_streak"] = state.get("challenge_streak", 0) + 1
            state["rp_settled"] = True
            if config.get("rank", {}).get("enabled", False):
                apply_challenge_rp(paths, CHALLENGE_WIN_RP, won=True)
        save_roast_state(paths, state)
        return state

    if state["deadline_epoch"] > 0 and now > state["deadline_epoch"]:
        state["status"] = "failed"
        state["missed_tasks"] = unfinished
        intensity = state.get("intensity", "savage")
        if use_ai_on_fail:
            fail_msg, model_lbl = _generate_failure_roast_llm(paths, config, unfinished, rank_label, intensity)
            state["failure_roast"] = fail_msg
            state["model_label"] = model_lbl
        else:
            state["failure_roast"] = _offline_failure_roast(unfinished, rank_label, intensity)
        if not state.get("rp_settled", False):
            state["losses"] = state.get("losses", 0) + 1
            state["challenge_streak"] = 0
            state["rp_settled"] = True
            if config.get("rank", {}).get("enabled", False):
                apply_challenge_rp(paths, CHALLENGE_FAIL_RP, won=False)
        save_roast_state(paths, state)
        return state

    save_roast_state(paths, state)
    return state


def generate_roast_and_challenge(
    paths: AppPaths,
    config: dict[str, Any],
    *,
    intensity: str | None = None,
    now_epoch: float | None = None,
    use_ai: bool = True,
) -> dict[str, Any]:
    """Scan Backlog/Today/Tomorrow, roast the user, and lock in a fresh 1-day challenge."""
    now = float(now_epoch if now_epoch is not None else time.time())
    prev = evaluate_active_challenge(paths, config, now_epoch=now, use_ai_on_fail=use_ai)

    roast_cfg = config.get("roast_agent", {})
    lvl = str(intensity or roast_cfg.get("intensity", "savage")).strip().lower()
    if lvl not in VALID_INTENSITIES:
        lvl = "savage"
    hours = max(1, min(72, int(roast_cfg.get("challenge_hours", 24) or 24)))

    ag = build_agenda_snapshot(paths, config)
    picked = _pick_challenge_tasks(ag, limit=4)
    backlog_pending = [
        {"title": str(t.get("title", "")).strip(), "age": str(t.get("age_label", ""))}
        for t in ag.get("backlog_tasks", [])
        if not bool(t.get("completed", False))
    ][:8]
    today_pending = [
        str(t.get("title", "")).strip()
        for t in ag.get("today_tasks", [])
        if not bool(t.get("completed", False))
    ][:8]
    tomorrow_pending = [
        str(t.get("title", "")).strip()
        for t in ag.get("tomorrow_tasks", [])
        if not bool(t.get("completed", False))
    ][:8]
    backlog_titles = [b["title"] for b in backlog_pending]

    rank_snap = build_rank_snapshot(paths)
    rank_label = str(rank_snap.get("label", "Drifter I"))
    streak_days = int(rank_snap.get("current_streak", 0))

    if not picked:
        fallback = _offline_roast_fallback([], [], [], [], rank_label, lvl)
        state = {
            **prev,
            "status": "idle",
            "intensity": lvl,
            "model_label": "Local",
            "roast": fallback["roast"],
            "challenge_headline": fallback["challenge_headline"],
            "taunt": fallback["taunt"],
            "failure_roast": "",
            "target_tasks": [],
            "missed_tasks": [],
            "created_epoch": now,
            "deadline_epoch": 0.0,
            "rp_settled": True,
        }
        save_roast_state(paths, state)
        return state

    ai_result: dict[str, Any] | None = None
    model_label = "Offline"
    if use_ai:
        tone_guide = {
            "playful": "cheeky, teasing, high-energy friend who calls out over-ambition with humor",
            "savage": "razor-sharp, sarcastic, no-mercy accountability rival who destroys excuses",
            "brutal": "ruthless, scathing, hilariously unfiltered drill-sergeant rival who tears apart delusion and procrastination (still motivating, zero slurs or self-harm)",
        }[lvl]
        sys_prompt = (
            f"You are Velpane's AI Roast & Challenge Agent — a {tone_guide}. "
            "Do NOT only mention backlog! Call out specific task names across ALL non-empty buckets provided:\n"
            "- Backlog: rotting graveyard of broken promises.\n"
            "- Today's To-Do: over-scheduled or still untouched while the clock burns.\n"
            "- Tomorrow's To-Do: mock their 'big dreamer' / overly ambitious fantasy planning when Today and Backlog aren't even cleared yet.\n"
            "- Rank & Streak: jab at their current tactical rank and streak.\n"
            "Be specific, punchy, and actually funny — never generic corporate productivity clichés. "
            'Return ONLY valid JSON: {"roast":"3-4 sharp, specific sentences roasting backlog + today + tomorrow ambition","challenge_headline":"punchy title <=65 chars","taunt":"1-sentence 24h dare with -40 RP threat"}'
        )
        payload = {
            "rank": rank_label,
            "daily_task_streak": streak_days,
            "today_done_vs_total": f"{ag.get('done_count', 0)}/{ag.get('total_count', 0)}",
            "backlog_pending": backlog_pending,
            "today_pending": today_pending,
            "tomorrow_pending": tomorrow_pending,
            "challenge_targets": picked,
        }
        ai_result, model_label = chat_json_failover(
            paths,
            config,
            sys_prompt,
            json.dumps(payload, ensure_ascii=False),
            max_tokens=420,
        )

    fallback = _offline_roast_fallback(
        picked,
        backlog_titles,
        today_pending,
        tomorrow_pending,
        rank_label,
        lvl,
    )
    roast_txt = str((ai_result or {}).get("roast", "")).strip() or fallback["roast"]
    headline_txt = str((ai_result or {}).get("challenge_headline", "")).strip() or fallback["challenge_headline"]
    taunt_txt = str((ai_result or {}).get("taunt", "")).strip() or fallback["taunt"]
    if not ai_result:
        model_label = f"{model_label} (Offline)" if model_label and model_label != "Offline" else "Offline"

    state = {
        "status": "active",
        "created_epoch": now,
        "deadline_epoch": now + hours * 3600.0,
        "intensity": lvl,
        "model_label": model_label,
        "roast": roast_txt,
        "challenge_headline": headline_txt,
        "taunt": taunt_txt,
        "failure_roast": "",
        "target_tasks": [{**t, "completed": False} for t in picked],
        "missed_tasks": [],
        "challenge_streak": int(prev.get("challenge_streak", 0)),
        "wins": int(prev.get("wins", 0)),
        "losses": int(prev.get("losses", 0)),
        "rp_settled": False,
    }
    save_roast_state(paths, state)
    return state


def format_time_remaining(deadline_epoch: float, *, now_epoch: float | None = None) -> str:
    now = float(now_epoch if now_epoch is not None else time.time())
    rem = int(deadline_epoch - now)
    if rem <= 0:
        return "Expired"
    hrs, rem = divmod(rem, 3600)
    mins = rem // 60
    if hrs > 0:
        return f"{hrs}h {mins:02d}m left"
    return f"{mins}m left"
