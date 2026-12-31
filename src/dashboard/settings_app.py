"""Desktop Dashboard Settings — Native Linux Mint Settings Application (GTK3).

Appears in the Linux Mint Menu under Settings -> Desktop Dashboard Settings.
All changes apply live to the desktop widget via atomic config.json updates.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .agent_backend import (
    PRESET_AGENT_CLIS,
    format_env_lines,
    get_configured_clis,
    parse_env_lines,
    slugify_cli_id,
)
from .config import AppPaths, DEFAULT_CONFIG, THEME_PRESETS, load_config, save_config, write_if_changed_atomic
from .fx_engine import (
    BUILTIN_CURVES,
    ELEMENT_ANIMATION_TARGETS,
    ENTRY_ANIMATION_STYLES,
    IDLE_ANIMATION_STYLES,
    PROCEDURAL_BACKDROPS,
    SECTION_STYLE_KEYS,
    evaluate_custom_curve,
    resolve_curve_spec,
)
from .themes import (
    delete_user_preset,
    derive_surface_colors,
    download_theme_preset,
    export_theme_preset,
    import_theme_preset,
    list_all_presets,
    rgba_css,
    save_user_preset,
)
from .modules.desktop_shortcuts import (
    RECOMMENDED_XFCE_SHORTCUTS,
    apply_xfce_shortcuts,
    is_xfconf_available,
    read_xfce_shortcuts,
    xfconf_property_path,
)
from .modules.news import DEFAULT_FEEDS
from .modules.profile_io import export_profile_file, import_profile_file
from .plugins import discover_plugins
from .power import is_widget_running, set_widget_enabled
from .runner import run_update
from .llm import PROVIDER_PRESETS, default_providers_list, normalize_completions_url
from .secrets import load_secrets, save_secrets
from .sound import play_event_sound

BUILTIN_SERVICES: list[tuple[str, str]] = [
    ("weather", "Weather"),
    ("news", "News"),
    ("aa_index", "AI Index"),
    ("hardware", "Hardware"),
    ("agenda", "Tasks"),
    ("sysmon", "System"),
]


def _build_settings_css(theme: dict[str, Any]) -> bytes:
    s = derive_surface_colors(theme)
    css = f"""
window, .settings-root {{
    background-color: {s['window_bg']};
    color: {s['text']};
    font-family: "Inter", "Ubuntu", "Cantarell", sans-serif;
}}
.settings-sidebar {{
    background-color: {s['sidebar_bg']};
    border-right: 1px solid {rgba_css(s['border'], 0.22)};
}}
.settings-brand {{
    color: {s['accent1']};
    font-size: 12px;
    font-weight: 800;
}}
.settings-brand-sub {{
    color: {s['muted']};
    font-size: 10px;
    font-weight: 600;
}}
.sidebar-cat {{
    color: {s['muted']};
    font-size: 10px;
    font-weight: 700;
    padding: 8px 14px 3px 14px;
}}
.sidebar-list {{
    background-color: transparent;
}}
.sidebar-row {{
    padding: 7px 12px 7px 14px;
    margin: 1px 8px;
    border-radius: 8px;
    border-left: 3px solid transparent;
    color: {s['muted']};
    font-size: 12px;
    font-weight: 500;
}}
.sidebar-row:hover {{
    background-color: {rgba_css(s['text'], 0.05)};
    color: {s['text']};
}}
.sidebar-row:selected {{
    background-color: {rgba_css(s['accent1'], 0.16)};
    border-left: 3px solid {s['accent1']};
    color: #FFFFFF;
    font-weight: 700;
}}
.sidebar-power-box {{
    background-color: {s['card_bg']};
    border: 1px solid {rgba_css(s['border'], 0.24)};
    border-radius: 10px;
    padding: 8px 10px;
    margin: 8px 10px 10px 10px;
}}
.page-header-title {{
    color: {s['text']};
    font-size: 16px;
    font-weight: 800;
}}
.page-header-sub {{
    color: {s['muted']};
    font-size: 11px;
}}
.settings-card {{
    background-color: {s['card_bg']};
    border: 1px solid {rgba_css(s['border'], 0.25)};
    border-radius: 11px;
    padding: 14px 16px;
}}
.card-section-title {{
    color: {s['muted']};
    font-size: 11px;
    font-weight: 700;
}}
.row-label {{
    color: {s['text']};
    font-size: 12px;
    font-weight: 500;
}}
.hex-badge, .val-badge {{
    background-color: {rgba_css(s['text'], 0.06)};
    border: 1px solid {rgba_css(s['border'], 0.28)};
    border-radius: 6px;
    color: {s['muted']};
    font-family: "JetBrains Mono", "DejaVu Sans Mono", monospace;
    font-size: 11px;
    padding: 2px 7px;
}}
.swatch-btn {{
    min-width: 44px;
    min-height: 24px;
    padding: 2px;
    border-radius: 7px;
    border: 1px solid {rgba_css(s['border'], 0.42)};
    background-color: {s['btn_bg']};
}}
.settings-footer {{
    background-color: {s['sidebar_bg']};
    border-top: 1px solid {rgba_css(s['border'], 0.22)};
    padding: 10px 16px;
}}
button {{
    background-image: none;
    background-color: {s['btn_bg']};
    border: 1px solid {rgba_css(s['border'], 0.30)};
    border-radius: 7px;
    color: {s['text']};
    padding: 4px 12px;
    font-size: 12px;
    font-weight: 600;
}}
button:hover {{
    background-color: {s['btn_hover']};
    border-color: {rgba_css(s['accent2'], 0.55)};
    color: #FFFFFF;
}}
.btn-primary {{
    background-color: {rgba_css(s['accent2'], 0.20)};
    border-color: {rgba_css(s['accent2'], 0.58)};
    color: {s['text']};
}}
.btn-primary:hover {{
    background-color: {rgba_css(s['accent2'], 0.34)};
    color: #FFFFFF;
}}
entry, combobox button {{
    background-image: none;
    background-color: {s['input_bg']};
    border: 1px solid {rgba_css(s['border'], 0.30)};
    border-radius: 7px;
    color: {s['text']};
    padding: 4px 9px;
}}
entry:focus {{
    border-color: {s['accent2']};
}}
switch {{
    background-color: {s['btn_hover']};
    border: 1px solid {rgba_css(s['border'], 0.30)};
    border-radius: 12px;
}}
switch:checked {{
    background-color: {s['accent1']};
    border-color: {s['accent1']};
}}
switch slider {{
    background-color: #F8FAFC;
    border-radius: 10px;
}}
scale trough {{
    background-color: {s['trough_bg']};
    border-radius: 4px;
    min-height: 5px;
}}
scale highlight {{
    background-image: linear-gradient(90deg, {s['accent1']}, {s['accent2']});
    border-radius: 4px;
}}
scale slider {{
    background-color: #F8FAFC;
    border: 2px solid {s['accent2']};
    border-radius: 99px;
    min-width: 14px;
    min-height: 14px;
}}
"""
    return css.encode("utf-8")

def main() -> int:
    try:
        import gi  # type: ignore[import-not-found]

        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk, Gio, GLib, Gtk, Pango  # type: ignore[import-not-found]
    except (ImportError, ValueError) as exc:
        print(f"GTK3 unavailable: {exc}", file=sys.stderr)
        return 1

    paths = AppPaths.detect()
    paths.ensure_dirs()

    def rgba_from_hex(hex_str: str) -> Gdk.RGBA:
        rgba = Gdk.RGBA()
        if not rgba.parse(hex_str):
            rgba.parse("#38BDF8")
        return rgba

    def hex_from_rgba(rgba: Gdk.RGBA) -> str:
        return f"#{int(rgba.red * 255):02X}{int(rgba.green * 255):02X}{int(rgba.blue * 255):02X}"

    css_provider = Gtk.CssProvider()

    def _apply_settings_theme_css(theme_dict: dict[str, Any]) -> None:
        try:
            css_provider.load_from_data(_build_settings_css(theme_dict))
        except Exception as exc:
            print(f"Settings CSS warning: {exc}", file=sys.stderr)

    try:
        _apply_settings_theme_css(load_config(paths).get("theme", {}))
        screen = Gdk.Screen.get_default()
        if screen is not None:
            Gtk.StyleContext.add_provider_for_screen(
                screen, css_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )
    except Exception as exc:
        print(f"Settings CSS warning: {exc}", file=sys.stderr)

    class SettingsWindow(Gtk.Window):
        def __init__(self) -> None:
            super().__init__(title="Velpane Settings")
            self.set_default_size(840, 580)
            self.set_border_width(0)
            self.set_position(Gtk.WindowPosition.CENTER)
            self.set_icon_name("preferences-desktop-theme")
            self.connect("destroy", Gtk.main_quit)

            self.config: dict[str, Any] = load_config(paths)
            self._loading = True
            self._commit_timer_id: int | None = None
            self._pending_rerun: bool = False

            shell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            shell.get_style_context().add_class("settings-root")
            self.add(shell)

            body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
            shell.pack_start(body, True, True, 0)

            # Left Navigation Sidebar (GNOME HIG / modern desktop pattern)
            sidebar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            sidebar.set_size_request(200, -1)
            sidebar.get_style_context().add_class("settings-sidebar")

            brand_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            brand_box.set_margin_start(14)
            brand_box.set_margin_end(12)
            brand_box.set_margin_top(14)
            brand_box.set_margin_bottom(8)
            b_title = Gtk.Label(label="◆ VELPANE")
            b_title.set_xalign(0.0)
            b_title.get_style_context().add_class("settings-brand")
            b_sub = Gtk.Label(label="Settings")
            b_sub.set_xalign(0.0)
            b_sub.get_style_context().add_class("settings-brand-sub")
            brand_box.pack_start(b_title, False, False, 0)
            brand_box.pack_start(b_sub, False, False, 0)
            sidebar.pack_start(brand_box, False, False, 0)

            nav_scroll = Gtk.ScrolledWindow()
            nav_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            self.nav_list = Gtk.ListBox()
            self.nav_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
            self.nav_list.get_style_context().add_class("sidebar-list")
            nav_scroll.add(self.nav_list)
            sidebar.pack_start(nav_scroll, True, True, 0)

            # Master Widget Power Switch pinned cleanly at sidebar bottom
            pwr_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            pwr_box.get_style_context().add_class("sidebar-power-box")
            p_lbl = Gtk.Label(label="Widget Active")
            p_lbl.set_xalign(0.0)
            p_lbl.get_style_context().add_class("row-label")
            self.master_widget_sw = Gtk.Switch()
            self.master_widget_sw.set_active(bool(self.config.get("widget_enabled", True)) or is_widget_running())
            self.master_widget_sw.connect("notify::active", self._on_master_widget_toggle)
            pwr_box.pack_start(p_lbl, True, True, 0)
            pwr_box.pack_end(self.master_widget_sw, False, False, 0)
            sidebar.pack_end(pwr_box, False, False, 0)

            body.pack_start(sidebar, False, False, 0)

            # Right Content Area: Page Header + Crossfade Stack inside ScrolledWindow
            right_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            body.pack_start(right_col, True, True, 0)

            self._page_hdr_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            self._page_hdr_box.set_margin_start(20)
            self._page_hdr_box.set_margin_end(20)
            self._page_hdr_box.set_margin_top(16)
            self._page_hdr_box.set_margin_bottom(8)
            self._page_title_lbl = Gtk.Label(label="Appearance")
            self._page_title_lbl.set_xalign(0.0)
            self._page_title_lbl.get_style_context().add_class("page-header-title")
            self._page_sub_lbl = Gtk.Label(label="Theme presets, accent colors, card transparency, and typography")
            self._page_sub_lbl.set_xalign(0.0)
            self._page_sub_lbl.get_style_context().add_class("page-header-sub")
            self._page_hdr_box.pack_start(self._page_title_lbl, False, False, 0)
            self._page_hdr_box.pack_start(self._page_sub_lbl, False, False, 0)
            right_col.pack_start(self._page_hdr_box, False, False, 0)

            self.stack = Gtk.Stack()
            self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
            self.stack.set_transition_duration(140)
            content_scroll = Gtk.ScrolledWindow()
            content_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            content_scroll.add(self.stack)
            right_col.pack_start(content_scroll, True, True, 0)

            self._row_to_page: dict[Gtk.ListBoxRow, tuple[str, str, str]] = {}
            pages_spec = [
                ("APPEARANCE", [
                    ("appearance", "◐", "Theme", "Presets, accent colors, opacity, and typography", self._build_appearance_tab),
                    ("layout", "⊞", "Layout", "Dimensions, anchor corner, and edge snapping", self._build_layout_tab),
                    ("effects", "✦", "Effects", "Glass sheen, cursor spotlight, edge glow, and transitions", self._build_effects_tab),
                    ("sounds", "♪", "Sounds", "Audio feedback for refreshes and task actions", self._build_sounds_tab),
                ]),
                ("MOTION & FX", [
                    ("fx_physics", "❖", "Physics", "Perspective tilt, click jelly, water ripples, and frame cap", self._build_fx_physics_tab),
                    ("fx_media", "▣", "Backdrop", "Procedural shaders, images, GIFs, videos, and stickers", self._build_fx_media_tab),
                    ("fx_curves", "∿", "Curves", "Bezier and spring curve editor with per-element bindings", self._build_fx_curves_tab),
                    ("fx_sections", "◈", "Sections", "Per-section colors, borders, spacing, and transitions", self._build_fx_sections_tab),
                ]),
                ("MODULES", [
                    ("services", "▤", "Modules", "Enable, disable, and configure built-in modules and plugins", self._build_services_tab),
                    ("ai_providers", "◈", "AI", "API keys, fallback order, and model routing", self._build_news_ai_tab),
                    ("rss", "◉", "News", "Topics, story count, and RSS feed sources", self._build_rss_tab),
                    ("agent", "▸", "Agent", "Embedded CLI terminal and routing configuration", self._build_agent_tab),
                    ("diary", "✎", "Diary", "Obsidian vault, agenda sync, magnetic snap, and shortcut", self._build_diary_tab),
                    ("study", "⏱", "Study", "Timer, weekly schedule, allowed apps, and browser lock", self._build_study_tab),
                ]),
                ("SYSTEM", [
                    ("updates", "↻", "Updates", "Check for updates, install releases, or roll back", self._build_updates_tab),
                ]),
            ]

            first_row: Gtk.ListBoxRow | None = None
            for cat_name, items in pages_spec:
                cat_row = Gtk.ListBoxRow()
                cat_row.set_selectable(False)
                cat_row.set_activatable(False)
                c_lbl = Gtk.Label(label=cat_name)
                c_lbl.set_xalign(0.0)
                c_lbl.get_style_context().add_class("sidebar-cat")
                cat_row.add(c_lbl)
                self.nav_list.add(cat_row)

                for page_id, icon, title, subtitle, builder in items:
                    page_widget = builder()
                    page_widget.set_margin_start(10)
                    page_widget.set_margin_end(14)
                    page_widget.set_margin_bottom(14)
                    self.stack.add_named(page_widget, page_id)

                    row = Gtk.ListBoxRow()
                    row.get_style_context().add_class("sidebar-row")
                    r_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                    i_lbl = Gtk.Label(label=icon)
                    t_lbl = Gtk.Label(label=title)
                    t_lbl.set_xalign(0.0)
                    r_box.pack_start(i_lbl, False, False, 0)
                    r_box.pack_start(t_lbl, True, True, 0)
                    row.add(r_box)
                    self.nav_list.add(row)
                    self._row_to_page[row] = (page_id, title, subtitle)
                    if first_row is None:
                        first_row = row

            self.nav_list.connect("row-selected", self._on_nav_row_selected)
            if first_row is not None:
                self.nav_list.select_row(first_row)

            # Bottom action bar
            bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            preview_btn = Gtk.Button(label="Preview Animation")
            preview_btn.connect("clicked", self._on_preview_anim)
            refresh_btn = Gtk.Button(label="Refresh Data Now")
            refresh_btn.connect("clicked", self._on_refresh_now)
            close_btn = Gtk.Button(label="Close")
            close_btn.connect("clicked", lambda *_: self.close())

            bar.pack_start(preview_btn, False, False, 0)
            bar.pack_start(refresh_btn, False, False, 0)
            bar.pack_end(close_btn, False, False, 0)
            shell.pack_end(bar, False, False, 0)

            self._loading = False

        def _on_nav_row_selected(self, _lb: Gtk.ListBox, row: Gtk.ListBoxRow | None) -> None:
            if row is None or row not in self._row_to_page:
                return
            page_id, title, subtitle = self._row_to_page[row]
            self.stack.set_visible_child_name(page_id)
            self._page_title_lbl.set_text(title)
            self._page_sub_lbl.set_text(subtitle)

        def _flush_commit(self) -> bool:
            self._commit_timer_id = None
            rerun = self._pending_rerun
            self._pending_rerun = False
            save_config(paths, self.config, fsync=False)
            if rerun:
                run_update(paths, render_only=True)
            return False

        def _commit(self, *, rerun_snapshot: bool = False, debounce_ms: int = 0) -> None:
            if self._loading:
                return
            if rerun_snapshot:
                self._pending_rerun = True
            if debounce_ms > 0:
                if self._commit_timer_id is not None:
                    GLib.source_remove(self._commit_timer_id)
                self._commit_timer_id = GLib.timeout_add(debounce_ms, self._flush_commit)
            else:
                if self._commit_timer_id is not None:
                    GLib.source_remove(self._commit_timer_id)
                    self._commit_timer_id = None
                self._flush_commit()

        def _row(self, grid: Gtk.Grid, row_idx: int, label_text: str, widget: Gtk.Widget) -> None:
            lbl = Gtk.Label(label=label_text)
            lbl.set_xalign(0.0)
            lbl.get_style_context().add_class("row-label")
            grid.attach(lbl, 0, row_idx, 1, 1)
            grid.attach(widget, 1, row_idx, 1, 1)

        def _make_card(self, section_title: str) -> tuple[Gtk.Box, Gtk.Grid]:
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            card.get_style_context().add_class("settings-card")
            hdr = Gtk.Label(label=section_title.upper())
            hdr.set_xalign(0.0)
            hdr.get_style_context().add_class("card-section-title")
            card.pack_start(hdr, False, False, 0)
            grid = Gtk.Grid(column_spacing=16, row_spacing=10)
            card.pack_start(grid, False, False, 0)
            return card, grid

        def _make_slider(self, lo: float, hi: float, step: float, val: float, digits: int = 0) -> Gtk.Scale:
            scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, lo, hi, step)
            scale.set_digits(digits)
            scale.set_value(val)
            scale.set_hexpand(True)
            return scale

        def _make_labeled_slider(
            self, lo: float, hi: float, step: float, val: float, digits: int, fmt_fn: Any
        ) -> tuple[Gtk.Box, Gtk.Scale, Gtk.Label]:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            scale = self._make_slider(lo, hi, step, val, digits=digits)
            scale.set_draw_value(False)
            badge = Gtk.Label(label=fmt_fn(val))
            badge.set_width_chars(6)
            badge.set_xalign(1.0)
            badge.get_style_context().add_class("val-badge")
            scale.connect("value-changed", lambda sc: badge.set_text(fmt_fn(sc.get_value())))
            row.pack_start(scale, True, True, 0)
            row.pack_end(badge, False, False, 0)
            return row, scale, badge

        def _build_appearance_tab(self) -> Gtk.Widget:
            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
            outer.set_border_width(8)
            theme = self.config["theme"]

            # Card 1: Theme & Palette (built-in + custom/community presets + import/export/download)
            pal_card, pal_grid = self._make_card("Theme & Palette")
            self._preset_combo = Gtk.ComboBoxText()
            self._preset_combo.set_hexpand(True)
            self._preset_combo.connect("changed", self._on_preset_changed)
            self._row(pal_grid, 0, "Theme Preset", self._preset_combo)

            self.color_buttons: dict[str, Gtk.ColorButton] = {}
            self.color_hex_labels: dict[str, Gtk.Label] = {}
            color_fields = [
                ("bg_color", "Card Background"),
                ("accent_primary", "Primary Accent (Headers & Glow)"),
                ("accent_secondary", "Secondary Accent (Sweep & Pills)"),
                ("border_color", "Border Hairline"),
                ("text_color", "Primary Text"),
            ]
            for idx, (key, title) in enumerate(color_fields, start=1):
                hex_val = str(theme.get(key, "#38BDF8")).upper()
                swatch_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                swatch_row.set_halign(Gtk.Align.END)
                swatch_row.set_hexpand(True)
                hex_lbl = Gtk.Label(label=hex_val)
                hex_lbl.get_style_context().add_class("hex-badge")
                btn = Gtk.ColorButton.new_with_rgba(rgba_from_hex(hex_val))
                btn.get_style_context().add_class("swatch-btn")
                btn.connect("color-set", self._on_color_set, key)
                self.color_buttons[key] = btn
                self.color_hex_labels[key] = hex_lbl
                swatch_row.pack_start(hex_lbl, False, False, 0)
                swatch_row.pack_start(btn, False, False, 0)
                self._row(pal_grid, idx, title, swatch_row)

            preset_act = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            save_p_btn = Gtk.Button(label="Save Preset…")
            save_p_btn.set_tooltip_text("Save your current colors & glow as a reusable preset")
            save_p_btn.connect("clicked", self._on_save_user_preset)
            imp_p_btn = Gtk.Button(label="Import…")
            imp_p_btn.set_tooltip_text("Import a .json theme preset file")
            imp_p_btn.connect("clicked", self._on_import_theme_preset)
            exp_p_btn = Gtk.Button(label="Export…")
            exp_p_btn.set_tooltip_text("Export current theme as a shareable .json file")
            exp_p_btn.connect("clicked", self._on_export_theme_preset)
            dl_p_btn = Gtk.Button(label="Download URL…")
            dl_p_btn.get_style_context().add_class("btn-primary")
            dl_p_btn.set_tooltip_text("Download and install a community .json theme from a URL")
            dl_p_btn.connect("clicked", self._on_download_theme_preset)
            self._del_preset_btn = Gtk.Button(label="Delete")
            self._del_preset_btn.set_tooltip_text("Delete the selected custom/community preset")
            self._del_preset_btn.connect("clicked", self._on_delete_user_preset)
            for b in (save_p_btn, imp_p_btn, exp_p_btn, dl_p_btn):
                preset_act.pack_start(b, False, False, 0)
            preset_act.pack_end(self._del_preset_btn, False, False, 0)
            pal_card.pack_start(preset_act, False, False, 4)

            self._theme_status_lbl = Gtk.Label(label="")
            self._theme_status_lbl.set_xalign(0.0)
            self._theme_status_lbl.get_style_context().add_class("page-header-sub")
            pal_card.pack_start(self._theme_status_lbl, False, False, 0)

            self._refresh_preset_combo(selected_name=str(theme.get("preset", "Neon Cyber")))
            outer.pack_start(pal_card, False, False, 0)

            # Card 2: Geometry & Typography (inline value pills instead of floating thumb numbers)
            geo_card, geo_grid = self._make_card("Geometry & Typography")
            op_row, self.opacity_slider, _ = self._make_labeled_slider(
                0.25, 1.0, 0.02, float(theme.get("opacity", 0.86)), 2, lambda v: f"{int(round(v * 100))}%"
            )
            self.opacity_slider.connect("value-changed", self._on_theme_slider, "opacity", float)
            self._row(geo_grid, 0, "Card Opacity", op_row)

            rad_row, self.radius_slider, _ = self._make_labeled_slider(
                0, 28, 1, float(theme.get("corner_radius", 16)), 0, lambda v: f"{int(round(v))} px"
            )
            self.radius_slider.connect("value-changed", self._on_theme_slider, "corner_radius", int)
            self._row(geo_grid, 1, "Corner Radius", rad_row)

            bd_row, self.border_slider, _ = self._make_labeled_slider(
                0.0, 3.0, 0.2, float(theme.get("border_width", 1.2)), 1, lambda v: f"{v:.1f} px"
            )
            self.border_slider.connect("value-changed", self._on_theme_slider, "border_width", float)
            self._row(geo_grid, 2, "Border Thickness", bd_row)

            f_row, self.font_slider, _ = self._make_labeled_slider(
                0.85, 1.35, 0.05, float(theme.get("font_scale", 1.0)), 2, lambda v: f"{int(round(v * 100))}%"
            )
            self.font_slider.connect("value-changed", self._on_theme_slider, "font_scale", float)
            self._row(geo_grid, 3, "Font Scale", f_row)

            outer.pack_start(geo_card, False, False, 0)

            # Card 3: Full Setup Profile (privacy-scrubbed Export / Import)
            prof_card, _ = self._make_card("Full Setup Profile (Shareable Backup)")
            prof_desc = Gtk.Label(
                label=(
                    "Export or import your full look & layout (theme, geometry, layout & snap, "
                    "effects, Motion/FX Studio, sounds, enabled modules, and public RSS feeds). "
                    "Private data — API keys, MCP/OAuth tokens, tunnel URLs, vault/PYQ/media paths, "
                    "location, and window coordinates — is automatically stripped."
                )
            )
            prof_desc.set_line_wrap(True)
            prof_desc.set_xalign(0.0)
            prof_desc.get_style_context().add_class("page-header-sub")
            prof_card.pack_start(prof_desc, False, False, 0)

            prof_act = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            exp_prof_btn = Gtk.Button(label="Export Profile…")
            exp_prof_btn.set_tooltip_text("Save a privacy-scrubbed Velpane setup profile (.json)")
            exp_prof_btn.connect("clicked", self._on_export_full_profile)
            imp_prof_btn = Gtk.Button(label="Import Profile…")
            imp_prof_btn.get_style_context().add_class("btn-primary")
            imp_prof_btn.set_tooltip_text("Apply a shared Velpane profile without touching secrets or personal paths")
            imp_prof_btn.connect("clicked", self._on_import_full_profile)
            prof_act.pack_start(exp_prof_btn, False, False, 0)
            prof_act.pack_start(imp_prof_btn, False, False, 0)
            prof_card.pack_start(prof_act, False, False, 4)

            self._profile_status_lbl = Gtk.Label(label="")
            self._profile_status_lbl.set_line_wrap(True)
            self._profile_status_lbl.set_xalign(0.0)
            self._profile_status_lbl.get_style_context().add_class("page-header-sub")
            prof_card.pack_start(self._profile_status_lbl, False, False, 0)

            outer.pack_start(prof_card, False, False, 0)
            return outer

        def _refresh_preset_combo(self, selected_name: str | None = None) -> None:
            presets = list_all_presets(paths)
            prev_loading = self._loading
            self._loading = True
            self._preset_combo.remove_all()
            names = list(presets.keys()) + ["Custom"]
            for name in names:
                self._preset_combo.append_text(name)
            target = selected_name or str(self.config.get("theme", {}).get("preset", "Neon Cyber"))
            self._preset_combo.set_active(names.index(target) if target in names else len(names) - 1)
            if hasattr(self, "_del_preset_btn"):
                self._del_preset_btn.set_sensitive(target not in THEME_PRESETS and target != "Custom")
            self._loading = prev_loading

        def _apply_preset_dict(self, name: str, preset: dict[str, Any]) -> None:
            self._loading = True
            self.config["theme"]["preset"] = name
            for key, val in preset.items():
                self.config["theme"][key] = list(val) if isinstance(val, list) else val
                if key in self.color_buttons:
                    self.color_buttons[key].set_rgba(rgba_from_hex(str(val)))
                if key in self.color_hex_labels:
                    self.color_hex_labels[key].set_text(str(val).upper())
            self.opacity_slider.set_value(float(preset.get("opacity", 0.88)))
            self.radius_slider.set_value(float(preset.get("corner_radius", 16)))
            self.border_slider.set_value(float(preset.get("border_width", 1.2)))
            self._loading = False
            if hasattr(self, "_del_preset_btn"):
                self._del_preset_btn.set_sensitive(name not in THEME_PRESETS and name != "Custom")
            _apply_settings_theme_css(self.config["theme"])
            self._commit()

        def _on_preset_changed(self, combo: Gtk.ComboBoxText) -> None:
            if self._loading:
                return
            name = combo.get_active_text()
            presets = list_all_presets(paths)
            if not name or name not in presets:
                if hasattr(self, "_del_preset_btn"):
                    self._del_preset_btn.set_sensitive(False)
                return
            self._apply_preset_dict(name, presets[name])

        def _on_color_set(self, btn: Gtk.ColorButton, key: str) -> None:
            hex_val = hex_from_rgba(btn.get_rgba())
            self.config["theme"]["preset"] = "Custom"
            self.config["theme"][key] = hex_val
            if key in ("accent_primary", "accent_secondary"):
                self.config["theme"].pop("aura_palette", None)
                self.config["theme"]["rgb_edge_glow"] = False
            if key in self.color_hex_labels:
                self.color_hex_labels[key].set_text(hex_val.upper())
            self._refresh_preset_combo(selected_name="Custom")
            _apply_settings_theme_css(self.config["theme"])
            self._commit()

        def _on_save_user_preset(self, *_args: Any) -> None:
            dlg = Gtk.Dialog(title="Save Custom Theme Preset", transient_for=self, flags=Gtk.DialogFlags.MODAL)
            dlg.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, Gtk.STOCK_SAVE, Gtk.ResponseType.OK)
            dlg.set_default_size(360, -1)
            area = dlg.get_content_area()
            area.set_border_width(14)
            area.set_spacing(8)
            g = Gtk.Grid(column_spacing=10, row_spacing=8)
            name_e = Gtk.Entry()
            name_e.set_placeholder_text("e.g. Midnight Rose")
            name_e.set_hexpand(True)
            auth_e = Gtk.Entry()
            auth_e.set_placeholder_text("Optional author name")
            auth_e.set_hexpand(True)
            self._row(g, 0, "Preset Name", name_e)
            self._row(g, 1, "Author", auth_e)
            area.pack_start(g, True, True, 0)
            dlg.show_all()
            if dlg.run() == Gtk.ResponseType.OK:
                pname = name_e.get_text().strip()
                if pname:
                    save_user_preset(paths, pname, self.config["theme"], author=auth_e.get_text().strip())
                    self.config["theme"]["preset"] = pname
                    self._refresh_preset_combo(selected_name=pname)
                    self._theme_status_lbl.set_text(f"Saved custom preset '{pname}'.")
                    self._commit()
            dlg.destroy()

        def _on_export_theme_preset(self, *_args: Any) -> None:
            dlg = Gtk.FileChooserDialog(
                title="Export Theme",
                parent=self,
                action=Gtk.FileChooserAction.SAVE,
            )
            dlg.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, Gtk.STOCK_SAVE, Gtk.ResponseType.OK)
            cur_name = str(self.config.get("theme", {}).get("preset", "custom-theme"))
            dlg.set_current_name(f"{cur_name.lower().replace(' ', '-')}.json")
            if dlg.run() == Gtk.ResponseType.OK:
                dest = dlg.get_filename()
                if dest:
                    out = export_theme_preset(Path(dest), cur_name, self.config["theme"])
                    self._theme_status_lbl.set_text(f"Exported preset to {out.name}.")
            dlg.destroy()

        def _on_import_theme_preset(self, *_args: Any) -> None:
            dlg = Gtk.FileChooserDialog(
                title="Import Theme",
                parent=self,
                action=Gtk.FileChooserAction.OPEN,
            )
            dlg.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, Gtk.STOCK_OPEN, Gtk.ResponseType.OK)
            flt = Gtk.FileFilter()
            flt.set_name("Theme Presets (*.json)")
            flt.add_pattern("*.json")
            dlg.add_filter(flt)
            if dlg.run() == Gtk.ResponseType.OK:
                src = dlg.get_filename()
                if src:
                    try:
                        name, clean_theme = import_theme_preset(paths, Path(src))
                        self._refresh_preset_combo(selected_name=name)
                        self._apply_preset_dict(name, clean_theme)
                        self._theme_status_lbl.set_text(f"Imported & applied '{name}'.")
                    except Exception as exc:
                        self._theme_status_lbl.set_text(f"Import failed: {exc}")
            dlg.destroy()

        def _on_download_theme_preset(self, *_args: Any) -> None:
            dlg = Gtk.Dialog(title="Download Theme", transient_for=self, flags=Gtk.DialogFlags.MODAL)
            dlg.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, "Download & Install", Gtk.ResponseType.OK)
            dlg.set_default_size(440, -1)
            area = dlg.get_content_area()
            area.set_border_width(14)
            area.set_spacing(8)
            url_e = Gtk.Entry()
            url_e.set_placeholder_text("https://raw.githubusercontent.com/.../my-theme.json")
            url_e.set_hexpand(True)
            area.pack_start(url_e, False, False, 0)
            dlg.show_all()
            if dlg.run() == Gtk.ResponseType.OK:
                url_val = url_e.get_text().strip()
                if url_val:
                    try:
                        name, clean_theme = download_theme_preset(paths, url_val)
                        self._refresh_preset_combo(selected_name=name)
                        self._apply_preset_dict(name, clean_theme)
                        self._theme_status_lbl.set_text(f"Downloaded & installed '{name}'.")
                    except Exception as exc:
                        self._theme_status_lbl.set_text(f"Download failed: {exc}")
            dlg.destroy()

        def _on_delete_user_preset(self, *_args: Any) -> None:
            cur = self._preset_combo.get_active_text() or ""
            if cur and delete_user_preset(paths, cur):
                self._refresh_preset_combo(selected_name="Prism Fracture")
                self._apply_preset_dict("Prism Fracture", list_all_presets(paths)["Prism Fracture"])
                self._theme_status_lbl.set_text(f"Deleted custom preset '{cur}'.")

        def _on_theme_slider(self, scale: Gtk.Scale, key: str, cast_fn: Any) -> None:
            self.config["theme"][key] = cast_fn(scale.get_value())
            self._commit(debounce_ms=75)

        def _on_export_full_profile(self, *_args: Any) -> None:
            dlg = Gtk.FileChooserDialog(
                title="Export Velpane Profile",
                parent=self,
                action=Gtk.FileChooserAction.SAVE,
            )
            dlg.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, Gtk.STOCK_SAVE, Gtk.ResponseType.OK)
            dlg.set_do_overwrite_confirmation(True)
            cur_name = str(self.config.get("theme", {}).get("preset", "velpane-profile"))
            slug = cur_name.lower().replace(" ", "-") or "velpane-profile"
            dlg.set_current_name(f"velpane-profile-{slug}.json")
            if dlg.run() == Gtk.ResponseType.OK:
                dest = dlg.get_filename()
                if dest:
                    try:
                        out_path, sections = export_profile_file(Path(dest), self.config, name=cur_name)
                        self._profile_status_lbl.set_text(
                            f"Exported privacy-scrubbed profile to {out_path.name} ({len(sections)} sections)."
                        )
                    except Exception as exc:
                        self._profile_status_lbl.set_text(f"Export failed: {exc}")
            dlg.destroy()

        def _on_import_full_profile(self, *_args: Any) -> None:
            dlg = Gtk.FileChooserDialog(
                title="Import Velpane Profile",
                parent=self,
                action=Gtk.FileChooserAction.OPEN,
            )
            dlg.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, Gtk.STOCK_OPEN, Gtk.ResponseType.OK)
            flt = Gtk.FileFilter()
            flt.set_name("Velpane Profiles (*.json)")
            flt.add_pattern("*.json")
            dlg.add_filter(flt)
            if dlg.run() == Gtk.ResponseType.OK:
                src = dlg.get_filename()
                if src:
                    try:
                        merged, profile_name, sections = import_profile_file(Path(src), self.config)
                        self.config = merged
                        theme = self.config.get("theme", {})
                        self._loading = True
                        for key, btn in self.color_buttons.items():
                            if key in theme:
                                val = str(theme[key])
                                btn.set_rgba(rgba_from_hex(val))
                                if key in self.color_hex_labels:
                                    self.color_hex_labels[key].set_text(val.upper())
                        if "opacity" in theme:
                            self.opacity_slider.set_value(float(theme["opacity"]))
                        if "corner_radius" in theme:
                            self.radius_slider.set_value(float(theme["corner_radius"]))
                        if "border_width" in theme:
                            self.border_slider.set_value(float(theme["border_width"]))
                        if "font_scale" in theme:
                            self.font_slider.set_value(float(theme["font_scale"]))
                        self._loading = False
                        self._refresh_preset_combo(selected_name=str(theme.get("preset", "Custom")))
                        _apply_settings_theme_css(theme)
                        self._commit()
                        self._profile_status_lbl.set_text(
                            f"Imported '{profile_name}' ({len(sections)} sections applied; "
                            f"secrets & personal paths preserved). Reopen Settings to sync other tabs."
                        )
                    except Exception as exc:
                        self._profile_status_lbl.set_text(f"Import failed: {exc}")
            dlg.destroy()

        def _build_layout_tab(self) -> Gtk.Widget:
            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
            outer.set_border_width(8)
            layout = self.config["layout"]

            # Card 1: Monitor, Anchor & Snap
            pos_card, grid = self._make_card("Position, Monitor & Snap")

            # Multi-monitor picker
            self._monitor_combo = Gtk.ComboBoxText()
            self._monitor_combo.append("auto", "Primary Monitor (Auto)")
            display = Gdk.Display.get_default()
            n_mon = int(display.get_n_monitors()) if display is not None else 0
            primary_mon = display.get_primary_monitor() if display is not None else None
            for idx in range(n_mon):
                mon = display.get_monitor(idx)
                if mon is None:
                    continue
                geom = mon.get_geometry()
                is_prim = " (Primary)" if (primary_mon is not None and mon == primary_mon) else ""
                model = (mon.get_model() or "").strip()
                suffix = f" · {model}" if model else ""
                self._monitor_combo.append(str(idx), f"Monitor {idx + 1} — {geom.width}×{geom.height}{suffix}{is_prim}")
            cur_mon = layout.get("monitor_index")
            if isinstance(cur_mon, int) and not isinstance(cur_mon, bool) and 0 <= cur_mon < n_mon:
                self._monitor_combo.set_active_id(str(cur_mon))
            else:
                self._monitor_combo.set_active_id("auto")
            self._monitor_combo.connect("changed", self._on_monitor_changed)
            self._row(grid, 0, "Target Monitor", self._monitor_combo)

            anchor_combo = Gtk.ComboBoxText()
            anchors = ["top_right", "top_left", "bottom_right", "bottom_left"]
            for a in anchors:
                anchor_combo.append_text(a)
            cur = str(layout.get("anchor", "top_right"))
            anchor_combo.set_active(anchors.index(cur) if cur in anchors else 0)
            anchor_combo.connect("changed", self._on_anchor_changed)
            self._row(grid, 1, "Desktop Corner Anchor", anchor_combo)

            w_slider = self._make_slider(270, 520, 5, float(layout.get("width", 340)), digits=0)
            w_slider.connect("value-changed", self._on_layout_slider, "width")
            self._row(grid, 2, "Widget Width (px)", w_slider)

            p_slider = self._make_slider(8, 26, 1, float(layout.get("padding", 16)), digits=0)
            p_slider.connect("value-changed", self._on_layout_slider, "padding")
            self._row(grid, 3, "Inner Padding (px)", p_slider)

            mx_slider = self._make_slider(0, 64, 2, float(layout.get("margin_x", 16)), digits=0)
            mx_slider.connect("value-changed", self._on_layout_slider, "margin_x")
            self._row(grid, 4, "Horizontal Edge Margin (px)", mx_slider)

            my_slider = self._make_slider(0, 64, 2, float(layout.get("margin_y", 16)), digits=0)
            my_slider.connect("value-changed", self._on_layout_slider, "margin_y")
            self._row(grid, 5, "Vertical Edge Margin (px)", my_slider)

            snap_sw = Gtk.Switch()
            snap_sw.set_active(bool(layout.get("snap_to_edges", True)))
            snap_sw.set_halign(Gtk.Align.START)
            snap_sw.connect("notify::active", self._on_layout_switch, "snap_to_edges")
            self._row(grid, 6, "Magnetic Desktop Border Snapping", snap_sw)

            drag_sw = Gtk.Switch()
            drag_sw.set_active(bool(layout.get("unlocked_drag", False)))
            drag_sw.set_halign(Gtk.Align.START)
            drag_sw.connect("notify::active", self._on_layout_switch, "unlocked_drag")
            self._row(grid, 7, "Unlock Drag & Corner Resize Handle", drag_sw)

            reset_btn = Gtk.Button(label="Reset to Anchor Position")
            reset_btn.connect("clicked", self._on_reset_pos)
            self._row(grid, 8, "Position", reset_btn)

            hint = Gtk.Label(label="Tip: You can also hold Alt + Drag on the widget anytime to reposition it.")
            hint.set_xalign(0.0)
            hint.get_style_context().add_class("page-header-sub")
            pos_card.pack_start(hint, False, False, 2)
            outer.pack_start(pos_card, False, False, 0)

            # Card 2: Global Xfce Keyboard Shortcuts Helper
            sc_card, sc_grid = self._make_card("Global Xfce Keyboard Shortcuts")
            sc_desc = Gtk.Label(
                label=(
                    "Bind Velpane's on-demand overlays (Study, Diary, CLI Agent, Settings) to "
                    "global Xfce hotkeys via xfconf-query so they launch instantly with 0 MB idle RAM."
                )
            )
            sc_desc.set_line_wrap(True)
            sc_desc.set_xalign(0.0)
            sc_desc.get_style_context().add_class("page-header-sub")
            sc_card.pack_start(sc_desc, False, False, 0)

            self._xfce_shortcut_badges: dict[str, Gtk.Label] = {}
            for row_idx, spec in enumerate(RECOMMENDED_XFCE_SHORTCUTS):
                badge = Gtk.Label(label="Checking…")
                badge.set_xalign(1.0)
                badge.get_style_context().add_class("hex-badge")
                self._xfce_shortcut_badges[spec.xfce_accel] = badge
                self._row(sc_grid, row_idx, f"{spec.label} ({spec.display_keys})", badge)

            sc_act = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            apply_sc_btn = Gtk.Button(label="Apply Xfce Shortcuts")
            apply_sc_btn.get_style_context().add_class("btn-primary")
            apply_sc_btn.set_sensitive(is_xfconf_available())
            apply_sc_btn.set_tooltip_text("Register all 4 Velpane global shortcuts in Xfce Keyboard Settings")
            apply_sc_btn.connect("clicked", self._on_apply_xfce_shortcuts)
            sc_act.pack_start(apply_sc_btn, False, False, 0)
            sc_card.pack_start(sc_act, False, False, 4)

            self._xfce_shortcut_status = Gtk.Label(
                label="" if is_xfconf_available() else "xfconf-query not detected (Xfce desktop required)."
            )
            self._xfce_shortcut_status.set_line_wrap(True)
            self._xfce_shortcut_status.set_xalign(0.0)
            self._xfce_shortcut_status.get_style_context().add_class("page-header-sub")
            sc_card.pack_start(self._xfce_shortcut_status, False, False, 0)

            self._refresh_xfce_shortcut_badges()
            outer.pack_start(sc_card, False, False, 0)
            return outer

        def _on_monitor_changed(self, combo: Gtk.ComboBoxText) -> None:
            active_id = combo.get_active_id()
            if active_id == "auto" or active_id is None:
                self.config["layout"]["monitor_index"] = None
            else:
                try:
                    self.config["layout"]["monitor_index"] = int(active_id)
                except ValueError:
                    self.config["layout"]["monitor_index"] = None
            self.config["layout"]["custom_x"] = None
            self.config["layout"]["custom_y"] = None
            self._commit()

        def _refresh_xfce_shortcut_badges(self) -> None:
            if not is_xfconf_available():
                for badge in self._xfce_shortcut_badges.values():
                    badge.set_text("Xfce only")
                return
            current = read_xfce_shortcuts()
            for spec in RECOMMENDED_XFCE_SHORTCUTS:
                badge = self._xfce_shortcut_badges.get(spec.xfce_accel)
                if badge is None:
                    continue
                bound = current.get(xfconf_property_path(spec.xfce_accel), "")
                if spec.command_name in bound:
                    badge.set_text("Bound ✓")
                elif bound:
                    badge.set_text("Custom")
                else:
                    badge.set_text("Not set")

        def _on_apply_xfce_shortcuts(self, *_args: Any) -> None:
            _ok, msg, _count = apply_xfce_shortcuts()
            self._xfce_shortcut_status.set_text(msg)
            self._refresh_xfce_shortcut_badges()

        def _on_anchor_changed(self, combo: Gtk.ComboBoxText) -> None:
            val = combo.get_active_text()
            if val:
                self.config["layout"]["anchor"] = val
                self.config["layout"]["custom_x"] = None
                self.config["layout"]["custom_y"] = None
                self._commit()

        def _on_layout_slider(self, scale: Gtk.Scale, key: str) -> None:
            self.config["layout"][key] = int(scale.get_value())
            if key in ("margin_x", "margin_y"):
                self.config["layout"]["custom_x"] = None
                self.config["layout"]["custom_y"] = None
            self._commit(debounce_ms=75)

        def _on_layout_switch(self, sw: Gtk.Switch, _pspec: Any, key: str) -> None:
            self.config["layout"][key] = sw.get_active()
            self._commit()

        def _on_reset_pos(self, *_args: Any) -> None:
            self.config["layout"]["custom_x"] = None
            self.config["layout"]["custom_y"] = None
            self._commit()

        def _build_effects_tab(self) -> Gtk.Widget:
            grid = Gtk.Grid(column_spacing=14, row_spacing=10)
            grid.set_border_width(12)
            eff = self.config["effects"]

            easings = [
                ("s_curve", "S-Curve (Cubic Ease In-Out)"),
                ("expo_out", "Expo Out (Snappy)"),
                ("back_out", "Back Out (Subtle Overshoot)"),
                ("linear", "Linear"),
                ("none", "Disabled (Instant)"),
            ]
            e_combo = Gtk.ComboBoxText()
            cur_e = str(eff.get("easing", "s_curve"))
            active_idx = 0
            for i, (eid, label) in enumerate(easings):
                e_combo.append(eid, label)
                if eid == cur_e:
                    active_idx = i
            e_combo.set_active(active_idx)
            e_combo.connect("changed", self._on_eff_combo, "easing")
            self._row(grid, 0, "Refresh Easing Curve", e_combo)

            styles = [
                ("fade_slide", "Fade + Vertical Slide"),
                ("fade_only", "Fade Only"),
                ("sweep_only", "Neon Sweep Bar Only"),
            ]
            s_combo = Gtk.ComboBoxText()
            cur_s = str(eff.get("anim_style", "fade_slide"))
            s_idx = 0
            for i, (sid, label) in enumerate(styles):
                s_combo.append(sid, label)
                if sid == cur_s:
                    s_idx = i
            s_combo.set_active(s_idx)
            s_combo.connect("changed", self._on_eff_combo, "anim_style")
            self._row(grid, 1, "Animation Style", s_combo)

            dur_slider = self._make_slider(150, 900, 25, float(eff.get("animate_ms", 450)), digits=0)
            dur_slider.connect("value-changed", self._on_eff_dur)
            self._row(grid, 2, "Animation Duration (ms)", dur_slider)

            toggles = [
                ("neon_sweep", "Top Neon Sweep Bar on Refresh"),
                ("glass_sheen", "Frosted Glass Specular Sheen"),
                ("cursor_spotlight", "Hover Cursor Light Spotlight"),
                ("rgb_edge_glow", "Proximity-Reactive RGB Edge Glow"),
                ("agent_animations", "Agent Expand/Collapse Animations"),
            ]
            for idx, (key, title) in enumerate(toggles, start=3):
                sw = Gtk.Switch()
                sw.set_active(bool(eff.get(key, True)))
                sw.set_halign(Gtk.Align.START)
                sw.connect("notify::active", self._on_eff_switch, key)
                self._row(grid, idx, title, sw)

            return grid

        def _on_eff_combo(self, combo: Gtk.ComboBoxText, key: str) -> None:
            val = combo.get_active_id()
            if val:
                self.config["effects"][key] = val
                self._commit()

        def _on_eff_dur(self, scale: Gtk.Scale) -> None:
            self.config["effects"]["animate_ms"] = int(scale.get_value())
            self._commit(debounce_ms=75)

        def _on_eff_switch(self, sw: Gtk.Switch, _pspec: Any, key: str) -> None:
            self.config["effects"][key] = sw.get_active()
            self._commit()

        def _build_sounds_tab(self) -> Gtk.Widget:
            grid = Gtk.Grid(column_spacing=14, row_spacing=10)
            grid.set_border_width(12)
            snd = self.config["sounds"]

            master = Gtk.Switch()
            master.set_active(bool(snd.get("enabled", True)))
            master.set_halign(Gtk.Align.START)
            master.connect("notify::active", self._on_snd_switch, "enabled")
            self._row(grid, 0, "Enable UI Sound Effects", master)

            packs = [("prism", "Prism Resonance"), ("glass", "Soft Glass Chime"), ("cyber", "Cyber Blip"), ("minimal", "Minimal Tick")]
            p_combo = Gtk.ComboBoxText()
            cur_p = str(snd.get("pack", "glass"))
            p_idx = 0
            for i, (pid, label) in enumerate(packs):
                p_combo.append(pid, label)
                if pid == cur_p:
                    p_idx = i
            p_combo.set_active(p_idx)
            p_combo.connect("changed", self._on_snd_pack)
            self._row(grid, 1, "Sound Pack", p_combo)

            vol_slider = self._make_slider(0.1, 1.0, 0.05, float(snd.get("volume", 0.65)), digits=2)
            vol_slider.connect("value-changed", self._on_snd_vol)
            self._row(grid, 2, "Volume", vol_slider)

            for idx, (key, title) in enumerate(
                [
                    ("on_refresh", "Play Chime on Data Refresh"),
                    ("on_task_check", "Play Chime on Task Checked"),
                    ("on_task_add", "Play Chime on Task Added"),
                ],
                start=3,
            ):
                sw = Gtk.Switch()
                sw.set_active(bool(snd.get(key, True)))
                sw.set_halign(Gtk.Align.START)
                sw.connect("notify::active", self._on_snd_switch, key)
                self._row(grid, idx, title, sw)

            alarm_vol_slider = self._make_slider(0.1, 1.0, 0.05, float(snd.get("alarm_volume", 1.0)), digits=2)
            alarm_vol_slider.connect("value-changed", self._on_alarm_vol)
            self._row(grid, 6, "Study Alarm Volume", alarm_vol_slider)

            alarm_rep_slider = self._make_slider(1, 5, 1, float(snd.get("alarm_repeats", 3)), digits=0)
            alarm_rep_slider.connect("value-changed", self._on_alarm_repeats)
            self._row(grid, 7, "Alarm Cycles", alarm_rep_slider)

            chk_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            test_btn = Gtk.Button(label="Test UI Chime")
            test_btn.connect("clicked", lambda *_: play_event_sound(paths, self.config, "refresh", force=True))
            test_alarm_btn = Gtk.Button(label="Test Study Alarm")
            test_alarm_btn.connect("clicked", lambda *_: play_event_sound(paths, self.config, "alarm", force=True))
            chk_row.pack_start(test_btn, False, False, 0)
            chk_row.pack_start(test_alarm_btn, False, False, 0)
            self._row(grid, 8, "Audio Check", chk_row)
            return grid

        def _on_snd_switch(self, sw: Gtk.Switch, _pspec: Any, key: str) -> None:
            self.config["sounds"][key] = sw.get_active()
            self._commit()

        def _on_snd_pack(self, combo: Gtk.ComboBoxText) -> None:
            val = combo.get_active_id()
            if val:
                self.config["sounds"]["pack"] = val
                self._commit()

        def _on_snd_vol(self, scale: Gtk.Scale) -> None:
            self.config["sounds"]["volume"] = round(float(scale.get_value()), 2)
            self._commit(debounce_ms=75)

        def _on_alarm_vol(self, scale: Gtk.Scale) -> None:
            self.config.setdefault("sounds", {})["alarm_volume"] = round(float(scale.get_value()), 2)
            self._commit(debounce_ms=75)

        def _on_alarm_repeats(self, scale: Gtk.Scale) -> None:
            self.config.setdefault("sounds", {})["alarm_repeats"] = int(round(scale.get_value()))
            self._commit(debounce_ms=75)

        def _build_services_tab(self) -> Gtk.Widget:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            box.set_border_width(12)

            grid = Gtk.Grid(column_spacing=14, row_spacing=8)
            enabled_set = set(self.config.get("enabled_modules", []))
            row = 0

            for mod_id, label in BUILTIN_SERVICES:
                sw = Gtk.Switch()
                sw.set_active(mod_id in enabled_set)
                sw.set_halign(Gtk.Align.START)
                sw.connect("notify::active", self._on_module_toggle, mod_id)
                self._row(grid, row, label, sw)
                row += 1

            for plugin in discover_plugins(paths):
                sw = Gtk.Switch()
                sw.set_active(plugin.plugin_id in enabled_set)
                sw.set_halign(Gtk.Align.START)
                sw.connect("notify::active", self._on_module_toggle, plugin.plugin_id)
                self._row(grid, row, f"Plugin: {plugin.title} ({plugin.path.name})", sw)
                row += 1

            box.pack_start(grid, False, False, 0)

            # Optional AI Roast & Challenge Agent + Tactical Rank System
            roast_card, r_grid = self._make_card("Optional: AI Roast Agent & Tactical Rank")
            roast_cfg = self.config.setdefault("roast_agent", {"enabled": False, "intensity": "savage", "challenge_hours": 24})
            rank_cfg = self.config.setdefault(
                "rank",
                {"enabled": False, "show_corner_badge": True, "ai_dynamic_rp": True},
            )

            roast_sw = Gtk.Switch()
            roast_sw.set_active(bool(roast_cfg.get("enabled", False)))
            roast_sw.set_halign(Gtk.Align.START)
            roast_sw.connect("notify::active", self._on_roast_switch, "enabled")
            self._row(r_grid, 0, "Enable AI Roast & Challenge Box (in Velpane)", roast_sw)

            int_combo = Gtk.ComboBoxText()
            for iid, ilbl in [("playful", "Playful"), ("savage", "Savage"), ("brutal", "Brutal")]:
                int_combo.append(iid, ilbl)
            cur_i = str(roast_cfg.get("intensity", "savage"))
            int_combo.set_active_id(cur_i if cur_i in ("playful", "savage", "brutal") else "savage")
            int_combo.connect("changed", self._on_roast_intensity)
            self._row(r_grid, 1, "Roast Intensity (uses Velpane AI API key)", int_combo)

            rank_sw = Gtk.Switch()
            rank_sw.set_active(bool(rank_cfg.get("enabled", False)))
            rank_sw.set_halign(Gtk.Align.START)
            rank_sw.connect("notify::active", self._on_rank_switch, "enabled")
            self._row(r_grid, 2, "Enable Tactical Task Rank & Daily Streaks", rank_sw)

            badge_sw = Gtk.Switch()
            badge_sw.set_active(bool(rank_cfg.get("show_corner_badge", True)))
            badge_sw.set_halign(Gtk.Align.START)
            badge_sw.connect("notify::active", self._on_rank_switch, "show_corner_badge")
            self._row(r_grid, 3, "Show Top-Right Rank Badge (in Velpane)", badge_sw)

            ai_rp_sw = Gtk.Switch()
            ai_rp_sw.set_active(bool(rank_cfg.get("ai_dynamic_rp", True)))
            ai_rp_sw.set_halign(Gtk.Align.START)
            ai_rp_sw.connect("notify::active", self._on_rank_switch, "ai_dynamic_rp")
            self._row(r_grid, 4, "AI Dynamic RP Auditor (batched & cached)", ai_rp_sw)

            open_roast_btn = Gtk.Button(label="Pop Out Roast Window (Optional)")
            open_roast_btn.connect("clicked", self._on_launch_roast_window)
            self._row(r_grid, 5, "Standalone View", open_roast_btn)

            box.pack_start(roast_card, False, False, 4)

            # Location settings
            loc_grid = Gtk.Grid(column_spacing=10, row_spacing=6)
            loc = self.config.get("location", {})
            self.city_entry = Gtk.Entry()
            self.city_entry.set_text(str(loc.get("city", "Jamugurihat")))
            self.lat_entry = Gtk.Entry()
            self.lat_entry.set_text(str(loc.get("latitude", 51.5072)))
            self.lon_entry = Gtk.Entry()
            self.lon_entry.set_text(str(loc.get("longitude", -0.1276)))
            save_loc = Gtk.Button(label="Save Location")
            save_loc.connect("clicked", self._on_save_location)

            self._row(loc_grid, 0, "Weather City", self.city_entry)
            self._row(loc_grid, 1, "Latitude", self.lat_entry)
            self._row(loc_grid, 2, "Longitude", self.lon_entry)
            self._row(loc_grid, 3, "", save_loc)
            box.pack_start(loc_grid, False, False, 4)

            # Artificial Analysis API key & 3s cyclic model name toggle
            aa_grid = Gtk.Grid(column_spacing=10, row_spacing=6)
            sec = load_secrets(paths)
            self.aa_key_entry = Gtk.Entry()
            self.aa_key_entry.set_visibility(False)
            self.aa_key_entry.set_placeholder_text("Paste Artificial Analysis API key (chmod 600)")
            self.aa_key_entry.set_text(sec.get("ARTIFICIAL_ANALYSIS_API_KEY", ""))
            self.aa_key_entry.set_hexpand(True)

            aa_cycle_sw = Gtk.Switch()
            aa_cycle_sw.set_active(bool(self.config.get("aa_index", {}).get("cyclic_names", True)))
            aa_cycle_sw.set_halign(Gtk.Align.START)
            aa_cycle_sw.connect("notify::active", self._on_aa_cycle_toggle)

            save_aa_btn = Gtk.Button(label="Save AA Key & Fetch Top 20")
            save_aa_btn.connect("clicked", self._on_save_aa_key)

            self._row(aa_grid, 0, "Artificial Analysis API Key", self.aa_key_entry)
            self._row(aa_grid, 1, "3s Cyclic Model Name Loop", aa_cycle_sw)
            self._row(aa_grid, 2, "", save_aa_btn)
            box.pack_start(aa_grid, False, False, 4)

            # Agenda Backlog Rollover setting
            ag_grid = Gtk.Grid(column_spacing=10, row_spacing=6)
            ag_carry_sw = Gtk.Switch()
            ag_carry_sw.set_active(bool(self.config.get("agenda", {}).get("carry_over_unfinished", True)))
            ag_carry_sw.set_halign(Gtk.Align.START)
            ag_carry_sw.connect("notify::active", self._on_agenda_carry_toggle)
            self._row(ag_grid, 0, "Roll Unfinished Tasks to Next-Day Backlog", ag_carry_sw)
            box.pack_start(ag_grid, False, False, 4)

            plugin_hint = Gtk.Label(
                label=f"Drop custom Python service plugins into:\n{paths.plugins_dir}"
            )
            plugin_hint.set_xalign(0.0)
            box.pack_end(plugin_hint, False, False, 0)
            sc = Gtk.ScrolledWindow()
            sc.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            sc.add(box)
            return sc

        def _on_agenda_carry_toggle(self, sw: Gtk.Switch, _pspec: Any) -> None:
            self.config.setdefault("agenda", {})["carry_over_unfinished"] = sw.get_active()
            self._commit(rerun_snapshot=True)

        def _on_module_toggle(self, sw: Gtk.Switch, _pspec: Any, mod_id: str) -> None:
            enabled = list(self.config.get("enabled_modules", []))
            if sw.get_active() and mod_id not in enabled:
                enabled.append(mod_id)
            elif not sw.get_active() and mod_id in enabled:
                enabled.remove(mod_id)
            self.config["enabled_modules"] = enabled
            self._commit(rerun_snapshot=True)

        def _on_roast_switch(self, sw: Gtk.Switch, _pspec: Any, key: str) -> None:
            self.config.setdefault("roast_agent", {})[key] = sw.get_active()
            self._commit()

        def _on_roast_intensity(self, combo: Gtk.ComboBoxText) -> None:
            val = combo.get_active_id()
            if val:
                self.config.setdefault("roast_agent", {})["intensity"] = val
                self._commit()

        def _on_rank_switch(self, sw: Gtk.Switch, _pspec: Any, key: str) -> None:
            self.config.setdefault("rank", {})[key] = sw.get_active()
            self._commit()

        def _on_launch_roast_window(self, *_args: Any) -> None:
            bin_p = Path.home() / ".local" / "bin" / "dashboard-roast"
            cmd = [str(bin_p)] if bin_p.exists() else [sys.executable, "-m", "dashboard.roast_overlay"]
            try:
                subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            except OSError:
                pass


        def _on_aa_cycle_toggle(self, sw: Gtk.Switch, _pspec: Any) -> None:
            self.config.setdefault("aa_index", {})["cyclic_names"] = sw.get_active()
            self._commit()

        def _on_save_aa_key(self, *_args: Any) -> None:
            key = self.aa_key_entry.get_text().strip()
            if key:
                save_secrets(paths, {"ARTIFICIAL_ANALYSIS_API_KEY": key})
                enabled = self.config.setdefault("enabled_modules", [])
                if "aa_index" not in enabled:
                    enabled.insert(2, "aa_index")
                    self._commit()
                self._on_refresh_now()

        def _on_save_location(self, *_args: Any) -> None:
            try:
                lat = float(self.lat_entry.get_text().strip())
                lon = float(self.lon_entry.get_text().strip())
            except ValueError:
                return
            self.config["location"] = {
                "city": self.city_entry.get_text().strip() or "Local",
                "latitude": lat,
                "longitude": lon,
            }
            self._commit()
            self._on_refresh_now()


        def _build_news_ai_tab(self) -> Gtk.Widget:
            root_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            root_box.set_border_width(10)

            mode_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            m_lbl = Gtk.Label(label="Free Model Routing Mode:")
            m_lbl.set_xalign(0.0)
            m_combo = Gtk.ComboBoxText()
            m_combo.append("auto_best_free", "Auto Best-Free")
            m_combo.append("rotate_providers", "Rotate Providers")
            cur_mode = str(self.config.get("ai_routing_mode", "auto_best_free"))
            m_combo.set_active(1 if cur_mode == "rotate_providers" else 0)
            m_combo.connect("changed", self._on_routing_mode_changed)
            mode_row.pack_start(m_lbl, False, False, 0)
            mode_row.pack_start(m_combo, True, True, 0)
            root_box.pack_start(mode_row, False, False, 0)

            lbl = Gtk.Label(label="Set Model ID to 'auto-best-free' on any provider for automatic best-free selection:")
            lbl.set_xalign(0.0)
            root_box.pack_start(lbl, False, False, 0)

            scroller = Gtk.ScrolledWindow()
            scroller.set_min_content_height(140)
            scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            self.prov_list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            scroller.add(self.prov_list_box)
            root_box.pack_start(scroller, True, True, 0)

            # Add / Update Provider Form
            form = Gtk.Grid(column_spacing=10, row_spacing=6)
            self.preset_prov_combo = Gtk.ComboBoxText()
            for pname in PROVIDER_PRESETS:
                self.preset_prov_combo.append_text(pname)
            self.preset_prov_combo.set_active(0)
            self.preset_prov_combo.connect("changed", self._on_prov_preset_pick)
            self._row(form, 0, "Provider Preset", self.preset_prov_combo)

            self.prov_name_entry = Gtk.Entry()
            self.prov_name_entry.set_text("Google Gemini")
            self.prov_url_entry = Gtk.Entry()
            self.prov_url_entry.set_text(PROVIDER_PRESETS["Google Gemini"]["base_url"])
            self.prov_model_entry = Gtk.Entry()
            self.prov_model_entry.set_text(PROVIDER_PRESETS["Google Gemini"]["model"])
            self.prov_key_entry = Gtk.Entry()
            self.prov_key_entry.set_visibility(False)
            self.prov_key_entry.set_placeholder_text("Paste API key (stored chmod 600 in secrets.env)")

            self._row(form, 1, "Display Name", self.prov_name_entry)
            self._row(form, 2, "Base URL", self.prov_url_entry)
            self._row(form, 3, "Model ID", self.prov_model_entry)
            self._row(form, 4, "API Key", self.prov_key_entry)

            add_btn = Gtk.Button(label="Add / Save Provider & Key")
            add_btn.connect("clicked", self._on_add_provider)
            self._row(form, 5, "", add_btn)

            root_box.pack_start(form, False, False, 4)
            self._reload_provider_rows()
            return root_box

        def _on_routing_mode_changed(self, combo: Gtk.ComboBoxText) -> None:
            val = combo.get_active_id()
            if val:
                self.config['ai_routing_mode'] = val
                self._commit()

        def _on_prov_preset_pick(self, combo: Gtk.ComboBoxText) -> None:
            pname = combo.get_active_text()
            if not pname or pname not in PROVIDER_PRESETS:
                return
            p = PROVIDER_PRESETS[pname]
            self.prov_name_entry.set_text(pname)
            self.prov_url_entry.set_text(p["base_url"])
            self.prov_model_entry.set_text(p["model"])
            sec = load_secrets(paths)
            self.prov_key_entry.set_text(sec.get(p["secret_key"], ""))

        def _reload_provider_rows(self) -> None:
            for child in self.prov_list_box.get_children():
                self.prov_list_box.remove(child)
            sec = load_secrets(paths)
            providers = self.config.setdefault("ai_providers", default_providers_list())
            for idx, prov in enumerate(providers):
                row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                sw = Gtk.Switch()
                sw.set_active(bool(prov.get("enabled", True)))
                sw.connect("notify::active", self._on_toggle_prov, idx)

                has_key = bool(sec.get(str(prov.get("secret_key", "")), "").strip())
                key_tag = "🔑" if has_key else "⚠ no key"
                info = Gtk.Label(label=f"{prov.get('name', 'Custom')} · {prov.get('model', '')} ({key_tag})")
                info.set_xalign(0.0)
                info.set_ellipsize(3)

                del_btn = Gtk.Button(label="×")
                del_btn.connect("clicked", self._on_delete_prov, idx)

                row.pack_start(sw, False, False, 0)
                row.pack_start(info, True, True, 0)
                row.pack_end(del_btn, False, False, 0)
                self.prov_list_box.pack_start(row, False, False, 0)
            self.prov_list_box.show_all()

        def _on_toggle_prov(self, sw: Gtk.Switch, _pspec: Any, idx: int) -> None:
            providers = self.config.setdefault("ai_providers", default_providers_list())
            if 0 <= idx < len(providers):
                providers[idx]["enabled"] = sw.get_active()
                self._commit()

        def _on_delete_prov(self, _btn: Any, idx: int) -> None:
            providers = self.config.setdefault("ai_providers", default_providers_list())
            if 0 <= idx < len(providers):
                providers.pop(idx)
                self._commit()
                self._reload_provider_rows()

        def _on_add_provider(self, *_args: Any) -> None:
            name = self.prov_name_entry.get_text().strip() or "Custom AI"
            url = normalize_completions_url(self.prov_url_entry.get_text())
            model = self.prov_model_entry.get_text().strip()
            api_key = self.prov_key_entry.get_text().strip()
            if not url or not model:
                return

            slug = "".join(ch if ch.isalnum() else "_" for ch in name.lower()).strip("_") or "custom"
            preset_key = PROVIDER_PRESETS.get(name, {}).get("secret_key")
            secret_key = preset_key or f"PROVIDER_KEY_{slug.upper()}"

            providers = self.config.setdefault("ai_providers", default_providers_list())
            updated = False
            for prov in providers:
                if prov.get("id") == slug or prov.get("name") == name:
                    prov["base_url"] = url
                    prov["model"] = model
                    prov["secret_key"] = secret_key
                    prov["enabled"] = True
                    updated = True
                    break
            if not updated:
                providers.append(
                    {
                        "id": slug,
                        "name": name,
                        "base_url": url,
                        "model": model,
                        "secret_key": secret_key,
                        "enabled": True,
                    }
                )
            if api_key:
                save_secrets(paths, {secret_key: api_key})
            self._commit()
            self._reload_provider_rows()
            self._on_refresh_now()


        def _on_master_widget_toggle(self, sw: Gtk.Switch, _pspec: Any) -> None:
            if self._loading:
                return
            state = sw.get_active()
            self.config["widget_enabled"] = state
            set_widget_enabled(paths, state, manage_process=True)

        def _build_rss_tab(self) -> Gtk.Widget:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            box.set_border_width(10)

            news_cfg = self.config.setdefault("news", {})
            top_grid = Gtk.Grid(column_spacing=12, row_spacing=6)
            cnt_slider = self._make_slider(3, 15, 1, float(news_cfg.get("max_stories", 8)), digits=0)
            cnt_slider.connect("value-changed", self._on_news_count_slider)
            self._row(top_grid, 0, "Story Count", cnt_slider)

            t_box = Gtk.FlowBox()
            t_box.set_selection_mode(Gtk.SelectionMode.NONE)
            t_box.set_max_children_per_line(4)
            cur_topics = set(news_cfg.get("selected_topics", ["Tech", "AI", "Science", "Space", "World", "Gaming"]))
            self._topic_checks = {}
            for topic in ("Tech", "AI", "Science", "Space", "World", "Business", "Gaming"):
                cb = Gtk.CheckButton(label=topic)
                cb.set_active(topic in cur_topics)
                cb.connect("toggled", self._on_topic_toggled)
                self._topic_checks[topic] = cb
                t_box.add(cb)
            self._row(top_grid, 1, "Active News Topics", t_box)

            cur_custom = news_cfg.get("custom_topics", [])
            self.custom_topics_entry = Gtk.Entry()
            self.custom_topics_entry.set_placeholder_text("e.g. Linux, Godot, Motorcycles")
            self.custom_topics_entry.set_text(", ".join(cur_custom) if isinstance(cur_custom, list) else str(cur_custom))
            self.custom_topics_entry.connect("changed", self._on_custom_topics_changed)
            self._row(top_grid, 2, "Custom Topics", self.custom_topics_entry)
            box.pack_start(top_grid, False, False, 2)

            scroller = Gtk.ScrolledWindow()
            scroller.set_min_content_height(180)
            scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            self.rss_list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            scroller.add(self.rss_list_box)
            box.pack_start(scroller, True, True, 0)

            form = Gtk.Grid(column_spacing=10, row_spacing=6)
            self.rss_name_entry = Gtk.Entry()
            self.rss_name_entry.set_placeholder_text("e.g. Hacker News")
            self.rss_cat_entry = Gtk.Entry()
            self.rss_cat_entry.set_placeholder_text("Tech / AI / Science / Gaming")
            self.rss_url_entry = Gtk.Entry()
            self.rss_url_entry.set_placeholder_text("https://example.com/rss.xml")
            add_btn = Gtk.Button(label="Add RSS Feed")
            add_btn.connect("clicked", self._on_add_rss)

            self._row(form, 0, "Feed Name", self.rss_name_entry)
            self._row(form, 1, "Category Tag", self.rss_cat_entry)
            self._row(form, 2, "RSS / Atom URL", self.rss_url_entry)
            self._row(form, 3, "", add_btn)
            box.pack_start(form, False, False, 4)

            self._reload_rss_rows()
            return box

        def _reload_rss_rows(self) -> None:
            for child in self.rss_list_box.get_children():
                self.rss_list_box.remove(child)
            feeds = self.config.setdefault("news", {}).setdefault("feeds", list(DEFAULT_FEEDS))
            for idx, feed in enumerate(feeds):
                row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                lbl = Gtk.Label(label=f"[{feed.get('category', 'Tech')}] {feed.get('name', 'Feed')} — {feed.get('url', '')}")
                lbl.set_xalign(0.0)
                lbl.set_ellipsize(3)
                del_btn = Gtk.Button(label="×")
                del_btn.connect("clicked", self._on_delete_rss, idx)
                row.pack_start(lbl, True, True, 0)
                row.pack_end(del_btn, False, False, 0)
                self.rss_list_box.pack_start(row, False, False, 0)
            self.rss_list_box.show_all()



        def _build_agent_tab(self) -> Gtk.Widget:
            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            outer.set_border_width(8)
            ag = self.config.setdefault("agent", {})
            if not isinstance(ag.get("clis"), list) or not ag.get("clis"):
                ag["clis"] = get_configured_clis(self.config, only_enabled=False)

            # Card 1: Registered CLI Agents (Pi, Hermes, Claude Code, Codex, OpenCode, Goose, Cursor, Antigravity, Custom)
            cli_card, _ = self._make_card("Registered CLI Agents")
            self._agent_cli_list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            cli_card.pack_start(self._agent_cli_list_box, False, False, 0)

            add_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            self._agent_preset_combo = Gtk.ComboBoxText()
            self._agent_preset_combo.append("__custom__", "+ Custom CLI…")
            for p in PRESET_AGENT_CLIS:
                self._agent_preset_combo.append(p["id"], f"{p['name']} ({p['command']})")
            self._agent_preset_combo.set_active(0)
            self._agent_preset_combo.set_hexpand(True)
            add_btn = Gtk.Button(label="Add CLI")
            add_btn.get_style_context().add_class("btn-primary")
            add_btn.connect("clicked", self._on_add_agent_cli_clicked)
            add_row.pack_start(self._agent_preset_combo, True, True, 0)
            add_row.pack_end(add_btn, False, False, 0)
            cli_card.pack_start(add_row, False, False, 4)
            outer.pack_start(cli_card, False, False, 0)

            # Card 2: Default CLI, OmniRoute & Terminal Window
            cfg_card, grid = self._make_card("Default CLI & Terminal")
            self._agent_default_combo = Gtk.ComboBoxText()
            self._agent_default_combo.set_hexpand(True)
            self._agent_default_combo.connect("changed", self._on_agent_cli_changed)
            self._row(grid, 0, "Default CLI Agent", self._agent_default_combo)

            self.agent_model_entry = Gtk.Entry()
            self.agent_model_entry.set_text(str(ag.get("model", "omni-best-free")))
            self.agent_model_entry.set_hexpand(True)
            self.agent_model_entry.connect("changed", self._on_agent_entry_changed, "model")
            self._row(grid, 1, "Default OmniRoute Model", self.agent_model_entry)

            self.agent_url_entry = Gtk.Entry()
            self.agent_url_entry.set_text(str(ag.get("omniroute_url", "http://127.0.0.1:20128/v1")))
            self.agent_url_entry.set_hexpand(True)
            self.agent_url_entry.connect("changed", self._on_agent_entry_changed, "omniroute_url")
            self._row(grid, 2, "OmniRoute Endpoint URL", self.agent_url_entry)

            w_row, w_slider, _ = self._make_labeled_slider(420, 860, 10, float(ag.get("width", 620)), 0, lambda v: f"{int(round(v))} px")
            w_slider.connect("value-changed", self._on_agent_slider, "width")
            self._row(grid, 3, "Terminal Width", w_row)

            h_row, h_slider, _ = self._make_labeled_slider(360, 680, 10, float(ag.get("height", 560)), 0, lambda v: f"{int(round(v))} px")
            h_slider.connect("value-changed", self._on_agent_slider, "height")
            self._row(grid, 4, "Terminal Height", h_row)

            f_row, f_slider, _ = self._make_labeled_slider(8, 15, 1, float(ag.get("font_size", 10)), 0, lambda v: f"{int(round(v))} pt")
            f_slider.connect("value-changed", self._on_agent_slider, "font_size")
            self._row(grid, 5, "Terminal Font Size", f_row)

            outer.pack_start(cfg_card, False, False, 0)

            act_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            launch_btn = Gtk.Button(label="Launch Default CLI")
            launch_btn.get_style_context().add_class("btn-primary")
            launch_btn.connect("clicked", self._on_launch_agent_now)
            stop_btn = Gtk.Button(label="Stop Agents")
            stop_btn.connect("clicked", self._on_stop_agent_now)
            act_row.pack_start(launch_btn, False, False, 0)
            act_row.pack_start(stop_btn, False, False, 0)
            outer.pack_start(act_row, False, False, 4)

            note = Gtk.Label(
                label="Custom CLIs run directly by default (OmniRoute is NOT started unless enabled per CLI). Zero idle RAM when closed."
            )
            note.set_line_wrap(True)
            note.set_xalign(0.0)
            note.get_style_context().add_class("page-header-sub")
            outer.pack_start(note, False, False, 2)

            self._refresh_agent_cli_ui()
            return outer

        def _refresh_agent_cli_ui(self) -> None:
            for ch in list(self._agent_cli_list_box.get_children()):
                self._agent_cli_list_box.remove(ch)
            clis = get_configured_clis(self.config, only_enabled=False)
            self.config.setdefault("agent", {})["clis"] = clis

            for idx, cli in enumerate(clis):
                row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                sw = Gtk.Switch()
                sw.set_active(bool(cli.get("enabled", True)))
                sw.connect("notify::active", self._on_toggle_agent_cli_enabled, idx)

                info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
                name_lbl = Gtk.Label(label=f"{cli['name']}  ·  {cli['command']}")
                name_lbl.set_xalign(0.0)
                name_lbl.get_style_context().add_class("row-label")
                info.pack_start(name_lbl, False, False, 0)

                badge = Gtk.Label(label="OmniRoute" if cli.get("needs_omniroute") else "Direct")
                badge.get_style_context().add_class("val-badge")

                edit_btn = Gtk.Button(label="Edit")
                edit_btn.connect("clicked", self._on_edit_agent_cli, idx)

                rm_btn = Gtk.Button(label="×")
                rm_btn.set_sensitive(len(clis) > 1)
                rm_btn.connect("clicked", self._on_remove_agent_cli, idx)

                row.pack_start(sw, False, False, 0)
                row.pack_start(info, True, True, 0)
                row.pack_start(badge, False, False, 0)
                row.pack_start(edit_btn, False, False, 0)
                row.pack_end(rm_btn, False, False, 0)
                self._agent_cli_list_box.pack_start(row, False, False, 0)
            self._agent_cli_list_box.show_all()

            prev_loading = self._loading
            self._loading = True
            self._agent_default_combo.remove_all()
            cur_def = str(self.config.get("agent", {}).get("default_cli", "pi"))
            active_idx = 0
            for i, cli in enumerate(clis):
                mode = "+ OmniRoute" if cli.get("needs_omniroute") else "Direct"
                self._agent_default_combo.append(cli["id"], f"{cli['name']} ({mode})")
                if cli["id"] == cur_def:
                    active_idx = i
            self._agent_default_combo.set_active(active_idx)
            self._loading = prev_loading

        def _open_agent_cli_dialog(self, initial: dict[str, Any], edit_idx: int | None = None) -> None:
            dlg = Gtk.Dialog(
                title="Edit CLI Agent" if edit_idx is not None else "Add CLI Agent",
                transient_for=self,
                flags=Gtk.DialogFlags.MODAL,
            )
            dlg.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, Gtk.STOCK_SAVE, Gtk.ResponseType.OK)
            dlg.set_default_size(460, -1)
            area = dlg.get_content_area()
            area.set_border_width(14)
            area.set_spacing(10)

            g = Gtk.Grid(column_spacing=12, row_spacing=8)
            name_e = Gtk.Entry()
            name_e.set_text(str(initial.get("name", "")))
            name_e.set_placeholder_text("e.g. Claude, Codex, Antigravity")
            name_e.set_hexpand(True)
            self._row(g, 0, "Display Name", name_e)

            cmd_e = Gtk.Entry()
            cmd_e.set_text(str(initial.get("command", "")))
            cmd_e.set_placeholder_text("e.g. claude, codex, opencode, goose session")
            cmd_e.set_hexpand(True)
            self._row(g, 1, "Launch Command", cmd_e)

            wd_e = Gtk.Entry()
            wd_e.set_text(str(initial.get("workdir", "")))
            wd_e.set_placeholder_text("Optional working dir (default: ~)")
            wd_e.set_hexpand(True)
            self._row(g, 2, "Working Directory", wd_e)

            omni_cb = Gtk.CheckButton(label="Start OmniRoute automatically before launching this CLI")
            omni_cb.set_active(bool(initial.get("needs_omniroute", False)))
            g.attach(omni_cb, 0, 3, 2, 1)

            env_lbl = Gtk.Label(label="Environment Variables")
            env_lbl.set_xalign(0.0)
            env_lbl.get_style_context().add_class("page-header-sub")
            g.attach(env_lbl, 0, 4, 2, 1)

            env_tv = Gtk.TextView()
            env_tv.set_size_request(-1, 68)
            env_tv.get_buffer().set_text(format_env_lines(initial.get("env")))
            env_sc = Gtk.ScrolledWindow()
            env_sc.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
            env_sc.add(env_tv)
            g.attach(env_sc, 0, 5, 2, 1)

            area.pack_start(g, True, True, 0)
            dlg.show_all()
            resp = dlg.run()
            if resp == Gtk.ResponseType.OK:
                name_val = name_e.get_text().strip()
                cmd_val = cmd_e.get_text().strip()
                if cmd_val:
                    buf = env_tv.get_buffer()
                    env_txt = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)
                    clis = list(get_configured_clis(self.config, only_enabled=False))
                    existing_ids = {c["id"] for i, c in enumerate(clis) if i != edit_idx}
                    cid = str(initial.get("id", "")).strip().lower()
                    if not cid or (edit_idx is None and cid in existing_ids):
                        cid = slugify_cli_id(name_val or cmd_val.split()[0], existing_ids)
                    entry = {
                        "id": cid,
                        "name": name_val or cid.title(),
                        "command": cmd_val,
                        "needs_omniroute": bool(omni_cb.get_active()),
                        "workdir": wd_e.get_text().strip(),
                        "env": parse_env_lines(env_txt),
                        "enabled": bool(initial.get("enabled", True)),
                    }
                    if edit_idx is not None and 0 <= edit_idx < len(clis):
                        clis[edit_idx] = entry
                    else:
                        clis.append(entry)
                    self.config.setdefault("agent", {})["clis"] = clis
                    self._commit()
                    self._refresh_agent_cli_ui()
            dlg.destroy()

        def _on_add_agent_cli_clicked(self, *_args: Any) -> None:
            pid = self._agent_preset_combo.get_active_id() or "__custom__"
            preset = next((dict(p, env=dict(p["env"])) for p in PRESET_AGENT_CLIS if p["id"] == pid), None)
            initial = preset or {"id": "", "name": "", "command": "", "needs_omniroute": False, "workdir": "", "env": {}, "enabled": True}
            self._open_agent_cli_dialog(initial, edit_idx=None)

        def _on_edit_agent_cli(self, _btn: Gtk.Button, idx: int) -> None:
            clis = get_configured_clis(self.config, only_enabled=False)
            if 0 <= idx < len(clis):
                self._open_agent_cli_dialog(clis[idx], edit_idx=idx)

        def _on_toggle_agent_cli_enabled(self, sw: Gtk.Switch, _pspec: Any, idx: int) -> None:
            clis = list(get_configured_clis(self.config, only_enabled=False))
            if 0 <= idx < len(clis):
                clis[idx]["enabled"] = bool(sw.get_active())
                self.config.setdefault("agent", {})["clis"] = clis
                self._commit()

        def _on_remove_agent_cli(self, _btn: Gtk.Button, idx: int) -> None:
            clis = list(get_configured_clis(self.config, only_enabled=False))
            if len(clis) <= 1 or not (0 <= idx < len(clis)):
                return
            removed = clis.pop(idx)
            ag = self.config.setdefault("agent", {})
            ag["clis"] = clis
            if ag.get("default_cli") == removed["id"]:
                ag["default_cli"] = clis[0]["id"]
            self._commit()
            self._refresh_agent_cli_ui()


        def _build_diary_tab(self) -> Gtk.Widget:
            from .modules.diary import get_configured_vault_dirs

            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            box.set_border_width(12)
            dy = self.config.setdefault(
                "diary",
                {
                    "vault_dir": "",
                    "vault_dirs": [],
                    "active_vault_dir": "",
                    "anchor": "right",
                    "width": 420,
                    "height": 260,
                    "magnetic_snap": True,
                    "pos_rx": 1.0,
                    "pos_ry": 0.5,
                },
            )
            dy["vault_dirs"] = get_configured_vault_dirs(dy)

            grid = Gtk.Grid(column_spacing=14, row_spacing=10)

            path_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            self.diary_vault_entry = Gtk.Entry()
            self.diary_vault_entry.set_placeholder_text("/path/to/ObsidianVault/Daily")
            self.diary_vault_entry.set_hexpand(True)
            browse_btn = Gtk.Button(label="Browse…")
            browse_btn.connect("clicked", self._on_diary_browse)
            add_btn = Gtk.Button(label="Add")
            add_btn.connect("clicked", self._on_diary_add_folder)
            path_row.pack_start(self.diary_vault_entry, True, True, 0)
            path_row.pack_start(browse_btn, False, False, 0)
            path_row.pack_start(add_btn, False, False, 0)
            self._row(grid, 0, "Add Diary Folder", path_row)

            self.diary_folders_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            self._rebuild_diary_folders_list()
            self._row(grid, 1, "Saved Folders", self.diary_folders_box)

            snap_sw = Gtk.Switch()
            snap_sw.set_active(bool(dy.get("magnetic_snap", True)))
            snap_sw.set_halign(Gtk.Align.START)
            snap_sw.connect("notify::active", self._on_diary_snap_switch)
            self._row(grid, 2, "Magnetic 8-Zone Snap", snap_sw)

            w_slider = self._make_slider(320, 680, 10, float(dy.get("width", 420)), digits=0)
            w_slider.connect("value-changed", self._on_diary_slider, "width")
            self._row(grid, 3, "Overlay Width (px)", w_slider)

            h_slider = self._make_slider(180, 520, 10, float(dy.get("height", 260)), digits=0)
            h_slider.connect("value-changed", self._on_diary_slider, "height")
            self._row(grid, 4, "Overlay Height (px)", h_slider)

            box.pack_start(grid, False, False, 0)

            act_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            open_btn = Gtk.Button(label="Open Diary Overlay Now")
            open_btn.connect("clicked", self._on_open_diary_now)
            act_row.pack_start(open_btn, False, False, 0)
            bind_d_btn = Gtk.Button(label="Bind Ctrl+Shift+D")
            bind_d_btn.connect("clicked", self._on_bind_xfce_shortcut, "<Primary><Shift>d", str(Path.home() / ".local/bin/dashboard-diary --toggle"))
            act_row.pack_start(bind_d_btn, False, False, 0)
            box.pack_start(act_row, False, False, 6)

            bin_path = Path.home() / ".local/bin/dashboard-diary"
            note = Gtk.Label(
                label=(
                    f"Standalone quick-capture overlay (0 MB idle RAM, zero polling). "
                    f"Bind any Xfce Keyboard Shortcut to:\n{bin_path} --toggle\n"
                    f"Enter saves & stays open · Shift+Enter newline · Ctrl+Enter or shortcut saves & closes · Esc dismisses."
                )
            )
            note.set_line_wrap(True)
            note.set_selectable(True)
            note.set_xalign(0.0)
            box.pack_start(note, False, False, 2)
            return box

        def _rebuild_diary_folders_list(self) -> None:
            for ch in list(self.diary_folders_box.get_children()):
                self.diary_folders_box.remove(ch)
                ch.destroy()
            dy = self.config.setdefault("diary", {})
            folders = list(dy.get("vault_dirs", []))
            if not folders:
                empty = Gtk.Label(label="No folders saved yet — browse and click Add.")
                empty.set_xalign(0.0)
                self.diary_folders_box.pack_start(empty, False, False, 0)
            else:
                for fpath in folders:
                    row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                    lbl = Gtk.Label(label=fpath)
                    lbl.set_xalign(0.0)
                    lbl.set_ellipsize(Pango.EllipsizeMode.START)
                    lbl.set_tooltip_text(fpath)
                    rm_btn = Gtk.Button(label="×")
                    rm_btn.set_tooltip_text(f"Remove {fpath}")
                    rm_btn.connect("clicked", self._on_diary_remove_folder, fpath)
                    row.pack_start(lbl, True, True, 0)
                    row.pack_end(rm_btn, False, False, 0)
                    self.diary_folders_box.pack_start(row, False, False, 0)
            self.diary_folders_box.show_all()

        def _on_diary_browse(self, *_args: Any) -> None:
            dlg = Gtk.FileChooserDialog(
                title="Select Obsidian Daily Diary Folder",
                parent=self,
                action=Gtk.FileChooserAction.SELECT_FOLDER,
            )
            dlg.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, Gtk.STOCK_OPEN, Gtk.ResponseType.OK)
            cur = self.diary_vault_entry.get_text().strip()
            if cur and Path(cur).expanduser().is_dir():
                dlg.set_current_folder(str(Path(cur).expanduser()))
            if dlg.run() == Gtk.ResponseType.OK:
                chosen = dlg.get_filename()
                if chosen:
                    self.diary_vault_entry.set_text(chosen)
                    self._on_diary_add_folder()
            dlg.destroy()

        def _on_diary_add_folder(self, *_args: Any) -> None:
            path_str = self.diary_vault_entry.get_text().strip()
            if not path_str:
                return
            dy = self.config.setdefault("diary", {})
            folders = list(dy.get("vault_dirs", []))
            if path_str not in folders:
                folders.append(path_str)
            dy["vault_dirs"] = folders
            if not dy.get("active_vault_dir"):
                dy["active_vault_dir"] = path_str
            dy["vault_dir"] = dy["active_vault_dir"]
            self.diary_vault_entry.set_text("")
            self._rebuild_diary_folders_list()
            self._commit(debounce_ms=75)

        def _on_diary_remove_folder(self, _btn: Gtk.Button, target: str) -> None:
            dy = self.config.setdefault("diary", {})
            folders = [f for f in dy.get("vault_dirs", []) if f != target]
            dy["vault_dirs"] = folders
            if dy.get("active_vault_dir") == target:
                dy["active_vault_dir"] = folders[0] if folders else ""
            dy["vault_dir"] = dy.get("active_vault_dir", "")
            self._rebuild_diary_folders_list()
            self._commit(debounce_ms=75)

        def _on_diary_snap_switch(self, sw: Gtk.Switch, _pspec: Any) -> None:
            self.config.setdefault("diary", {})["magnetic_snap"] = bool(sw.get_active())
            self._commit(debounce_ms=75)

        def _on_diary_slider(self, scale: Gtk.Scale, key: str) -> None:
            self.config.setdefault("diary", {})[key] = int(scale.get_value())
            self._commit(debounce_ms=75)

        def _on_open_diary_now(self, *_args: Any) -> None:
            bin_p = Path.home() / ".local/bin/dashboard-diary"
            if not bin_p.exists():
                try:
                    bin_p.parent.mkdir(parents=True, exist_ok=True)
                    app_home = paths.app_home or (Path.home() / ".local/share/desktop-dashboard-app")
                    bin_p.write_text(
                        f'#!/usr/bin/env bash\nexec env PYTHONPATH="{app_home}" python3 -OO -m dashboard.diary_overlay "$@"\n',
                        encoding="utf-8",
                    )
                    bin_p.chmod(0o755)
                except OSError:
                    pass
            if bin_p.exists():
                subprocess.Popen([str(bin_p)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)



        def _on_bind_xfce_shortcut(self, btn: Gtk.Button, accel: str, cmd: str) -> None:
            if not shutil.which("xfconf-query"):
                btn.set_label("xfconf-query not found")
                return
            try:
                subprocess.run(
                    [
                        "xfconf-query",
                        "-c", "xfce4-keyboard-shortcuts",
                        "-p", f"/commands/custom/{accel}",
                        "-n", "-t", "string", "-s", cmd,
                    ],
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=10,
                )
                btn.set_label("Shortcut Bound ✓")
            except (OSError, subprocess.SubprocessError):
                btn.set_label("Bind failed")

        def _build_study_tab(self) -> Gtk.Widget:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            box.set_border_width(12)
            st = self.config.setdefault("study", {})

            grid = Gtk.Grid(column_spacing=12, row_spacing=8)

            sched_sw = Gtk.Switch()
            sched_sw.set_active(bool(st.get("schedule_enabled", True)))
            sched_sw.set_halign(Gtk.Align.START)
            sched_sw.connect("notify::active", self._on_study_sched_switch)
            self._row(grid, 0, "Weekly Focus Schedule", sched_sw)

            self.study_apps_entry = Gtk.Entry()
            self.study_apps_entry.set_text(", ".join(st.get("allowed_apps", [])))
            self.study_apps_entry.set_hexpand(True)
            self.study_apps_entry.connect("activate", self._on_study_save_lists)
            self._row(grid, 1, "Allowed Apps", self.study_apps_entry)

            self.study_yt_entry = Gtk.Entry()
            self.study_yt_entry.set_text(", ".join(st.get("youtube_whitelist", [])))
            self.study_yt_entry.set_hexpand(True)
            self.study_yt_entry.connect("activate", self._on_study_save_lists)
            self._row(grid, 2, "YouTube Study Keywords", self.study_yt_entry)

            save_lists_btn = Gtk.Button(label="Save Allowed Apps & Keywords")
            save_lists_btn.connect("clicked", self._on_study_save_lists)
            self._row(grid, 3, "", save_lists_btn)

            box.pack_start(grid, False, False, 0)

            act_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            open_btn = Gtk.Button(label="Open Study & Focus Overlay")
            open_btn.connect("clicked", self._on_open_study_now)
            bind_s_btn = Gtk.Button(label="Bind Ctrl+Shift+S")
            bind_s_btn.connect(
                "clicked",
                self._on_bind_xfce_shortcut,
                "<Primary><Shift>s",
                str(Path.home() / ".local/bin/dashboard-study --toggle"),
            )
            act_row.pack_start(open_btn, False, False, 0)
            act_row.pack_start(bind_s_btn, False, False, 0)
            box.pack_start(act_row, False, False, 6)

            bin_p = Path.home() / ".local/bin/dashboard-study"
            vm_path = Path.home() / ".config/desktop-dashboard/brave_study_lock.user.js"
            note = Gtk.Label(
                label=(
                    f"Shortcut command: {bin_p} --toggle\n"
                    f"Brave Violentmonkey userscript: {vm_path}\n"
                    f"Syncs live weekly hours via http://127.0.0.1:{int(st.get('sync_port', 17420))}/study-status."
                )
            )
            note.set_line_wrap(True)
            note.set_selectable(True)
            note.set_xalign(0.0)
            box.pack_start(note, False, False, 2)

            # Optional Study Mode Intermission Video Plugin section
            sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
            box.pack_start(sep, False, False, 4)

            im_hdr = Gtk.Label(label="OPTIONAL: STUDY BREAK INTERMISSION CLIPS")
            im_hdr.set_xalign(0.0)
            box.pack_start(im_hdr, False, False, 0)

            from .modules.intermission_ctl import get_intermission_status

            im_cfg = st.setdefault("intermission", {})
            im_stat = get_intermission_status()

            im_grid = Gtk.Grid(column_spacing=12, row_spacing=8)

            self._im_enable_sw = Gtk.Switch()
            self._im_enable_sw.set_active(bool(im_stat["service_active"] or im_cfg.get("enabled", False)))
            self._im_enable_sw.set_halign(Gtk.Align.START)
            self._im_enable_sw.connect("notify::active", self._on_intermission_toggle)
            self._row(im_grid, 0, "Enable Intermission Service", self._im_enable_sw)

            start_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            pick_start_btn = Gtk.Button(label="Choose Break Start Clip…")
            pick_start_btn.connect("clicked", self._on_pick_intermission_clip, "start")
            test_start_btn = Gtk.Button(label="▶ Test Start")
            test_start_btn.connect("clicked", self._on_test_intermission_clip, "start")
            self._im_start_lbl = Gtk.Label(label="Ready" if im_stat["start_clip_ready"] else "Not set")
            start_row.pack_start(pick_start_btn, False, False, 0)
            start_row.pack_start(test_start_btn, False, False, 0)
            start_row.pack_start(self._im_start_lbl, False, False, 4)
            self._row(im_grid, 1, "Break Start Video", start_row)

            end_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            pick_end_btn = Gtk.Button(label="Choose Break End Clip…")
            pick_end_btn.connect("clicked", self._on_pick_intermission_clip, "end")
            test_end_btn = Gtk.Button(label="▶ Test End")
            test_end_btn.connect("clicked", self._on_test_intermission_clip, "end")
            self._im_end_lbl = Gtk.Label(label="Ready" if im_stat["end_clip_ready"] else "Not set")
            end_row.pack_start(pick_end_btn, False, False, 0)
            end_row.pack_start(test_end_btn, False, False, 0)
            end_row.pack_start(self._im_end_lbl, False, False, 4)
            self._row(im_grid, 2, "Break End Video", end_row)

            self._im_vol_slider = self._make_slider(0, 200, 5, float(im_cfg.get("volume", 125)), digits=0)
            self._im_vol_slider.connect("value-changed", self._on_intermission_volume)
            self._row(im_grid, 3, "Clip Volume (%)", self._im_vol_slider)

            box.pack_start(im_grid, False, False, 0)

            player_txt = im_stat["player"] or "none detected (install mpv)"
            self._im_status_lbl = Gtk.Label(
                label=f"Player: {player_txt} · Clips folder: {im_stat['install_dir']}"
            )
            self._im_status_lbl.set_line_wrap(True)
            self._im_status_lbl.set_xalign(0.0)
            box.pack_start(self._im_status_lbl, False, False, 2)
            return box

        def _on_intermission_toggle(self, sw: Gtk.Switch, _pspec: Any) -> None:
            from .modules.intermission_ctl import set_intermission_enabled

            enabled = bool(sw.get_active())
            vol = int(self._im_vol_slider.get_value()) if hasattr(self, "_im_vol_slider") else 125
            st = self.config.setdefault("study", {})
            im_cfg = st.setdefault("intermission", {})
            im_cfg["enabled"] = enabled
            im_cfg["volume"] = vol
            if enabled:
                allowed = st.setdefault("allowed_apps", [])
                lower_set = {str(x).lower() for x in allowed}
                for p in ("mpv", "vlc", "ffplay"):
                    if p not in lower_set:
                        allowed.append(p)
                if hasattr(self, "study_apps_entry"):
                    self.study_apps_entry.set_text(", ".join(allowed))
            self._commit(debounce_ms=50)
            res = set_intermission_enabled(enabled, volume=vol)
            if res.get("ok"):
                self._im_status_lbl.set_text(str(res.get("message") or "Updated."))
            else:
                self._im_status_lbl.set_text(str(res.get("error") or "Failed to update service."))

        def _on_intermission_volume(self, scale: Gtk.Scale) -> None:
            from .modules.intermission_ctl import set_intermission_enabled

            vol = int(scale.get_value())
            im_cfg = self.config.setdefault("study", {}).setdefault("intermission", {})
            im_cfg["volume"] = vol
            self._commit(debounce_ms=120)
            if self._im_enable_sw.get_active():
                set_intermission_enabled(True, volume=vol)

        def _on_pick_intermission_clip(self, _btn: Gtk.Button, kind: str) -> None:
            from .modules.intermission_ctl import install_clip_file

            dlg = Gtk.FileChooserDialog(
                title=f"Select Break {'Start' if kind == 'start' else 'End'} Video Clip",
                parent=self,
                action=Gtk.FileChooserAction.OPEN,
            )
            dlg.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, Gtk.STOCK_OPEN, Gtk.ResponseType.OK)
            flt = Gtk.FileFilter()
            flt.set_name("Video files (*.mp4, *.webm, *.mkv, *.mov)")
            for pat in ("*.mp4", "*.webm", "*.mkv", "*.mov", "*.MP4", "*.WEBM", "*.MKV", "*.MOV"):
                flt.add_pattern(pat)
            dlg.add_filter(flt)
            if dlg.run() == Gtk.ResponseType.OK:
                chosen = dlg.get_filename() or ""
                if chosen:
                    res = install_clip_file(chosen, kind)
                    if res.get("ok"):
                        if kind == "start":
                            self._im_start_lbl.set_text("Ready")
                        else:
                            self._im_end_lbl.set_text("Ready")
                        self._im_status_lbl.set_text(f"Installed {kind} clip -> {res['dest']}")
                    else:
                        self._im_status_lbl.set_text(str(res.get("error") or "Failed to copy clip."))
            dlg.destroy()

        def _on_test_intermission_clip(self, _btn: Gtk.Button, kind: str) -> None:
            from .modules.intermission_ctl import preview_intermission_clip

            vol = int(self._im_vol_slider.get_value()) if hasattr(self, "_im_vol_slider") else 125
            res = preview_intermission_clip(kind, volume=vol)
            if res.get("ok"):
                self._im_status_lbl.set_text(f"Previewing {kind} clip…")
            else:
                self._im_status_lbl.set_text(str(res.get("error") or "Could not preview clip."))

        def _on_study_sched_switch(self, sw: Gtk.Switch, _pspec: Any) -> None:
            self.config.setdefault("study", {})["schedule_enabled"] = bool(sw.get_active())
            self._commit(debounce_ms=75)

        def _on_study_save_lists(self, *_args: Any) -> None:
            st = self.config.setdefault("study", {})
            apps = [x.strip().lower() for x in self.study_apps_entry.get_text().split(",") if x.strip()]
            kws = [x.strip().lower() for x in self.study_yt_entry.get_text().split(",") if x.strip()]
            if apps:
                st["allowed_apps"] = apps
            if kws:
                st["youtube_whitelist"] = kws
            self._commit(debounce_ms=50)

        def _on_open_study_now(self, *_args: Any) -> None:
            bin_p = Path.home() / ".local/bin/dashboard-study"
            if bin_p.exists():
                subprocess.Popen([str(bin_p)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)

        def _ensure_cust(self) -> dict[str, Any]:
            cust = self.config.setdefault("customization", {})
            if not isinstance(cust, dict):
                cust = {}
                self.config["customization"] = cust
            return cust

        def _build_fx_physics_tab(self) -> Gtk.Widget:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            cust = self._ensure_cust()
            t3d = cust.setdefault("tilt_3d", {})
            jelly = cust.setdefault("jelly_physics", {})
            water = cust.setdefault("water_ripples", {})

            # Card 1: Performance Tier & Low-Spec Safety
            c_perf, g_perf = self._make_card("Performance")
            prof_combo = Gtk.ComboBoxText()
            profiles = [
                ("low_spec", "Low-Spec Safe (Zero Heavy FX)"),
                ("balanced", "Balanced Studio (30 FPS Cap)"),
                ("high_end", "High-End Workstation (60 FPS Cap)"),
            ]
            cur_prof = str(cust.get("performance_profile", "low_spec"))
            for idx, (pid, plabel) in enumerate(profiles):
                prof_combo.append(pid, plabel)
                if pid == cur_prof:
                    prof_combo.set_active(idx)
            if prof_combo.get_active() < 0:
                prof_combo.set_active(0)

            fps_row, fps_sc, _ = self._make_labeled_slider(
                12, 60, 2, float(cust.get("fps_cap", 30)), 0, lambda v: f"{int(v)} fps"
            )
            auto_pause_sw = Gtk.Switch()
            auto_pause_sw.set_active(bool(cust.get("auto_pause_fullscreen", True)))
            auto_pause_sw.set_halign(Gtk.Align.START)

            kill_fx_btn = Gtk.Button(label="Disable All FX")

            # Card 2 switches referenced by _on_prof_changed
            t3d_sw = Gtk.Switch()
            j_sw = Gtk.Switch()
            w_sw = Gtk.Switch()

            def _on_prof_changed(cb: Gtk.ComboBoxText) -> None:
                pid = cb.get_active_id() or "low_spec"
                cust["performance_profile"] = pid
                if pid == "low_spec":
                    fps_sc.set_value(24)
                    t3d["enabled"] = False
                    jelly["enabled"] = False
                    water["enabled"] = False
                    cust.setdefault("backdrop_fx", {})["type"] = "none"
                    cust.setdefault("media_backdrop", {})["enabled"] = False
                    cust.setdefault("sticker_overlay", {})["enabled"] = False
                    t3d_sw.set_active(False)
                    j_sw.set_active(False)
                    w_sw.set_active(False)
                elif pid == "balanced":
                    fps_sc.set_value(30)
                else:
                    fps_sc.set_value(60)
                cust["fps_cap"] = int(fps_sc.get_value())
                self._commit()

            prof_combo.connect("changed", _on_prof_changed)
            fps_sc.connect("value-changed", lambda sc: (cust.__setitem__("fps_cap", int(sc.get_value())), self._commit(debounce_ms=80)))
            auto_pause_sw.connect("notify::active", lambda sw, _p: (cust.__setitem__("auto_pause_fullscreen", sw.get_active()), self._commit()))
            kill_fx_btn.connect("clicked", lambda *_: prof_combo.set_active_id("low_spec"))

            self._row(g_perf, 0, "Hardware Preset", prof_combo)
            self._row(g_perf, 1, "FX Frame Rate Cap", fps_row)
            self._row(g_perf, 2, "Auto-Pause on Fullscreen", auto_pause_sw)
            self._row(g_perf, 3, "Instant Safety Reset", kill_fx_btn)
            box.pack_start(c_perf, False, False, 0)

            # Card 2: 3D Perspective & Parallax Card
            c_3d, g_3d = self._make_card("3D Perspective")
            t3d_sw.set_active(bool(t3d.get("enabled", False)))
            t3d_sw.set_halign(Gtk.Align.START)
            t3d_sw.connect("notify::active", lambda sw, _p: (t3d.__setitem__("enabled", sw.get_active()), self._commit()))

            mode_cb = Gtk.ComboBoxText()
            modes = [("cursor_tilt", "Cursor 3D Tilt"), ("ambient_float", "Ambient 3D Levitation"), ("fixed_angle", "Fixed 3D Showcase Angle")]
            cur_mode = str(t3d.get("mode", "cursor_tilt"))
            for i, (mid, mlbl) in enumerate(modes):
                mode_cb.append(mid, mlbl)
                if mid == cur_mode:
                    mode_cb.set_active(i)
            if mode_cb.get_active() < 0:
                mode_cb.set_active(0)
            mode_cb.connect("changed", lambda cb: (t3d.__setitem__("mode", cb.get_active_id() or "cursor_tilt"), self._commit()))

            tilt_row, tilt_sc, _ = self._make_labeled_slider(0, 35, 1, float(t3d.get("max_tilt_deg", 14)), 0, lambda v: f"{int(v)}°")
            tilt_sc.connect("value-changed", lambda sc: (t3d.__setitem__("max_tilt_deg", float(sc.get_value())), self._commit(debounce_ms=80)))

            depth_row, depth_sc, _ = self._make_labeled_slider(0, 28, 1, float(t3d.get("depth_px", 10)), 0, lambda v: f"{int(v)} px")
            depth_sc.connect("value-changed", lambda sc: (t3d.__setitem__("depth_px", float(sc.get_value())), self._commit(debounce_ms=80)))

            sh_row, sh_sc, _ = self._make_labeled_slider(0, 30, 1, float(t3d.get("shadow_elevation", 14)), 0, lambda v: f"{int(v)} px")
            sh_sc.connect("value-changed", lambda sc: (t3d.__setitem__("shadow_elevation", float(sc.get_value())), self._commit(debounce_ms=80)))

            glare_sw = Gtk.Switch()
            glare_sw.set_active(bool(t3d.get("specular_glare", True)))
            glare_sw.set_halign(Gtk.Align.START)
            glare_sw.connect("notify::active", lambda sw, _p: (t3d.__setitem__("specular_glare", sw.get_active()), self._commit()))

            glare_row, glare_sc, _ = self._make_labeled_slider(0.0, 0.8, 0.02, float(t3d.get("glare_intensity", 0.22)), 2, lambda v: f"{int(v*100)}%")
            glare_sc.connect("value-changed", lambda sc: (t3d.__setitem__("glare_intensity", round(float(sc.get_value()), 2)), self._commit(debounce_ms=80)))

            self._row(g_3d, 0, "Enable 3D Card Mode", t3d_sw)
            self._row(g_3d, 1, "3D Motion Mode", mode_cb)
            self._row(g_3d, 2, "Max Tilt Angle", tilt_row)
            self._row(g_3d, 3, "3D Extruded Depth", depth_row)
            self._row(g_3d, 4, "Parallax Drop Shadow", sh_row)
            self._row(g_3d, 5, "Holographic Specular Glare", glare_sw)
            self._row(g_3d, 6, "Glare Intensity", glare_row)
            box.pack_start(c_3d, False, False, 0)

            # Card 3: Click Jelly / Wobbly Spring Physics
            c_jelly, g_jelly = self._make_card("Click Jelly")
            j_sw.set_active(bool(jelly.get("enabled", False)))
            j_sw.set_halign(Gtk.Align.START)
            j_sw.connect("notify::active", lambda sw, _p: (jelly.__setitem__("enabled", sw.get_active()), self._commit()))

            jk_row, jk_sc, _ = self._make_labeled_slider(60, 500, 10, float(jelly.get("stiffness", 240)), 0, lambda v: f"{int(v)}")
            jk_sc.connect("value-changed", lambda sc: (jelly.__setitem__("stiffness", float(sc.get_value())), self._commit(debounce_ms=80)))

            jd_row, jd_sc, _ = self._make_labeled_slider(2, 30, 0.5, float(jelly.get("damping", 9.5)), 1, lambda v: f"{v:.1f}")
            jd_sc.connect("value-changed", lambda sc: (jelly.__setitem__("damping", round(float(sc.get_value()), 1)), self._commit(debounce_ms=80)))

            ja_row, ja_sc, _ = self._make_labeled_slider(0.03, 0.30, 0.01, float(jelly.get("amplitude", 0.12)), 2, lambda v: f"{int(v*100)}%")
            ja_sc.connect("value-changed", lambda sc: (jelly.__setitem__("amplitude", round(float(sc.get_value()), 2)), self._commit(debounce_ms=80)))

            jr_sw = Gtk.Switch()
            jr_sw.set_active(bool(jelly.get("ripple_rings", True)))
            jr_sw.set_halign(Gtk.Align.START)
            jr_sw.connect("notify::active", lambda sw, _p: (jelly.__setitem__("ripple_rings", sw.get_active()), self._commit()))

            self._row(g_jelly, 0, "Enable Jelly Click Physics", j_sw)
            self._row(g_jelly, 1, "Spring Stiffness (k)", jk_row)
            self._row(g_jelly, 2, "Friction Damping (c)", jd_row)
            self._row(g_jelly, 3, "Squash Amplitude", ja_row)
            self._row(g_jelly, 4, "Elastic Impact Rings", jr_sw)
            box.pack_start(c_jelly, False, False, 0)

            # Card 4: Mouse Water Ripples & Underwater Caustics
            c_water, g_water = self._make_card("Water Ripples")
            w_sw.set_active(bool(water.get("enabled", False)))
            w_sw.set_halign(Gtk.Align.START)
            w_sw.connect("notify::active", lambda sw, _p: (water.__setitem__("enabled", sw.get_active()), self._commit()))

            ws_row, ws_sc, _ = self._make_labeled_slider(0.2, 1.8, 0.05, float(water.get("ripple_strength", 0.75)), 2, lambda v: f"{int(v*100)}%")
            ws_sc.connect("value-changed", lambda sc: (water.__setitem__("ripple_strength", round(float(sc.get_value()), 2)), self._commit(debounce_ms=80)))

            wsp_row, wsp_sc, _ = self._make_labeled_slider(0.4, 2.5, 0.1, float(water.get("wave_speed", 1.0)), 1, lambda v: f"{v:.1f}x")
            wsp_sc.connect("value-changed", lambda sc: (water.__setitem__("wave_speed", round(float(sc.get_value()), 1)), self._commit(debounce_ms=80)))

            wd_row, wd_sc, _ = self._make_labeled_slider(0.4, 2.2, 0.1, float(water.get("wake_density", 1.0)), 1, lambda v: f"{v:.1f}x")
            wd_sc.connect("value-changed", lambda sc: (water.__setitem__("wake_density", round(float(sc.get_value()), 1)), self._commit(debounce_ms=80)))

            wc_sw = Gtk.Switch()
            wc_sw.set_active(bool(water.get("caustics", False)))
            wc_sw.set_halign(Gtk.Align.START)
            wc_sw.connect("notify::active", lambda sw, _p: (water.__setitem__("caustics", sw.get_active()), self._commit()))

            wt_ent = Gtk.Entry()
            wt_ent.set_placeholder_text("Auto (Theme Accent) or #38BDF8")
            wt_ent.set_text(str(water.get("tint_color", "")))
            wt_ent.connect("changed", lambda e: (water.__setitem__("tint_color", e.get_text().strip()), self._commit(debounce_ms=200)))

            self._row(g_water, 0, "Enable Water Ripples", w_sw)
            self._row(g_water, 1, "Ripple Strength", ws_row)
            self._row(g_water, 2, "Wave Propagation Speed", wsp_row)
            self._row(g_water, 3, "Mouse Wake Density", wd_row)
            self._row(g_water, 4, "Ambient Underwater Caustics", wc_sw)
            self._row(g_water, 5, "Water Tint", wt_ent)
            box.pack_start(c_water, False, False, 0)

            return box

        def _build_fx_media_tab(self) -> Gtk.Widget:
            import shutil as _shutil
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            cust = self._ensure_cust()
            bgfx = cust.setdefault("backdrop_fx", {})
            media = cust.setdefault("media_backdrop", {})
            sticker = cust.setdefault("sticker_overlay", {})

            # Card 1: Procedural Live Backdrop Shaders
            c_bg, g_bg = self._make_card("Procedural Backdrop")
            fx_cb = Gtk.ComboBoxText()
            cur_fx = str(bgfx.get("type", "none"))
            for i, (fid, flbl) in enumerate(PROCEDURAL_BACKDROPS):
                fx_cb.append(fid, flbl)
                if fid == cur_fx:
                    fx_cb.set_active(i)
            if fx_cb.get_active() < 0:
                fx_cb.set_active(0)
            fx_cb.connect("changed", lambda cb: (bgfx.__setitem__("type", cb.get_active_id() or "none"), self._commit()))

            spd_row, spd_sc, _ = self._make_labeled_slider(0.2, 3.0, 0.1, float(bgfx.get("speed", 1.0)), 1, lambda v: f"{v:.1f}x")
            spd_sc.connect("value-changed", lambda sc: (bgfx.__setitem__("speed", round(float(sc.get_value()), 1)), self._commit(debounce_ms=80)))

            op_row, op_sc, _ = self._make_labeled_slider(0.1, 1.0, 0.05, float(bgfx.get("opacity", 0.55)), 2, lambda v: f"{int(v*100)}%")
            op_sc.connect("value-changed", lambda sc: (bgfx.__setitem__("opacity", round(float(sc.get_value()), 2)), self._commit(debounce_ms=80)))

            den_row, den_sc, _ = self._make_labeled_slider(0.3, 1.0, 0.05, float(bgfx.get("density", 0.8)), 2, lambda v: f"{int(v*100)}%")
            den_sc.connect("value-changed", lambda sc: (bgfx.__setitem__("density", round(float(sc.get_value()), 2)), self._commit(debounce_ms=80)))

            bgc_ent = Gtk.Entry()
            bgc_ent.set_placeholder_text("Auto (Theme Accent) or #A855F7")
            bgc_ent.set_text(str(bgfx.get("custom_color", "")))
            bgc_ent.connect("changed", lambda e: (bgfx.__setitem__("custom_color", e.get_text().strip()), self._commit(debounce_ms=200)))

            self._row(g_bg, 0, "Backdrop Effect", fx_cb)
            self._row(g_bg, 1, "Animation Speed", spd_row)
            self._row(g_bg, 2, "Effect Opacity", op_row)
            self._row(g_bg, 3, "Particle / Layer Density", den_row)
            self._row(g_bg, 4, "Custom Color Override", bgc_ent)
            box.pack_start(c_bg, False, False, 0)

            # Card 2: Custom Image / Animated GIF / Looping Video Behind Widget
            c_med, g_med = self._make_card("Media Backdrop")
            m_sw = Gtk.Switch()
            m_sw.set_active(bool(media.get("enabled", False)))
            m_sw.set_halign(Gtk.Align.START)
            m_sw.connect("notify::active", lambda sw, _p: (media.__setitem__("enabled", sw.get_active()), self._commit()))

            m_path_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            m_ent = Gtk.Entry()
            m_ent.set_placeholder_text("Path to .png, .jpg, .gif, .webp, .mp4, or .webm")
            m_ent.set_text(str(media.get("path", "")))
            m_ent.connect("changed", lambda e: (media.__setitem__("path", e.get_text().strip()), self._commit(debounce_ms=200)))
            m_browse = Gtk.Button(label="Browse…")
            m_clear = Gtk.Button(label="Clear")

            def _pick_media(_btn: Gtk.Button) -> None:
                dlg = Gtk.FileChooserDialog(
                    title="Choose Backdrop Image, GIF, or Video",
                    transient_for=self,
                    action=Gtk.FileChooserAction.OPEN,
                )
                dlg.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, Gtk.STOCK_OPEN, Gtk.ResponseType.OK)
                flt = Gtk.FileFilter()
                flt.set_name("Media (PNG, JPG, GIF, WebP, MP4, WebM, MKV)")
                for pat in ("*.png", "*.jpg", "*.jpeg", "*.gif", "*.webp", "*.mp4", "*.webm", "*.mkv", "*.mov"):
                    flt.add_pattern(pat)
                dlg.add_filter(flt)
                if dlg.run() == Gtk.ResponseType.OK:
                    fname = dlg.get_filename() or ""
                    m_ent.set_text(fname)
                    media["path"] = fname
                    if fname and not m_sw.get_active():
                        m_sw.set_active(True)
                    self._commit()
                dlg.destroy()

            m_browse.connect("clicked", _pick_media)
            m_clear.connect("clicked", lambda *_: (m_ent.set_text(""), media.__setitem__("path", ""), m_sw.set_active(False), self._commit()))
            m_path_box.pack_start(m_ent, True, True, 0)
            m_path_box.pack_start(m_browse, False, False, 0)
            m_path_box.pack_start(m_clear, False, False, 0)

            fit_cb = Gtk.ComboBoxText()
            for i, (fid, flbl) in enumerate([("cover", "Cover (Fill Card)"), ("contain", "Contain (Fit Inside)"), ("stretch", "Stretch")]):
                fit_cb.append(fid, flbl)
                if fid == str(media.get("fit_mode", "cover")):
                    fit_cb.set_active(i)
            if fit_cb.get_active() < 0:
                fit_cb.set_active(0)
            fit_cb.connect("changed", lambda cb: (media.__setitem__("fit_mode", cb.get_active_id() or "cover"), self._commit()))

            mop_row, mop_sc, _ = self._make_labeled_slider(0.05, 1.0, 0.05, float(media.get("opacity", 0.55)), 2, lambda v: f"{int(v*100)}%")
            mop_sc.connect("value-changed", lambda sc: (media.__setitem__("opacity", round(float(sc.get_value()), 2)), self._commit(debounce_ms=80)))

            mpar_row, mpar_sc, _ = self._make_labeled_slider(0, 24, 1, float(media.get("parallax_px", 0)), 0, lambda v: f"{int(v)} px")
            mpar_sc.connect("value-changed", lambda sc: (media.__setitem__("parallax_px", float(sc.get_value())), self._commit(debounce_ms=80)))

            vfps_row, vfps_sc, _ = self._make_labeled_slider(10, 30, 2, float(media.get("video_fps", 24)), 0, lambda v: f"{int(v)} fps")
            vfps_sc.connect("value-changed", lambda sc: (media.__setitem__("video_fps", int(sc.get_value())), self._commit(debounce_ms=80)))

            has_ff = bool(_shutil.which("ffmpeg"))
            ff_lbl = Gtk.Label(
                label="ffmpeg detected ✓ (MP4 / WebM video loops ready)" if has_ff else "GIF & Images ready · Install ffmpeg (" + chr(96) + "sudo apt install ffmpeg" + chr(96) + ") for MP4/WebM videos"
            )
            ff_lbl.set_xalign(0.0)
            ff_lbl.get_style_context().add_class("helper-text")

            self._row(g_med, 0, "Enable Custom Media", m_sw)
            self._row(g_med, 1, "Image / GIF / Video File", m_path_box)
            self._row(g_med, 2, "Fit Mode", fit_cb)
            self._row(g_med, 3, "Backdrop Opacity", mop_row)
            self._row(g_med, 4, "Mouse Parallax Shift", mpar_row)
            self._row(g_med, 5, "Video Loop FPS Cap", vfps_row)
            c_med.pack_start(ff_lbl, False, False, 0)
            box.pack_start(c_med, False, False, 0)

            # Card 3: Floating Custom Sticker / Mascot Overlay
            c_st, g_st = self._make_card("Floating Sticker")
            st_sw = Gtk.Switch()
            st_sw.set_active(bool(sticker.get("enabled", False)))
            st_sw.set_halign(Gtk.Align.START)
            st_sw.connect("notify::active", lambda sw, _p: (sticker.__setitem__("enabled", sw.get_active()), self._commit()))

            st_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            st_ent = Gtk.Entry()
            st_ent.set_placeholder_text("Path to transparent .png, .gif, or .webp")
            st_ent.set_text(str(sticker.get("path", "")))
            st_ent.connect("changed", lambda e: (sticker.__setitem__("path", e.get_text().strip()), self._commit(debounce_ms=200)))
            st_browse = Gtk.Button(label="Browse…")

            def _pick_sticker(_btn: Gtk.Button) -> None:
                dlg = Gtk.FileChooserDialog(
                    title="Choose Sticker / Logo Image",
                    transient_for=self,
                    action=Gtk.FileChooserAction.OPEN,
                )
                dlg.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, Gtk.STOCK_OPEN, Gtk.ResponseType.OK)
                if dlg.run() == Gtk.ResponseType.OK:
                    fname = dlg.get_filename() or ""
                    st_ent.set_text(fname)
                    sticker["path"] = fname
                    if fname and not st_sw.get_active():
                        st_sw.set_active(True)
                    self._commit()
                dlg.destroy()

            st_browse.connect("clicked", _pick_sticker)
            st_box.pack_start(st_ent, True, True, 0)
            st_box.pack_start(st_browse, False, False, 0)

            sx_row, sx_sc, _ = self._make_labeled_slider(0.0, 1.0, 0.02, float(sticker.get("x_pct", 0.85)), 2, lambda v: f"{int(v*100)}%")
            sx_sc.connect("value-changed", lambda sc: (sticker.__setitem__("x_pct", round(float(sc.get_value()), 2)), self._commit(debounce_ms=80)))

            sy_row, sy_sc, _ = self._make_labeled_slider(0.0, 1.0, 0.02, float(sticker.get("y_pct", 0.12)), 2, lambda v: f"{int(v*100)}%")
            sy_sc.connect("value-changed", lambda sc: (sticker.__setitem__("y_pct", round(float(sc.get_value()), 2)), self._commit(debounce_ms=80)))

            ssc_row, ssc_sc, _ = self._make_labeled_slider(0.08, 1.5, 0.02, float(sticker.get("scale", 0.35)), 2, lambda v: f"{v:.2f}x")
            ssc_sc.connect("value-changed", lambda sc: (sticker.__setitem__("scale", round(float(sc.get_value()), 2)), self._commit(debounce_ms=80)))

            sop_row, sop_sc, _ = self._make_labeled_slider(0.1, 1.0, 0.05, float(sticker.get("opacity", 0.90)), 2, lambda v: f"{int(v*100)}%")
            sop_sc.connect("value-changed", lambda sc: (sticker.__setitem__("opacity", round(float(sc.get_value()), 2)), self._commit(debounce_ms=80)))

            sflt_sw = Gtk.Switch()
            sflt_sw.set_active(bool(sticker.get("float_anim", True)))
            sflt_sw.set_halign(Gtk.Align.START)
            sflt_sw.connect("notify::active", lambda sw, _p: (sticker.__setitem__("float_anim", sw.get_active()), self._commit()))

            self._row(g_st, 0, "Enable Sticker Overlay", st_sw)
            self._row(g_st, 1, "Sticker Image / GIF", st_box)
            self._row(g_st, 2, "Horizontal Position (X)", sx_row)
            self._row(g_st, 3, "Vertical Position (Y)", sy_row)
            self._row(g_st, 4, "Scale", ssc_row)
            self._row(g_st, 5, "Opacity", sop_row)
            self._row(g_st, 6, "Gentle Float Bobbing", sflt_sw)
            box.pack_start(c_st, False, False, 0)
            return box

        def _build_fx_curves_tab(self) -> Gtk.Widget:
            import math as _math
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            cust = self._ensure_cust()
            curves = cust.setdefault("curves", {})
            elem_anims = cust.setdefault("element_animations", {})

            # Card 1: Interactive Draggable Animation Graph Editor
            c_ed, g_ed = self._make_card("Curve Editor")

            curve_cb = Gtk.ComboBoxText()
            type_cb = Gtk.ComboBoxText()
            type_cb.append("bezier", "Cubic Bezier")
            type_cb.append("spring", "Spring Physics")

            new_name_ent = Gtk.Entry()
            new_name_ent.set_placeholder_text("New curve name (e.g. cyber_snap)")
            new_curve_btn = Gtk.Button(label="+ Create Curve")
            new_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            new_row.pack_start(new_name_ent, True, True, 0)
            new_row.pack_start(new_curve_btn, False, False, 0)

            graph_area = Gtk.DrawingArea()
            graph_area.set_size_request(340, 210)
            graph_area.add_events(
                Gdk.EventMask.BUTTON_PRESS_MASK
                | Gdk.EventMask.BUTTON_RELEASE_MASK
                | Gdk.EventMask.POINTER_MOTION_MASK
            )

            coords_lbl = Gtk.Label(label="")
            coords_lbl.set_xalign(0.0)
            coords_lbl.get_style_context().add_class("helper-text")

            test_btn = Gtk.Button(label="▶ Test Curve Motion")

            sp_k_row, sp_k_sc, _ = self._make_labeled_slider(40, 500, 10, 200, 0, lambda v: f"{int(v)}")
            sp_c_row, sp_c_sc, _ = self._make_labeled_slider(2, 40, 0.5, 12, 1, lambda v: f"{v:.1f}")

            ed_state: dict[str, Any] = {
                "curve_name": "custom_1",
                "dragging": None,
                "test_t": -1.0,
                "test_timer": None,
                "syncing": False,
            }

            def _all_curve_names() -> list[str]:
                return list(curves.keys()) + [k for k in BUILTIN_CURVES.keys() if k not in curves]

            def _get_active_spec() -> dict[str, Any]:
                nm = ed_state["curve_name"]
                if nm not in curves:
                    curves[nm] = dict(resolve_curve_spec(nm, curves))
                return curves[nm]

            def _populate_curve_combo(select_name: str | None = None) -> None:
                ed_state["syncing"] = True
                curve_cb.remove_all()
                names = _all_curve_names()
                target = select_name or ed_state["curve_name"]
                sel_idx = 0
                for idx, nm in enumerate(names):
                    curve_cb.append(nm, nm)
                    if nm == target:
                        sel_idx = idx
                curve_cb.set_active(sel_idx)
                ed_state["curve_name"] = names[sel_idx] if names else "custom_1"
                ed_state["syncing"] = False

            def _sync_controls_from_spec() -> None:
                ed_state["syncing"] = True
                sp = _get_active_spec()
                ctype = str(sp.get("type", "bezier"))
                type_cb.set_active_id("spring" if ctype == "spring" else "bezier")
                if ctype == "spring":
                    sp_k_sc.set_value(float(sp.get("stiffness", 200.0)))
                    sp_c_sc.set_value(float(sp.get("damping", 12.0)))
                    coords_lbl.set_text(
                        f"Spring: mass=1.0 · stiffness={sp.get('stiffness', 200):.0f} · damping={sp.get('damping', 12):.1f}"
                    )
                else:
                    p1 = sp.get("p1", [0.42, 0.0])
                    p2 = sp.get("p2", [0.58, 1.0])
                    coords_lbl.set_text(f"cubic-bezier({p1[0]:.2f}, {p1[1]:.2f}, {p2[0]:.2f}, {p2[1]:.2f})")
                ed_state["syncing"] = False
                graph_area.queue_draw()

            def _graph_box(w: float, h: float) -> tuple[float, float, float, float]:
                gx, gy = 36.0, 28.0
                gw, gh = max(80.0, w - 72.0), max(80.0, h - 72.0)
                return gx, gy, gw, gh

            def _to_px(nx: float, ny: float, gx: float, gy: float, gw: float, gh: float) -> tuple[float, float]:
                y_norm = (1.35 - ny) / 1.70
                return gx + nx * gw, gy + y_norm * gh

            def _from_px(px: float, py: float, gx: float, gy: float, gw: float, gh: float) -> tuple[float, float]:
                nx = max(0.0, min(1.0, (px - gx) / gw))
                ny = max(-0.35, min(1.35, 1.35 - ((py - gy) / gh) * 1.70))
                return round(nx, 2), round(ny, 2)

            def _on_draw_graph(da: Gtk.DrawingArea, cr: Any) -> bool:
                alloc = da.get_allocation()
                w, h = float(alloc.width), float(alloc.height)
                gx, gy, gw, gh = _graph_box(w, h)
                cr.set_source_rgba(0.06, 0.08, 0.13, 0.92)
                cr.rectangle(0, 0, w, h)
                cr.fill()

                cr.set_line_width(1.0)
                for v in (0.0, 0.25, 0.5, 0.75, 1.0):
                    x0, y0 = _to_px(v, 0.0, gx, gy, gw, gh)
                    _, y1 = _to_px(v, 1.0, gx, gy, gw, gh)
                    cr.set_source_rgba(0.58, 0.64, 0.72, 0.28 if v in (0.0, 1.0) else 0.12)
                    cr.move_to(x0, y0)
                    cr.line_to(x0, y1)
                    cr.stroke()
                    lx0, ly = _to_px(0.0, v, gx, gy, gw, gh)
                    lx1, _ = _to_px(1.0, v, gx, gy, gw, gh)
                    cr.move_to(lx0, ly)
                    cr.line_to(lx1, ly)
                    cr.stroke()

                sp = _get_active_spec()
                cr.set_line_width(2.5)
                cr.set_source_rgba(0.22, 0.74, 0.97, 0.95)
                steps = 48
                for i in range(steps + 1):
                    t_v = i / float(steps)
                    yv = evaluate_custom_curve(sp, t_v)
                    px, py = _to_px(t_v, yv, gx, gy, gw, gh)
                    if i == 0:
                        cr.move_to(px, py)
                    else:
                        cr.line_to(px, py)
                cr.stroke()

                if str(sp.get("type", "bezier")) != "spring":
                    p1 = sp.get("p1", [0.42, 0.0])
                    p2 = sp.get("p2", [0.58, 1.0])
                    s_px, s_py = _to_px(0.0, 0.0, gx, gy, gw, gh)
                    e_px, e_py = _to_px(1.0, 1.0, gx, gy, gw, gh)
                    p1x, p1y = _to_px(p1[0], p1[1], gx, gy, gw, gh)
                    p2x, p2y = _to_px(p2[0], p2[1], gx, gy, gw, gh)
                    cr.set_line_width(1.2)
                    cr.set_source_rgba(0.22, 0.74, 0.97, 0.55)
                    cr.move_to(s_px, s_py)
                    cr.line_to(p1x, p1y)
                    cr.stroke()
                    cr.set_source_rgba(0.66, 0.33, 0.97, 0.55)
                    cr.move_to(e_px, e_py)
                    cr.line_to(p2x, p2y)
                    cr.stroke()
                    for hx, hy, col in ((p1x, p1y, (0.22, 0.74, 0.97)), (p2x, p2y, (0.66, 0.33, 0.97))):
                        cr.arc(hx, hy, 6.5, 0.0, _math.tau)
                        cr.set_source_rgba(col[0], col[1], col[2], 1.0)
                        cr.fill()
                        cr.arc(hx, hy, 6.5, 0.0, _math.tau)
                        cr.set_source_rgba(1.0, 1.0, 1.0, 0.9)
                        cr.set_line_width(1.4)
                        cr.stroke()

                tt = ed_state["test_t"]
                if 0.0 <= tt <= 1.0:
                    yv = evaluate_custom_curve(sp, tt)
                    bx, by = _to_px(tt, yv, gx, gy, gw, gh)
                    cr.arc(bx, by, 5.5, 0.0, _math.tau)
                    cr.set_source_rgba(0.98, 0.75, 0.14, 1.0)
                    cr.fill()
                    track_y = h - 14.0
                    cr.set_source_rgba(0.58, 0.64, 0.72, 0.25)
                    cr.set_line_width(3.0)
                    cr.move_to(gx, track_y)
                    cr.line_to(gx + gw, track_y)
                    cr.stroke()
                    mx = gx + max(-0.15, min(1.15, yv)) * gw
                    cr.arc(mx, track_y, 6.0, 0.0, _math.tau)
                    cr.set_source_rgba(0.20, 0.83, 0.60, 1.0)
                    cr.fill()
                return False

            def _on_graph_press(da: Gtk.DrawingArea, ev: Any) -> bool:
                sp = _get_active_spec()
                if str(sp.get("type", "bezier")) == "spring":
                    return False
                alloc = da.get_allocation()
                gx, gy, gw, gh = _graph_box(float(alloc.width), float(alloc.height))
                p1 = sp.get("p1", [0.42, 0.0])
                p2 = sp.get("p2", [0.58, 1.0])
                p1x, p1y = _to_px(p1[0], p1[1], gx, gy, gw, gh)
                p2x, p2y = _to_px(p2[0], p2[1], gx, gy, gw, gh)
                if _math.hypot(ev.x - p1x, ev.y - p1y) <= 14.0:
                    ed_state["dragging"] = "p1"
                elif _math.hypot(ev.x - p2x, ev.y - p2y) <= 14.0:
                    ed_state["dragging"] = "p2"
                return True

            def _on_graph_motion(da: Gtk.DrawingArea, ev: Any) -> bool:
                which = ed_state["dragging"]
                if not which:
                    return False
                alloc = da.get_allocation()
                gx, gy, gw, gh = _graph_box(float(alloc.width), float(alloc.height))
                nx, ny = _from_px(ev.x, ev.y, gx, gy, gw, gh)
                sp = _get_active_spec()
                sp["type"] = "bezier"
                sp[which] = [nx, ny]
                _sync_controls_from_spec()
                self._commit(debounce_ms=100)
                return True

            def _on_graph_release(_da: Gtk.DrawingArea, _ev: Any) -> bool:
                ed_state["dragging"] = None
                return True

            def _on_test_curve(_btn: Gtk.Button) -> None:
                if ed_state["test_timer"] is not None:
                    GLib.source_remove(ed_state["test_timer"])
                ed_state["test_t"] = 0.0
                t0 = time.monotonic()

                def _tick() -> bool:
                    el = (time.monotonic() - t0) / 0.85
                    if el >= 1.0:
                        ed_state["test_t"] = -1.0
                        ed_state["test_timer"] = None
                        graph_area.queue_draw()
                        return False
                    ed_state["test_t"] = el
                    graph_area.queue_draw()
                    return True

                ed_state["test_timer"] = GLib.timeout_add(16, _tick)

            graph_area.connect("draw", _on_draw_graph)
            graph_area.connect("button-press-event", _on_graph_press)
            graph_area.connect("motion-notify-event", _on_graph_motion)
            graph_area.connect("button-release-event", _on_graph_release)
            test_btn.connect("clicked", _on_test_curve)

            def _on_curve_selected(cb: Gtk.ComboBoxText) -> None:
                if ed_state["syncing"]:
                    return
                nm = cb.get_active_id()
                if nm:
                    ed_state["curve_name"] = nm
                    _sync_controls_from_spec()

            def _on_type_changed(cb: Gtk.ComboBoxText) -> None:
                if ed_state["syncing"]:
                    return
                sp = _get_active_spec()
                ctype = cb.get_active_id() or "bezier"
                sp["type"] = ctype
                if ctype == "spring":
                    sp.setdefault("mass", 1.0)
                    sp.setdefault("stiffness", 200.0)
                    sp.setdefault("damping", 12.0)
                else:
                    sp.setdefault("p1", [0.42, 0.0])
                    sp.setdefault("p2", [0.58, 1.0])
                _sync_controls_from_spec()
                self._commit()

            def _on_create_curve(_btn: Gtk.Button) -> None:
                raw = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in new_name_ent.get_text().strip().lower()).strip("_")
                if not raw:
                    return
                curves[raw] = {"type": "bezier", "p1": [0.20, 0.90], "p2": [0.30, 1.15]}
                new_name_ent.set_text("")
                _populate_curve_combo(select_name=raw)
                _sync_controls_from_spec()
                self._commit()

            curve_cb.connect("changed", _on_curve_selected)
            type_cb.connect("changed", _on_type_changed)
            new_curve_btn.connect("clicked", _on_create_curve)
            sp_k_sc.connect("value-changed", lambda sc: (
                None if ed_state["syncing"] else (
                    _get_active_spec().__setitem__("stiffness", float(sc.get_value())),
                    _sync_controls_from_spec(),
                    self._commit(debounce_ms=100),
                )
            ))
            sp_c_sc.connect("value-changed", lambda sc: (
                None if ed_state["syncing"] else (
                    _get_active_spec().__setitem__("damping", round(float(sc.get_value()), 1)),
                    _sync_controls_from_spec(),
                    self._commit(debounce_ms=100),
                )
            ))

            _populate_curve_combo("custom_1")
            _sync_controls_from_spec()

            self._row(g_ed, 0, "Edit Curve", curve_cb)
            self._row(g_ed, 1, "Curve Math Type", type_cb)
            self._row(g_ed, 2, "Create New Curve", new_row)
            c_ed.pack_start(graph_area, False, False, 4)
            c_ed.pack_start(coords_lbl, False, False, 0)
            self._row(g_ed, 3, "Spring Stiffness", sp_k_row)
            self._row(g_ed, 4, "Spring Damping", sp_c_row)
            c_ed.pack_start(test_btn, False, False, 2)
            box.pack_start(c_ed, False, False, 0)

            # Card 2: Per-Element Animation Curve Bindings
            c_el, g_el = self._make_card("Element Curves")
            all_cnames = _all_curve_names()
            for r_idx, (el_key, el_label) in enumerate(ELEMENT_ANIMATION_TARGETS[:7]):
                cfg_el = elem_anims.setdefault(el_key, {"curve": "s_curve", "duration_ms": 350, "style": "fade"})
                row_w = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                cb_c = Gtk.ComboBoxText()
                for ci, cname in enumerate(all_cnames):
                    cb_c.append(cname, cname)
                    if cname == str(cfg_el.get("curve", "s_curve")):
                        cb_c.set_active(ci)
                if cb_c.get_active() < 0:
                    cb_c.set_active(0)
                cb_c.connect("changed", lambda cb, k=el_key: (elem_anims.setdefault(k, {}).__setitem__("curve", cb.get_active_id() or "s_curve"), self._commit()))

                dur_spin = Gtk.SpinButton.new_with_range(50, 2000, 25)
                dur_spin.set_value(int(cfg_el.get("duration_ms", 350)))
                dur_spin.connect("value-changed", lambda sp, k=el_key: (elem_anims.setdefault(k, {}).__setitem__("duration_ms", int(sp.get_value())), self._commit(debounce_ms=100)))

                ms_lbl = Gtk.Label(label="ms")
                ms_lbl.get_style_context().add_class("helper-text")
                row_w.pack_start(cb_c, True, True, 0)
                row_w.pack_start(dur_spin, False, False, 0)
                row_w.pack_start(ms_lbl, False, False, 0)
                self._row(g_el, r_idx, el_label, row_w)
            box.pack_start(c_el, False, False, 0)
            return box

        def _build_fx_sections_tab(self) -> Gtk.Widget:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            cust = self._ensure_cust()
            sec_styles = cust.setdefault("section_styles", {})
            curves = cust.get("curves") or {}
            all_cnames = list(curves.keys()) + [k for k in BUILTIN_CURVES.keys() if k not in curves]

            c_sec, g_sec = self._make_card("Section Overrides")

            sec_cb = Gtk.ComboBoxText()
            for _idx, (skey, slbl) in enumerate(SECTION_STYLE_KEYS):
                sec_cb.append(skey, slbl)
            sec_cb.set_active(0)

            en_sw = Gtk.Switch()
            en_sw.set_halign(Gtk.Align.START)

            bg_ent = Gtk.Entry()
            bg_op_row, bg_op_sc, _ = self._make_labeled_slider(0.0, 1.0, 0.05, 0.45, 2, lambda v: f"{int(v*100)}%")
            acc_ent = Gtk.Entry()
            txt_ent = Gtk.Entry()
            bd_ent = Gtk.Entry()
            bdw_row, bdw_sc, _ = self._make_labeled_slider(0.0, 4.0, 0.2, 1.0, 1, lambda v: f"{v:.1f} px")
            rad_row, rad_sc, _ = self._make_labeled_slider(0, 24, 1, 10, 0, lambda v: f"{int(v)} px")
            pad_row, pad_sc, _ = self._make_labeled_slider(0, 20, 1, 8, 0, lambda v: f"{int(v)} px")
            fs_row, fs_sc, _ = self._make_labeled_slider(0.75, 1.45, 0.05, 1.0, 2, lambda v: f"{v:.2f}x")

            ent_anim_cb = Gtk.ComboBoxText()
            for aid, albl in ENTRY_ANIMATION_STYLES:
                ent_anim_cb.append(aid, albl)
            idle_anim_cb = Gtk.ComboBoxText()
            for aid, albl in IDLE_ANIMATION_STYLES:
                idle_anim_cb.append(aid, albl)
            scurve_cb = Gtk.ComboBoxText()
            for cname in all_cnames:
                scurve_cb.append(cname, cname)

            reset_sec_btn = Gtk.Button(label="Reset This Section to Global Defaults")

            st_sync = {"busy": False}

            def _cur_sec() -> dict[str, Any]:
                k = sec_cb.get_active_id() or "weather"
                return sec_styles.setdefault(
                    k,
                    {
                        "enabled": False, "bg_color": "#0F131C", "bg_opacity": 0.45,
                        "accent_color": "#38BDF8", "text_color": "#E2E8F0", "border_color": "#38BDF8",
                        "border_width": 1.0, "corner_radius": 10, "font_scale": 1.0, "padding": 8,
                        "entry_anim": "inherit", "idle_anim": "none", "curve": "s_curve", "duration_ms": 400,
                    },
                )

            def _load_sec_into_ui(*_a: Any) -> None:
                st_sync["busy"] = True
                s = _cur_sec()
                en_sw.set_active(bool(s.get("enabled", False)))
                bg_ent.set_text(str(s.get("bg_color", "#0F131C")))
                bg_op_sc.set_value(float(s.get("bg_opacity", 0.45)))
                acc_ent.set_text(str(s.get("accent_color", "#38BDF8")))
                txt_ent.set_text(str(s.get("text_color", "#E2E8F0")))
                bd_ent.set_text(str(s.get("border_color", "#38BDF8")))
                bdw_sc.set_value(float(s.get("border_width", 1.0)))
                rad_sc.set_value(float(s.get("corner_radius", 10)))
                pad_sc.set_value(float(s.get("padding", 8)))
                fs_sc.set_value(float(s.get("font_scale", 1.0)))
                ent_anim_cb.set_active_id(str(s.get("entry_anim", "inherit")))
                idle_anim_cb.set_active_id(str(s.get("idle_anim", "none")))
                scurve_cb.set_active_id(str(s.get("curve", "s_curve")))
                st_sync["busy"] = False

            def _save_sec_field(key: str, val: Any, debounce: int = 80) -> None:
                if st_sync["busy"]:
                    return
                _cur_sec()[key] = val
                self._commit(debounce_ms=debounce)

            sec_cb.connect("changed", _load_sec_into_ui)
            en_sw.connect("notify::active", lambda sw, _p: _save_sec_field("enabled", sw.get_active(), 0))
            bg_ent.connect("changed", lambda e: _save_sec_field("bg_color", e.get_text().strip(), 150))
            bg_op_sc.connect("value-changed", lambda sc: _save_sec_field("bg_opacity", round(float(sc.get_value()), 2)))
            acc_ent.connect("changed", lambda e: _save_sec_field("accent_color", e.get_text().strip(), 150))
            txt_ent.connect("changed", lambda e: _save_sec_field("text_color", e.get_text().strip(), 150))
            bd_ent.connect("changed", lambda e: _save_sec_field("border_color", e.get_text().strip(), 150))
            bdw_sc.connect("value-changed", lambda sc: _save_sec_field("border_width", round(float(sc.get_value()), 1)))
            rad_sc.connect("value-changed", lambda sc: _save_sec_field("corner_radius", int(sc.get_value())))
            pad_sc.connect("value-changed", lambda sc: _save_sec_field("padding", int(sc.get_value())))
            fs_sc.connect("value-changed", lambda sc: _save_sec_field("font_scale", round(float(sc.get_value()), 2)))
            ent_anim_cb.connect("changed", lambda cb: _save_sec_field("entry_anim", cb.get_active_id() or "inherit", 0))
            idle_anim_cb.connect("changed", lambda cb: _save_sec_field("idle_anim", cb.get_active_id() or "none", 0))
            scurve_cb.connect("changed", lambda cb: _save_sec_field("curve", cb.get_active_id() or "s_curve", 0))

            def _on_reset_sec(_btn: Gtk.Button) -> None:
                k = sec_cb.get_active_id() or "weather"
                default_s = dict(DEFAULT_CONFIG["customization"]["section_styles"].get(k, {}))
                if default_s:
                    sec_styles[k] = default_s
                _load_sec_into_ui()
                self._commit()

            reset_sec_btn.connect("clicked", _on_reset_sec)
            _load_sec_into_ui()

            self._row(g_sec, 0, "Select Widget Section", sec_cb)
            self._row(g_sec, 1, "Enable Custom Override", en_sw)
            self._row(g_sec, 2, "Card Background", bg_ent)
            self._row(g_sec, 3, "Card Background Opacity", bg_op_row)
            self._row(g_sec, 4, "Header Accent Color", acc_ent)
            self._row(g_sec, 5, "Text Color", txt_ent)
            self._row(g_sec, 6, "Border Color", bd_ent)
            self._row(g_sec, 7, "Border Width", bdw_row)
            self._row(g_sec, 8, "Corner Radius", rad_row)
            self._row(g_sec, 9, "Inner Padding", pad_row)
            self._row(g_sec, 10, "Section Font Scale", fs_row)
            self._row(g_sec, 11, "Entry Animation Style", ent_anim_cb)
            self._row(g_sec, 12, "Idle Animation Style", idle_anim_cb)
            self._row(g_sec, 13, "Custom Animation Curve", scurve_cb)
            c_sec.pack_start(reset_sec_btn, False, False, 4)
            box.pack_start(c_sec, False, False, 0)
            return box

        def _build_updates_tab(self) -> Gtk.Widget:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            box.set_border_width(12)
            upd = self.config.setdefault("updates", {"auto_check": True, "check_interval_min": 15, "branch": "main"})

            info_grid = Gtk.Grid(column_spacing=14, row_spacing=6)
            self._u_lbls: dict[str, Gtk.Label] = {}
            rows = [
                ("installed", "Installed Version"),
                ("latest", "Latest on GitHub"),
                ("previous", "Preserved Alternate"),
                ("channel", "Update Channel"),
                ("last_checked", "Last Successful Check"),
                ("status", "Update Status"),
                ("progress", "Progress / Details"),
            ]
            for idx, (key, title) in enumerate(rows):
                val_lbl = Gtk.Label(label="—")
                val_lbl.set_xalign(0.0)
                val_lbl.set_line_wrap(True)
                self._u_lbls[key] = val_lbl
                self._row(info_grid, idx, title, val_lbl)
            box.pack_start(info_grid, False, False, 0)

            self._u_restart_banner = Gtk.Label(
                label="Update applied — reopen Velpane Settings to load the new version."
            )
            self._u_restart_banner.set_xalign(0.0)
            self._u_restart_banner.set_line_wrap(True)
            self._u_restart_banner.set_no_show_all(True)
            box.pack_start(self._u_restart_banner, False, False, 2)

            # Action buttons row
            btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            self._u_check_btn = Gtk.Button(label="Check for Updates")
            self._u_check_btn.connect("clicked", self._on_u_check_clicked)
            self._u_install_btn = Gtk.Button(label="Update Now")
            self._u_install_btn.connect("clicked", self._on_u_install_clicked)
            self._u_switch_btn = Gtk.Button(label="Revert to Previous Version")
            self._u_switch_btn.connect("clicked", self._on_u_switch_clicked)
            btn_row.pack_start(self._u_check_btn, False, False, 0)
            btn_row.pack_start(self._u_install_btn, False, False, 0)
            btn_row.pack_start(self._u_switch_btn, False, False, 0)
            box.pack_start(btn_row, False, False, 4)

            # Automatic checking controls
            auto_grid = Gtk.Grid(column_spacing=14, row_spacing=8)
            auto_sw = Gtk.Switch()
            auto_sw.set_active(bool(upd.get("auto_check", True)))
            auto_sw.set_halign(Gtk.Align.START)
            auto_sw.connect("notify::active", self._on_u_auto_toggle)
            self._row(auto_grid, 0, "Automatic Update Checks", auto_sw)

            iv_combo = Gtk.ComboBoxText()
            iv_opts = [("15", "Every 15 minutes"), ("30", "Every 30 minutes"), ("60", "Every 60 minutes"), ("0", "Disabled")]
            cur_iv = str(int(upd.get("check_interval_min", 15)))
            iv_idx = 0
            for i, (vid, lbl) in enumerate(iv_opts):
                iv_combo.append(vid, lbl)
                if vid == cur_iv:
                    iv_idx = i
            iv_combo.set_active(iv_idx)
            iv_combo.connect("changed", self._on_u_interval_changed)
            self._row(auto_grid, 1, "Background Check Interval", iv_combo)
            box.pack_start(auto_grid, False, False, 4)

            # Commit summary / changes box
            chg_hdr = Gtk.Label(label="Changes between installed and latest commit:")
            chg_hdr.set_xalign(0.0)
            box.pack_start(chg_hdr, False, False, 0)
            self._u_changes_lbl = Gtk.Label(label="No pending commits.")
            self._u_changes_lbl.set_xalign(0.0)
            self._u_changes_lbl.set_line_wrap(True)
            box.pack_start(self._u_changes_lbl, False, False, 2)

            # Watch shared update_state.json for instant two-way sync with the desktop widget
            if paths.state_dir is not None:
                paths.state_dir.mkdir(parents=True, exist_ok=True)
                self._u_state_mon = Gio.File.new_for_path(str(paths.state_dir)).monitor_directory(
                    Gio.FileMonitorFlags.NONE, None
                )
                self._u_state_mon.connect("changed", self._on_u_state_fs_event)

            self._refresh_updates_tab()
            sc = Gtk.ScrolledWindow()
            sc.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            sc.add(box)
            return sc

        def _on_u_state_fs_event(self, _m: Any, f: Any, other: Any, ev: Any) -> None:
            target = paths.update_state_file.name
            fn = f.get_basename() if f is not None else ""
            on = other.get_basename() if other is not None else ""
            if fn == target or on == target:
                GLib.idle_add(self._refresh_updates_tab)

        def _refresh_updates_tab(self) -> bool:
            from .updater import load_update_state
            st = load_update_state(paths)
            i_sha = str(st.get("installed_commit", ""))[:7] or "local"
            l_sha = str(st.get("latest_commit", ""))[:7] or "unknown"
            p_sha = str(st.get("previous_commit", ""))[:7]

            self._u_lbls["installed"].set_text(f"v{st.get('installed_version', '?')} ({i_sha})")
            self._u_lbls["latest"].set_text(f"v{st.get('latest_version', '?')} ({l_sha})")
            self._u_lbls["previous"].set_text(
                f"v{st.get('previous_version', '?')} ({p_sha})" if p_sha else "None preserved yet"
            )
            self._u_lbls["channel"].set_text(f"GitHub · {st.get('channel', 'main')} branch")
            self._u_lbls["last_checked"].set_text(str(st.get("last_checked", "")) or "Never")

            op = str(st.get("operation_status", "idle"))
            chk = str(st.get("check_status", "idle"))
            self._u_lbls["status"].set_text(f"{chk} / {op}")
            prog = str(st.get("last_error") or st.get("progress_message") or "Idle")
            self._u_lbls["progress"].set_text(prog)

            if st.get("settings_restart_needed"):
                self._u_restart_banner.show()
            else:
                self._u_restart_banner.hide()

            busy = op in ("downloading", "verifying", "preparing", "installing", "restarting") or chk == "checking"
            self._u_check_btn.set_sensitive(not busy)
            self._u_install_btn.set_sensitive(bool(st.get("update_available")) and not busy)

            if not p_sha:
                self._u_switch_btn.set_label("No Previous Version")
                self._u_switch_btn.set_sensitive(False)
            elif bool(st.get("is_rolled_back", False)):
                self._u_switch_btn.set_label("Restore Latest Version")
                self._u_switch_btn.set_sensitive(not busy)
            else:
                self._u_switch_btn.set_label("Revert to Previous Version")
                self._u_switch_btn.set_sensitive(not busy)

            commits = st.get("commit_summary", [])
            if isinstance(commits, list) and commits:
                self._u_changes_lbl.set_text("\n".join(f"• {c}" for c in commits))
            else:
                self._u_changes_lbl.set_text("No pending commits.")
            return False

        def _spawn_updater(self, *args: str) -> None:
            bin_p = Path.home() / ".local/bin/dashboard-updater"
            if bin_p.exists():
                subprocess.Popen(
                    [str(bin_p), *args],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )

        def _on_u_check_clicked(self, *_args: Any) -> None:
            self._spawn_updater("check")

        def _on_u_install_clicked(self, *_args: Any) -> None:
            self._spawn_updater("install", "--from-settings")

        def _on_u_switch_clicked(self, *_args: Any) -> None:
            from .updater import load_update_state
            st = load_update_state(paths)
            p_sha = str(st.get("previous_commit", ""))[:7]
            if not p_sha:
                return
            rolled = bool(st.get("is_rolled_back", False))
            cur_v = st.get("installed_version", "?")
            prev_v = st.get("previous_version", "?")
            dlg = Gtk.MessageDialog(
                transient_for=self,
                flags=0,
                message_type=Gtk.MessageType.QUESTION,
                buttons=Gtk.ButtonsType.YES_NO,
                text="Restore Latest Version?" if rolled else "Revert to Previous Version?",
            )
            dlg.format_secondary_text(
                f"Current: v{cur_v}\n{'Latest' if rolled else 'Previous'}: v{prev_v} ({p_sha})\n\n"
                f"Switch to v{prev_v} ({p_sha})?"
            )
            resp = dlg.run()
            dlg.destroy()
            if resp == Gtk.ResponseType.YES:
                self._spawn_updater("switch", "--from-settings")

        def _on_u_auto_toggle(self, sw: Gtk.Switch, _pspec: Any) -> None:
            self.config.setdefault("updates", {})["auto_check"] = sw.get_active()
            self._commit()
            self._spawn_updater("sync-timer")

        def _on_u_interval_changed(self, combo: Gtk.ComboBoxText) -> None:
            val = combo.get_active_id()
            if val is not None:
                self.config.setdefault("updates", {})["check_interval_min"] = int(val)
                self._commit()
                self._spawn_updater("sync-timer")

        def _on_agent_cli_changed(self, combo: Gtk.ComboBoxText) -> None:
            val = combo.get_active_id()
            if val:
                self.config.setdefault("agent", {})["default_cli"] = val
                self._commit()

        def _on_agent_entry_changed(self, entry: Gtk.Entry, key: str) -> None:
            self.config.setdefault("agent", {})[key] = entry.get_text().strip()
            self._commit(debounce_ms=150)

        def _on_agent_slider(self, scale: Gtk.Scale, key: str) -> None:
            self.config.setdefault("agent", {})[key] = int(scale.get_value())
            self._commit(debounce_ms=75)

        def _on_launch_agent_now(self, *_args: Any) -> None:
            cli = str(self.config.get("agent", {}).get("default_cli", "pi"))
            bin_p = paths.home / ".local/bin/dashboard-agent" if hasattr(paths, "home") else Path.home() / ".local/bin/dashboard-agent"
            if bin_p.exists():
                subprocess.Popen([str(bin_p), "--cli", cli], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)

        def _on_stop_agent_now(self, *_args: Any) -> None:
            bin_p = Path.home() / ".local/bin/dashboard-agent-stop"
            if bin_p.exists():
                subprocess.Popen([str(bin_p)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)

        def _on_news_count_slider(self, scale: Gtk.Scale) -> None:
            self.config.setdefault("news", {})["max_stories"] = int(scale.get_value())
            self._commit(debounce_ms=75)

        def _on_topic_toggled(self, _cb: Gtk.CheckButton) -> None:
            chosen = [t for t, cb in self._topic_checks.items() if cb.get_active()]
            self.config.setdefault("news", {})["selected_topics"] = chosen
            self._commit()

        def _on_custom_topics_changed(self, entry: Gtk.Entry) -> None:
            custom_list = [x.strip() for x in entry.get_text().split(",") if x.strip()]
            self.config.setdefault("news", {})["custom_topics"] = custom_list
            self._commit(debounce_ms=300)

        def _on_add_rss(self, *_args: Any) -> None:
            url = self.rss_url_entry.get_text().strip()
            if not url.startswith(("http://", "https://")):
                return
            name = self.rss_name_entry.get_text().strip() or "Custom Feed"
            cat = self.rss_cat_entry.get_text().strip() or "Tech"
            feeds = self.config.setdefault("news", {}).setdefault("feeds", list(DEFAULT_FEEDS))
            feeds.append({"name": name, "category": cat, "url": url})
            self.rss_name_entry.set_text("")
            self.rss_cat_entry.set_text("")
            self.rss_url_entry.set_text("")
            self._commit()
            self._reload_rss_rows()

        def _on_delete_rss(self, _btn: Any, idx: int) -> None:
            feeds = self.config.setdefault("news", {}).setdefault("feeds", list(DEFAULT_FEEDS))
            if 0 <= idx < len(feeds):
                feeds.pop(idx)
                self._commit()
                self._reload_rss_rows()

        def _on_preview_anim(self, *_args: Any) -> None:
            write_if_changed_atomic(paths.preview_trigger_file, f"{time.time():.6f}\n")

        def _on_refresh_now(self, *_args: Any) -> None:
            subprocess.Popen(
                [sys.executable, "-m", "dashboard.runner", "--force"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

    win = SettingsWindow()
    win.show_all()
    Gtk.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
