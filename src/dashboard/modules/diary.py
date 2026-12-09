"""Append-only Obsidian Daily Diary storage backend, file management, and 8-zone ratio snap math."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

# 8 resolution-independent screen anchor zones (normalized 0.0..1.0 across workarea)
SNAP_ZONES: tuple[tuple[str, float, float], ...] = (
    ("top_left", 0.0, 0.0),
    ("top_center", 0.5, 0.0),
    ("top_right", 1.0, 0.0),
    ("middle_left", 0.0, 0.5),
    ("middle_right", 1.0, 0.5),
    ("bottom_left", 0.0, 1.0),
    ("bottom_center", 0.5, 1.0),
    ("bottom_right", 1.0, 1.0),
)


def get_configured_vault_dirs(diary_cfg: dict) -> list[str]:
    """Return deduplicated list of saved diary folder paths (migrates legacy vault_dir)."""
    seen: set[str] = set()
    out: list[str] = []
    raw_list = diary_cfg.get("vault_dirs", [])
    if isinstance(raw_list, list):
        for item in raw_list:
            s = str(item or "").strip()
            if s and s not in seen:
                seen.add(s)
                out.append(s)
    legacy = str(diary_cfg.get("vault_dir", "") or "").strip()
    if legacy and legacy not in seen:
        seen.add(legacy)
        out.insert(0, legacy)
    return out


def sanitize_note_stem(name: str) -> str:
    """Clean a user-entered note name into a safe filename stem (no .md suffix or path separators)."""
    s = str(name or "").strip()
    if s.lower().endswith(".md"):
        s = s[:-3].strip()
    s = s.replace("/", "-").replace("\\", "-").replace("\x00", "").strip()
    if s in ("", ".", ".."):
        return ""
    return s


def list_folder_md_files(vault_dir: str | Path) -> list[str]:
    """List existing .md file stems in vault_dir (newest modified first), safely returning [] if unavailable."""
    raw_dir = str(vault_dir or "").strip()
    if not raw_dir:
        return []
    folder = Path(raw_dir).expanduser()
    try:
        if not folder.is_dir():
            return []
        entries: list[tuple[float, str]] = []
        with os.scandir(folder) as it:
            for de in it:
                if de.name.startswith(".") or not de.name.lower().endswith(".md"):
                    continue
                if de.is_file():
                    try:
                        mtime = de.stat().st_mtime
                    except OSError:
                        mtime = 0.0
                    entries.append((mtime, de.name[:-3]))
        entries.sort(key=lambda item: (-item[0], item[1].lower()))
        return [stem for _mt, stem in entries]
    except OSError:
        return []


def read_diary_file(vault_dir: str | Path, file_stem: str) -> tuple[bool, str, str]:
    """Read an existing .md file's text when the user explicitly opens it from the file dropdown."""
    raw_dir = str(vault_dir or "").strip()
    stem = sanitize_note_stem(file_stem)
    if not raw_dir or not stem:
        return False, "", "Invalid folder or file name."
    target = Path(raw_dir).expanduser() / f"{stem}.md"
    try:
        if not target.is_file():
            return True, "", ""
        return True, target.read_text(encoding="utf-8", errors="replace"), ""
    except OSError as exc:
        return False, "", f"Could not open {target.name}: {exc}"


def write_diary_full_file(vault_dir: str | Path, file_stem: str, content: str) -> tuple[bool, Path | None, str]:
    """Atomically save full text when editing an existing opened .md file."""
    raw_dir = str(vault_dir or "").strip()
    stem = sanitize_note_stem(file_stem)
    if not raw_dir:
        return False, None, "Diary folder is not set. Configure it in Settings → Daily Diary."
    if not stem:
        return False, None, "Invalid file name."
    folder = Path(raw_dir).expanduser()
    if not folder.exists() or not folder.is_dir():
        return False, None, f"Diary folder unavailable (missing or drive not mounted): {folder}"
    target = folder / f"{stem}.md"
    tmp = folder / f".{stem}.md.tmp.{os.getpid()}"
    try:
        tmp.write_text(content, encoding="utf-8")
        os.replace(tmp, target)
        return True, target, ""
    except OSError as exc:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return False, target, f"Could not save {target.name}: {exc}"


def rename_diary_file(
    vault_dir: str | Path,
    old_stem: str,
    new_stem: str,
) -> tuple[bool, str, str]:
    """Rename only the selected note file (or active stem if not yet written to disk).

    Returns (ok, committed_stem, error_message).
    """
    clean_old = sanitize_note_stem(old_stem)
    clean_new = sanitize_note_stem(new_stem)
    if not clean_new:
        return False, clean_old, "File name cannot be empty."
    if clean_new == clean_old:
        return True, clean_old, ""

    raw_dir = str(vault_dir or "").strip()
    if not raw_dir:
        return True, clean_new, ""

    folder = Path(raw_dir).expanduser()
    if not folder.exists() or not folder.is_dir():
        return False, clean_old, f"Diary folder unavailable: {folder}"

    old_path = folder / f"{clean_old}.md"
    new_path = folder / f"{clean_new}.md"
    if new_path.exists():
        return False, clean_old, f"'{clean_new}.md' already exists."
    if old_path.exists():
        try:
            old_path.rename(new_path)
        except OSError as exc:
            return False, clean_old, f"Rename failed: {exc}"
    return True, clean_new, ""


def snap_to_nearest_zone(rx: float, ry: float) -> tuple[str, float, float]:
    """Return (zone_name, snapped_rx, snapped_ry) for the nearest of the 8 screen zones."""
    cx = max(0.0, min(1.0, float(rx)))
    cy = max(0.0, min(1.0, float(ry)))
    best_name, best_x, best_y = SNAP_ZONES[0]
    best_d2 = float("inf")
    for name, zx, zy in SNAP_ZONES:
        d2 = (cx - zx) ** 2 + (cy - zy) ** 2
        if d2 < best_d2:
            best_d2 = d2
            best_name, best_x, best_y = name, zx, zy
    return best_name, best_x, best_y


def ratios_to_screen_pos(
    rx: float,
    ry: float,
    ax: int,
    ay: int,
    aw: int,
    ah: int,
    card_w: int,
    card_h: int,
    *,
    margin: int = 20,
) -> tuple[int, int]:
    """Convert normalized [0..1] ratios into pixel (x, y) scaled to any screen workarea."""
    cx = max(0.0, min(1.0, float(rx)))
    cy = max(0.0, min(1.0, float(ry)))
    span_x = max(0, aw - card_w - 2 * margin)
    span_y = max(0, ah - card_h - 2 * margin)
    x = int(round(ax + margin + cx * span_x))
    y = int(round(ay + margin + cy * span_y))
    return x, y


def screen_pos_to_ratios(
    x: int,
    y: int,
    ax: int,
    ay: int,
    aw: int,
    ah: int,
    card_w: int,
    card_h: int,
    *,
    margin: int = 20,
) -> tuple[float, float]:
    """Convert pixel (x, y) into normalized [0..1] ratios for resolution-independent persistence."""
    span_x = max(1, aw - card_w - 2 * margin)
    span_y = max(1, ah - card_h - 2 * margin)
    rx = max(0.0, min(1.0, (float(x) - (ax + margin)) / float(span_x)))
    ry = max(0.0, min(1.0, (float(y) - (ay + margin)) / float(span_y)))
    return rx, ry


def format_diary_block(
    text: str,
    *,
    is_new_file: bool,
    file_stem: str | None = None,
    now: datetime | None = None,
) -> str:
    """Format a Markdown block for Obsidian Daily Notes (YYYY-MM-DD.md or custom stem)."""
    ts = now or datetime.now()
    day_str = ts.strftime("%Y-%m-%d")
    time_str = ts.strftime("%H:%M")
    heading = sanitize_note_stem(file_stem or "") or day_str
    body = text.strip()
    if is_new_file:
        return f"---\ndate: {day_str}\n---\n\n# {heading}\n\n### {time_str}\n{body}\n"
    return f"\n### {time_str}\n{body}\n"


def append_diary_entry(
    vault_dir: str | Path,
    text: str,
    *,
    file_stem: str | None = None,
    now: datetime | None = None,
) -> tuple[bool, Path | None, str]:
    """Append a timestamped entry to today's YYYY-MM-DD.md (or custom file_stem) without reading into RAM.

    Returns (ok, target_path, error_message).
    - Empty/whitespace-only text returns (True, None, "") without touching disk.
    - Never creates missing parent/mount directories so unmounted NTFS/external drives
      fail safely with an actionable OSError message instead of writing into the root FS.
    """
    cleaned = text.strip()
    if not cleaned:
        return True, None, ""

    raw_dir = str(vault_dir or "").strip()
    if not raw_dir:
        return False, None, "Diary folder is not set. Configure it in Settings → Daily Diary."

    folder = Path(raw_dir).expanduser()
    if not folder.exists() or not folder.is_dir():
        return (
            False,
            None,
            f"Diary folder unavailable (missing or drive not mounted): {folder}",
        )

    ts = now or datetime.now()
    stem = sanitize_note_stem(file_stem or "") or ts.strftime("%Y-%m-%d")
    target = folder / f"{stem}.md"
    fd: int | None = None
    try:
        fd = os.open(str(target), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        is_empty = os.fstat(fd).st_size == 0
        payload = format_diary_block(cleaned, is_new_file=is_empty, file_stem=stem, now=ts).encode("utf-8")
        view = memoryview(payload)
        written = 0
        while written < len(payload):
            n = os.write(fd, view[written:])
            if n <= 0:
                raise OSError("Short write while appending diary entry")
            written += n
        return True, target, ""
    except OSError as exc:
        return False, target, f"Could not save entry: {exc}"
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
