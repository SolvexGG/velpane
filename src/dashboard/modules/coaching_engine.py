"""Deterministic local Coaching Mode engine for Velpane Study Mode.

Owns all persistent coaching state so connected MCP agents never have to
remember schedules, error logs, or difficulty tiers across chats:
  - Active Coaching session context (PYQ Mode / Concept Mode)
  - 1-3-5-7 Spaced Repetition scheduler with anti-pileup daily caps
  - Local Error Log (atomic JSON state + human-readable Markdown mirrors)
  - Weekly Test scheduling & adaptive difficulty / frequency feedback loop
  - Sandboxed opt-in local PYQ PDF folder search
  - Non-blocking PYQ capture queue & Concept Mode lecture segment state
"""

from __future__ import annotations

import json
import re
import secrets
import shutil
import subprocess
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from ..config import AppPaths, load_config, read_json_safe, save_config, write_json_atomic
from .study import build_study_status_payload
from .coaching_concept import (
    evaluate_playback_wall,
    extract_youtube_video_id,
    parse_description_timestamps,
)

VALID_MODES: tuple[str, ...] = ("pyq", "concept")
VALID_STAGES: tuple[str, ...] = ("first_time", "revision")
VALID_SCOPES: tuple[str, ...] = ("entire_chapter", "specific_topics")
VALID_PERMISSIONS: tuple[str, ...] = ("allow", "ask", "deny")
VALID_ERROR_CATEGORIES: tuple[str, ...] = (
    "concept_gap",
    "formula_mixup",
    "sign_or_unit_slip",
    "calculation_error",
    "misread_question",
    "approach_stuck",
)

STANDARD_OFFSETS: tuple[tuple[int, str, str], ...] = (
    (0, "day_0_eod", "3-6 questions"),
    (3, "day_3", "3-4 questions"),
    (5, "day_5", "3-4 questions"),
    (7, "day_7", "3-6 questions"),
)

TIGHT_REMEDIATION_OFFSETS: tuple[tuple[int, str, str], ...] = (
    (1, "remediate_day_1", "3-4 questions"),
    (2, "remediate_day_2", "3-4 questions"),
    (4, "remediate_day_4", "3-4 questions"),
    (7, "remediate_day_7", "4-6 questions"),
)

DAY_NAME_TO_WEEKDAY: dict[str, int] = {
    "mon": 0,
    "tue": 1,
    "wed": 2,
    "thu": 3,
    "fri": 4,
    "sat": 5,
    "sun": 6,
}


def slugify_chapter(name: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", str(name or "").strip().lower()).strip("_")
    return cleaned or "general"


def _parse_iso_date(raw: str | None) -> date:
    if not raw:
        return date.today()
    try:
        return date.fromisoformat(str(raw).strip()[:10])
    except ValueError:
        return date.today()


def _next_weekly_test_date(from_day: date, weekday_key: str) -> date:
    target_wd = DAY_NAME_TO_WEEKDAY.get(str(weekday_key or "sun").lower(), 6)
    days_ahead = (target_wd - from_day.weekday()) % 7
    if days_ahead == 0:
        days_ahead = 7
    return from_day + timedelta(days=days_ahead)


def ensure_mcp_auth_token(paths: AppPaths) -> str:
    """Return existing MCP Bearer token or generate and persist a fresh 32-byte secret."""
    cfg = load_config(paths)
    study_cfg = cfg.setdefault("study", {})
    coaching_cfg = study_cfg.setdefault("coaching", {})
    token = str(coaching_cfg.get("mcp_auth_token") or "").strip()
    if len(token) >= 24:
        return token
    token = secrets.token_urlsafe(32)
    coaching_cfg["mcp_auth_token"] = token
    save_config(paths, cfg)
    return token


class CoachingEngine:
    """Thread-safe local coaching state, regimen scheduler, and MCP tool backend."""

    def __init__(
        self,
        paths: AppPaths,
        study_status_fn: Callable[[AppPaths], dict[str, Any]] = build_study_status_payload,
        on_capture_overlay_change: Callable[[dict[str, Any]], None] | None = None,
        on_segment_map_change: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.paths = paths
        self._study_status_fn = study_status_fn
        self._on_capture_overlay_change = on_capture_overlay_change
        self._on_segment_map_change = on_segment_map_change
        self._lock = threading.RLock()

        # Non-blocking PYQ capture state (Phase 2 GTK overlay plugs into these hooks)
        self._capture_overlay_state: dict[str, Any] = {
            "visible": False,
            "prompt": "",
            "updated_at": 0.0,
        }
        self._latest_capture: dict[str, Any] | None = None

        # Concept Mode YouTube playback & segment state (Phase 3 companion/mpv plugs in)
        self._lecture_state: dict[str, Any] = {
            "url": "",
            "configured_url": "",
            "configured_video_id": "",
            "current_url": "",
            "title": "",
            "segments": [],
            "current_sec": 0.0,
            "active_segment_id": "",
            "at_topic_wall": False,
            "cleared_segment_ids": [],
            "paused": True,
            "board_snapshot": None,
            "updated_at": 0.0,
        }

    # -------------------- Paths & Config Helpers --------------------

    def _coaching_cfg(self) -> dict[str, Any]:
        cfg = load_config(self.paths)
        study_cfg = cfg.get("study") or {}
        coaching_cfg = study_cfg.get("coaching") or {}
        return coaching_cfg if isinstance(coaching_cfg, dict) else {}

    @property
    def coaching_dir(self) -> Path:
        custom = str(self._coaching_cfg().get("markdown_output_dir") or "").strip()
        base = Path(custom).expanduser() if custom else (self.paths.data_dir / "coaching")
        base.mkdir(parents=True, exist_ok=True)
        return base

    @property
    def state_path(self) -> Path:
        self.paths.data_dir.mkdir(parents=True, exist_ok=True)
        cdir = self.paths.data_dir / "coaching"
        cdir.mkdir(parents=True, exist_ok=True)
        return cdir / "regimen_state.json"

    def _default_state(self) -> dict[str, Any]:
        return {
            "version": 1,
            "active_session": None,
            "topics": {},
            "tasks": [],
            "errors": [],
            "weekly_tests": [],
        }

    def _load_state(self) -> dict[str, Any]:
        data = read_json_safe(self.state_path, self._default_state())
        if not isinstance(data, dict):
            return self._default_state()
        for key, default in self._default_state().items():
            if key not in data or not isinstance(data[key], type(default)):
                if default is not None:
                    data[key] = default
                elif key not in data:
                    data[key] = None
        return data

    def _save_state(self, state: dict[str, Any]) -> None:
        write_json_atomic(self.state_path, state)

    # -------------------- Session Onboarding --------------------

    def start_coaching_session(
        self,
        *,
        mode: str,
        chapter: str,
        stage: str = "first_time",
        scope: str = "entire_chapter",
        specific_topics: list[str] | None = None,
        pyq_folder_permission: str | None = None,
    ) -> dict[str, Any]:
        mode_clean = mode.strip().lower()
        if mode_clean not in VALID_MODES:
            raise ValueError(f"Unsupported coaching mode: {mode!r}")
        stage_clean = stage.strip().lower()
        if stage_clean not in VALID_STAGES:
            stage_clean = "first_time"
        scope_clean = scope.strip().lower()
        if scope_clean not in VALID_SCOPES:
            scope_clean = "entire_chapter"
        chapter_clean = str(chapter or "").strip()
        if not chapter_clean:
            raise ValueError("chapter must not be empty")

        with self._lock:
            state = self._load_state()
            session_id = f"coach_{int(time.time())}_{secrets.token_hex(3)}"
            session = {
                "session_id": session_id,
                "mode": mode_clean,
                "chapter": chapter_clean,
                "chapter_slug": slugify_chapter(chapter_clean),
                "stage": stage_clean,
                "scope": scope_clean,
                "specific_topics": [str(t).strip() for t in (specific_topics or []) if str(t).strip()],
                "started_at": datetime.now().isoformat(timespec="seconds"),
                "active": True,
            }
            state["active_session"] = session

            slug = session["chapter_slug"]
            topics = state["topics"]
            if slug not in topics:
                topics[slug] = {
                    "chapter": chapter_clean,
                    "difficulty_tier": 2,
                    "sessions_completed": 0,
                    "last_practiced": None,
                }
            self._save_state(state)

            if pyq_folder_permission and pyq_folder_permission in VALID_PERMISSIONS:
                cfg = load_config(self.paths)
                cfg.setdefault("study", {}).setdefault("coaching", {})[
                    "pyq_folder_permission"
                ] = pyq_folder_permission
                save_config(self.paths, cfg)

            return self.get_coaching_session()

    def end_coaching_session(self) -> dict[str, Any]:
        with self._lock:
            state = self._load_state()
            if isinstance(state.get("active_session"), dict):
                state["active_session"]["active"] = False
                state["active_session"]["ended_at"] = datetime.now().isoformat(timespec="seconds")
                self._save_state(state)
            self.hide_pyq_capture_button()
            return {"ok": True}

    def get_coaching_session(self) -> dict[str, Any]:
        with self._lock:
            state = self._load_state()
            cfg = self._coaching_cfg()
            try:
                study_status = self._study_status_fn(self.paths)
            except Exception:  # noqa: BLE001
                study_status = {"focus_active": False, "on_break": False}

            session = state.get("active_session")
            chapter_slug = session.get("chapter_slug") if isinstance(session, dict) else None
            topic_meta = state["topics"].get(chapter_slug) if chapter_slug else None

            return {
                "active_session": session,
                "topic_meta": topic_meta,
                "study_status": {
                    "focus_active": bool(study_status.get("focus_active", False)),
                    "on_break": bool(study_status.get("on_break", False)),
                },
                "pyq_folder_permission": str(cfg.get("pyq_folder_permission", "ask")),
                "pyq_folder_configured": bool(str(cfg.get("pyq_folder_path", "")).strip()),
                "capture_send_mode": str(cfg.get("capture_send_mode", "auto")),
                "preferred_channels": list(cfg.get("preferred_channels") or []),
            }

    # -------------------- Non-Blocking PYQ Capture Queue --------------------

    def show_pyq_capture_button(self, prompt: str = "") -> dict[str, Any]:
        with self._lock:
            self._capture_overlay_state = {
                "visible": True,
                "prompt": str(prompt or "").strip(),
                "updated_at": round(time.time(), 3),
            }
            cb = self._on_capture_overlay_change
            snapshot = dict(self._capture_overlay_state)
        if cb is not None:
            try:
                cb(snapshot)
            except Exception:  # noqa: BLE001
                pass
        return {"ok": True, "overlay": snapshot}

    def hide_pyq_capture_button(self) -> dict[str, Any]:
        with self._lock:
            self._capture_overlay_state = {
                "visible": False,
                "prompt": "",
                "updated_at": round(time.time(), 3),
            }
            cb = self._on_capture_overlay_change
            snapshot = dict(self._capture_overlay_state)
        if cb is not None:
            try:
                cb(snapshot)
            except Exception:  # noqa: BLE001
                pass
        return {"ok": True, "overlay": snapshot}

    def submit_captured_pyq(
        self,
        *,
        text: str = "",
        image_base64: str = "",
        local_ocr_text: str = "",
        parts_count: int = 1,
        source_mode: str = "paste",
    ) -> dict[str, Any]:
        """Called by the local GTK capture overlay when user clicks Send."""
        with self._lock:
            capture = {
                "capture_id": f"cap_{int(time.time())}_{secrets.token_hex(3)}",
                "text": str(text or "").strip(),
                "image_base64": str(image_base64 or "").strip(),
                "local_ocr_text": str(local_ocr_text or "").strip(),
                "parts_count": max(1, int(parts_count)),
                "source_mode": str(source_mode or "paste"),
                "captured_at": datetime.now().isoformat(timespec="seconds"),
                "consumed": False,
            }
            self._latest_capture = capture
            return {"ok": True, "capture_id": capture["capture_id"]}

    def get_captured_pyq(self, *, fmt: str = "auto", mark_consumed: bool = True) -> dict[str, Any]:
        with self._lock:
            cap = self._latest_capture
            if cap is None:
                return {
                    "ok": False,
                    "status": "pending",
                    "message": "No question captured yet. Wait for the user to click the green checkmark and confirm Send.",
                    "overlay_visible": bool(self._capture_overlay_state.get("visible", False)),
                }

            effective_fmt = str(fmt or "").strip().lower()
            if not effective_fmt or effective_fmt == "auto":
                effective_fmt = str(self._coaching_cfg().get("capture_send_mode", "auto")).lower()

            payload: dict[str, Any] = {
                "ok": True,
                "capture_id": cap["capture_id"],
                "source_mode": cap["source_mode"],
                "parts_count": cap["parts_count"],
                "captured_at": cap["captured_at"],
                "text": cap["text"],
                "local_ocr_text": cap["local_ocr_text"],
            }
            if effective_fmt != "text_only" and cap["image_base64"]:
                payload["image_base64"] = cap["image_base64"]
            else:
                payload["image_base64"] = ""
            if mark_consumed:
                cap["consumed"] = True
            return payload

    # -------------------- Local Markdown Question Archive --------------------

    def save_pyq_to_markdown(
        self,
        *,
        chapter: str,
        question_id: str,
        text: str,
        status: str = "attempted",
        notes: str = "",
    ) -> dict[str, Any]:
        chapter_clean = str(chapter or "General").strip() or "General"
        slug = slugify_chapter(chapter_clean)
        qid = str(question_id or f"Q_{int(time.time())}").strip()
        body = str(text or "").strip()
        if not body:
            raise ValueError("text must not be empty")

        with self._lock:
            q_dir = self.coaching_dir / "questions" / slug
            q_dir.mkdir(parents=True, exist_ok=True)
            md_path = q_dir / f"session_{date.today().isoformat()}.md"

            if not md_path.exists():
                header = (
                    f"---\n"
                    f"chapter: {chapter_clean}\n"
                    f"date: {date.today().isoformat()}\n"
                    f"source: velpane-coaching\n"
                    f"---\n\n"
                    f"# {chapter_clean} — PYQ Session ({date.today().isoformat()})\n\n"
                )
            else:
                header = ""

            entry_lines = [
                f"## {qid} [{status}]",
                f"- Saved: {datetime.now().strftime('%H:%M:%S')}",
                "",
                body,
                "",
            ]
            if notes.strip():
                entry_lines.extend([f"**Notes:** {notes.strip()}", ""])

            existing = md_path.read_text(encoding="utf-8") if md_path.exists() else ""
            tmp = md_path.with_suffix(".md.tmp")
            tmp.write_text(existing + header + "\n".join(entry_lines), encoding="utf-8")
            tmp.replace(md_path)
            return {
                "ok": True,
                "path": str(md_path),
                "question_id": qid,
                "status": status,
            }

    # -------------------- Sandboxed Local PYQ Folder Search --------------------

    def search_local_pyq_folder(self, query: str, max_results: int = 8) -> dict[str, Any]:
        cfg = self._coaching_cfg()
        perm = str(cfg.get("pyq_folder_permission", "ask")).strip().lower()
        if perm != "allow":
            return {
                "ok": False,
                "error": "permission_denied",
                "permission": perm,
                "message": "Local PYQ folder access is not permitted by the user.",
            }

        raw_dir = str(cfg.get("pyq_folder_path") or "").strip()
        if not raw_dir:
            return {
                "ok": False,
                "error": "folder_not_configured",
                "message": "No local PYQ folder path is configured.",
            }

        root = Path(raw_dir).expanduser().resolve()
        if not root.is_dir():
            return {
                "ok": False,
                "error": "folder_not_found",
                "message": f"Configured PYQ folder does not exist: {root}",
            }

        tokens = [t.lower() for t in re.split(r"\s+", str(query or "").strip()) if len(t) >= 2]
        if not tokens:
            return {"ok": False, "error": "empty_query", "message": "Provide at least one search term."}

        allowed_exts = {".pdf", ".md", ".txt", ".png", ".jpg", ".jpeg"}
        matches: list[dict[str, Any]] = []
        pdftotext_bin = shutil.which("pdftotext")

        for item in sorted(root.rglob("*")):
            if len(matches) >= max(1, min(25, int(max_results))):
                break
            if not item.is_file() or item.suffix.lower() not in allowed_exts:
                continue
            try:
                resolved = item.resolve()
                resolved.relative_to(root)
            except (OSError, ValueError):
                continue

            rel_name = str(resolved.relative_to(root))
            name_lower = rel_name.lower()
            name_hits = sum(1 for tok in tokens if tok in name_lower)
            snippet = ""

            if resolved.suffix.lower() in (".md", ".txt"):
                try:
                    content = resolved.read_text(encoding="utf-8", errors="ignore")[:30000]
                    content_lower = content.lower()
                    text_hits = sum(1 for tok in tokens if tok in content_lower)
                    if text_hits > 0:
                        idx = min(
                            (content_lower.find(tok) for tok in tokens if tok in content_lower),
                            default=0,
                        )
                        start = max(0, idx - 80)
                        snippet = content[start : start + 320].strip()
                        name_hits += text_hits
                except OSError:
                    pass
            elif resolved.suffix.lower() == ".pdf" and name_hits > 0 and pdftotext_bin:
                try:
                    proc = subprocess.run(
                        [pdftotext_bin, "-f", "1", "-l", "2", str(resolved), "-"],
                        capture_output=True,
                        text=True,
                        timeout=2.0,
                        check=False,
                    )
                    if proc.returncode == 0 and proc.stdout.strip():
                        snippet = proc.stdout.strip()[:320]
                except (OSError, subprocess.TimeoutExpired):
                    pass

            if name_hits > 0:
                matches.append(
                    {
                        "relative_path": rel_name,
                        "ext": resolved.suffix.lower(),
                        "score": name_hits,
                        "snippet": snippet,
                    }
                )

        matches.sort(key=lambda m: (-int(m["score"]), str(m["relative_path"])))
        return {
            "ok": True,
            "query": query,
            "matches": matches[: max(1, min(25, int(max_results)))],
        }

    # -------------------- 1-3-5-7 Regimen & Weekly Test Engine --------------------

    def _schedule_cycle_locked(
        self,
        state: dict[str, Any],
        *,
        chapter: str,
        subtopics: list[str],
        start_day: date,
        tight: bool = False,
    ) -> list[dict[str, Any]]:
        slug = slugify_chapter(chapter)
        offsets = TIGHT_REMEDIATION_OFFSETS if tight else STANDARD_OFFSETS
        created: list[dict[str, Any]] = []

        # Avoid duplicate pending tasks for the exact same chapter + due_date + stage
        existing_keys = {
            (t.get("chapter_slug"), t.get("due_date"), t.get("checkpoint"))
            for t in state["tasks"]
            if t.get("status") == "pending"
        }

        for offset_days, checkpoint, q_range in offsets:
            due = (start_day + timedelta(days=offset_days)).isoformat()
            if (slug, due, checkpoint) in existing_keys:
                continue
            task = {
                "task_id": f"tsk_{slug}_{due}_{checkpoint}_{secrets.token_hex(2)}",
                "chapter": chapter,
                "chapter_slug": slug,
                "subtopics": list(subtopics),
                "checkpoint": checkpoint,
                "question_target": q_range,
                "due_date": due,
                "is_weekly_test": False,
                "is_remediation": bool(tight),
                "status": "pending",
                "created_at": datetime.now().isoformat(timespec="seconds"),
            }
            state["tasks"].append(task)
            created.append(task)

        # Ensure an upcoming Weekly Test is scheduled
        self._ensure_weekly_test_locked(state, start_day)
        return created

    def _ensure_weekly_test_locked(self, state: dict[str, Any], from_day: date) -> None:
        has_pending_weekly = any(
            t.get("is_weekly_test") and t.get("status") == "pending" for t in state["tasks"]
        )
        if has_pending_weekly:
            return
        cfg = self._coaching_cfg()
        due_day = _next_weekly_test_date(from_day, str(cfg.get("weekly_test_day", "sun")))
        state["tasks"].append(
            {
                "task_id": f"weekly_{due_day.isoformat()}_{secrets.token_hex(2)}",
                "chapter": "Weekly Diagnostic Test",
                "chapter_slug": "weekly_test",
                "subtopics": [],
                "checkpoint": "weekly_test",
                "question_target": "8-12 mixed questions",
                "due_date": due_day.isoformat(),
                "is_weekly_test": True,
                "is_remediation": False,
                "status": "pending",
                "created_at": datetime.now().isoformat(timespec="seconds"),
            }
        )

    def get_due_coaching_tasks(self, target_date: str | None = None) -> dict[str, Any]:
        today = _parse_iso_date(target_date)
        today_iso = today.isoformat()
        cfg = self._coaching_cfg()
        max_blocks = max(1, int(cfg.get("max_daily_review_blocks", 3)))

        with self._lock:
            state = self._load_state()
            active_errors = [e for e in state["errors"] if e.get("status") == "active"]
            error_counts_by_slug: dict[str, int] = {}
            for err in active_errors:
                slug = str(err.get("chapter_slug", ""))
                error_counts_by_slug[slug] = error_counts_by_slug.get(slug, 0) + int(
                    err.get("recurrence_count", 1)
                )

            due_reviews: list[dict[str, Any]] = []
            due_weekly: list[dict[str, Any]] = []

            for task in state["tasks"]:
                if task.get("status") != "pending":
                    continue
                if str(task.get("due_date", "")) > today_iso:
                    continue
                enriched = dict(task)
                slug = str(task.get("chapter_slug", ""))
                topic_meta = state["topics"].get(slug) or {}
                enriched["difficulty_tier"] = int(topic_meta.get("difficulty_tier", 2))
                enriched["active_error_count"] = error_counts_by_slug.get(slug, 0)
                if task.get("is_weekly_test"):
                    due_weekly.append(enriched)
                else:
                    due_reviews.append(enriched)

            # Anti-pileup sort: remediation + highest active errors + earliest due date first
            due_reviews.sort(
                key=lambda t: (
                    0 if t.get("is_remediation") else 1,
                    -int(t.get("active_error_count", 0)),
                    str(t.get("due_date", "")),
                )
            )
            queued = due_reviews[:max_blocks]
            deferred = due_reviews[max_blocks:]

            return {
                "ok": True,
                "date": today_iso,
                "due_tasks": queued,
                "due_weekly_tests": due_weekly,
                "deferred_count": len(deferred),
                "max_daily_review_blocks": max_blocks,
                "active_errors_summary": [
                    {
                        "id": e["id"],
                        "chapter": e["chapter"],
                        "subtopic": e["subtopic"],
                        "error_category": e["error_category"],
                        "recurrence_count": e.get("recurrence_count", 1),
                        "fix_rule": e.get("fix_rule", ""),
                    }
                    for e in active_errors[:20]
                ],
            }

    # -------------------- Local Error Log (JSON + Markdown) --------------------

    def _rewrite_error_log_markdown_locked(self, state: dict[str, Any], chapter: str, slug: str) -> Path:
        err_dir = self.coaching_dir / "error_log"
        err_dir.mkdir(parents=True, exist_ok=True)
        md_path = err_dir / f"{slug}.md"

        chapter_errors = [e for e in state["errors"] if e.get("chapter_slug") == slug]
        lines = [
            "---",
            f"chapter: {chapter}",
            f"updated: {datetime.now().isoformat(timespec='seconds')}",
            f"active_errors: {sum(1 for e in chapter_errors if e.get('status') == 'active')}",
            "---",
            "",
            f"# {chapter} — Error Log",
            "",
        ]
        for err in chapter_errors:
            lines.extend(
                [
                    f"## {err['id']} — {err['subtopic']} (`{err['error_category']}`) [{err['status']}]",
                    f"- **Occurrences:** {err.get('recurrence_count', 1)}",
                    f"- **Last Seen:** {err.get('updated_at', err.get('timestamp', ''))}",
                    f"- **Question Ref:** {err.get('question_ref', 'N/A')}",
                    f"- **Mental Trace / What Went Wrong:** {err.get('user_mental_trace', '')}",
                    f"- **Fix Rule:** {err.get('fix_rule', '')}",
                    "",
                ]
            )
        tmp = md_path.with_suffix(".md.tmp")
        tmp.write_text("\n".join(lines), encoding="utf-8")
        tmp.replace(md_path)
        return md_path

    def log_coaching_error(
        self,
        *,
        chapter: str,
        subtopic: str,
        question_ref: str = "",
        error_category: str = "concept_gap",
        user_mental_trace: str = "",
        fix_rule: str = "",
    ) -> dict[str, Any]:
        chapter_clean = str(chapter or "").strip()
        subtopic_clean = str(subtopic or "General").strip() or "General"
        if not chapter_clean:
            raise ValueError("chapter must not be empty")
        cat_clean = str(error_category or "concept_gap").strip().lower()
        if cat_clean not in VALID_ERROR_CATEGORIES:
            cat_clean = "concept_gap"

        slug = slugify_chapter(chapter_clean)
        now_iso = datetime.now().isoformat(timespec="seconds")

        with self._lock:
            state = self._load_state()
            existing = next(
                (
                    e
                    for e in state["errors"]
                    if e.get("status") == "active"
                    and e.get("chapter_slug") == slug
                    and str(e.get("subtopic", "")).lower() == subtopic_clean.lower()
                    and e.get("error_category") == cat_clean
                ),
                None,
            )

            if existing is not None:
                existing["recurrence_count"] = int(existing.get("recurrence_count", 1)) + 1
                existing["updated_at"] = now_iso
                existing["consecutive_correct"] = 0
                if question_ref.strip():
                    existing["question_ref"] = question_ref.strip()
                if user_mental_trace.strip():
                    existing["user_mental_trace"] = user_mental_trace.strip()
                if fix_rule.strip():
                    existing["fix_rule"] = fix_rule.strip()
                entry = existing
            else:
                entry = {
                    "id": f"err_{slug}_{secrets.token_hex(3)}",
                    "timestamp": now_iso,
                    "updated_at": now_iso,
                    "chapter": chapter_clean,
                    "chapter_slug": slug,
                    "subtopic": subtopic_clean,
                    "question_ref": str(question_ref or "").strip(),
                    "error_category": cat_clean,
                    "user_mental_trace": str(user_mental_trace or "").strip(),
                    "fix_rule": str(fix_rule or "").strip(),
                    "recurrence_count": 1,
                    "consecutive_correct": 0,
                    "status": "active",
                }
                state["errors"].append(entry)

            self._save_state(state)
            md_path = self._rewrite_error_log_markdown_locked(state, chapter_clean, slug)
            return {"ok": True, "error_entry": dict(entry), "markdown_path": str(md_path)}

    def get_error_log(
        self,
        *,
        chapter: str | None = None,
        only_active: bool = True,
    ) -> dict[str, Any]:
        slug_filter = slugify_chapter(chapter) if chapter and chapter.strip() else None
        with self._lock:
            state = self._load_state()
            results = []
            for err in state["errors"]:
                if only_active and err.get("status") != "active":
                    continue
                if slug_filter and err.get("chapter_slug") != slug_filter:
                    continue
                results.append(dict(err))
            results.sort(key=lambda e: (-int(e.get("recurrence_count", 1)), str(e.get("updated_at", ""))))
            return {"ok": True, "count": len(results), "errors": results}

    # -------------------- Session & Weekly Test Result Recording --------------------

    def record_session_result(
        self,
        *,
        chapter: str,
        total_q: int,
        correct_q: int,
        task_id: str = "",
        missed_subtopics: list[str] | None = None,
        is_weekly_test: bool = False,
        session_date: str | None = None,
    ) -> dict[str, Any]:
        total = max(1, int(total_q))
        correct = max(0, min(total, int(correct_q)))
        accuracy = round((correct / total) * 100.0, 1)
        missed = [str(s).strip() for s in (missed_subtopics or []) if str(s).strip()]
        today = _parse_iso_date(session_date)

        cfg = self._coaching_cfg()
        level_up_pct = float(cfg.get("weekly_level_up_pct", 80))
        remediate_pct = float(cfg.get("weekly_remediate_pct", 65))

        chapter_clean = str(chapter or "General").strip() or "General"
        slug = slugify_chapter(chapter_clean)

        with self._lock:
            state = self._load_state()

            # Mark matching task completed if provided
            completed_task = None
            if task_id:
                for task in state["tasks"]:
                    if task.get("task_id") == task_id:
                        task["status"] = "completed"
                        task["completed_at"] = datetime.now().isoformat(timespec="seconds")
                        task["accuracy_pct"] = accuracy
                        completed_task = task
                        break

            # Ensure topic metadata exists
            topic = state["topics"].setdefault(
                slug,
                {
                    "chapter": chapter_clean,
                    "difficulty_tier": 2,
                    "sessions_completed": 0,
                    "last_practiced": None,
                },
            )
            topic["sessions_completed"] = int(topic.get("sessions_completed", 0)) + 1
            topic["last_practiced"] = today.isoformat()

            # Auto-resolve active errors on this chapter if 100% accuracy achieved twice
            missed_lower = {m.lower() for m in missed}
            for err in state["errors"]:
                if err.get("status") != "active" or err.get("chapter_slug") != slug:
                    continue
                if str(err.get("subtopic", "")).lower() not in missed_lower and accuracy >= 80.0:
                    err["consecutive_correct"] = int(err.get("consecutive_correct", 0)) + 1
                    if err["consecutive_correct"] >= 2:
                        err["status"] = "resolved"
                        err["updated_at"] = datetime.now().isoformat(timespec="seconds")
                else:
                    err["consecutive_correct"] = 0

            adaptation: dict[str, Any] = {
                "action": "standard_cycle",
                "difficulty_tier": int(topic["difficulty_tier"]),
                "needs_error_correlation": False,
                "scheduled_tasks": [],
            }

            if is_weekly_test:
                state["weekly_tests"].append(
                    {
                        "date": today.isoformat(),
                        "chapter": chapter_clean,
                        "total_q": total,
                        "correct_q": correct,
                        "accuracy_pct": accuracy,
                        "missed_subtopics": missed,
                    }
                )
                if accuracy >= level_up_pct:
                    topic["difficulty_tier"] = min(5, int(topic["difficulty_tier"]) + 1)
                    adaptation["action"] = "level_up"
                    adaptation["difficulty_tier"] = int(topic["difficulty_tier"])
                elif accuracy < remediate_pct:
                    if accuracy < 50.0:
                        topic["difficulty_tier"] = max(1, int(topic["difficulty_tier"]) - 1)
                    adaptation["action"] = "remediate_and_correlate"
                    adaptation["difficulty_tier"] = int(topic["difficulty_tier"])
                    adaptation["needs_error_correlation"] = True
                    created = self._schedule_cycle_locked(
                        state,
                        chapter=chapter_clean,
                        subtopics=missed or [chapter_clean],
                        start_day=today,
                        tight=True,
                    )
                    adaptation["scheduled_tasks"] = [t["task_id"] for t in created]
                else:
                    adaptation["action"] = "maintain"
                self._ensure_weekly_test_locked(state, today)
            elif completed_task is None:
                # Fresh Day-0 chapter/topic session -> schedule full 1-3-5-7 cycle
                created = self._schedule_cycle_locked(
                    state,
                    chapter=chapter_clean,
                    subtopics=missed,
                    start_day=today,
                    tight=False,
                )
                adaptation["scheduled_tasks"] = [t["task_id"] for t in created]

            self._save_state(state)
            if any(e.get("chapter_slug") == slug for e in state["errors"]):
                self._rewrite_error_log_markdown_locked(state, chapter_clean, slug)

            return {
                "ok": True,
                "chapter": chapter_clean,
                "accuracy_pct": accuracy,
                "is_weekly_test": bool(is_weekly_test),
                "adaptation": adaptation,
            }

    # -------------------- Concept Mode (YouTube Lecture Gatekeeper Hooks) --------------------

    def get_youtube_lecture_context(self, url: str) -> dict[str, Any]:
        """Extract metadata, description chapters, and transcript locally when yt-dlp is installed."""
        url_clean = str(url or "").strip()
        video_id = extract_youtube_video_id(url_clean)
        if not video_id:
            return {"ok": False, "error": "invalid_url", "message": "Provide a valid YouTube video URL."}
        if url_clean == video_id:
            url_clean = f"https://www.youtube.com/watch?v={video_id}"

        yt_dlp = shutil.which("yt-dlp")
        if not yt_dlp:
            return {
                "ok": False,
                "error": "yt_dlp_not_installed",
                "url": url_clean,
                "message": "Install yt-dlp for local chapter and transcript scraping, or fall back to board snapshots.",
            }

        try:
            proc = subprocess.run(
                [yt_dlp, "--dump-single-json", "--no-warnings", "--skip-download", url_clean],
                capture_output=True,
                text=True,
                timeout=15.0,
                check=False,
            )
            if proc.returncode != 0 or not proc.stdout.strip():
                return {
                    "ok": False,
                    "error": "scrape_failed",
                    "url": url_clean,
                    "detail": (proc.stderr or "").strip()[:300],
                }
            meta = json.loads(proc.stdout)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": "scrape_exception", "detail": str(exc)}

        chapters = meta.get("chapters") or []
        subtitles = meta.get("subtitles") or {}
        auto_caps = meta.get("automatic_captions") or {}
        duration_sec = int(meta.get("duration") or 0)
        parsed_chapters: list[dict[str, Any]] = []
        for idx, c in enumerate(chapters):
            if not isinstance(c, dict):
                continue
            start_s = float(c.get("start_time") or 0.0)
            end_s = float(c.get("end_time") or 0.0)
            parsed_chapters.append(
                {
                    "id": f"seg_{idx + 1}",
                    "title": str(c.get("title") or ""),
                    "start_sec": start_s,
                    "end_sec": end_s,
                    "skip_before": idx == 0 and start_s >= 15.0,
                }
            )
        if not parsed_chapters:
            parsed_chapters = parse_description_timestamps(
                str(meta.get("description") or ""),
                total_duration_sec=float(duration_sec),
            )
        return {
            "ok": True,
            "url": url_clean,
            "title": str(meta.get("title") or ""),
            "channel": str(meta.get("channel") or meta.get("uploader") or ""),
            "duration_sec": duration_sec,
            "chapters": parsed_chapters,
            "description_excerpt": str(meta.get("description") or "")[:2000],
            "available_subtitle_langs": sorted(set(list(subtitles.keys()) + list(auto_caps.keys())))[:15],
        }

    def set_lecture_segment_map(self, *, url: str, segments: list[dict[str, Any]]) -> dict[str, Any]:
        clean_url = str(url or "").strip()
        video_id = extract_youtube_video_id(clean_url)
        if not video_id:
            return {"ok": False, "error": "invalid_url", "message": "Provide a valid YouTube video URL."}
        normalized: list[dict[str, Any]] = []
        for idx, seg in enumerate(segments or [], start=1):
            if not isinstance(seg, dict):
                continue
            start_sec = max(0.0, float(seg.get("start_sec", 0.0)))
            end_sec = max(start_sec + 1.0, float(seg.get("end_sec", start_sec + 60.0)))
            normalized.append(
                {
                    "id": str(seg.get("id") or f"seg_{idx}"),
                    "title": str(seg.get("title") or f"Segment {idx}"),
                    "start_sec": start_sec,
                    "end_sec": end_sec,
                    "skip_before": bool(seg.get("skip_before", False)),
                }
            )
        normalized.sort(key=lambda s: float(s["start_sec"]))

        with self._lock:
            self._lecture_state["url"] = clean_url
            self._lecture_state["configured_url"] = clean_url
            self._lecture_state["configured_video_id"] = video_id
            self._lecture_state["segments"] = normalized
            self._lecture_state["active_segment_id"] = normalized[0]["id"] if normalized else ""
            self._lecture_state["at_topic_wall"] = False
            self._lecture_state["cleared_segment_ids"] = []
            self._lecture_state["updated_at"] = round(time.time(), 3)
            snapshot = dict(self._lecture_state)
            cb = self._on_segment_map_change

        if cb is not None:
            try:
                cb(snapshot)
            except Exception:  # noqa: BLE001
                pass
        return {"ok": True, "segment_count": len(normalized), "segments": normalized}

    def update_lecture_playback_state(
        self,
        *,
        url: str | None = None,
        current_sec: float | None = None,
        paused: bool | None = None,
        at_topic_wall: bool | None = None,
        active_segment_id: str | None = None,
        board_snapshot_b64: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if url is not None:
                self._lecture_state["url"] = str(url)
            if current_sec is not None:
                self._lecture_state["current_sec"] = max(0.0, float(current_sec))
            if paused is not None:
                self._lecture_state["paused"] = bool(paused)
            if at_topic_wall is not None:
                self._lecture_state["at_topic_wall"] = bool(at_topic_wall)
            if active_segment_id is not None:
                self._lecture_state["active_segment_id"] = str(active_segment_id)
            if board_snapshot_b64 is not None:
                self._lecture_state["board_snapshot"] = {
                    "image_base64": str(board_snapshot_b64),
                    "captured_at": datetime.now().isoformat(timespec="seconds"),
                    "video_sec": self._lecture_state["current_sec"],
                }
            self._lecture_state["updated_at"] = round(time.time(), 3)
            return dict(self._lecture_state)

    def get_lecture_playback_state(self) -> dict[str, Any]:
        with self._lock:
            state = dict(self._lecture_state)
            state["has_board_snapshot"] = bool(state.get("board_snapshot"))
            state.pop("board_snapshot", None)
            return {"ok": True, **state}

    def get_lecture_board_snapshot(self, mode: str = "auto_slide_change") -> dict[str, Any]:
        with self._lock:
            snap = self._lecture_state.get("board_snapshot")
            if not isinstance(snap, dict) or not snap.get("image_base64"):
                return {
                    "ok": False,
                    "status": "no_snapshot",
                    "mode": str(mode or "auto_slide_change"),
                    "message": "No board/slide keyframe captured yet.",
                }
            return {
                "ok": True,
                "mode": str(mode or "auto_slide_change"),
                **snap,
            }

    def evaluate_youtube_sync(
        self,
        *,
        url: str,
        current_sec: float,
        paused: bool = False,
        title: str = "",
    ) -> dict[str, Any]:
        """Update live playback state without overwriting configured_url; enforce walls only on matching video."""
        incoming_url = str(url or "").strip()
        incoming_vid = extract_youtube_video_id(incoming_url)

        with self._lock:
            self._lecture_state["current_url"] = incoming_url
            if title:
                self._lecture_state["title"] = str(title)
            self._lecture_state["current_sec"] = max(0.0, float(current_sec))
            self._lecture_state["paused"] = bool(paused)
            self._lecture_state["updated_at"] = round(time.time(), 3)

            configured_url = str(self._lecture_state.get("configured_url") or "")
            configured_vid = str(self._lecture_state.get("configured_video_id") or "")
            segments = list(self._lecture_state.get("segments") or [])
            cleared = list(self._lecture_state.get("cleared_segment_ids") or [])

            # Guard against enforcing segments on an unrelated YouTube video
            if segments:
                if configured_vid:
                    if incoming_vid != configured_vid:
                        self._lecture_state["at_topic_wall"] = False
                        return {
                            "ok": True,
                            "action": "play",
                            "segment": None,
                            "target_sec": None,
                            "video_mismatch": True,
                            "cleared_ids": cleared,
                        }
                elif configured_url and incoming_url and incoming_url != configured_url:
                    self._lecture_state["at_topic_wall"] = False
                    return {
                        "ok": True,
                        "action": "play",
                        "segment": None,
                        "target_sec": None,
                        "video_mismatch": True,
                        "cleared_ids": cleared,
                    }

            decision = evaluate_playback_wall(segments, self._lecture_state["current_sec"], cleared)
            seg = decision.get("segment")
            if isinstance(seg, dict):
                self._lecture_state["active_segment_id"] = str(seg.get("id") or "")
            self._lecture_state["at_topic_wall"] = decision.get("action") == "wall"
            return {"ok": True, "video_mismatch": False, "cleared_ids": cleared, **decision}

    def handle_wall_action(self, *, action: str, segment_id: str = "") -> dict[str, Any]:
        """Process a Topic Wall button press (rewind or clear_wall)."""
        act = str(action or "").strip().lower()
        seg_id = str(segment_id or "").strip()
        if act not in ("rewind", "clear_wall", "continue_pyq"):
            return {"ok": False, "error": "invalid_action"}
        with self._lock:
            valid_ids = {str(seg.get("id") or "") for seg in self._lecture_state.get("segments") or []}
            if not seg_id or seg_id not in valid_ids:
                return {"ok": False, "error": "unknown_segment"}
            cleared = list(self._lecture_state.get("cleared_segment_ids") or [])
            if act in ("clear_wall", "continue_pyq") and seg_id and seg_id not in cleared:
                cleared.append(seg_id)
                self._lecture_state["cleared_segment_ids"] = cleared
            self._lecture_state["at_topic_wall"] = False
            self._lecture_state["updated_at"] = round(time.time(), 3)
            return {"ok": True, "action": act, "segment_id": seg_id, "cleared_ids": cleared}
