"""On-demand dedicated AI Roast & 1-Day Challenge Accountability Window for Velpane.

Launched on demand via `~/.local/bin/dashboard-roast` (or the widget's Tasks bar
when `roast_agent.enabled` is True). Zero background RAM when closed.
"""

from __future__ import annotations

import subprocess
import threading
from pathlib import Path
from typing import Any

from .config import AppPaths, load_config
from .modules.agenda import toggle_task
from .modules.roast_agent import (
    evaluate_active_challenge,
    format_time_remaining,
    generate_roast_and_challenge,
    load_roast_state,
)
from .modules.task_rank import build_rank_snapshot, record_task_completion
from .themes import derive_surface_colors


def _build_roast_css(theme: dict[str, Any]) -> str:
    s = derive_surface_colors(theme)
    return f"""
    window {{
        background-color: {s['panel_bg']};
        color: {s['text']};
    }}
    .roast-card {{
        background-color: {s['card_bg']};
        border: 1px solid {s['card_border']};
        border-radius: 12px;
        padding: 12px 14px;
    }}
    .roast-card-fail {{
        background-color: rgba(244, 63, 94, 0.14);
        border: 1px solid rgba(244, 63, 94, 0.55);
        border-radius: 12px;
        padding: 12px 14px;
    }}
    .roast-card-win {{
        background-color: rgba(16, 185, 129, 0.14);
        border: 1px solid rgba(16, 185, 129, 0.55);
        border-radius: 12px;
        padding: 12px 14px;
    }}
    .roast-title {{
        font-size: 16px;
        font-weight: 800;
        color: {s['accent1']};
    }}
    .roast-sub {{
        font-size: 11px;
        color: {s['muted']};
    }}
    .roast-body {{
        font-size: 13px;
        color: {s['text']};
    }}
    .roast-taunt {{
        font-size: 12px;
        font-weight: 700;
        color: {s['accent2']};
    }}
    .roast-pill {{
        background-color: {s['chip_bg']};
        border: 1px solid {s['card_border']};
        border-radius: 8px;
        padding: 3px 8px;
        font-size: 11px;
        font-weight: 700;
        color: {s['accent1']};
    }}
    button.roast-primary {{
        background-image: none;
        background-color: {s['accent1']};
        color: #0b101b;
        border: none;
        border-radius: 8px;
        font-weight: 700;
        padding: 6px 12px;
    }}
    """


def main() -> int:
    paths = AppPaths.detect()
    paths.ensure_dirs()
    config = load_config(paths)

    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, GLib, Gtk

    css = Gtk.CssProvider()
    css.load_from_data(_build_roast_css(config.get("theme", {})).encode("utf-8"))
    Gtk.StyleContext.add_provider_for_screen(
        Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )

    class RoastWindow(Gtk.Window):
        def __init__(self) -> None:
            super().__init__(title="Velpane — AI Roast & Challenge Agent")
            self.set_default_size(460, 480)
            self.set_position(Gtk.WindowPosition.CENTER)
            self.set_border_width(14)

            self._busy = False
            self._state = evaluate_active_challenge(paths, config, use_ai_on_fail=False)

            root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            self.add(root)

            # Header
            hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            t_lbl = Gtk.Label(label="AI Roast & 1-Day Challenge")
            t_lbl.set_xalign(0.0)
            t_lbl.get_style_context().add_class("roast-title")
            self.sub_lbl = Gtk.Label(label="Inspects Backlog, Today & Tomorrow (excludes Long-Term Projects)")
            self.sub_lbl.set_xalign(0.0)
            self.sub_lbl.get_style_context().add_class("roast-sub")
            title_box.pack_start(t_lbl, False, False, 0)
            title_box.pack_start(self.sub_lbl, False, False, 0)

            self.rank_pill = Gtk.Label(label="")
            self.rank_pill.set_valign(Gtk.Align.START)
            self.rank_pill.get_style_context().add_class("roast-pill")

            hdr.pack_start(title_box, True, True, 0)
            hdr.pack_end(self.rank_pill, False, False, 0)
            root.pack_start(hdr, False, False, 0)

            # Roast Message Card
            self.roast_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            self.roast_card.get_style_context().add_class("roast-card")
            self.roast_hdr_lbl = Gtk.Label(label="")
            self.roast_hdr_lbl.set_xalign(0.0)
            self.roast_hdr_lbl.get_style_context().add_class("roast-sub")
            self.roast_body_lbl = Gtk.Label(label="")
            self.roast_body_lbl.set_line_wrap(True)
            self.roast_body_lbl.set_xalign(0.0)
            self.roast_body_lbl.get_style_context().add_class("roast-body")
            self.roast_taunt_lbl = Gtk.Label(label="")
            self.roast_taunt_lbl.set_line_wrap(True)
            self.roast_taunt_lbl.set_xalign(0.0)
            self.roast_taunt_lbl.get_style_context().add_class("roast-taunt")
            self.roast_card.pack_start(self.roast_hdr_lbl, False, False, 0)
            self.roast_card.pack_start(self.roast_body_lbl, False, False, 0)
            self.roast_card.pack_start(self.roast_taunt_lbl, False, False, 0)
            root.pack_start(self.roast_card, False, False, 0)

            # Active Challenge Tasks Card
            chal_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            chal_card.get_style_context().add_class("roast-card")
            chal_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            self.chal_title_lbl = Gtk.Label(label="ACTIVE CHALLENGE")
            self.chal_title_lbl.set_xalign(0.0)
            self.chal_title_lbl.get_style_context().add_class("roast-sub")
            self.timer_lbl = Gtk.Label(label="")
            self.timer_lbl.get_style_context().add_class("roast-pill")
            chal_hdr.pack_start(self.chal_title_lbl, True, True, 0)
            chal_hdr.pack_end(self.timer_lbl, False, False, 0)
            chal_card.pack_start(chal_hdr, False, False, 0)

            self.tasks_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            chal_card.pack_start(self.tasks_box, False, False, 0)
            root.pack_start(chal_card, True, True, 0)

            # Action Row
            act = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            self.roast_btn = Gtk.Button(label="Roast Me & Start 1-Day Challenge")
            self.roast_btn.get_style_context().add_class("roast-primary")
            self.roast_btn.connect("clicked", self._on_generate_roast)

            self.check_btn = Gtk.Button(label="Verify Progress")
            self.check_btn.connect("clicked", self._on_check_progress)

            act.pack_start(self.roast_btn, True, True, 0)
            act.pack_end(self.check_btn, False, False, 0)
            root.pack_start(act, False, False, 0)

            self._render_state()
            # If the active challenge just expired, fetch a brutal AI failure roast in background
            if self._state.get("status") == "failed" and not self._state.get("model_label"):
                self._run_async(lambda: evaluate_active_challenge(paths, config, use_ai_on_fail=True))
            elif self._state.get("status") == "idle":
                self._on_generate_roast()

            GLib.timeout_add_seconds(30, self._on_timer_tick)
            self.connect("destroy", Gtk.main_quit)

        def _on_timer_tick(self) -> bool:
            if not self._busy and self._state.get("status") == "active":
                self._state = evaluate_active_challenge(paths, config, use_ai_on_fail=False)
                self._render_state()
            return True

        def _run_async(self, fn: Any) -> None:
            if self._busy:
                return
            self._busy = True
            self.roast_btn.set_sensitive(False)
            self.roast_btn.set_label("Cooking roast…")

            def _worker() -> None:
                try:
                    new_state = fn()
                except Exception as exc:
                    new_state = load_roast_state(paths)
                    new_state["roast"] = f"Roast engine error: {exc}"
                GLib.idle_add(self._on_async_done, new_state)

            threading.Thread(target=_worker, daemon=True).start()

        def _on_async_done(self, new_state: dict[str, Any]) -> bool:
            self._busy = False
            self._state = new_state
            self.roast_btn.set_sensitive(True)
            self._render_state()
            self._trigger_widget_refresh()
            return False

        def _trigger_widget_refresh(self) -> None:
            bin_p = Path.home() / ".local" / "bin" / "dashboard-update"
            if bin_p.exists():
                try:
                    subprocess.Popen(
                        [str(bin_p), "--render-only"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        start_new_session=True,
                    )
                except OSError:
                    pass

        def _on_generate_roast(self, *_args: Any) -> None:
            cfg = load_config(paths)
            self._run_async(lambda: generate_roast_and_challenge(paths, cfg, use_ai=True))

        def _on_check_progress(self, *_args: Any) -> None:
            # evaluate with use_ai_on_fail=True can make a slow AI call; keep it
            # off the UI thread like every other roast action.
            cfg = load_config(paths)
            self._run_async(lambda: evaluate_active_challenge(paths, cfg, use_ai_on_fail=True))

        def _on_toggle_challenged_task(self, chk: Gtk.CheckButton, task_id: int, bucket: str) -> None:
            cfg = load_config(paths)
            carry = bool(cfg.get("agenda", {}).get("carry_over_unfinished", True))
            task_rp = None
            try:
                from .modules.agenda import load_agenda

                _day, tasks = load_agenda(paths, carry_over_unfinished=carry)
                for t in tasks:
                    if t.task_id == task_id:
                        task_rp = t.rp
                        break
            except Exception:
                pass
            toggle_task(paths, task_id, carry_over_unfinished=carry)
            if cfg.get("rank", {}).get("enabled", False):
                record_task_completion(
                    paths,
                    task_id,
                    bucket=bucket,
                    completed=chk.get_active(),
                    base_rp=task_rp,
                )
            self._state = evaluate_active_challenge(paths, cfg, use_ai_on_fail=False)
            self._render_state()
            self._trigger_widget_refresh()

        def _render_state(self) -> None:
            st = self._state
            status = st.get("status", "idle")
            rank = build_rank_snapshot(paths)
            self.rank_pill.set_text(f"{rank['label']} · {rank['rp']} RP · 🔥 {rank['current_streak']}d")

            ctx = self.roast_card.get_style_context()
            ctx.remove_class("roast-card")
            ctx.remove_class("roast-card-fail")
            ctx.remove_class("roast-card-win")
            if status == "failed":
                ctx.add_class("roast-card-fail")
            elif status == "won":
                ctx.add_class("roast-card-win")
            else:
                ctx.add_class("roast-card")

            model_lbl = st.get("model_label", "")
            meta = f"Intensity: {str(st.get('intensity', 'savage')).title()}"
            if model_lbl:
                meta += f" · {model_lbl}"
            meta += f" · W:{st.get('wins', 0)} / L:{st.get('losses', 0)}"
            self.roast_hdr_lbl.set_text(meta)

            if status == "failed":
                self.roast_body_lbl.set_text(st.get("failure_roast") or st.get("roast") or "Challenge failed.")
                self.roast_taunt_lbl.set_text("FAILED (-40 RP) — Hit Redemption below and don't duck it this time.")
                self.roast_btn.set_label("Start Redemption Challenge")
                self.timer_lbl.set_text("FAILED")
            elif status == "won":
                self.roast_body_lbl.set_text(
                    "Respect. You actually cleared every challenged task before the 24h buzzer."
                )
                self.roast_taunt_lbl.set_text(
                    f"CHALLENGE WON (+50 RP) · Streak: {st.get('challenge_streak', 1)}"
                )
                self.roast_btn.set_label("Roll Next 1-Day Challenge")
                self.timer_lbl.set_text("CLEARED ✓")
            elif status == "active":
                self.roast_body_lbl.set_text(st.get("roast", ""))
                self.roast_taunt_lbl.set_text(st.get("taunt", ""))
                self.roast_btn.set_label("Reroll Roast & Challenge")
                self.timer_lbl.set_text(format_time_remaining(float(st.get("deadline_epoch", 0.0))))
            else:
                self.roast_body_lbl.set_text(st.get("roast") or "Click below to get roasted on your tasks.")
                self.roast_taunt_lbl.set_text(st.get("taunt", ""))
                self.roast_btn.set_label("Roast Me & Start 1-Day Challenge")
                self.timer_lbl.set_text("IDLE")

            self.chal_title_lbl.set_text(st.get("challenge_headline") or "1-DAY CHALLENGE TARGETS")

            for child in self.tasks_box.get_children():
                self.tasks_box.remove(child)

            targets = st.get("target_tasks", [])
            if not targets:
                em = Gtk.Label(label="No active challenge tasks. Add items to Today or Backlog.")
                em.set_line_wrap(True)
                em.set_xalign(0.0)
                em.get_style_context().add_class("roast-sub")
                self.tasks_box.pack_start(em, False, False, 2)
            else:
                done_n = sum(1 for item in targets if bool(item.get("completed", False)))
                lines = [
                    f"{'✓' if item.get('completed') else '•'} {item.get('title', '')}"
                    for item in targets
                ]
                summary = Gtk.Label(
                    label=f"Progress: {done_n}/{len(targets)} cleared (check off in Tasks)\n" + "\n".join(lines)
                )
                summary.set_line_wrap(True)
                summary.set_xalign(0.0)
                summary.get_style_context().add_class("roast-body")
                self.tasks_box.pack_start(summary, False, False, 2)
            self.tasks_box.show_all()

    win = RoastWindow()
    win.show_all()
    Gtk.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
