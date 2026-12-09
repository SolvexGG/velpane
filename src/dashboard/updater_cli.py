"""CLI interface for Desktop Dashboard Update Manager (`dashboard-updater`)."""

from __future__ import annotations

import argparse
import json
import sys

from .config import AppPaths
from .updater import (
    bootstrap_current_version,
    check_for_updates,
    install_update,
    load_update_state,
    switch_version,
    sync_update_timer,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Desktop Dashboard Update Manager & Version Rollback.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_check = sub.add_parser("check", help="Check GitHub for new commits on main.")
    p_check.add_argument("--scheduled", action="store_true", help="Respect auto_check interval settings.")

    p_status = sub.add_parser("status", help="Show current update state.")
    p_status.add_argument("--json", action="store_true", help="Output raw JSON.")

    p_inst = sub.add_parser("install", help="Download, validate, and atomically install latest update.")
    p_inst.add_argument("--from-settings", action="store_true", help="Mark Settings app restart hint.")

    p_sw = sub.add_parser("switch", help="Toggle between current and preserved previous version.")
    p_sw.add_argument("--from-settings", action="store_true", help="Mark Settings app restart hint.")

    p_rest = sub.add_parser("restore", help="Restore latest preserved version after a rollback.")
    p_rest.add_argument("--from-settings", action="store_true", help="Mark Settings app restart hint.")

    sub.add_parser("bootstrap", help="Migrate flat install into versioned symlink layout.")
    sub.add_parser("sync-timer", help="Sync systemd update-check timer with config.json.")

    args = parser.parse_args(argv)
    paths = AppPaths.detect()
    paths.ensure_dirs()

    if args.cmd == "check":
        st = check_for_updates(paths, scheduled=args.scheduled)
        print(json.dumps(st, indent=2))
        return 0 if st.get("check_status") != "error" else 1

    if args.cmd == "status":
        st = load_update_state(paths)
        if args.json:
            print(json.dumps(st, indent=2))
        else:
            print(f"Installed: v{st['installed_version']} ({st['installed_commit'][:7] or 'local'})")
            print(f"Latest:    v{st['latest_version']} ({st['latest_commit'][:7] or 'unknown'})")
            prev_s = f"v{st['previous_version']} ({st['previous_commit'][:7]})" if st.get("previous_commit") else "None"
            print(f"Previous:  {prev_s}")
            print(f"Status:    {st['check_status']} / {st['operation_status']}")
            if st.get("last_error"):
                print(f"Error:     {st['last_error']}")
        return 0

    if args.cmd == "install":
        ok, st = install_update(paths, from_settings=args.from_settings)
        print(st.get("progress_message") or st.get("last_error") or ("OK" if ok else "Failed"))
        return 0 if ok else 1

    if args.cmd == "switch":
        ok, st = switch_version(paths, from_settings=args.from_settings)
        print(st.get("progress_message") or st.get("last_error") or ("OK" if ok else "Failed"))
        return 0 if ok else 1

    if args.cmd == "restore":
        st = load_update_state(paths)
        if not st.get("is_rolled_back"):
            print("Already on latest version.")
            return 0
        ok, st = switch_version(paths, from_settings=args.from_settings)
        print(st.get("progress_message") or st.get("last_error") or ("OK" if ok else "Failed"))
        return 0 if ok else 1

    if args.cmd == "bootstrap":
        bootstrap_current_version(paths)
        print("Versioned layout verified.")
        return 0

    if args.cmd == "sync-timer":
        ok, msg = sync_update_timer(paths)
        print(msg)
        return 0 if ok else 1

    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
