"""Offline Daily Agenda & To-Do List module with Today, Tomorrow, Backlog, and Long-Term Projects."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from ..config import AppPaths, read_json_safe, write_json_atomic

VALID_BUCKETS: tuple[str, ...] = ("today", "tomorrow", "backlog", "projects")


@dataclass
class TaskItem:
    task_id: int
    title: str
    completed: bool = False
    created_date: str = ""
    is_backlog: bool = False
    bucket: str = "today"
    rp: int | None = None
    difficulty: str = ""
    rp_audited: bool = False

    def __post_init__(self) -> None:
        if self.bucket not in VALID_BUCKETS:
            self.bucket = "backlog" if self.is_backlog else "today"
        self.is_backlog = self.bucket == "backlog"
        if self.rp is not None:
            try:
                val = int(self.rp)
                self.rp = val if val > 0 else None
            except (TypeError, ValueError):
                self.rp = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": self.task_id,
            "title": self.title,
            "completed": self.completed,
            "created_date": self.created_date,
            "is_backlog": self.bucket == "backlog",
            "bucket": self.bucket,
            "rp": self.rp,
            "difficulty": self.difficulty,
            "rp_audited": bool(self.rp_audited),
        }
        return payload


def _today_iso() -> str:
    return date.today().isoformat()


def _age_label(created_date: str, current_day: str) -> str:
    if not created_date:
        return ""
    try:
        d0 = date.fromisoformat(created_date)
        d1 = date.fromisoformat(current_day)
        delta = (d1 - d0).days
        if delta <= 0:
            return ""
        return f"{delta}d"
    except ValueError:
        return ""


def _sanitize_tasks(raw_tasks: Any, default_date: str) -> list[TaskItem]:
    if not isinstance(raw_tasks, list):
        return []
    result: list[TaskItem] = []
    seen_ids: set[int] = set()
    for entry in raw_tasks:
        if not isinstance(entry, dict):
            continue
        title = str(entry.get("title", "")).strip()
        if not title:
            continue
        try:
            tid = int(entry.get("id", 0))
        except (TypeError, ValueError):
            tid = 0
        if tid <= 0 or tid in seen_ids:
            tid = (max(seen_ids) + 1) if seen_ids else 1
        seen_ids.add(tid)
        created = str(entry.get("created_date", "")).strip() or default_date
        raw_bucket = str(entry.get("bucket", "")).strip().lower()
        is_backlog = bool(entry.get("is_backlog", False))
        bucket = raw_bucket if raw_bucket in VALID_BUCKETS else ("backlog" if is_backlog else "today")
        raw_rp = entry.get("rp")
        parsed_rp: int | None = None
        if raw_rp is not None and not isinstance(raw_rp, bool):
            try:
                iv = int(raw_rp)
                if iv > 0:
                    parsed_rp = iv
            except (TypeError, ValueError):
                parsed_rp = None
        difficulty = str(entry.get("difficulty", "") or "").strip()[:32]
        rp_audited = bool(entry.get("rp_audited", False)) and parsed_rp is not None
        result.append(
            TaskItem(
                task_id=tid,
                title=title,
                completed=bool(entry.get("completed", False)),
                created_date=created,
                is_backlog=(bucket == "backlog"),
                bucket=bucket,
                rp=parsed_rp,
                difficulty=difficulty,
                rp_audited=rp_audited,
            )
        )
    return result


def load_agenda(
    paths: AppPaths,
    carry_over_unfinished: bool = True,
    today_str: str | None = None,
) -> tuple[str, list[TaskItem]]:
    current_day = today_str or _today_iso()
    raw = read_json_safe(paths.agenda_file, {"date": current_day, "tasks": []})
    stored_day = str(raw.get("date", current_day)) or current_day
    tasks = _sanitize_tasks(raw.get("tasks", []), default_date=stored_day)

    if stored_day != current_day:
        rolled: list[TaskItem] = []
        for t in tasks:
            if t.bucket == "projects":
                # Long-term projects are completely independent of daily rollover and never enter backlog
                rolled.append(t)
                continue
            if t.completed:
                continue
            if t.bucket == "tomorrow":
                # Midnight flush: Tomorrow's list becomes Today's list, preserving cached RP grade
                rolled.append(
                    TaskItem(
                        task_id=t.task_id,
                        title=t.title,
                        completed=False,
                        created_date=current_day,
                        is_backlog=False,
                        bucket="today",
                        rp=t.rp,
                        difficulty=t.difficulty,
                        rp_audited=t.rp_audited,
                    )
                )
            elif carry_over_unfinished:
                rolled.append(
                    TaskItem(
                        task_id=t.task_id,
                        title=t.title,
                        completed=False,
                        created_date=t.created_date or stored_day,
                        is_backlog=True,
                        bucket="backlog",
                        rp=t.rp,
                        difficulty=t.difficulty,
                        rp_audited=t.rp_audited,
                    )
                )
        tasks = rolled
        save_agenda(paths, tasks, current_day)

    return current_day, tasks


def save_agenda(paths: AppPaths, tasks: list[TaskItem], day_str: str | None = None) -> bool:
    payload = {
        "date": day_str or _today_iso(),
        "tasks": [t.to_dict() for t in tasks],
    }
    return write_json_atomic(paths.agenda_file, payload)


def add_task(
    paths: AppPaths,
    title: str,
    carry_over_unfinished: bool = True,
    bucket: str = "today",
) -> TaskItem:
    cleaned = " ".join(title.strip().split())
    if not cleaned:
        raise ValueError("Task title cannot be empty.")
    norm_bucket = bucket.strip().lower() if isinstance(bucket, str) else "today"
    if norm_bucket not in VALID_BUCKETS:
        norm_bucket = "today"
    day_str, tasks = load_agenda(paths, carry_over_unfinished=carry_over_unfinished)
    next_id = max((t.task_id for t in tasks), default=0) + 1
    item = TaskItem(
        task_id=next_id,
        title=cleaned,
        completed=False,
        created_date=day_str,
        is_backlog=(norm_bucket == "backlog"),
        bucket=norm_bucket,
    )
    tasks.append(item)
    save_agenda(paths, tasks, day_str)
    return item


def edit_task(
    paths: AppPaths,
    task_id: int,
    new_title: str,
    carry_over_unfinished: bool = True,
) -> bool:
    cleaned = " ".join(new_title.strip().split())
    if not cleaned:
        return False
    day_str, tasks = load_agenda(paths, carry_over_unfinished=carry_over_unfinished)
    for task in tasks:
        if task.task_id == task_id:
            if task.title != cleaned:
                task.title = cleaned
                # Clear cached RP so edited task can be re-graded once
                task.rp = None
                task.difficulty = ""
                task.rp_audited = False
            save_agenda(paths, tasks, day_str)
            return True
    return False


def update_task_rp_batch(
    paths: AppPaths,
    grades: dict[int, tuple[int, str]],
    carry_over_unfinished: bool = True,
) -> int:
    """Persist cached (rp, difficulty) grades for one or more tasks atomically."""
    if not grades:
        return 0
    day_str, tasks = load_agenda(paths, carry_over_unfinished=carry_over_unfinished)
    updated = 0
    for task in tasks:
        if task.task_id in grades:
            rp_val, diff_label = grades[task.task_id]
            try:
                safe_rp = max(1, int(rp_val))
            except (TypeError, ValueError):
                continue
            task.rp = safe_rp
            task.difficulty = str(diff_label or "").strip()[:32]
            task.rp_audited = True
            updated += 1
    if updated > 0:
        save_agenda(paths, tasks, day_str)
    return updated


def toggle_task(paths: AppPaths, task_id: int, carry_over_unfinished: bool = True) -> bool:
    day_str, tasks = load_agenda(paths, carry_over_unfinished=carry_over_unfinished)
    for task in tasks:
        if task.task_id == task_id:
            task.completed = not task.completed
            save_agenda(paths, tasks, day_str)
            return True
    return False


def remove_task(paths: AppPaths, task_id: int, carry_over_unfinished: bool = True) -> bool:
    day_str, tasks = load_agenda(paths, carry_over_unfinished=carry_over_unfinished)
    filtered = [t for t in tasks if t.task_id != task_id]
    if len(filtered) == len(tasks):
        return False
    save_agenda(paths, filtered, day_str)
    return True


def clear_completed(paths: AppPaths, carry_over_unfinished: bool = True) -> int:
    day_str, tasks = load_agenda(paths, carry_over_unfinished=carry_over_unfinished)
    remaining = [t for t in tasks if not t.completed]
    removed = len(tasks) - len(remaining)
    if removed > 0:
        save_agenda(paths, remaining, day_str)
    return removed


def build_agenda_snapshot(paths: AppPaths, config: dict[str, Any]) -> dict[str, Any]:
    agenda_cfg = config.get("agenda", {})
    carry = bool(agenda_cfg.get("carry_over_unfinished", True))
    day_str, tasks = load_agenda(paths, carry_over_unfinished=carry)

    today_raw = [t for t in tasks if t.bucket == "today"]
    tomorrow_raw = [t for t in tasks if t.bucket == "tomorrow"]
    backlog_raw = [t for t in tasks if t.bucket == "backlog"]
    projects_raw = [t for t in tasks if t.bucket == "projects"]

    today_ordered = [t for t in today_raw if not t.completed] + [t for t in today_raw if t.completed]
    tomorrow_ordered = [t for t in tomorrow_raw if not t.completed] + [t for t in tomorrow_raw if t.completed]
    backlog_ordered = sorted(
        [t for t in backlog_raw if not t.completed],
        key=lambda t: (t.created_date or day_str, t.task_id),
    ) + sorted(
        [t for t in backlog_raw if t.completed],
        key=lambda t: (t.created_date or day_str, t.task_id),
    )
    projects_ordered = [t for t in projects_raw if not t.completed] + [t for t in projects_raw if t.completed]

    today_dicts = [t.to_dict() for t in today_ordered]
    tomorrow_dicts = [t.to_dict() for t in tomorrow_ordered]
    backlog_dicts = []
    for t in backlog_ordered:
        d = t.to_dict()
        d["age_label"] = _age_label(t.created_date, day_str)
        backlog_dicts.append(d)
    projects_dicts = [t.to_dict() for t in projects_ordered]

    return {
        "date": day_str,
        "done_count": sum(1 for t in today_raw if t.completed),
        "total_count": len(today_raw),
        "tomorrow_count": len(tomorrow_raw),
        "backlog_pending_count": sum(1 for t in backlog_raw if not t.completed),
        "backlog_total_count": len(backlog_raw),
        "projects_pending_count": sum(1 for t in projects_raw if not t.completed),
        "projects_total_count": len(projects_raw),
        "today_tasks": today_dicts,
        "tomorrow_tasks": tomorrow_dicts,
        "backlog_tasks": backlog_dicts,
        "projects_tasks": projects_dicts,
    }
