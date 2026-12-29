"""Batched & Cached Dynamic RP Difficulty Auditor for Velpane Tasks.

Grades each task ONCE and caches `(rp, difficulty, rp_audited=True)` on the task
in `tasks.json` so API keys are never burned by repeated polling.
- Daily / Tomorrow / Backlog tasks: 5-600 RP
  (Trivial 5-10, Light 15-25, Standard 30-50, Hard 60-110, Epic 150-300, Monumental 350-600)
- Long-Term Projects (`projects` bucket): 150-3,000 RP
  (Epic 250-600, Legendary 800-1500, Mythic 1800-3000)
- Zero-API local heuristic fallback works offline or when `rank.ai_dynamic_rp` is disabled.
"""

from __future__ import annotations

import json
import re
from typing import Any

from ..config import AppPaths
from ..llm import chat_json_failover
from .agenda import TaskItem, load_agenda, update_task_rp_batch

REGULAR_RP_MIN = 5
REGULAR_RP_MAX = 600
PROJECT_RP_MIN = 150
PROJECT_RP_MAX = 3000

_TRIVIAL_RE = re.compile(
    r"\b(drink water|water|brush|make bed|stretch|check email|reply|text|ping|take meds|"
    r"vitamins|shower|walk dog|feed|tidy desk|charge|backup phone|log in)\b",
    re.IGNORECASE,
)
_LIGHT_RE = re.compile(
    r"\b(quick|skim|read notes|review notes|flashcards|15\s*min|20\s*min|organize|"
    r"clean|grocery|groceries|laundry|buy|order|schedule|email|call|watch lecture)\b",
    re.IGNORECASE,
)
_HARD_RE = re.compile(
    r"\b(mock test|full test|pyqs?|previous year|refactor|debug|implement|write essay|"
    r"solve\s+\d+|chapter|workout|gym session|deep work|3\s*hour|4\s*hour|architecture|"
    r"algorithm|shader|rigging|topology|study\s+all|complete\s+chapter)\b",
    re.IGNORECASE,
)
_EPIC_RE = re.compile(
    r"\b(prototype|vertical slice|entire unit|full subject|build app|mini game|"
    r"portfolio|website|redesign|migrate|benchmark|overhaul|course|certification)\b",
    re.IGNORECASE,
)
_MONUMENTAL_RE = re.compile(
    r"\b(homemade gym|home gym|renovate|entire syllabus|full syllabus|complete syllabus|"
    r"build pc|custom desk|furniture|marathon|write book|full album)\b",
    re.IGNORECASE,
)
_MYTHIC_RE = re.compile(
    r"\b(release on steam|ship on steam|steam release|publish.*steam|full game|"
    r"commercial|launch.*store|play store|app store|finish.*game|ship.*v1\.0|"
    r"1\.0 release|publish book|startup|mvp launch)\b",
    re.IGNORECASE,
)


def classify_difficulty(rp: int, bucket: str = "today") -> str:
    """Map an RP value to its difficulty tier label."""
    v = int(rp)
    if bucket == "projects":
        if v >= 1800:
            return "Mythic"
        if v >= 800:
            return "Legendary"
        return "Epic"
    if v <= 10:
        return "Trivial"
    if v <= 25:
        return "Light"
    if v <= 55:
        return "Standard"
    if v <= 120:
        return "Hard"
    if v <= 320:
        return "Epic"
    return "Monumental"


def clamp_rp_for_bucket(rp: int, bucket: str) -> int:
    lo, hi = (PROJECT_RP_MIN, PROJECT_RP_MAX) if bucket == "projects" else (REGULAR_RP_MIN, REGULAR_RP_MAX)
    return max(lo, min(hi, int(rp)))


def estimate_task_rp_local(title: str, bucket: str = "today") -> tuple[int, str]:
    """Zero-API deterministic heuristic grader for offline or non-AI mode."""
    text = " ".join(str(title or "").strip().split())
    if bucket == "projects":
        if _MYTHIC_RE.search(text):
            rp = 2400
        elif _MONUMENTAL_RE.search(text) or _EPIC_RE.search(text):
            rp = 1100
        elif _HARD_RE.search(text):
            rp = 600
        else:
            rp = 450
        rp = clamp_rp_for_bucket(rp, "projects")
        return rp, classify_difficulty(rp, "projects")

    if _MYTHIC_RE.search(text):
        rp = 550
    elif _MONUMENTAL_RE.search(text):
        rp = 500
    elif _EPIC_RE.search(text):
        rp = 220
    elif _HARD_RE.search(text):
        rp = 75 if bucket == "backlog" else 65
    elif _TRIVIAL_RE.search(text):
        rp = 10
    elif _LIGHT_RE.search(text):
        rp = 20
    else:
        # Mild word-count nuance for standard tasks
        words = len(text.split())
        if words <= 2:
            rp = 20
        elif words >= 9:
            rp = 45
        else:
            rp = 35 if bucket == "backlog" else 30

    rp = clamp_rp_for_bucket(rp, bucket)
    return rp, classify_difficulty(rp, bucket)


_SYSTEM_PROMPT = (
    "You are Velpane's strict, fair RP Difficulty Auditor. "
    "Grade each user task by real-world effort, time, and difficulty into integer RP.\n"
    "RULES:\n"
    "- For bucket 'today', 'tomorrow', or 'backlog': RP MUST be between 5 and 600.\n"
    "  * Trivial (1-5 min chore, e.g. drink water, make bed): 5-10\n"
    "  * Light (10-25 min easy task): 15-25\n"
    "  * Standard (30-90 min normal study/work/workout): 30-50\n"
    "  * Hard (2-4 hr deep work, mock test, tough coding/PYQs): 60-110\n"
    "  * Epic (multi-day major milestone): 150-300\n"
    "  * Monumental (massive physical/mental backlog feat, e.g. build a homemade gym): 350-600\n"
    "- For bucket 'projects' (long-term multi-week/month projects): RP MUST be between 150 and 3000.\n"
    "  * Epic (1-3 week project): 250-600\n"
    "  * Legendary (major app, game prototype, big portfolio): 800-1500\n"
    "  * Mythic (massive ship like finishing a full game & releasing on Steam): 1800-3000\n"
    "Return ONLY valid JSON: {\"grades\": [{\"id\": <int>, \"rp\": <int>, \"difficulty\": \"<tier>\"}]}"
)


def audit_ungraded_tasks(
    paths: AppPaths,
    config: dict[str, Any],
    *,
    use_ai: bool | None = None,
    max_batch: int = 20,
    poster_fn: Any | None = None,
) -> dict[int, tuple[int, str]]:
    """Grade all uncompleted tasks missing a cached RP audit in ONE batched call.

    Returns dict of `{task_id: (rp, difficulty)}` that were newly graded and persisted.
    """
    agenda_cfg = config.get("agenda", {}) if isinstance(config, dict) else {}
    carry = bool(agenda_cfg.get("carry_over_unfinished", True))
    rank_cfg = config.get("rank", {}) if isinstance(config, dict) else {}
    ai_enabled = bool(rank_cfg.get("ai_dynamic_rp", True)) if use_ai is None else bool(use_ai)

    _day, tasks = load_agenda(paths, carry_over_unfinished=carry)
    pending: list[TaskItem] = [
        t for t in tasks if (not t.completed) and (not t.rp_audited or t.rp is None)
    ][:max(1, int(max_batch))]

    if not pending:
        return {}

    by_id: dict[int, TaskItem] = {t.task_id: t for t in pending}
    grades: dict[int, tuple[int, str]] = {}

    if ai_enabled:
        payload = {
            "tasks": [
                {"id": t.task_id, "bucket": t.bucket, "title": t.title[:160]}
                for t in pending
            ]
        }
        try:
            parsed, _meta = chat_json_failover(
                paths,
                config,
                _SYSTEM_PROMPT,
                json.dumps(payload, ensure_ascii=False),
                max_tokens=450,
                poster_fn=poster_fn,
            )
        except Exception:
            parsed = None

        if isinstance(parsed, dict):
            raw_grades = parsed.get("grades", [])
            if isinstance(raw_grades, list):
                for entry in raw_grades:
                    if not isinstance(entry, dict):
                        continue
                    try:
                        tid = int(entry.get("id", 0))
                        raw_rp = int(entry.get("rp", 0))
                    except (TypeError, ValueError):
                        continue
                    task = by_id.get(tid)
                    if task is None or raw_rp <= 0:
                        continue
                    clamped = clamp_rp_for_bucket(raw_rp, task.bucket)
                    diff = str(entry.get("difficulty", "") or "").strip()[:24] or classify_difficulty(
                        clamped, task.bucket
                    )
                    grades[tid] = (clamped, diff)

    # Zero-API local fallback for any task not graded by AI (or when AI is off/offline)
    for task in pending:
        if task.task_id not in grades:
            grades[task.task_id] = estimate_task_rp_local(task.title, task.bucket)

    update_task_rp_batch(paths, grades, carry_over_unfinished=carry)
    return grades
