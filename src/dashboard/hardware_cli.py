"""CLI helper for managing tracked PC hardware parts."""

from __future__ import annotations

import argparse
import sys

from .config import AppPaths, load_config
from .modules.hardware import (
    CATEGORIES,
    add_or_overwrite_part,
    clear_all_parts,
    fetch_hardware_prices,
    format_inr,
    load_hardware,
    remove_part,
    set_global_tracking,
    toggle_part_enabled,
)
from .runner import run_update


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Indian PC Hardware Price Tracker CLI.")
    parser.add_argument("--add", nargs=2, metavar=("CATEGORY", "PART_NAME"), help=f"Track part ({'/'.join(CATEGORIES)})")
    parser.add_argument("--overwrite", nargs=3, metavar=("ID", "CATEGORY", "PART_NAME"), help="Overwrite tracked part ID")
    parser.add_argument("--remove", type=int, metavar="ID", help="Remove part by ID")
    parser.add_argument("--toggle", type=int, metavar="ID", help="Pause/resume part by ID")
    parser.add_argument("--pause", action="store_true", help="Pause all hardware tracking")
    parser.add_argument("--resume", action="store_true", help="Resume all hardware tracking")
    parser.add_argument("--clear", action="store_true", help="Clear all tracked parts")
    parser.add_argument("--hunt", type=int, nargs="?", const=-1, metavar="ID", help="Run live price hunt now (all or ID)")
    parser.add_argument("--list", action="store_true", help="List tracked parts")
    args = parser.parse_args(argv)

    paths = AppPaths.detect()
    paths.ensure_dirs()
    cfg = load_config(paths)

    if args.add:
        entry = add_or_overwrite_part(paths, args.add[0], args.add[1])
        run_update(paths, render_only=True)
        fetch_hardware_prices(paths, cfg, only_part_id=int(entry["id"]))
        run_update(paths, render_only=True)
        print(f"Tracked #{entry['id']}: [{entry['category']}] {entry['query']}")
        return 0

    if args.overwrite:
        entry = add_or_overwrite_part(paths, args.overwrite[1], args.overwrite[2], replace_id=int(args.overwrite[0]))
        run_update(paths, render_only=True)
        fetch_hardware_prices(paths, cfg, only_part_id=int(entry["id"]))
        run_update(paths, render_only=True)
        print(f"Overwrote #{entry['id']}: [{entry['category']}] {entry['query']}")
        return 0

    if args.remove is not None:
        ok = remove_part(paths, args.remove)
        run_update(paths, render_only=True)
        return 0 if ok else 1

    if args.toggle is not None:
        ok = toggle_part_enabled(paths, args.toggle)
        run_update(paths, render_only=True)
        return 0 if ok else 1

    if args.pause:
        set_global_tracking(paths, False)
        run_update(paths, render_only=True)
        return 0

    if args.resume:
        set_global_tracking(paths, True)
        run_update(paths, render_only=True)
        return 0

    if args.clear:
        clear_all_parts(paths)
        run_update(paths, render_only=True)
        return 0

    if args.hunt is not None:
        only_id = None if args.hunt == -1 else args.hunt
        fetch_hardware_prices(paths, cfg, only_part_id=only_id)
        run_update(paths, render_only=True)
        return 0

    store = load_hardware(paths)
    print(f"Hardware Tracking: {'ENABLED' if store['tracking_enabled'] else 'PAUSED'}")
    for it in store["items"]:
        st = "ON" if it.get("enabled", True) else "PAUSED"
        print(f"  #{it['id']} [{it['category']}] {it['query']} — {format_inr(it.get('price_inr'))} ({it.get('store') or st})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
