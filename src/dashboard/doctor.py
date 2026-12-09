"""Phase 6 System Integration Health Check & Resource Profiler (dashboard-doctor)."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

from .config import AppPaths, read_json_safe
from .secrets import secrets_path


def _check_systemd_timer() -> tuple[bool, str]:
    try:
        res = subprocess.run(
            ["systemctl", "--user", "is-active", "desktop-dashboard.timer"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        active = res.stdout.strip() == "active"
        return active, res.stdout.strip() or res.stderr.strip() or "inactive"
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)


def _check_widget_process() -> tuple[bool, str]:
    try:
        res = subprocess.run(
            ["ps", "-eo", "pid,pcpu,rss,args"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        matches = [
            line.strip()
            for line in res.stdout.splitlines()
            if "dashboard.widget" in line and "grep" not in line
        ]
        if not matches:
            return False, "Not running"
        parts = matches[0].split(None, 3)
        pid, pcpu, rss_kb = parts[0], parts[1], int(parts[2])
        rss_mb = rss_kb / 1024.0
        extra = f" (WARNING: {len(matches)} instances)" if len(matches) > 1 else ""
        return len(matches) == 1, f"PID {pid} · RAM {rss_mb:.1f} MB · CPU {pcpu}%{extra}"
    except (OSError, ValueError, IndexError, subprocess.SubprocessError) as exc:
        return False, str(exc)


def run_diagnostics(paths: AppPaths | None = None) -> list[tuple[str, bool, str]]:
    """Run all Phase 6 acceptance checks and return list of (check_name, passed, detail)."""
    resolved = paths or AppPaths.detect()
    results: list[tuple[str, bool, str]] = []

    # 1. Widget process + RAM/CPU
    ok, detail = _check_widget_process()
    results.append(("Widget Process & Footprint", ok, detail))

    # 2. Systemd user timer
    ok, detail = _check_systemd_timer()
    results.append(("systemd User Timer (30m)", ok, detail))

    # 3. Xfce Autostart + Mint Menu entry
    home = Path.home()
    autostart = home / ".config/autostart/desktop-dashboard.desktop"
    menu_entry = home / ".local/share/applications/desktop-dashboard-settings.desktop"
    results.append(("Xfce Autostart Entry", autostart.exists(), str(autostart)))
    results.append(("Mint Settings Menu Entry", menu_entry.exists(), str(menu_entry)))

    # 4. Secrets permission audit (must be 0600)
    sp = secrets_path(resolved)
    if sp.exists():
        mode = stat.S_IMODE(os.stat(sp).st_mode)
        results.append(("Secrets File Security", mode == 0o600, f"chmod {oct(mode)[2:]} ({sp.name})"))
    else:
        results.append(("Secrets File Security", False, "secrets.env not created yet"))

    # 5. RAM-backed runtime snapshot & offline JSON caches
    snap_ok = resolved.runtime_snapshot_file.exists()
    in_ram = str(resolved.runtime_snapshot_file).startswith("/run/")
    results.append(
        ("Runtime Snapshot (tmpfs)", snap_ok, f"{resolved.runtime_snapshot_file} ({'RAM' if in_ram else 'disk'})")
    )

    caches = ["weather.json", "articles.json", "hardware.json", "agenda.json"]
    present = [c for c in caches if (resolved.data_dir / c).exists()]
    results.append(("Offline Caches Ready", len(present) >= 2, f"{len(present)}/4 present: {', '.join(present)}"))

    # 6. Log rotation / size check
    log_p = resolved.cache_dir / "updater.log"
    log_kb = (log_p.stat().st_size / 1024.0) if log_p.exists() else 0.0
    results.append(("Updater Log Size (<256KB)", log_kb <= 260.0, f"{log_kb:.1f} KB"))

    # 7. Update Manager & Versioned Symlinks
    from .updater import load_update_state
    u_st = load_update_state(resolved)
    cur_link = resolved.app_home / "current" if resolved.app_home else None
    has_ver = bool(cur_link and cur_link.is_symlink() and cur_link.exists())
    prev_lbl = f" · prev v{u_st['previous_version']} ({u_st['previous_commit'][:7]})" if u_st.get("previous_commit") else " · no prev"
    results.append(
        (
            "Update Manager & Rollback",
            has_ver,
            f"v{u_st.get('installed_version', '?')} ({u_st.get('installed_commit', '')[:7] or 'local'}){prev_lbl} · {u_st.get('check_status', 'idle')}",
        )
    )

    # 8. Background Update Check Timer
    try:
        u_res = subprocess.run(
            ["systemctl", "--user", "is-active", "desktop-dashboard-update-check.timer"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        u_active = u_res.stdout.strip() == "active"
        results.append(("Update Check Timer (15m)", u_active, u_res.stdout.strip() or "inactive"))
    except (OSError, subprocess.SubprocessError) as exc:
        results.append(("Update Check Timer (15m)", False, str(exc)))

    return results


def main() -> int:
    print("=== Desktop Dashboard Phase 6 Health & Resource Audit ===")
    checks = run_diagnostics()
    passed = 0
    for name, ok, detail in checks:
        badge = "[PASS]" if ok else "[WARN]"
        if ok:
            passed += 1
        print(f"  {badge} {name:<28} {detail}")
    print(f"\nSummary: {passed}/{len(checks)} checks passed.")
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
