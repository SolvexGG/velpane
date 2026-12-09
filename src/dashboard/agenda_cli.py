"""CLI helper for managing tasks from terminal or scripts."""

from __future__ import annotations

import argparse
import sys

from .config import AppPaths, load_config
from .modules.agenda import (
    _age_label,
    add_task,
    clear_completed,
    edit_task,
    load_agenda,
    remove_task,
    toggle_task,
)
from .runner import run_update


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline Daily Agenda CLI.")
    parser.add_argument("--add", metavar="TITLE", help="Add a task.")
    parser.add_argument("--bucket", choices=("today", "tomorrow", "backlog"), default="today", help="Target bucket for --add.")
    parser.add_argument("--edit", nargs=2, metavar=("ID", "TITLE"), help="Edit a task's title by ID.")
    parser.add_argument("--toggle", metavar="ID", type=int, help="Toggle task by ID.")
    parser.add_argument("--remove", metavar="ID", type=int, help="Remove task by ID.")
    parser.add_argument("--clear-done", action="store_true", help="Remove completed tasks.")
    parser.add_argument("--list", action="store_true", help="List today's tasks and backlog.")
    args = parser.parse_args(argv)

    paths = AppPaths.detect()
    paths.ensure_dirs()
    cfg = load_config(paths)
    carry = bool(cfg.get("agenda", {}).get("carry_over_unfinished", True))

    if args.add:
        item = add_task(paths, args.add, carry_over_unfinished=carry, bucket=args.bucket)
        run_update(paths, render_only=True)
        print(f"Added #{item.task_id}: {item.title}")
        return 0
    if args.edit:
        try:
            tid = int(args.edit[0])
        except ValueError:
            print("Invalid task ID.")
            return 1
        if edit_task(paths, tid, args.edit[1], carry_over_unfinished=carry):
            run_update(paths, render_only=True)
            print(f"Updated #{tid}: {args.edit[1]}")
            return 0
        print(f"Task #{tid} not found.")
        return 1
    if args.toggle is not None:
        if toggle_task(paths, args.toggle, carry_over_unfinished=carry):
            run_update(paths, render_only=True)
            return 0
        return 1
    if args.remove is not None:
        if remove_task(paths, args.remove, carry_over_unfinished=carry):
            run_update(paths, render_only=True)
            return 0
        return 1
    if args.clear_done:
        count = clear_completed(paths, carry_over_unfinished=carry)
        run_update(paths, render_only=True)
        print(f"Cleared {count} completed task(s).")
        return 0

    day_str, tasks = load_agenda(paths, carry_over_unfinished=carry)
    today_tasks = [t for t in tasks if t.bucket == "today"]
    tomorrow_tasks = [t for t in tasks if t.bucket == "tomorrow"]
    backlog_tasks = [t for t in tasks if t.bucket == "backlog"]

    print(f"Today's Agenda ({day_str}):")
    if not today_tasks:
        print("  (empty)")
    for task in today_tasks:
        mark = "x" if task.completed else " "
        print(f"  {task.task_id}. [{mark}] {task.title}")

    if tomorrow_tasks:
        print("\nTomorrow's To-Do:")
        for task in tomorrow_tasks:
            mark = "x" if task.completed else " "
            print(f"  {task.task_id}. [{mark}] {task.title}")

    if backlog_tasks:
        print("\nBacklog:")
        for task in backlog_tasks:
            mark = "x" if task.completed else " "
            age = _age_label(task.created_date, day_str)
            tag = f" ({age})" if age else ""
            print(f"  {task.task_id}. [{mark}] {task.title}{tag}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
