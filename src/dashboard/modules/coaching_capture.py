"""Region screenshot capture, vertical '+ Add Part' stitching, and local OCR fallback for Coaching Mode.

Designed for low-spec Linux desktops (X11/Xfce + Wayland fallback) with graceful
degradation when optional tools (Pillow, tesseract, screenshot binaries) are absent.
"""

from __future__ import annotations

import base64
import io
import os
import shutil
import subprocess
import tempfile
from pathlib import Path


def encode_png_base64(png_bytes: bytes) -> str:
    """Return ASCII base64 encoding of PNG bytes."""
    if not png_bytes:
        return ""
    return base64.b64encode(png_bytes).decode("ascii")


def stitch_images_vertically(
    png_parts: list[bytes],
    *,
    divider_px: int = 4,
    divider_rgb: tuple[int, int, int] = (70, 82, 102),
    bg_rgb: tuple[int, int, int] = (24, 28, 36),
) -> bytes:
    """Vertically stitch one or more PNG crops into a single clean PNG image.

    Used by the '+ Add Part' PYQ capture flow (e.g., question text in one column
    and diagram or options in another column / next page).
    """
    valid = [p for p in (png_parts or []) if p]
    if not valid:
        raise ValueError("No PNG image parts provided for stitching.")
    if len(valid) == 1:
        return valid[0]

    try:
        from PIL import Image
    except ImportError as exc:
        raise RuntimeError(
            "Pillow is required to stitch multiple captures; install python3-pil."
        ) from exc

    images = [Image.open(io.BytesIO(raw)).convert("RGB") for raw in valid]
    max_w = max(img.width for img in images)
    div = max(0, int(divider_px))
    total_h = sum(img.height for img in images) + div * (len(images) - 1)

    canvas = Image.new("RGB", (max_w, total_h), bg_rgb)
    y = 0
    for idx, img in enumerate(images):
        x = (max_w - img.width) // 2
        canvas.paste(img, (x, y))
        y += img.height
        if idx < len(images) - 1 and div > 0:
            bar = Image.new("RGB", (max_w, div), divider_rgb)
            canvas.paste(bar, (0, y))
            y += div

    buf = io.BytesIO()
    canvas.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def run_local_ocr(png_bytes: bytes, *, timeout_sec: float = 8.0) -> str:
    """Run lightweight local tesseract OCR on PNG bytes (returns '' if unavailable)."""
    if not png_bytes:
        return ""
    tesseract = shutil.which("tesseract")
    if not tesseract:
        return ""
    try:
        proc = subprocess.run(
            [tesseract, "stdin", "stdout", "--psm", "6"],
            input=png_bytes,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout_sec,
            check=False,
        )
        if proc.returncode != 0:
            return ""
        return proc.stdout.decode("utf-8", errors="replace").strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def detect_region_capture_tool() -> str | None:
    """Return the name of the first available interactive region-screenshot tool."""
    if os.environ.get("WAYLAND_DISPLAY"):
        if shutil.which("grim") and shutil.which("slurp"):
            return "grim+slurp"
    for candidate in ("xfce4-screenshooter", "maim", "scrot", "gnome-screenshot"):
        if shutil.which(candidate):
            return candidate
    if shutil.which("grim") and shutil.which("slurp"):
        return "grim+slurp"
    return None


def capture_region_png(*, timeout_sec: float = 60.0) -> bytes | None:
    """Invoke interactive drag-to-select region screenshot and return PNG bytes, or None if cancelled."""
    tool = detect_region_capture_tool()
    if tool is None:
        return None

    with tempfile.NamedTemporaryFile(prefix="velpane_pyq_", suffix=".png", delete=False) as tf:
        out_path = Path(tf.name)
    try:
        out_path.unlink(missing_ok=True)
        if tool == "xfce4-screenshooter":
            cmd = ["xfce4-screenshooter", "-r", "-s", str(out_path)]
            proc = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout_sec, check=False)
        elif tool == "maim":
            cmd = ["maim", "-s", "-u", str(out_path)]
            proc = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout_sec, check=False)
        elif tool == "scrot":
            cmd = ["scrot", "-s", str(out_path)]
            proc = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout_sec, check=False)
        elif tool == "gnome-screenshot":
            cmd = ["gnome-screenshot", "-a", "-f", str(out_path)]
            proc = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout_sec, check=False)
        elif tool == "grim+slurp":
            slurp = subprocess.run(
                ["slurp"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=timeout_sec,
                check=False,
            )
            geom = (slurp.stdout or "").strip()
            if slurp.returncode != 0 or not geom:
                return None
            proc = subprocess.run(
                ["grim", "-g", geom, str(out_path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=timeout_sec,
                check=False,
            )
        else:
            return None

        if proc.returncode != 0 or not out_path.is_file() or out_path.stat().st_size == 0:
            return None
        return out_path.read_bytes()
    except (OSError, subprocess.TimeoutExpired):
        return None
    finally:
        try:
            out_path.unlink(missing_ok=True)
        except OSError:
            pass
