"""GTK3 UI components for Velpane Study Mode's Coaching Mode (Phase 2).

Provides:
  - PyqCaptureFloatingButton: Tiny always-on-top green checkmark at the top-right
    corner spawned non-blockingly when the MCP agent requests a PYQ capture.
  - PyqCaptureDialog: Compact Paste vs. "Can't do it" (drag-to-select region) flow
    with instant thumbnail preview, Retake, "+ Add Part" vertical stitching, and
    editable local tesseract OCR fallback for text-only LLMs.
  - CoachingCardController: Collapsible Coaching Mode card embedded inside
    StudyOverlayWindow (onboarding drawer, MCP/tunnel controls, 1-click Copy URL +
    Bearer token, and today's 1-3-5-7 spaced-repetition task summary).
"""

from __future__ import annotations

import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any, Callable

from .agent_backend import (
    configure_local_agent_mcp,
    launch_local_agent_target,
    list_local_agent_targets,
)
from .config import AppPaths, load_config, save_config
from .modules.coaching_capture import (
    capture_region_png,
    detect_region_capture_tool,
    encode_png_base64,
    run_local_ocr,
    stitch_images_vertically,
)
from .modules.coaching_engine import CoachingEngine, ensure_mcp_auth_token
from .modules.coaching_mcp import CoachingMcpServer
from .modules.coaching_tunnel import CoachingTunnelManager
from .modules.coaching_concept import BoardChangeDetector, MpvLecturePlayer

COACHING_EXTRA_CSS = """
.coach-check-win {
    background: rgba(16, 185, 129, 0.96);
    border-radius: 999px;
    border: 2px solid rgba(255, 255, 255, 0.85);
}
.coach-check-btn {
    background: transparent;
    color: #ffffff;
    font-size: 20px;
    font-weight: 800;
    border: none;
    box-shadow: none;
    padding: 0;
}
.coach-check-btn:hover {
    background: rgba(255, 255, 255, 0.18);
    border-radius: 999px;
}
.coach-live-badge {
    color: #34d399;
    font-weight: 700;
    font-size: 11px;
}
.coach-off-badge {
    color: #94a3b8;
    font-weight: 600;
    font-size: 11px;
}
.coach-dialog-box {
    padding: 12px;
}
"""


def _load_pixbuf_scaled(png_bytes: bytes, max_w: int = 440, max_h: int = 240) -> Any:
    """Decode PNG bytes into a scaled GdkPixbuf for thumbnail preview."""
    import gi

    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf

    loader = GdkPixbuf.PixbufLoader.new_with_type("png")
    loader.write(png_bytes)
    loader.close()
    pb = loader.get_pixbuf()
    if pb is None:
        return None
    w, h = pb.get_width(), pb.get_height()
    if w <= 0 or h <= 0:
        return pb
    scale = min(1.0, max_w / float(w), max_h / float(h))
    if scale < 1.0:
        return pb.scale_simple(max(1, int(w * scale)), max(1, int(h * scale)), GdkPixbuf.InterpType.BILINEAR)
    return pb


def open_folder_in_file_manager(folder_path: str) -> dict[str, Any]:
    """Open a local folder in Thunar (falling back to xdg-open)."""
    target = Path(str(folder_path or "").strip()).expanduser()
    if not str(folder_path or "").strip() or not target.is_dir():
        return {"ok": False, "error": f"Folder not found: {folder_path}"}
    fm = shutil.which("thunar") or shutil.which("xdg-open")
    if not fm:
        return {"ok": False, "error": "Neither thunar nor xdg-open is installed."}
    argv = [fm, str(target)]
    try:
        subprocess.Popen(
            argv,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return {"ok": True, "argv": argv, "path": str(target)}
    except OSError as exc:
        return {"ok": False, "error": f"Failed to open folder: {exc}"}


class PyqCaptureFloatingButton:
    """Top-right always-on-top green checkmark overlay + Paste / Drag-Select / +Add Part flow."""

    def __init__(
        self,
        engine: CoachingEngine,
        *,
        on_status: Callable[[str, bool], None] | None = None,
    ) -> None:
        import gi

        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk, GLib, Gtk

        self._Gtk = Gtk
        self._Gdk = Gdk
        self._GLib = GLib
        self.engine = engine
        self._on_status = on_status
        self._prompt: str = ""
        self._dialog: Any = None
        self._parts: list[bytes] = []

        win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        win.set_title("Velpane PYQ Capture")
        win.set_decorated(False)
        win.set_resizable(False)
        win.set_skip_taskbar_hint(True)
        win.set_skip_pager_hint(True)
        win.set_keep_above(True)
        win.stick()
        win.set_size_request(46, 46)
        win.get_style_context().add_class("coach-check-win")

        btn = Gtk.Button(label="✓")
        btn.set_tooltip_text("Click when ready to capture PYQ question")
        btn.get_style_context().add_class("coach-check-btn")
        btn.connect("clicked", self._on_check_clicked)
        win.add(btn)
        self.window = win

    def _place_top_right(self) -> None:
        display = self._Gdk.Display.get_default()
        mon = (display.get_primary_monitor() or display.get_monitor(0)) if display else None
        if mon is not None:
            wa = mon.get_workarea()
            x = int(wa.x + wa.width - 64)
            y = int(wa.y + 18)
            self.window.move(x, y)

    def set_visible_state(self, visible: bool, prompt: str = "") -> None:
        """Thread-safe toggle called from MCP worker threads via GLib.idle_add."""
        self._prompt = prompt

        def _apply() -> bool:
            if visible:
                self._place_top_right()
                self.window.show_all()
                self.window.present()
            else:
                self._close_dialog()
                self.window.hide()
            return False

        self._GLib.idle_add(_apply)

    def _notify(self, msg: str, is_error: bool = False) -> None:
        if self._on_status is not None:
            self._GLib.idle_add(lambda: (self._on_status(msg, is_error), False)[1])

    def _close_dialog(self) -> None:
        if self._dialog is not None:
            try:
                self._dialog.destroy()
            except Exception:  # noqa: BLE001
                pass
            self._dialog = None

    def _on_check_clicked(self, *_args: Any) -> None:
        self._parts = []
        self._open_input_dialog()

    def _open_input_dialog(self) -> None:
        Gtk = self._Gtk
        self._close_dialog()

        dlg = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        dlg.set_title("Capture PYQ Question")
        dlg.set_keep_above(True)
        dlg.set_resizable(False)
        dlg.set_default_size(460, 260)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.get_style_context().add_class("coach-dialog-box")
        dlg.add(box)

        hint_text = self._prompt or "Paste the question text below, or click 'Can't do it' to drag-select a region."
        hint_lbl = Gtk.Label(label=hint_text)
        hint_lbl.set_line_wrap(True)
        hint_lbl.set_xalign(0.0)
        box.pack_start(hint_lbl, False, False, 0)

        sc = Gtk.ScrolledWindow()
        sc.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sc.set_size_request(430, 120)
        tv = Gtk.TextView()
        tv.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        sc.add(tv)
        box.pack_start(sc, True, True, 0)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)

        send_txt_btn = Gtk.Button(label="✓ Send Text")
        cant_btn = Gtk.Button(label="Can't do it (Drag Select)")
        cancel_btn = Gtk.Button(label="Cancel")

        def _send_text(*_a: Any) -> None:
            buf = tv.get_buffer()
            raw = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True).strip()
            if not raw:
                self._notify("Paste text first or use 'Can't do it' to drag-select.", True)
                return
            self.engine.submit_captured_pyq(text=raw, source_mode="paste")
            self._close_dialog()
            self._notify("PYQ text queued for Coaching agent.", False)

        def _start_drag(*_a: Any) -> None:
            self._close_dialog()
            self._trigger_region_capture(append_part=False)

        send_txt_btn.connect("clicked", _send_text)
        cant_btn.connect("clicked", _start_drag)
        cancel_btn.connect("clicked", lambda *_: self._close_dialog())

        btn_row.pack_start(send_txt_btn, True, True, 0)
        btn_row.pack_start(cant_btn, True, True, 0)
        btn_row.pack_end(cancel_btn, False, False, 0)
        box.pack_start(btn_row, False, False, 0)

        self._dialog = dlg
        dlg.show_all()
        dlg.present()

    def _trigger_region_capture(self, *, append_part: bool) -> None:
        if detect_region_capture_tool() is None:
            self._notify("No screenshot tool found (install xfce4-screenshooter, maim, or scrot).", True)
            return

        # Briefly hide checkmark so it never appears inside the screenshot
        self.window.hide()

        def _launch_after_hide() -> bool:
            def _worker() -> None:
                png = capture_region_png()
                self._GLib.idle_add(self._on_region_captured, png, append_part)

            threading.Thread(target=_worker, daemon=True).start()
            return False

        self._GLib.timeout_add(160, _launch_after_hide)

    def _on_region_captured(self, png_bytes: bytes | None, append_part: bool) -> bool:
        self._place_top_right()
        self.window.show_all()

        if not png_bytes:
            if append_part and self._parts:
                self._open_preview_dialog()
            else:
                self._notify("Region capture cancelled.", False)
            return False

        if append_part:
            self._parts.append(png_bytes)
        else:
            self._parts = [png_bytes]

        self._open_preview_dialog()
        return False

    def _open_preview_dialog(self) -> None:
        Gtk = self._Gtk
        self._close_dialog()

        try:
            stitched = stitch_images_vertically(self._parts)
        except Exception as exc:  # noqa: BLE001
            self._notify(f"Failed to stitch capture: {exc}", True)
            return

        dlg = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        dlg.set_title(f"Preview Capture ({len(self._parts)} part{'s' if len(self._parts) != 1 else ''})")
        dlg.set_keep_above(True)
        dlg.set_resizable(False)
        dlg.set_default_size(480, 380)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.get_style_context().add_class("coach-dialog-box")
        dlg.add(box)

        pb = _load_pixbuf_scaled(stitched)
        if pb is not None:
            img_widget = Gtk.Image.new_from_pixbuf(pb)
            box.pack_start(img_widget, False, False, 0)

        # Editable local OCR fallback box (auto-populated asynchronously via tesseract if installed)
        ocr_lbl = Gtk.Label(label="Local OCR fallback (editable — used for text-only models):")
        ocr_lbl.set_xalign(0.0)
        box.pack_start(ocr_lbl, False, False, 0)

        ocr_sc = Gtk.ScrolledWindow()
        ocr_sc.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        ocr_sc.set_size_request(450, 72)
        ocr_tv = Gtk.TextView()
        ocr_tv.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        ocr_tv.get_buffer().set_text("Running local OCR...")
        ocr_sc.add(ocr_tv)
        box.pack_start(ocr_sc, False, False, 0)

        def _ocr_worker() -> None:
            txt = run_local_ocr(stitched)
            self._GLib.idle_add(
                lambda: (
                    ocr_tv.get_buffer().set_text(txt if txt else ""),
                    False,
                )[1]
                if self._dialog is dlg
                else False
            )

        threading.Thread(target=_ocr_worker, daemon=True).start()

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        send_btn = Gtk.Button(label="✓ Send")
        retake_btn = Gtk.Button(label="↺ Retake")
        add_part_btn = Gtk.Button(label="+ Add Part")
        cancel_btn = Gtk.Button(label="Cancel")

        def _on_send(*_a: Any) -> None:
            buf = ocr_tv.get_buffer()
            ocr_text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True).strip()
            if ocr_text == "Running local OCR...":
                ocr_text = ""
            self.engine.submit_captured_pyq(
                text="",
                image_base64=encode_png_base64(stitched),
                local_ocr_text=ocr_text,
                parts_count=len(self._parts),
                source_mode="region_screenshot",
            )
            self._close_dialog()
            self._notify(f"Queued {len(self._parts)}-part capture for Coaching agent.", False)

        def _on_retake(*_a: Any) -> None:
            if self._parts:
                self._parts.pop()
            self._close_dialog()
            self._trigger_region_capture(append_part=bool(self._parts))

        def _on_add_part(*_a: Any) -> None:
            self._close_dialog()
            self._trigger_region_capture(append_part=True)

        send_btn.connect("clicked", _on_send)
        retake_btn.connect("clicked", _on_retake)
        add_part_btn.connect("clicked", _on_add_part)
        cancel_btn.connect("clicked", lambda *_: self._close_dialog())

        btn_row.pack_start(send_btn, True, True, 0)
        btn_row.pack_start(retake_btn, False, False, 0)
        btn_row.pack_start(add_part_btn, False, False, 0)
        btn_row.pack_end(cancel_btn, False, False, 0)
        box.pack_start(btn_row, False, False, 0)

        self._dialog = dlg
        dlg.show_all()
        dlg.present()

    def destroy(self) -> None:
        self._close_dialog()
        try:
            self.window.destroy()
        except Exception:  # noqa: BLE001
            pass


class CoachingCardController:
    """Collapsible Coaching Mode card embedded directly inside StudyOverlayWindow."""

    def __init__(
        self,
        paths: AppPaths,
        *,
        on_flash_status: Callable[[str, bool], None] | None = None,
    ) -> None:
        import gi

        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk, GLib, Gtk

        self._Gtk = Gtk
        self._Gdk = Gdk
        self._GLib = GLib
        self.paths = paths
        self._on_flash_status = on_flash_status

        self.engine = CoachingEngine(
            paths,
            on_capture_overlay_change=self._handle_overlay_state_change,
        )
        self.tunnel = CoachingTunnelManager()
        self.mpv_player = MpvLecturePlayer()
        self._board_detector = BoardChangeDetector()
        self._mpv_poll_id: int | None = None
        self._mpv_wall_dialog: Any = None
        self._active_mpv_wall_seg_id: str = ''
        self.mcp: CoachingMcpServer | None = None
        self.floating_btn = PyqCaptureFloatingButton(self.engine, on_status=on_flash_status)

        self._expanded = False
        self._running = False
        self._active_endpoint = ""
        self._active_token = ""

        self.card = self._build_card()
        self._refresh_due_tasks()

    def _flash(self, msg: str, is_error: bool = False) -> None:
        if self._on_flash_status is not None:
            self._on_flash_status(msg, is_error)

    def _handle_overlay_state_change(self, state: dict[str, Any]) -> None:
        self.floating_btn.set_visible_state(
            bool(state.get("visible", False)),
            prompt=str(state.get("prompt", "")),
        )

    def _build_card(self) -> Any:
        Gtk = self._Gtk
        cfg = load_config(self.paths).get("study", {}).get("coaching", {})

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        card.get_style_context().add_class("study-card")

        # Header row
        hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._toggle_btn = Gtk.Button(label="▸ COACHING MODE (MCP)")
        self._toggle_btn.get_style_context().add_class("study-btn")
        self._toggle_btn.connect("clicked", self._on_toggle_expand)

        self._badge = Gtk.Label(label="○ OFF")
        self._badge.get_style_context().add_class("coach-off-badge")

        hdr.pack_start(self._toggle_btn, False, False, 0)
        hdr.pack_end(self._badge, False, False, 2)
        card.pack_start(hdr, False, False, 0)

        # Collapsible panel
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        panel.set_no_show_all(True)
        self._panel = panel
        card.pack_start(panel, False, False, 0)

        # Row 1: Mode + Stage
        r1 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._mode_cb = Gtk.ComboBoxText()
        self._mode_cb.append("pyq", "PYQ Mode (Human Bisect)")
        self._mode_cb.append("concept", "Concept Mode (YouTube)")
        self._mode_cb.set_active_id("pyq")
        self._mode_cb.connect("changed", self._on_mode_changed)

        self._stage_cb = Gtk.ComboBoxText()
        self._stage_cb.append("first_time", "First Time")
        self._stage_cb.append("revision", "Revision")
        self._stage_cb.set_active_id("first_time")

        r1.pack_start(self._mode_cb, True, True, 0)
        r1.pack_start(self._stage_cb, False, False, 0)
        panel.pack_start(r1, False, False, 0)

        # Row 2: Chapter / Topic + Scope
        r2 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._chapter_entry = Gtk.Entry()
        self._chapter_entry.set_placeholder_text("Chapter / Topic (e.g. Rotational Motion)")
        self._scope_cb = Gtk.ComboBoxText()
        self._scope_cb.append("entire_chapter", "Entire Chapter")
        self._scope_cb.append("specific_topics", "Specific Topics")
        self._scope_cb.set_active_id("entire_chapter")
        self._scope_cb.connect("changed", self._on_scope_changed)

        r2.pack_start(self._chapter_entry, True, True, 0)
        r2.pack_start(self._scope_cb, False, False, 0)
        panel.pack_start(r2, False, False, 0)

        # Optional specific topics input
        self._subtopics_entry = Gtk.Entry()
        self._subtopics_entry.set_placeholder_text("Specific subtopics (comma-separated)")
        self._subtopics_entry.set_no_show_all(True)
        panel.pack_start(self._subtopics_entry, False, False, 0)

        # Concept Mode row: YouTube URL + low-RAM mpv IPC + Brave Companion script link
        self._concept_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._concept_row.set_no_show_all(True)
        self._yt_entry = Gtk.Entry()
        self._yt_entry.set_placeholder_text("YouTube Lecture URL (Concept Mode)")
        mpv_btn = Gtk.Button(label="▶ mpv")
        mpv_btn.set_tooltip_text("Launch low-RAM mpv IPC player with Topic Walls (requires yt-dlp)")
        mpv_btn.get_style_context().add_class("study-btn")
        mpv_btn.connect("clicked", self._on_launch_mpv)
        comp_btn = Gtk.Button(label="Brave JS")
        comp_btn.set_tooltip_text("Copy Brave/Violentmonkey companion script URL")
        comp_btn.get_style_context().add_class("study-btn")
        comp_btn.connect("clicked", self._on_copy_companion_url)
        self._concept_row.pack_start(self._yt_entry, True, True, 0)
        self._concept_row.pack_start(mpv_btn, False, False, 0)
        self._concept_row.pack_end(comp_btn, False, False, 0)
        panel.pack_start(self._concept_row, False, False, 0)

        # Row 3: Tunnel provider + PYQ folder permission + persistent Folder indicator
        r3 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._tunnel_cb = Gtk.ComboBoxText()
        self._tunnel_cb.append("ngrok", "Tunnel: ngrok (free)")
        self._tunnel_cb.append("cloudflared", "Tunnel: cloudflared")
        self._tunnel_cb.append("custom", "Tunnel: custom")
        self._tunnel_cb.append("none", "Localhost only")
        self._tunnel_cb.set_active_id(str(cfg.get("tunnel_provider", "ngrok")))
        self._tunnel_cb.connect("changed", self._on_tunnel_changed)

        self._perm_cb = Gtk.ComboBoxText()
        self._perm_cb.append("ask", "PDFs: Ask")
        self._perm_cb.append("allow", "PDFs: Allow")
        self._perm_cb.append("deny", "PDFs: Deny")
        self._perm_cb.set_active_id(str(cfg.get("pyq_folder_permission", "ask")))

        folder_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        folder_btn = Gtk.Button(label="📁 Folder")
        folder_btn.set_tooltip_text("Select local PYQ PDF folder (saved permanently)")
        folder_btn.get_style_context().add_class("study-btn")
        folder_btn.connect("clicked", self._on_pick_folder)

        self._selected_folder_path: str = str(cfg.get("pyq_folder_path") or "").strip()
        self._folder_status_btn = Gtk.Button(label="selected")
        self._folder_status_btn.set_relief(Gtk.ReliefStyle.NONE)
        self._folder_status_btn.set_halign(Gtk.Align.CENTER)
        self._folder_status_btn.set_no_show_all(True)
        self._folder_status_btn.get_style_context().add_class("coach-folder-selected")
        self._folder_status_btn.connect("clicked", self._on_open_selected_folder)

        folder_col.pack_start(folder_btn, False, False, 0)
        folder_col.pack_start(self._folder_status_btn, False, False, 0)

        r3.pack_start(self._tunnel_cb, True, True, 0)
        r3.pack_start(self._perm_cb, False, False, 0)
        r3.pack_end(folder_col, False, False, 0)
        panel.pack_start(r3, False, False, 0)

        # Row 3b: Localhost-only CLI harness / Desktop App launcher
        self._local_agent_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._local_agent_row.set_no_show_all(True)
        self._local_targets: dict[str, dict[str, Any]] = {}
        self._local_agent_cb = Gtk.ComboBoxText()
        self._populate_local_agent_targets()

        self._local_launch_mode_cb = Gtk.ComboBoxText()
        self._local_launch_mode_cb.append("terminal", "Terminal")
        self._local_launch_mode_cb.append("desktop", "Desktop App")
        self._local_launch_mode_cb.set_active_id(str(cfg.get("local_agent_launch_mode", "terminal")))

        local_cfg_btn = Gtk.Button(label="⚙ MCP")
        local_cfg_btn.set_tooltip_text("Auto-configure Velpane Coaching MCP in this agent's config (uses env-var auth)")
        local_cfg_btn.get_style_context().add_class("study-btn")
        local_cfg_btn.connect("clicked", self._on_configure_local_mcp)

        local_launch_btn = Gtk.Button(label="Open")
        local_launch_btn.set_tooltip_text("Launch selected local CLI harness or its desktop app")
        local_launch_btn.get_style_context().add_class("study-btn")
        local_launch_btn.connect("clicked", self._on_launch_local_agent)

        self._local_agent_row.pack_start(self._local_agent_cb, True, True, 0)
        self._local_agent_row.pack_start(self._local_launch_mode_cb, False, False, 0)
        self._local_agent_row.pack_end(local_launch_btn, False, False, 0)
        self._local_agent_row.pack_end(local_cfg_btn, False, False, 0)
        panel.pack_start(self._local_agent_row, False, False, 0)

        # Row 4: Start/Stop + Copy MCP Info + Manual Capture
        r4 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._start_btn = Gtk.Button(label="▶ Start Coaching MCP")
        self._start_btn.get_style_context().add_class("study-btn")
        self._start_btn.connect("clicked", self._on_toggle_start)

        self._copy_btn = Gtk.Button(label="Copy URL + Token")
        self._copy_btn.get_style_context().add_class("study-btn")
        self._copy_btn.set_sensitive(False)
        self._copy_btn.connect("clicked", self._on_copy_mcp)

        self._cap_btn = Gtk.Button(label="✓ Capture")
        self._cap_btn.set_tooltip_text("Toggle top-right PYQ capture button manually")
        self._cap_btn.get_style_context().add_class("study-btn")
        self._cap_btn.connect("clicked", self._on_manual_capture)

        r4.pack_start(self._start_btn, True, True, 0)
        r4.pack_start(self._copy_btn, False, False, 0)
        r4.pack_end(self._cap_btn, False, False, 0)
        panel.pack_start(r4, False, False, 0)

        # Live endpoint & due tasks labels
        self._endpoint_lbl = Gtk.Label(label="MCP stopped · Localhost + optional public tunnel")
        self._endpoint_lbl.set_xalign(0.0)
        self._endpoint_lbl.set_line_wrap(True)
        self._endpoint_lbl.get_style_context().add_class("study-hint")
        panel.pack_start(self._endpoint_lbl, False, False, 0)

        self._due_lbl = Gtk.Label(label="1-3-5-7 Due Today: none")
        self._due_lbl.set_xalign(0.0)
        self._due_lbl.set_line_wrap(True)
        self._due_lbl.get_style_context().add_class("study-hint")
        panel.pack_start(self._due_lbl, False, False, 0)

        return card

    def _on_toggle_expand(self, *_args: Any) -> None:
        self._expanded = not self._expanded
        self._toggle_btn.set_label(
            "▾ COACHING MODE (MCP)" if self._expanded else "▸ COACHING MODE (MCP)"
        )
        if self._expanded:
            self._panel.set_no_show_all(False)
            self._panel.show_all()
            self._on_scope_changed()
            self._on_mode_changed()
            self._on_tunnel_changed()
            self._sync_folder_indicator(self._selected_folder_path)
            self._refresh_due_tasks()
        else:
            self._panel.hide()
            self._panel.set_no_show_all(True)

    def _on_scope_changed(self, *_args: Any) -> None:
        if self._scope_cb.get_active_id() == "specific_topics":
            self._subtopics_entry.set_no_show_all(False)
            self._subtopics_entry.show()
        else:
            self._subtopics_entry.hide()
            self._subtopics_entry.set_no_show_all(True)

    def _on_mode_changed(self, *_args: Any) -> None:
        if self._mode_cb.get_active_id() == "concept":
            self._concept_row.set_no_show_all(False)
            self._concept_row.show_all()
        else:
            self._concept_row.hide()
            self._concept_row.set_no_show_all(True)

    def _populate_local_agent_targets(self) -> None:
        full_cfg = load_config(self.paths)
        targets = list_local_agent_targets(full_cfg)
        self._local_targets = {}
        self._local_agent_cb.remove_all()
        for t in targets:
            tid = str(t["id"])
            self._local_targets[tid] = t
            label = str(t.get("name") or tid.title())
            if t.get("has_desktop_app"):
                label = f"{label} (CLI / App)"
            self._local_agent_cb.append(tid, label)
        saved_id = str(full_cfg.get("study", {}).get("coaching", {}).get("local_agent_id", "")).strip().lower()
        if saved_id and saved_id in self._local_targets:
            self._local_agent_cb.set_active_id(saved_id)
        elif targets:
            self._local_agent_cb.set_active_id(str(targets[0]["id"]))

    def _on_tunnel_changed(self, *_args: Any) -> None:
        if self._tunnel_cb.get_active_id() == "none":
            self._populate_local_agent_targets()
            self._local_agent_row.set_no_show_all(False)
            self._local_agent_row.show_all()
        else:
            self._local_agent_row.hide()
            self._local_agent_row.set_no_show_all(True)

    def _on_launch_local_agent(self, *_args: Any) -> None:
        tid = self._local_agent_cb.get_active_id() or ""
        target = self._local_targets.get(tid)
        if not target:
            self._flash("Select a local agent harness first.", True)
            return
        mode = self._local_launch_mode_cb.get_active_id() or "terminal"
        cfg = load_config(self.paths)
        ccfg = cfg.setdefault("study", {}).setdefault("coaching", {})
        ccfg["local_agent_id"] = tid
        ccfg["local_agent_launch_mode"] = mode
        save_config(self.paths, cfg)

        local_ep = self.mcp.local_endpoint if self.mcp is not None else self._active_endpoint
        res = launch_local_agent_target(
            target,
            launch_mode=mode,
            mcp_endpoint=local_ep,
            auth_token=self._active_token,
        )
        if res.get("ok"):
            kind = "desktop app" if mode == "desktop" else "terminal"
            self._flash(f"Opened {res.get('name', tid)} in {kind}.", False)
        else:
            self._flash(str(res.get("error") or "Failed to launch local agent."), True)

    def _on_configure_local_mcp(self, *_args: Any) -> None:
        tid = self._local_agent_cb.get_active_id() or ""
        if not tid:
            self._flash("Select a local agent harness first.", True)
            return
        cfg = load_config(self.paths)
        port = int(cfg.get("study", {}).get("coaching", {}).get("mcp_port", 17421))
        local_ep = self.mcp.local_endpoint if self.mcp is not None else f"http://127.0.0.1:{port}/mcp"
        res = configure_local_agent_mcp(tid, local_ep)
        if res.get("ok"):
            self._flash(str(res.get("message") or f"Configured MCP for {tid}."), False)
        else:
            self._flash(str(res.get("error") or f"Failed to configure MCP for {tid}."), True)

    def _sync_folder_indicator(self, folder_path: str) -> None:
        cleaned = str(folder_path or "").strip()
        self._selected_folder_path = cleaned
        if cleaned:
            self._folder_status_btn.set_tooltip_text(cleaned)
            self._folder_status_btn.set_no_show_all(False)
            self._folder_status_btn.show()
        else:
            self._folder_status_btn.set_tooltip_text("")
            self._folder_status_btn.hide()
            self._folder_status_btn.set_no_show_all(True)

    def _on_open_selected_folder(self, *_args: Any) -> None:
        if not self._selected_folder_path:
            return
        res = open_folder_in_file_manager(self._selected_folder_path)
        if not res.get("ok"):
            self._flash(str(res.get("error") or "Could not open folder."), True)

    def _on_copy_companion_url(self, *_args: Any) -> None:
        port = self.mcp.bound_port if self.mcp is not None else int(
            load_config(self.paths).get("study", {}).get("coaching", {}).get("mcp_port", 17421)
        )
        url = f"http://127.0.0.1:{port}/coaching/companion.user.js"
        clip = self._Gtk.Clipboard.get(self._Gdk.SELECTION_CLIPBOARD)
        clip.set_text(url, -1)
        clip.store()
        self._flash("Copied Brave companion userscript URL to clipboard.", False)

    def _close_mpv_wall_dialog(self) -> None:
        if self._mpv_wall_dialog is not None:
            try:
                self._mpv_wall_dialog.destroy()
            except Exception:  # noqa: BLE001
                pass
            self._mpv_wall_dialog = None
        self._active_mpv_wall_seg_id = ""

    def _open_mpv_wall_dialog(self, seg: dict[str, Any], rewind_sec: float) -> None:
        Gtk = self._Gtk
        seg_id = str(seg.get("id") or "")
        if self._active_mpv_wall_seg_id == seg_id and self._mpv_wall_dialog is not None:
            return
        self._close_mpv_wall_dialog()
        self._active_mpv_wall_seg_id = seg_id

        dlg = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        dlg.set_title("Velpane Topic Wall")
        dlg.set_keep_above(True)
        dlg.set_resizable(False)
        dlg.set_default_size(420, 170)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.get_style_context().add_class("coach-dialog-box")
        dlg.add(box)

        title_lbl = Gtk.Label(label=f"Topic Wall: {seg.get('title', 'Segment Complete')}")
        title_lbl.set_line_wrap(True)
        title_lbl.set_xalign(0.0)
        box.pack_start(title_lbl, False, False, 0)

        hint_lbl = Gtk.Label(
            label="Complete your in-context PYQ checkpoint with the Coaching agent, or rewind this segment."
        )
        hint_lbl.set_line_wrap(True)
        hint_lbl.set_xalign(0.0)
        box.pack_start(hint_lbl, False, False, 0)

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        rewind_btn = Gtk.Button(label="↺ Rewind Segment")
        continue_btn = Gtk.Button(label="✓ Continue → PYQ")
        snap_btn = Gtk.Button(label="Board Snapshot")

        def _on_rewind(*_a: Any) -> None:
            self.engine.handle_wall_action(action="rewind", segment_id=seg_id)
            self.mpv_player.seek_to(rewind_sec)
            self.mpv_player.set_paused(False)
            self._close_mpv_wall_dialog()
            self._flash("Rewound segment.", False)

        def _on_continue(*_a: Any) -> None:
            self.engine.handle_wall_action(action="clear_wall", segment_id=seg_id)
            self.mpv_player.set_paused(False)
            self._close_mpv_wall_dialog()
            self._flash("Topic Wall cleared — resuming lecture.", False)

        def _on_snap(*_a: Any) -> None:
            png = self.mpv_player.capture_frame_png()
            if png:
                self.engine.update_lecture_playback_state(board_snapshot_b64=encode_png_base64(png))
                self._flash("Board snapshot updated for Coaching agent.", False)
            else:
                self._flash("Could not capture frame from mpv.", True)

        rewind_btn.connect("clicked", _on_rewind)
        continue_btn.connect("clicked", _on_continue)
        snap_btn.connect("clicked", _on_snap)

        row.pack_start(rewind_btn, False, False, 0)
        row.pack_start(continue_btn, True, True, 0)
        row.pack_end(snap_btn, False, False, 0)
        box.pack_start(row, False, False, 0)

        self._mpv_wall_dialog = dlg
        dlg.show_all()
        dlg.present()

    def _on_launch_mpv(self, *_args: Any) -> None:
        url = self._yt_entry.get_text().strip()
        if not url:
            self._flash("Paste a YouTube lecture URL first.", True)
            return
        res = self.mpv_player.start(url)
        if not res.get("ok"):
            self._flash(str(res.get("error") or "Failed to start mpv"), True)
            return
        self._flash("Launched Concept Mode lecture in mpv IPC player.", False)
        if self._mpv_poll_id is None:
            self._mpv_poll_id = self._GLib.timeout_add(900, self._poll_mpv_wall)

    def _poll_mpv_wall(self) -> bool:
        if not self.mpv_player.is_running:
            self._mpv_poll_id = None
            self._close_mpv_wall_dialog()
            return False
        pos = self.mpv_player.get_time_pos()
        if pos is not None:
            decision = self.engine.evaluate_youtube_sync(
                url=self._yt_entry.get_text().strip(),
                current_sec=pos,
                paused=False,
            )
            if decision.get("action") == "skip" and decision.get("target_sec") is not None:
                self.mpv_player.seek_to(float(decision["target_sec"]))
            elif decision.get("action") == "wall":
                self.mpv_player.set_paused(True)
                seg = decision.get("segment") or {}
                self._open_mpv_wall_dialog(seg, float(decision.get("rewind_sec", 0.0)))
            elif decision.get("segment") is None:
                # Broken/missing transcript fallback: capture board keyframes only on slide changes
                png = self.mpv_player.capture_frame_png()
                if png:
                    changed, _score = self._board_detector.should_capture(png)
                    if changed:
                        self.engine.update_lecture_playback_state(
                            board_snapshot_b64=encode_png_base64(png)
                        )
        return True

    def _on_pick_folder(self, *_args: Any) -> None:
        Gtk = self._Gtk
        dlg = Gtk.FileChooserDialog(
            title="Select Local PYQ PDF Folder",
            action=Gtk.FileChooserAction.SELECT_FOLDER,
        )
        dlg.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, Gtk.STOCK_OPEN, Gtk.ResponseType.OK)
        if self._selected_folder_path and Path(self._selected_folder_path).is_dir():
            dlg.set_current_folder(self._selected_folder_path)
        if dlg.run() == Gtk.ResponseType.OK:
            chosen = dlg.get_filename() or ""
            if chosen:
                cfg = load_config(self.paths)
                ccfg = cfg.setdefault("study", {}).setdefault("coaching", {})
                ccfg["pyq_folder_path"] = chosen
                ccfg["pyq_folder_permission"] = "allow"
                save_config(self.paths, cfg)
                self._perm_cb.set_active_id("allow")
                self._sync_folder_indicator(chosen)
                self._flash(f"PYQ folder saved: {Path(chosen).name}", False)
        dlg.destroy()

    def _refresh_due_tasks(self) -> None:
        try:
            due = self.engine.get_due_coaching_tasks()
            tasks = due.get("due_tasks") or []
            weekly = due.get("due_weekly_tests") or []
            if not tasks and not weekly:
                self._due_lbl.set_text("1-3-5-7 Due Today: All caught up")
                return
            parts = [f"{t['chapter']} ({t['checkpoint']})" for t in tasks[:3]]
            if weekly:
                parts.append("Weekly Test due")
            extra = int(due.get("deferred_count", 0))
            suffix = f" (+{extra} deferred)" if extra else ""
            self._due_lbl.set_text("Due Today: " + " · ".join(parts) + suffix)
        except Exception:  # noqa: BLE001
            pass

    def _on_toggle_start(self, *_args: Any) -> None:
        if self._running:
            self.stop_coaching()
            return

        chapter = self._chapter_entry.get_text().strip() or "General Study"
        mode = self._mode_cb.get_active_id() or "pyq"
        stage = self._stage_cb.get_active_id() or "first_time"
        scope = self._scope_cb.get_active_id() or "entire_chapter"
        subtopics = [s.strip() for s in self._subtopics_entry.get_text().split(",") if s.strip()]
        perm = self._perm_cb.get_active_id() or "ask"
        provider = self._tunnel_cb.get_active_id() or "ngrok"

        cfg = load_config(self.paths)
        ccfg = cfg.setdefault("study", {}).setdefault("coaching", {})
        ccfg["tunnel_provider"] = provider
        ccfg["pyq_folder_permission"] = perm
        save_config(self.paths, cfg)

        self.engine.start_coaching_session(
            mode=mode,
            chapter=chapter,
            stage=stage,
            scope=scope,
            specific_topics=subtopics,
            pyq_folder_permission=perm,
        )

        port = int(ccfg.get("mcp_port", 17421))
        token = ensure_mcp_auth_token(self.paths)
        self.mcp = CoachingMcpServer(
            self.engine,
            port=port,
            auth_token=token,
            on_pairing_code=self._on_oauth_pairing_code,
        )
        mcp_info = self.mcp.start()
        self._active_token = token
        self._active_endpoint = str(mcp_info["local_endpoint"])
        self._running = True

        self._start_btn.set_label("■ Stop Coaching MCP")
        self._copy_btn.set_sensitive(True)
        self._badge.set_text("● MCP LIVE")
        self._badge.get_style_context().remove_class("coach-off-badge")
        self._badge.get_style_context().add_class("coach-live-badge")
        self._endpoint_lbl.set_text(f"Local MCP: {self._active_endpoint}")

        if provider != "none":
            self._endpoint_lbl.set_text(f"Starting {provider} tunnel...")
            custom_cmd = str(ccfg.get("tunnel_custom_cmd", ""))
            static_url = str(ccfg.get("tunnel_public_url", ""))
            bound_port = self.mcp.bound_port

            def _tunnel_worker() -> None:
                res = self.tunnel.start(
                    port=bound_port,
                    provider=provider,
                    custom_cmd=custom_cmd,
                    static_public_url=static_url,
                )
                self._GLib.idle_add(self._on_tunnel_ready, res)

            threading.Thread(target=_tunnel_worker, daemon=True).start()
        else:
            self._flash("Coaching MCP active on localhost.", False)

    def _on_oauth_pairing_code(self, client_name: str, code: str, ttl_sec: int) -> None:
        def _show() -> bool:
            if not self._running:
                return False
            self._endpoint_lbl.set_text(
                f"OAuth Pairing Code ({client_name}): {code}  •  valid {max(1, ttl_sec // 60)}m"
            )
            self._flash(f"One-time OAuth pairing code for {client_name}: {code}", False)
            return False

        self._GLib.idle_add(_show)

    def _on_tunnel_ready(self, res: dict[str, Any]) -> bool:
        if not self._running:
            return False
        if res.get("ok") and res.get("mcp_endpoint"):
            if self.mcp is not None and res.get("public_url"):
                self.mcp.set_public_base_url(str(res["public_url"]))
            self._active_endpoint = str(res["mcp_endpoint"])
            self._endpoint_lbl.set_text(f"Public MCP: {self._active_endpoint}")
            self._flash("Coaching MCP + public tunnel live!", False)
        else:
            err = str(res.get("error") or "Tunnel unavailable")
            self._endpoint_lbl.set_text(f"Local MCP: {self._active_endpoint} ({err})")
            self._flash(err, True)
        return False

    def _on_copy_mcp(self, *_args: Any) -> None:
        if not self._active_endpoint:
            return
        clip = self._Gtk.Clipboard.get(self._Gdk.SELECTION_CLIPBOARD)
        payload = f"MCP URL: {self._active_endpoint}\nAuthorization: Bearer {self._active_token}"
        clip.set_text(payload, -1)
        clip.store()
        self._flash("Copied MCP URL + Bearer token to clipboard.", False)

    def _on_manual_capture(self, *_args: Any) -> None:
        if self.floating_btn.window.get_visible():
            self.engine.hide_pyq_capture_button()
        else:
            self.engine.show_pyq_capture_button("Manual PYQ capture ready")

    def stop_coaching(self) -> None:
        self._running = False
        self.tunnel.stop()
        self.mpv_player.stop()
        self._close_mpv_wall_dialog()
        if self._mpv_poll_id is not None:
            self._GLib.source_remove(self._mpv_poll_id)
            self._mpv_poll_id = None
        if self.mcp is not None:
            self.mcp.stop()
            self.mcp = None
        self.engine.end_coaching_session()
        self._start_btn.set_label("▶ Start Coaching MCP")
        self._copy_btn.set_sensitive(False)
        self._badge.set_text("○ OFF")
        self._badge.get_style_context().remove_class("coach-live-badge")
        self._badge.get_style_context().add_class("coach-off-badge")
        self._endpoint_lbl.set_text("MCP stopped · Localhost + optional public tunnel")
        self._refresh_due_tasks()

    def shutdown(self) -> None:
        self.stop_coaching()
        self.floating_btn.destroy()
