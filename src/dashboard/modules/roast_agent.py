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


def _pick_challenge_tasks(ag: dict[str, Any], limit: int = 3) -> list[dict[str, Any]]:
    """Pick Today's pending tasks plus at most 1 most-important (oldest) Backlog task.

    Strictly excludes Tomorrow's tasks and Long-Term Projects from the 1-day challenge.
    """
    today_pending = [t for t in ag.get("today_tasks", []) if not bool(t.get("completed", False))]
    backlog_pending = [t for t in ag.get("backlog_tasks", []) if not bool(t.get("completed", False))]

    picked: list[dict[str, Any]] = []
    seen: set[int] = set()

    def _take(task: dict[str, Any], default_bucket: str) -> None:
        tid = int(task.get("id", 0))
        if tid <= 0 or tid in seen:
            return
        seen.add(tid)
        picked.append(
            {
                "id": tid,
                "title": str(task.get("title", "")).strip(),
                "bucket": str(task.get("bucket", default_bucket)),
                "age_label": str(task.get("age_label", "")),
            }
        )

    # Focus on Today's tasks first (leave 1 slot for the oldest/most important Backlog task if present)
    today_cap = limit - 1 if (backlog_pending and limit >= 2) else limit
    for task in today_pending[:today_cap]:
        _take(task, "today")

    # Add the single most important (oldest) Backlog task
    if backlog_pending and len(picked) < limit:
        _take(backlog_pending[0], "backlog")

    # If Today had fewer tasks than today_cap, fill remaining slots from Today first, then at most 1 extra Backlog
    for task in today_pending[today_cap:]:
        if len(picked) >= limit:
            break
        _take(task, "today")
    if not today_pending and len(backlog_pending) > 1 and len(picked) < min(2, limit):
        _take(backlog_pending[1], "backlog")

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
            f"Chat, are we seeing this? Bro is parked in {rank_label} with {evidence} — "
            f"writing a Tomorrow schedule like he's a 10x anime protagonist when Today's list is still on 0% HP. "
            f"Actual comedy, dud."
        )
        taunt = "24 hours on the clock, dud — clear these or chat gets to watch you eat -40 RP."
    elif intensity == "playful":
        roast = (
            f"Okay dud, {rank_label} with {evidence}? Love the main-character ambition, "
            f"you're queuing Tomorrow's boss fights before even beating the tutorial today."
        )
        taunt = "Clear these in 24 hours and collect an easy +50 RP W."
    else:
        roast = (
            f"Look at this list, dud — {rank_label} with {evidence}. "
            f"Bro really wrote a whole Tomorrow fan-fiction while the backlog is sitting there like an abandoned Minecraft server."
        )
        taunt = "24 hours to beat the allegations. Clear every task below or take the -40 RP L."
    return {
        "roast": roast,
        "challenge_headline": f"24-Hour Beat-The-Allegations Run ({len(picked)} tasks)",
        "taunt": taunt,
    }


def _offline_failure_roast(missed: list[dict[str, Any]], rank_label: str, intensity: str) -> str:
    titles = ", ".join(f"'{m.get('title', 'task')}'" for m in missed[:3])
    if intensity == "playful":
        return (
            f"Oof, buzzer beater missed, {rank_label}! {titles} survived the 24h timer. "
            f"That's -40 RP — run it back on Redemption."
        )
    if intensity == "brutal":
        return (
            f"Chat, clip it — 24 whole hours and bro got 3-0'd by {titles}. "
            f"Peak {rank_label} gameplay right there, -40 RP and the streak is gone. Run it back."
        )
    return (
        f"Nah dud, {titles} really just outlasted you for a full 24 hours in {rank_label}. "
        f"-40 RP and a reset streak — hit Redemption and beat the allegations."
    )


def _generate_failure_roast_llm(
    paths: AppPaths,
    config: dict[str, Any],
    missed: list[dict[str, Any]],
    rank_label: str,
    intensity: str,
) -> tuple[str, str]:
    sys_prompt = (
        f"You are Velpane's {intensity} comedic roast-battle accountability rival (chaotic Twitch streamer / xQc-style banter). "
        "The user FAILED their 24-hour task challenge. Roast them in a hilarious, methodical, punchy way — "
        "like a funny roast battle or Twitch streamer reacting to a whiffed clutch ('dud', 'chat', absurd gaming/anime analogies). "
        "NEVER sound genuinely angry, toxic, or mean-spirited, and NEVER call them worthless or attack their character — keep it 100% comedy aimed at their tasks, over-ambition, and missed clutch. "
        'Return ONLY valid JSON: {"failure_roast":"2-3 hilarious, punchy sentences citing the exact missed tasks and rank"}'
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


def _leaks_tomorrow_task(text: str, tomorrow_titles: list[str], allowed_titles: list[str]) -> bool:
    """Return True if challenge text accidentally references a Tomorrow task."""
    low = text.lower()
    if not low or not tomorrow_titles:
        return False
    allowed_low = {t.lower().strip() for t in allowed_titles if t.strip()}
    for raw in tomorrow_titles:
        t = raw.lower().strip()
        if not t or t in allowed_low:
            continue
        if len(t) >= 4 and t in low:
            return True
    return False


def sanitize_challenge_taunt(
    taunt: str,
    tomorrow_titles: list[str],
    picked: list[dict[str, Any]],
) -> str:
    """Guarantee the 24h challenge dare NEVER asks the user to do Tomorrow's tasks."""
    allowed_titles = [str(p.get("title", "")).strip() for p in picked if str(p.get("title", "")).strip()]
    if taunt.strip() and not _leaks_tomorrow_task(taunt, tomorrow_titles, allowed_titles):
        return taunt.strip()
    names = ", ".join(f"'{t}'" for t in allowed_titles[:3])
    if names:
        return f"24 hours on the clock, dud — clear {names} today or eat -40 RP."
    return "24 hours on the clock, dud — clear Today's tasks or eat -40 RP."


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
            "playful": "funny, chaotic Twitch-streamer friend teasing your over-ambitious task list with lighthearted gaming analogies",
            "savage": "methodical, rapid-fire roast-battle comic with chaotic xQc-style Twitch streamer delivery ('dud', 'chat', absurd comparisons, disbelief at your schedule)",
            "brutal": "peak chaotic xQc / roast-battle comedy — ruthless, hyper-specific punchlines, absurd gaming/anime metaphors, and comedic disbelief at your schedule",
        }[lvl]
        sys_prompt = (
            f"You are Velpane's AI Roast & Challenge Agent — {tone_guide}. "
            "RULES FOR THE ROAST:\n"
            "- Be genuinely FUNNY and methodical (setup -> punchline), like a comedy roast battle or xQc reacting on stream ('dud', 'chat', gaming/anime metaphors).\n"
            "- NEVER sound genuinely mad, crashing out, bitter, or mean-spirited. NEVER insult the user's self-worth or call them worthless/pathetic/loser. Attack the *list*, the *ambition*, and the *comedy of the schedule*.\n"
            "- Roast ALL non-empty buckets specifically by task name in `roast`:\n"
            "  * TOP_BACKLOG_TASKS: ancient fossils collecting dust like an abandoned save file.\n"
            "  * TODAY_TASKS_TO_COMPLETE: untouched while bro is queuing side-quests.\n"
            "  * TOMORROW_TASKS_DO_NOT_CHALLENGE_TODAY: hilarious 'big dreamer' main-character over-scheduling. Those are TOMORROW's problems — joke about them in `roast`, NEVER ask the user to complete them today!\n"
            "  * Rank & Streak: funny competitive-rank banter.\n"
            "- STRICT CHALLENGE RULE for `taunt` and `challenge_headline`: ONLY mention tasks from `ALLOWED_CHALLENGE_TASKS_ONLY` (Today's tasks + at most 1 top Backlog task). NEVER mention any task from `TOMORROW_TASKS_DO_NOT_CHALLENGE_TODAY` in `taunt` or `challenge_headline`!\n"
            'Return ONLY valid JSON: {"roast":"3-4 hilarious, punchy roast-battle sentences","challenge_headline":"funny punchy title <=65 chars","taunt":"1-2 sentence text-only 24h dare targeting ONLY ALLOWED_CHALLENGE_TASKS_ONLY with -40 RP banter"}'
        )
        payload = {
            "rank": rank_label,
            "daily_task_streak": streak_days,
            "today_done_vs_total": f"{ag.get('done_count', 0)}/{ag.get('total_count', 0)}",
            "TODAY_TASKS_TO_COMPLETE": today_pending,
            "TOP_BACKLOG_TASKS": backlog_pending,
            "TOMORROW_TASKS_DO_NOT_CHALLENGE_TODAY": tomorrow_pending,
            "ALLOWED_CHALLENGE_TASKS_ONLY": [str(p.get("title", "")) for p in picked],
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
    raw_headline = str((ai_result or {}).get("challenge_headline", "")).strip() or fallback["challenge_headline"]
    allowed_titles = [str(p.get("title", "")) for p in picked]
    headline_txt = (
        fallback["challenge_headline"]
        if _leaks_tomorrow_task(raw_headline, tomorrow_pending, allowed_titles)
        else raw_headline
    )
    raw_taunt = str((ai_result or {}).get("taunt", "")).strip() or fallback["taunt"]
    taunt_txt = sanitize_challenge_taunt(raw_taunt, tomorrow_pending, picked)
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
