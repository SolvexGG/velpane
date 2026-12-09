"""Shared Update Manager & Atomic Version Rollback Backend for Desktop Dashboard.

Handles:
- Isolated GitHub checking via a bare mirror (NEVER touches ~/projects/desktop-dashboard).
- Atomic staged installation into ~/.local/share/desktop-dashboard-app/versions/<sha>/.
- Atomic symlink switching (current / previous / dashboard) with automatic recovery.
- Reversible rollback (Revert to Previous Version <-> Restore Latest Version).
- Shared atomic JSON state at ~/.local/state/desktop-dashboard/update_state.json.
- Rotating log at ~/.cache/desktop-dashboard/update.log (never logs credentials).
"""

from __future__ import annotations

import compileall
import fcntl
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from . import __version__
from .config import AppPaths, load_config, read_json_safe, write_if_changed_atomic, write_json_atomic

DEFAULT_REPO_URL = "https://github.com/SolvexGG/velpane.git"
DEFAULT_BRANCH = "main"
REQUIRED_PACKAGE_FILES = (
    "__init__.py",
    "config.py",
    "widget.py",
    "settings_app.py",
    "runner.py",
    "updater.py",
)

VERSION_RE = re.compile(r'__version__\s*=\s*["\']([^"\']+)["\']')


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _short_sha(sha: str) -> str:
    s = sha.strip()
    return s[:7] if len(s) >= 7 else s


def _configure_logger(paths: AppPaths) -> logging.Logger:
    logger = logging.getLogger("desktop_dashboard.updater")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    paths.cache_dir.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        paths.update_log_file,
        maxBytes=256 * 1024,
        backupCount=2,
        encoding="utf-8",
    )
    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    logger.addHandler(handler)
    return logger


def default_update_state(installed_version: str = __version__) -> dict[str, Any]:
    return {
        "installed_commit": "",
        "installed_version": installed_version,
        "latest_commit": "",
        "latest_version": installed_version,
        "previous_commit": "",
        "previous_version": "",
        "is_rolled_back": False,
        "update_available": False,
        "check_status": "idle",       # idle | checking | update_available | up_to_date | error
        "operation_status": "idle",   # idle | downloading | verifying | preparing | installing | restarting | success | error
        "progress_message": "",
        "last_checked": "",
        "last_checked_epoch": 0.0,
        "last_error": "",
        "channel": DEFAULT_BRANCH,
        "commit_summary": [],
        "settings_restart_needed": False,
    }


def load_update_state(paths: AppPaths) -> dict[str, Any]:
    base = default_update_state()
    raw = read_json_safe(paths.update_state_file, {})
    if isinstance(raw, dict):
        base.update(raw)
    # Reconcile symlink metadata if versions exist on disk
    cur_meta = _read_symlink_meta(paths.app_home / "current")
    prev_meta = _read_symlink_meta(paths.app_home / "previous")
    if cur_meta.get("commit"):
        base["installed_commit"] = cur_meta["commit"]
    if cur_meta.get("version"):
        base["installed_version"] = cur_meta["version"]
    if prev_meta.get("commit"):
        base["previous_commit"] = prev_meta["commit"]
        base["previous_version"] = prev_meta.get("version", "")
    else:
        base["previous_commit"] = ""
        base["previous_version"] = ""
        base["is_rolled_back"] = False
    return base


def save_update_state(paths: AppPaths, state: dict[str, Any]) -> bool:
    paths.state_dir.mkdir(parents=True, exist_ok=True)
    import json

    serialized = json.dumps(state, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    return write_if_changed_atomic(paths.update_state_file, serialized, fsync=True)


def _read_symlink_meta(link_path: Path) -> dict[str, str]:
    try:
        if not link_path.exists():
            return {}
        resolved = link_path.resolve(strict=True)
        meta = read_json_safe(resolved / "version_meta.json", {})
        if isinstance(meta, dict) and meta.get("commit"):
            return {
                "commit": str(meta.get("commit", "")),
                "version": str(meta.get("version", "")),
                "dir_name": resolved.name,
            }
        # Fallback: parse version from __init__.py
        ver = _parse_version_from_pkg(resolved / "dashboard")
        return {"commit": resolved.name, "version": ver, "dir_name": resolved.name}
    except OSError:
        return {}


def _parse_version_from_pkg(pkg_dir: Path) -> str:
    init_py = pkg_dir / "__init__.py"
    try:
        m = VERSION_RE.search(init_py.read_text(encoding="utf-8"))
        if m:
            return m.group(1).strip()
    except OSError:
        pass
    return __version__


def _format_version_label(version: str, commit: str) -> str:
    ver = version.strip().lstrip("v") or __version__
    short = _short_sha(commit)
    return f"v{ver} ({short})" if short else f"v{ver}"


def _atomic_symlink(link_path: Path, target_rel: str) -> None:
    link_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_link = link_path.parent / f".{link_path.name}.{os.getpid()}.tmp"
    if tmp_link.exists() or tmp_link.is_symlink():
        tmp_link.unlink()
    os.symlink(target_rel, tmp_link)
    os.replace(tmp_link, link_path)


def _git_env() -> dict[str, str]:
    env = os.environ.copy()
    # Never hang waiting for interactive terminal credentials
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _run_git(args: list[str], cwd: Path | None = None, timeout: int = 30) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=_git_env(),
        check=False,
    )


def _classify_git_error(stderr: str, returncode: int) -> str:
    low = (stderr or "").lower()
    if any(k in low for k in ("authentication failed", "could not read username", "permission denied", "403", "401")):
        return "Authentication failed — check Git credentials"
    if any(k in low for k in ("could not resolve host", "unable to access", "failed to connect", "timed out", "network is unreachable")):
        return "GitHub unavailable — connection error"
    if any(k in low for k in ("repository not found", "not found", "does not appear to be a git repository")):
        return "Repository inaccessible"
    return f"Git error (exit {returncode})"


def _ensure_mirror(paths: AppPaths, repo_url: str, branch: str, logger: logging.Logger) -> tuple[bool, str]:
    mirror = paths.app_home / "repo_mirror"
    paths.app_home.mkdir(parents=True, exist_ok=True)
    try:
        if not (mirror / "HEAD").exists():
            if mirror.exists():
                shutil.rmtree(mirror, ignore_errors=True)
            res = _run_git(["clone", "--bare", "--filter=blob:none", "--branch", branch, repo_url, str(mirror)], timeout=60)
            if res.returncode != 0:
                # Fallback without partial clone filter for older git / local test repos
                shutil.rmtree(mirror, ignore_errors=True)
                res = _run_git(["clone", "--bare", "--branch", branch, repo_url, str(mirror)], timeout=60)
            if res.returncode != 0:
                err = _classify_git_error(res.stderr, res.returncode)
                logger.warning("Mirror clone failed: %s", err)
                return False, err
            return True, ""

        # Ensure remote URL matches configured repo_url
        _run_git(["remote", "set-url", "origin", repo_url], cwd=mirror, timeout=10)
        res = _run_git(["fetch", "--force", "origin", f"refs/heads/{branch}:refs/heads/{branch}"], cwd=mirror, timeout=45)
        if res.returncode != 0:
            err = _classify_git_error(res.stderr, res.returncode)
            logger.warning("Mirror fetch failed: %s", err)
            return False, err
        return True, ""
    except subprocess.TimeoutExpired:
        logger.warning("Git operation timed out")
        return False, "GitHub unavailable — request timed out"
    except OSError as exc:
        logger.warning("Git executable error: %s", exc)
        return False, f"Git error: {exc}"


def _resolve_branch_sha(mirror: Path, branch: str) -> str:
    res = _run_git(["rev-parse", f"refs/heads/{branch}"], cwd=mirror, timeout=10)
    if res.returncode == 0:
        return res.stdout.strip()
    return ""


def _read_version_at_commit(mirror: Path, commit: str) -> str:
    res = _run_git(["show", f"{commit}:src/dashboard/__init__.py"], cwd=mirror, timeout=10)
    if res.returncode == 0:
        m = VERSION_RE.search(res.stdout)
        if m:
            return m.group(1).strip()
    return __version__


def _commit_summary_between(mirror: Path, old_commit: str, new_commit: str, limit: int = 8) -> list[str]:
    if not new_commit or old_commit == new_commit:
        return []
    rev_range = f"{old_commit}..{new_commit}" if old_commit else new_commit
    res = _run_git(["log", f"-n{limit}", "--pretty=format:%h %s", rev_range], cwd=mirror, timeout=10)
    if res.returncode == 0 and res.stdout.strip():
        return [line.strip() for line in res.stdout.splitlines() if line.strip()]
    return []


def _acquire_lock(paths: AppPaths):
    paths.runtime_dir.mkdir(parents=True, exist_ok=True)
    fh = open(paths.update_lock_file, "w", encoding="utf-8")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return None
    return fh


def _release_lock(fh) -> None:
    if fh is not None:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        try:
            fh.close()
        except OSError:
            pass


def bootstrap_current_version(paths: AppPaths, commit_sha: str = "", version: str = "") -> Path | None:
    """Migrate a flat ~/.local/share/desktop-dashboard-app/dashboard directory into versions/ atomically."""
    app_home = paths.app_home
    cur_link = app_home / "current"
    dash_link = app_home / "dashboard"
    if cur_link.is_symlink() and (cur_link / "dashboard").is_dir():
        return cur_link.resolve()

    if not dash_link.is_dir() or dash_link.is_symlink():
        return None

    ver = version or _parse_version_from_pkg(dash_link)
    sha = commit_sha or f"local-{ver}"
    versions_dir = app_home / "versions"
    target_dir = versions_dir / _short_sha(sha)
    versions_dir.mkdir(parents=True, exist_ok=True)

    if not target_dir.exists():
        staging = versions_dir / f".bootstrap-{os.getpid()}.staging"
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(parents=True, exist_ok=True)
        shutil.copytree(dash_link, staging / "dashboard")
        write_json_atomic(
            staging / "version_meta.json",
            {"commit": sha, "version": ver, "installed_at": _now_iso()},
        )
        os.replace(staging, target_dir)

    _atomic_symlink(cur_link, f"versions/{target_dir.name}")
    backup_flat = app_home / f".dashboard.flat.{os.getpid()}.bak"
    os.replace(dash_link, backup_flat)
    try:
        _atomic_symlink(dash_link, "current/dashboard")
        shutil.rmtree(backup_flat, ignore_errors=True)
    except OSError:
        os.replace(backup_flat, dash_link)
        raise
    return target_dir


def _validate_staged_package(staged_root: Path) -> tuple[bool, str]:
    pkg = staged_root / "dashboard"
    if not pkg.is_dir():
        return False, "Invalid update source: missing dashboard package"
    for req in REQUIRED_PACKAGE_FILES:
        if not (pkg / req).is_file():
            return False, f"Invalid update source: missing {req}"
    try:
        ok = compileall.compile_dir(str(pkg), quiet=1, force=True)
        if not ok:
            return False, "Validation failed: Python syntax error in staged update"
    except Exception as exc:
        return False, f"Validation error: {exc}"

    # Subprocess import smoke test (isolated from current interpreter)
    env = os.environ.copy()
    env["PYTHONPATH"] = str(staged_root)
    res = subprocess.run(
        [sys.executable, "-c", "import dashboard, dashboard.config, dashboard.updater"],
        capture_output=True,
        text=True,
        timeout=15,
        env=env,
        check=False,
    )
    if res.returncode != 0:
        err_line = (res.stderr.strip().splitlines() or ["import smoke test failed"])[-1]
        return False, f"Validation failed: {err_line}"
    return True, ""


def _prune_old_versions(paths: AppPaths) -> None:
    versions_dir = paths.app_home / "versions"
    if not versions_dir.is_dir():
        return
    keep: set[Path] = set()
    for name in ("current", "previous"):
        lp = paths.app_home / name
        try:
            if lp.exists():
                keep.add(lp.resolve(strict=True))
        except OSError:
            pass
    for entry in versions_dir.iterdir():
        if not entry.is_dir() or entry.name.endswith(".staging"):
            continue
        try:
            if entry.resolve() not in keep:
                shutil.rmtree(entry, ignore_errors=True)
        except OSError:
            pass


def _is_widget_running() -> bool:
    try:
        res = subprocess.run(["pgrep", "-f", "dashboard\\.widget"], capture_output=True, text=True, timeout=3, check=False)
        return res.returncode == 0 and bool(res.stdout.strip())
    except OSError:
        return False


def _restart_widget_if_needed(was_running: bool, skip_process_control: bool = False) -> tuple[bool, str]:
    if skip_process_control or not was_running:
        return True, ""
    if not os.environ.get("DISPLAY"):
        return True, ""
    subprocess.run(["pkill", "-f", "dashboard\\.widget"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(0.45)
    w_bin = Path.home() / ".local/bin/dashboard-widget"
    if not w_bin.exists():
        return False, "Restart failed: dashboard-widget wrapper not found"
    try:
        subprocess.Popen(
            [str(w_bin)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            env=os.environ.copy(),
        )
    except OSError as exc:
        return False, f"Restart failed: {exc}"
    time.sleep(1.0)
    if not _is_widget_running():
        return False, "Restart failed: new widget exited immediately"
    return True, ""


def check_for_updates(
    paths: AppPaths | None = None,
    *,
    scheduled: bool = False,
    repo_url_override: str | None = None,
    branch_override: str | None = None,
) -> dict[str, Any]:
    resolved = paths or AppPaths.detect()
    resolved.ensure_dirs()
    cfg = load_config(resolved)
    upd_cfg = cfg.get("updates", {})

    if scheduled:
        if not bool(upd_cfg.get("auto_check", True)):
            return load_update_state(resolved)
        interval_min = int(upd_cfg.get("check_interval_min", 15))
        if interval_min <= 0:
            return load_update_state(resolved)
        prev = load_update_state(resolved)
        elapsed = time.time() - float(prev.get("last_checked_epoch", 0.0))
        if elapsed < (interval_min * 60 - 30):
            return prev

    lock = _acquire_lock(resolved)
    if lock is None:
        return load_update_state(resolved)

    logger = _configure_logger(resolved)
    try:
        repo_url = repo_url_override or str(upd_cfg.get("repo_url", DEFAULT_REPO_URL))
        branch = branch_override or str(upd_cfg.get("branch", DEFAULT_BRANCH))

        state = load_update_state(resolved)
        state["channel"] = branch
        state["check_status"] = "checking"
        state["operation_status"] = "idle"
        state["progress_message"] = ""
        state["last_error"] = ""
        save_update_state(resolved, state)

        ok, err = _ensure_mirror(resolved, repo_url, branch, logger)
        if not ok:
            state["check_status"] = "error"
            state["last_error"] = err
            save_update_state(resolved, state)
            return state

        mirror = resolved.app_home / "repo_mirror"
        latest_sha = _resolve_branch_sha(mirror, branch)
        if not latest_sha:
            state["check_status"] = "error"
            state["last_error"] = f"Invalid branch or commit on {branch}"
            save_update_state(resolved, state)
            return state

        latest_ver = _read_version_at_commit(mirror, latest_sha)
        installed_sha = state.get("installed_commit", "")
        now_iso = _now_iso()
        state["latest_commit"] = latest_sha
        state["latest_version"] = latest_ver
        state["last_checked"] = now_iso
        state["last_checked_epoch"] = round(time.time(), 2)
        state["last_error"] = ""

        # If currently rolled back, the newer version is already preserved in previous_commit
        if installed_sha and installed_sha == latest_sha:
            state["update_available"] = False
            state["check_status"] = "up_to_date"
            state["commit_summary"] = []
        else:
            state["update_available"] = True
            state["check_status"] = "update_available"
            state["commit_summary"] = _commit_summary_between(mirror, installed_sha, latest_sha)

        save_update_state(resolved, state)
        logger.info("Check complete: installed=%s latest=%s available=%s", _short_sha(installed_sha), _short_sha(latest_sha), state["update_available"])
        return state
    finally:
        _release_lock(lock)


def install_update(
    paths: AppPaths | None = None,
    *,
    from_settings: bool = False,
    repo_url_override: str | None = None,
    branch_override: str | None = None,
    skip_process_control: bool = False,
    restart_hook=None,
) -> tuple[bool, dict[str, Any]]:
    resolved = paths or AppPaths.detect()
    resolved.ensure_dirs()
    lock = _acquire_lock(resolved)
    if lock is None:
        return False, load_update_state(resolved)

    logger = _configure_logger(resolved)
    cfg = load_config(resolved)
    upd_cfg = cfg.get("updates", {})
    repo_url = repo_url_override or str(upd_cfg.get("repo_url", DEFAULT_REPO_URL))
    branch = branch_override or str(upd_cfg.get("branch", DEFAULT_BRANCH))

    state = load_update_state(resolved)
    try:
        # Step 1: Downloading source
        state["operation_status"] = "downloading"
        state["progress_message"] = "Downloading source from GitHub..."
        state["last_error"] = ""
        save_update_state(resolved, state)

        ok, err = _ensure_mirror(resolved, repo_url, branch, logger)
        if not ok:
            state["operation_status"] = "error"
            state["last_error"] = err
            state["progress_message"] = err
            save_update_state(resolved, state)
            return False, state

        mirror = resolved.app_home / "repo_mirror"
        target_sha = _resolve_branch_sha(mirror, branch)
        if not target_sha:
            err = "Update source could not be downloaded"
            state["operation_status"] = "error"
            state["last_error"] = err
            state["progress_message"] = err
            save_update_state(resolved, state)
            return False, state

        # Ensure current installation is versioned before replacing
        bootstrap_current_version(resolved, commit_sha=state.get("installed_commit", ""), version=state.get("installed_version", __version__))

        # Extract commit into isolated staging directory (never touches ~/projects/desktop-dashboard!)
        versions_dir = resolved.app_home / "versions"
        versions_dir.mkdir(parents=True, exist_ok=True)
        staging = versions_dir / f".{_short_sha(target_sha)}-{os.getpid()}.staging"
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(parents=True, exist_ok=True)

        with tempfile.TemporaryDirectory(prefix="dd_extract_") as td:
            tar_path = Path(td) / "src.tar"
            arc = _run_git(["archive", "--format=tar", f"--output={tar_path}", target_sha], cwd=mirror, timeout=30)
            if arc.returncode != 0 or not tar_path.exists():
                shutil.rmtree(staging, ignore_errors=True)
                err = "Update source could not be downloaded"
                state["operation_status"] = "error"
                state["last_error"] = err
                state["progress_message"] = err
                save_update_state(resolved, state)
                return False, state

            import tarfile
            with tarfile.open(tar_path, "r") as tf:
                tf.extractall(td)
            extracted_pkg = Path(td) / "src/dashboard"
            if not extracted_pkg.is_dir():
                shutil.rmtree(staging, ignore_errors=True)
                err = "Invalid update source: missing src/dashboard"
                state["operation_status"] = "error"
                state["last_error"] = err
                state["progress_message"] = err
                save_update_state(resolved, state)
                return False, state
            shutil.copytree(extracted_pkg, staging / "dashboard")

        # Step 2: Validating source
        state["operation_status"] = "verifying"
        state["progress_message"] = "Validating staged source..."
        save_update_state(resolved, state)

        valid, v_err = _validate_staged_package(staging)
        if not valid:
            shutil.rmtree(staging, ignore_errors=True)
            state["operation_status"] = "error"
            state["last_error"] = v_err
            state["progress_message"] = v_err
            save_update_state(resolved, state)
            logger.error("Staged update rejected: %s", v_err)
            return False, state

        # Step 3: Preparing installation
        state["operation_status"] = "preparing"
        state["progress_message"] = "Preparing atomic installation..."
        save_update_state(resolved, state)

        target_ver = _parse_version_from_pkg(staging / "dashboard")
        write_json_atomic(
            staging / "version_meta.json",
            {"commit": target_sha, "version": target_ver, "installed_at": _now_iso()},
        )
        final_dir = versions_dir / _short_sha(target_sha)
        if final_dir.exists():
            shutil.rmtree(final_dir, ignore_errors=True)
        os.replace(staging, final_dir)

        # Step 4: Atomic switch (preserve old current as previous)
        state["operation_status"] = "installing"
        state["progress_message"] = f"Installing v{target_ver}..."
        save_update_state(resolved, state)

        cur_link = resolved.app_home / "current"
        prev_link = resolved.app_home / "previous"
        dash_link = resolved.app_home / "dashboard"

        old_cur_target = os.readlink(cur_link) if cur_link.is_symlink() else ""
        old_prev_target = os.readlink(prev_link) if prev_link.is_symlink() else ""
        was_running = False if skip_process_control else _is_widget_running()

        if old_cur_target and old_cur_target != f"versions/{final_dir.name}":
            _atomic_symlink(prev_link, old_cur_target)
        _atomic_symlink(cur_link, f"versions/{final_dir.name}")
        _atomic_symlink(dash_link, "current/dashboard")

        # Step 5: Restarting dashboard & verifying operational
        state["operation_status"] = "restarting"
        state["progress_message"] = "Restarting dashboard..."
        save_update_state(resolved, state)

        if restart_hook is not None:
            r_ok, r_err = restart_hook()
        else:
            r_ok, r_err = _restart_widget_if_needed(was_running, skip_process_control=skip_process_control)

        if not r_ok:
            # Automatic rollback recovery!
            logger.error("Post-install restart failed (%s); restoring previous version", r_err)
            if old_cur_target:
                _atomic_symlink(cur_link, old_cur_target)
                _atomic_symlink(dash_link, "current/dashboard")
            if old_prev_target:
                _atomic_symlink(prev_link, old_prev_target)
            elif prev_link.is_symlink():
                prev_link.unlink()
            _restart_widget_if_needed(was_running, skip_process_control=skip_process_control)
            state = load_update_state(resolved)
            state["operation_status"] = "error"
            state["last_error"] = r_err or "Installation failed — restored previous version"
            state["progress_message"] = state["last_error"]
            save_update_state(resolved, state)
            return False, state

        _prune_old_versions(resolved)

        state = load_update_state(resolved)
        state["installed_commit"] = target_sha
        state["installed_version"] = target_ver
        state["latest_commit"] = target_sha
        state["latest_version"] = target_ver
        state["is_rolled_back"] = False
        state["update_available"] = False
        state["check_status"] = "up_to_date"
        state["operation_status"] = "success"
        state["progress_message"] = f"Updated to v{target_ver} ({_short_sha(target_sha)})"
        state["last_error"] = ""
        state["commit_summary"] = []
        state["settings_restart_needed"] = bool(from_settings)
        save_update_state(resolved, state)
        logger.info("Successfully installed v%s (%s)", target_ver, _short_sha(target_sha))
        return True, state
    except Exception as exc:
        logger.exception("Unexpected error during update install")
        state["operation_status"] = "error"
        state["last_error"] = f"Installation failed: {exc}"
        state["progress_message"] = state["last_error"]
        save_update_state(resolved, state)
        return False, state
    finally:
        _release_lock(lock)


def switch_version(
    paths: AppPaths | None = None,
    *,
    from_settings: bool = False,
    skip_process_control: bool = False,
    restart_hook=None,
) -> tuple[bool, dict[str, Any]]:
    """Atomically swap `current` and `previous` (reversible Revert <-> Restore toggle)."""
    resolved = paths or AppPaths.detect()
    resolved.ensure_dirs()
    lock = _acquire_lock(resolved)
    if lock is None:
        return False, load_update_state(resolved)

    logger = _configure_logger(resolved)
    state = load_update_state(resolved)
    cur_link = resolved.app_home / "current"
    prev_link = resolved.app_home / "previous"
    dash_link = resolved.app_home / "dashboard"

    try:
        if not (cur_link.is_symlink() and prev_link.is_symlink()):
            state["operation_status"] = "error"
            state["last_error"] = "No previous version available to switch"
            state["progress_message"] = state["last_error"]
            save_update_state(resolved, state)
            return False, state

        old_cur = os.readlink(cur_link)
        old_prev = os.readlink(prev_link)
        target_dir = (resolved.app_home / old_prev).resolve()
        if not (target_dir / "dashboard").is_dir():
            state["operation_status"] = "error"
            state["last_error"] = "Rollback failed: preserved version is missing"
            state["progress_message"] = state["last_error"]
            save_update_state(resolved, state)
            return False, state

        was_running = False if skip_process_control else _is_widget_running()
        state["operation_status"] = "installing"
        state["progress_message"] = "Switching version atomically..."
        state["last_error"] = ""
        save_update_state(resolved, state)

        # Atomic swap
        _atomic_symlink(cur_link, old_prev)
        _atomic_symlink(prev_link, old_cur)
        _atomic_symlink(dash_link, "current/dashboard")

        state["operation_status"] = "restarting"
        state["progress_message"] = "Restarting dashboard..."
        save_update_state(resolved, state)

        if restart_hook is not None:
            r_ok, r_err = restart_hook()
        else:
            r_ok, r_err = _restart_widget_if_needed(was_running, skip_process_control=skip_process_control)

        if not r_ok:
            # Auto-recover back to original working version
            logger.error("Version switch restart failed (%s); restoring original version", r_err)
            _atomic_symlink(cur_link, old_cur)
            _atomic_symlink(prev_link, old_prev)
            _atomic_symlink(dash_link, "current/dashboard")
            _restart_widget_if_needed(was_running, skip_process_control=skip_process_control)
            state = load_update_state(resolved)
            state["operation_status"] = "error"
            state["last_error"] = r_err or "Rollback failed — restored active version"
            state["progress_message"] = state["last_error"]
            save_update_state(resolved, state)
            return False, state

        was_rolled_back = bool(state.get("is_rolled_back", False))
        state = load_update_state(resolved)
        state["is_rolled_back"] = not was_rolled_back
        state["operation_status"] = "success"
        action_word = "Restored" if was_rolled_back else "Reverted to"
        state["progress_message"] = f"{action_word} v{state['installed_version']} ({_short_sha(state['installed_commit'])})"
        state["last_error"] = ""
        state["settings_restart_needed"] = bool(from_settings)
        # Recompute update_available cleanly
        if state.get("latest_commit") and state.get("installed_commit") != state.get("latest_commit"):
            state["update_available"] = not state["is_rolled_back"]
        else:
            state["update_available"] = False
            state["check_status"] = "up_to_date"
        save_update_state(resolved, state)
        logger.info("%s v%s (%s)", action_word, state["installed_version"], _short_sha(state["installed_commit"]))
        return True, state
    except Exception as exc:
        logger.exception("Unexpected error during version switch")
        state["operation_status"] = "error"
        state["last_error"] = f"Rollback failed: {exc}"
        state["progress_message"] = state["last_error"]
        save_update_state(resolved, state)
        return False, state
    finally:
        _release_lock(lock)


def sync_update_timer(paths: AppPaths | None = None) -> tuple[bool, str]:
    """Sync systemd desktop-dashboard-update-check.timer with config.json updates settings."""
    resolved = paths or AppPaths.detect()
    cfg = load_config(resolved)
    upd = cfg.get("updates", {})
    auto_on = bool(upd.get("auto_check", True))
    interval_min = int(upd.get("check_interval_min", 15))
    timer_path = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "systemd/user/desktop-dashboard-update-check.timer"

    if not auto_on or interval_min <= 0:
        res = subprocess.run(
            ["systemctl", "--user", "disable", "--now", "desktop-dashboard-update-check.timer"],
            capture_output=True,
            text=True,
            check=False,
        )
        return res.returncode == 0, "Disabled automatic background update timer"

    timer_content = (
        "[Unit]\n"
        "Description=Check GitHub for Desktop Dashboard updates\n\n"
        "[Timer]\n"
        "OnBootSec=2min\n"
        f"OnUnitActiveSec={interval_min}min\n"
        "Persistent=true\n"
        "WakeSystem=false\n\n"
        "[Install]\n"
        "WantedBy=timers.target\n"
    )
    timer_path.parent.mkdir(parents=True, exist_ok=True)
    write_if_changed_atomic(timer_path, timer_content)
    subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True, check=False)
    res = subprocess.run(
        ["systemctl", "--user", "enable", "--now", "desktop-dashboard-update-check.timer"],
        capture_output=True,
        text=True,
        check=False,
    )
    return res.returncode == 0, f"Enabled automatic check timer (every {interval_min} min)"
