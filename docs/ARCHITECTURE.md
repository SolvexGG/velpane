# Lightweight AI-Powered Desktop Dashboard — Developer & Plugin Documentation (v9.0)

Self-contained technical reference for the **Linux Mint Xfce GTK3 + Cairo Desktop Dashboard** built for low-spec hardware (4 GB RAM, integrated graphics). Paste this document into any future AI session or keep it in `~/projects/desktop-dashboard/` to build new plugins, services, or UI features without losing context.

## 1. Architecture Overview & Measured Footprint

The system strictly separates **short-lived background data collection**, **always-on desktop rendering**, and **on-demand terminal AI agents** so idle CPU stays at `0.0%` and resident memory stays in near-C territory—verified live at **`26.2 MB RSS` / `19.3 MB PSS` / `15.5 MB Private_Dirty`** (<0.4% of 4 GB RAM) with zero browser engines or resident proxy daemons.

- **Presentation Layer (`dashboard.widget`):** Native GTK3 + Cairo desktop overlay (`Gtk.WindowType.TOPLEVEL`, undecorated, `set_keep_below(True)`, `stick()`, `skip_taskbar`, `skip_pager`, RGBA visual). Launched with `python3 -OO` via Xfce autostart (`exec dashboard-widget`) and strictly decoupled from network/SSL/XML/ThreadPool/`Vte` imports (`urllib`, `ssl`, `http.client`, `xml.etree`, `logging`, `concurrent.futures`, `gi.repository.Vte` are never loaded into the resident widget). Watches RAM-backed `snapshot.json` (via both file- and directory-level `Gio.FileMonitor` plus a 0.0%-CPU 30-second `stat()` staleness watchdog that continues refreshing weather/data even while collapsed and syncs immediately on expand) and `config.json` via Linux `inotify`, publishes its live geometry/collapse state to `main_geom.json`, and calls `gc.collect()` + glibc `malloc_trim(0)` after renders.
- **Background Updater (`dashboard.runner`):** Short-lived Python 3 process triggered every 30 minutes by a `systemd` user timer (`OnCalendar=*:00/30`, `Persistent=true`, `WakeSystem=false`). Protected by a non-blocking `fcntl.flock` (`updater.lock`), checks per-module intervals, skips network calls when offline (`is_online()`), isolates exceptions per module, and writes `snapshot.json` atomically to `$XDG_RUNTIME_DIR` (`tmpfs` in RAM).
- **On-Demand Embedded Terminal Agent (`dashboard.agent_widget` / `Prism CLI`):** Strictly separate GTK3 + `Vte.Terminal` (`gir1.2-vte-2.91`) window that **never** launches on boot (`0 MB` idle RAM). Launches only when you click **Chat** or **Speak** on the main widget, auto-booting `omniroute` and running the real **`Pi`** (`pi`) or **`Hermes`** (`hermes --tui`) CLI. Clicking `⏻` on **either** the main widget or the Prism CLI terminal widget terminates `omniroute`, `pi`, `hermes`, the detached `hermes_cli.main` gateway daemon, and the agent window—reclaiming **~630–1,000 MB RAM** immediately.
- **Customization Studio (`dashboard.settings_app`, v8.8):** On-demand 8-tab GTK3 settings app registered under **Mint Menu → Settings → Desktop Dashboard Settings** (*Appearance*, *Layout & Snap*, *Animations & Light*, *Sound Effects*, *Modular Services*, *AI Providers*, *News & RSS*, and *Prism Agent*). Uses 75 ms debounced atomic writes to `config.json` for zero-lag live previews and frees 100% of its RAM (~73 MB) when closed.
- **Concurrency & Single-Instance Locks:** Non-blocking `fcntl.flock` locks in `$XDG_RUNTIME_DIR/desktop-dashboard/` (`widget.lock`, `updater.lock`, `news_cli.lock`) prevent duplicate widgets or overlapping refreshes from racing on cache files.

## 2. Installed Directory Layout & CLI Commands

| Path | Role |
| :--- | :--- |
| `~/.local/share/desktop-dashboard-app/dashboard/` | Installed Python package source code (Main Widget, Settings Studio, Prism CLI Agent, and all modules) |
| `~/.config/desktop-dashboard/config.json` | User settings (theme, layout, effects, animations, sounds, enabled modules, AI providers, news topics/custom topics, RSS feeds, AA chart config, Prism Agent preferences) |
| `~/.config/desktop-dashboard/secrets.env` | Owner-only (`chmod 600`) API keys (`GEMINI_API_KEY`, `NVIDIA_API_KEY`, `OPENCODE_API_KEY`, `OPENROUTER_API_KEY`, `ARTIFICIAL_ANALYSIS_API_KEY`, custom `PROVIDER_KEY_*`) |
| `~/.config/desktop-dashboard/plugins/*.py` | Drop-in user plugin directory (auto-discovered by `plugins.py`) |
| `~/.local/share/desktop-dashboard/` | Persistent offline JSON caches (`weather.json`, `articles.json`, `seen_articles.json`, `hardware.json`, `agenda.json`, `aa_index.json`, `state.json`) |
| `/run/user/1000/desktop-dashboard/snapshot.json` | RAM-backed (`tmpfs`) unified render snapshot watched by the widget |
| `/run/user/1000/desktop-dashboard/main_geom.json` | RAM-backed parent widget position, height, and collapsed flag watched by `agent_widget` for flush docking and parent-child collapse sync |
| `/run/user/1000/desktop-dashboard/llm_router_state.json` | RAM-backed 15-minute `429`/`503` model cooldown cache & rotation index |
| `/run/user/1000/desktop-dashboard/*.lock` | `fcntl.flock` concurrency locks (`widget.lock`, `updater.lock`, `news_cli.lock`) |
| `~/.cache/desktop-dashboard/updater.log` | Rotating log file (capped at 256 KB, 2 backups) |
| `~/.cache/desktop-dashboard/sounds/*.wav` | Pure-Python synthesized 16-bit WAV UI chimes (`prism`, `glass`, `cyber`, `minimal`) |
| `~/.config/systemd/user/desktop-dashboard.{service,timer}` | 30-minute persistent background scheduler |
| `~/.config/autostart/desktop-dashboard.desktop` | Xfce session autostart (`sleep 3 && dashboard-update --render-only && exec dashboard-widget`) |
| `~/.local/share/applications/desktop-dashboard-settings.desktop` | Linux Mint Settings menu launcher |

### Installed CLI Wrappers (`~/.local/bin/`)

| Command | Module | Purpose |
| :--- | :--- | :--- |
| `dashboard-widget` | `dashboard.widget` | Launch the GTK3+Cairo desktop widget (`python3 -OO`, single-instance locked) |
| `dashboard-settings` | `dashboard.settings_app` | Open **Desktop Dashboard Settings** GUI (on-demand) |
| `dashboard-update` | `dashboard.runner` | Run background update (`--force`, `--render-only`) |
| `dashboard-toggle` | `dashboard.power` | Completely enable/disable widget + autostart + timer (bind to Xfce shortcut using full absolute path `/home/<user>/.local/bin/dashboard-toggle`, never `~`) |
| `dashboard-news` | `dashboard.news_cli` | Trigger locked news refresh, topic toggles, or custom-topic updates from widget popover or terminal |
| `dashboard-hw` | `dashboard.hardware_cli` | Manage tracked Indian PC hardware (`--add CAT "Name"`, `--overwrite ID CAT "Name"`, `--hunt`, `--list`, `--pause`, `--resume`, `--clear`) |
| `dashboard-agenda` | `dashboard.agenda_cli` | Manage offline tasks & multi-day backlog (`--add`, `--edit ID TITLE`, `--toggle ID`, `--remove ID`, `--clear-done`, `--list`) |
| `dashboard-agent` | `dashboard.agent_widget` | Launch the on-demand **Prism CLI** embedded terminal (`--cli pi` or `--cli hermes`) + auto-boot `omniroute` |
| `dashboard-agent-stop` | `dashboard.agent_backend` | Kill `omniroute`, `pi`, `hermes`, `hermes_cli.main` gateway, and `agent_widget` to reclaim RAM immediately |
| `dashboard-updater` | `dashboard.updater_cli` | Check GitHub (`check`), inspect state (`status`), atomically install (`install`), or toggle rollback (`switch` / `restore`) |
| `dashboard-upgrade` | `install.sh` wrapper | Pull & install latest `main` (or `--branch <name>`) directly from GitHub |
| `dashboard-doctor` | `dashboard.doctor` | Run the 8-point health, security, cache, and RAM/CPU audit |

## 3. Core Modules, Scrolling Caps & Refresh Cadences

| Module ID | File | Interval | Data Source, Layout & Key Behavior |
| :--- | :--- | :--- | :--- |
| `weather` | `modules/weather.py` | 30 min (`1800s`) | Open-Meteo free non-commercial API (no key, CC BY 4.0 attribution). Configurable city/lat/lon and `Asia/Kolkata` timezone. |
| `news` | `modules/news.py` | 30 min (`1800s`) | Pure-stdlib RSS/Atom collector covering 7 built-in topics (`Tech`, `AI`, `Science`, `Space`, `World`, `Business`, `Gaming`) + arbitrary user-typed **Custom Topics** via Google News RSS. Uses round-robin topic interleaving, 7-day seen URL hashes, Jaccard deduplication ($\ge 0.55$), relative age badges (`15m`, `2h`, `1d`), dedicated `↻` refresh button, and `☰` topic/count popover (`3–15` headlines). Bounded scrollable list (`94 px` max height); clicking opens articles via `xdg-open`. |
| `hardware` | `modules/hardware.py` | 6 hours (`21600s`) | Parallel (`ThreadPoolExecutor`, max 4 workers) Indian PC hardware tracker. Queries Shopify JSON (`EliteHubs`, `Vishal Peripherals`), WooCommerce Store API (`PrimeABGB`, `PCStudio`, `TLG Gaming`), and Bing India RSS. Enforces deterministic **strict spec-gate** (`filter_strict_spec_matches()` handling `32GB`, `2x16GB`, `16*2GB`, `8*4GB`, `16GB x 2`, DDR4 vs DDR5, desktop vs SO-DIMM, and GPU/CPU `Ti`/`XT`/`X3D` flags), then selects cheapest in-stock match via `llm.py` with deterministic fallback. Bounded scrollable list (`94 px` max height, unlimited tracked parts); inline `+` / `✎` entry cancels via side `×`, `Escape`, or clicking anywhere else on the widget/desktop. |
| `agenda` | `modules/agenda.py` | Instant / Offline | Local `agenda.json` with **multi-day Backlog rollover**, inline **`✎` editing**, and **multi-line word wrapping** (`Pango.WrapMode.WORD_CHAR`) so long tasks wrap cleanly inside the widget width. Completed tasks (Today or Backlog) remain crossed out until midnight and are **deleted automatically** on the next day's rollover; unfinished tasks from previous days accumulate in a collapsible **`BACKLOG (N)`** subsection with muted age badges (`1d`, `2d`, …) and original-date tooltips while **Today's Agenda** starts blank. Inline add/edit boxes cancel via side `×`, `Escape`, or clicking anywhere else on the widget/desktop. Bounded scrollable list (`112 px` max height). |
| `sysmon` | `modules/sysmon.py` | Live `2 sec` in-place | `LiveSystemSampler` updates 4 cached `Gtk.Label` references in-place every 2 seconds (zero widget rebuilds, pauses when collapsed): real `/proc/stat` **CPU %**, `/proc/meminfo` **Memory**, Windows Task Manager-style `/proc/diskstats` **Disk Active %** (whole physical disks only), and non-blocking background thread **Internet Ping** (`1.1.1.1:443` / `8.8.8.8:443` every 5s). |
| `aa_index` | `modules/aa_index.py` | 24 hours (`86400s`) | Artificial Analysis API v2 (`/api/v2/language/models` + `x-api-key`). Uses official `model_creator.color`, deduplicates reasoning tiers and legacy point releases by model family, caps 3 flagship models per lab, renders Top 20 in a compact `116 px` native Cairo bar graph (`AABarChart`), supports toggleable 3-second cyclic model-name spotlight + hover override, and opens clicked bars in Brave Browser. |

## 4. Visual Themes, Effects, Sound Packs & Settings Studio (v8.8)

- **Themes (`THEME_PRESETS` in `config.py`):** Includes `Prism Fracture` (default wallpaper-matched theme: matte volcanic obsidian `#111116`, neon coral-magenta `#F43F5E` service headers, electric cyan `#38BDF8` accents, crisp `#E2E8F0` news headlines, warm amber `#F59E0B` backlog headers, `rgb_edge_glow: True`), plus `Neon Cyber`, `Nord Frost`, `Obsidian Gold`, `Emerald Mint`, and `Custom`.
- **Proximity-Reactive RGB Boundary Glow:** Toggleable in **Settings → Animations & Light** (`effects.rgb_edge_glow`). When active and the cursor moves within `110 px` of any outer card boundary, Cairo illuminates that edge segment with a multi-stop wallpaper spectrum (`#38BDF8` cyan → `#A855F7` violet → `#EC4899` magenta → `#FB923C` orange → `#34D399` emerald) alongside a multi-tone prism cursor spotlight (0.0% idle CPU when mouse leaves).
- **Sound Packs (`sound.py`):** Pure-Python 16-bit WAV synthesis played non-blocking via `paplay`/`aplay`:
  - **`Prism Resonance` (`prism`):** Modern, warm, low-pitched resonant tones (`196–392 Hz`, smooth cosine attack, lush `0.31–0.57s` tails).
  - **`Soft Glass Chime` (`glass`), `Cyber Blip` (`cyber`), `Minimal Tick` (`minimal`):** Preserved as optional packs in Settings.
- **Settings Studio Tabs (`settings_app.py`, v8.8):**
  - *Appearance*, *Layout & Snap*, *Animations & Light* (easing curve, style, duration, Neon Sweep, Border Glow, Glass Sheen, Cursor Spotlight, **Proximity-Reactive RGB Edge Glow**, and **Prism Agent Expand/Collapse Animations**), *Sound Effects*, *Modular Services* (scrollable; updated service names, Weather coordinates, Artificial Analysis Top 20 v5 key + 3s cyclic toggle, and **Roll Unfinished Tasks to Next-Day Backlog** toggle), *AI Providers*, *News & RSS* (headline count `3–15`, 7 topics, custom topics, RSS feed list), and *Prism Agent* (default `Pi`/`Hermes` CLI, OmniRoute model & URL, terminal width/height/font-size sliders, and Launch/Stop buttons).
- **Bounded Scrolling, Text Wrapping & Inline Cancel:** Only `news` (`94 px`), `hardware` (`94 px`), and `agenda` (`112 px`) scroll internally via `Gtk.ScrolledWindow` (`propagate_natural_height=True`, 4 px overlay scrollbars) so the card never overflows a 1366 × 768 desktop. Long agenda tasks wrap onto new lines inside the widget width via `Pango.WrapMode.WORD_CHAR`. Every inline input bar (Agenda add/edit, Hardware add/edit) includes a side `×` cancel button and cancels cleanly on `Escape` or clicking anywhere else on the widget or desktop. Clicking **`>` / `<`** performs an $O(1)$ dual-container swap into a 36 px corner pill with Settings-configurable easing curves and animations, automatically hiding/restoring the docked Prism CLI Agent in lockstep.

## 5. Multi-Provider AI Router (`src/dashboard/llm.py`)

Both `news` and `hardware` share `chat_json_failover(paths, config, system_prompt, user_prompt)` using pure `urllib.request`:

- **`auto-best-free` Model Ladders:** Setting `"model": "auto-best-free"` expands automatically per provider from strongest to fastest free model:
  - **Google Gemini:** `gemini-4-hydrogen` → `gemini-3.8-flash` → `gemini-3.6-flash` → `gemini-3.5-flash-lite` → `gemini-3.1-flash-lite`
  - **NVIDIA NIM:** `meta/llama-3.3-70b-instruct` → `qwen/qwen2.5-72b-instruct` → `mistralai/mistral-small-24b-instruct` → `nvidia/llama-3.1-nemotron-70b-instruct`
  - **OpenCode Zen:** `x-preview-f-free` → `nemotron-3-ultra-free` → `nemotron-3.5-lightning-free` → `hy3-free` → `laguna-s-2.1-free`
  - **OpenRouter:** `openrouter/free` → `google/gemma-4-31b-it:free` → `meta-llama/llama-3.3-70b-instruct:free`
- **Routing Modes (`ai_routing_mode`):** `auto_best_free` (priority cascade) or `rotate_providers` (rotates starting provider across refreshes).
- **Cooldown Cache:** Any model returning HTTP `429`/`503`/timeout is placed on a 15-minute cooldown in `/run/user/1000/desktop-dashboard/llm_router_state.json`.
- **Custom Providers:** Any OpenAI-compatible `/v1/chat/completions` endpoint can be added in **Desktop Dashboard Settings → AI Providers**; keys are saved to `secrets.env` (`chmod 600`).

## 6. On-Demand Embedded Terminal Agent (`Prism CLI`)

The `AGENT` footer row on the main widget provides **Chat**, **Speak**, and a live status power pill (**glowing `⏻ ON`** / **grey `⏻ OFF`**) controlling a completely separate GTK3 + `Vte.Terminal` window (`dashboard/agent_widget.py` + `dashboard/agent_backend.py`):

- **Zero Idle Footprint:** Never starts on boot. Clicking **Chat** or **Speak** launches `dashboard-agent`, which boots `omniroute` (`http://127.0.0.1:20128/v1`) via `/bin/bash -lic "exec omniroute"` (so `nvm`'s Node PATH and `~/.omniroute/.env` resolve cleanly in GUI sessions) and opens a `620 × 560 px` (configurable in **Settings → Prism Agent**, `TERM=xterm-256color`, `COLORTERM=truecolor`) Prism-themed embedded terminal.
- **Full Native CLIs:** Header tabs switch directly between **`Pi`** (`pi --model omni-best-free`) and **`Hermes`** (`hermes --tui`), retaining full terminal tools, bash execution, file access, context memory, and native CLI model pickers. Includes a custom Cairo maroon-neon Prism logo.
- **Docking, Collapse Sync & Animations:** Docks flush-left of the main widget using `/run/user/1000/desktop-dashboard/main_geom.json`. Collapsing the agent turns it into a compact `<` tab aligned on the inner edge of the main widget; collapsing the parent widget hides both the open agent window and its `<` tab via `inotify`, reappearing cleanly when the parent widget expands, using the animation style and duration configured in **Desktop Dashboard Settings**.
- **Unified Full Teardown (`⏻` on either widget / `dashboard-agent-stop`):** `stop_agent_services()` terminates `omniroute`, `pi`, `hermes`, and the detached `hermes_cli.main` gateway daemon **before** terminating `dashboard.agent_widget` (and `agent_widget._on_power_off` also spawns detached `dashboard-agent-stop`), so clicking `⏻` on either the Prism CLI terminal widget or the main widget cleanly shuts down the entire stack and updates the main widget pill to `⏻ OFF`.

## 7. Writing New Drop-In Plugins (Zero Core Code Edits)

Drop any `.py` file into `~/.config/desktop-dashboard/plugins/` (files starting with `_` are ignored). `plugins.py` auto-discovers it, lists it in **Desktop Dashboard Settings → Modular Services** with a toggle switch, and isolates exceptions so a broken plugin never crashes the dashboard.

### Plugin Contract

```python
from __future__ import annotations
from typing import Any

PLUGIN_ID = "my_service"          # Unique snake_case ID (must match enabled_modules entry)
PLUGIN_TITLE = "MY SERVICE"       # Uppercase badge shown in card header
PLUGIN_SUBTITLE = "Live"          # Default right-aligned meta label
INTERVAL_SEC = 1800               # Informational refresh cadence


def fetch(config: dict[str, Any]) -> dict[str, Any]:
    """Return status text + up to 5 label/value rows rendered automatically on the widget."""
    return {
        "status": "OK",
        "items": [
            {"label": "Metric A", "value": "42 ms"},
            {"label": "Metric B", "value": "Online"},
        ],
    }
```

### Activating a New Plugin

1. Save the file to `~/.config/desktop-dashboard/plugins/my_service.py`.
2. Open **Desktop Dashboard Settings → Modular Services** and toggle **Plugin: MY SERVICE** ON (or add `"my_service"` to `"enabled_modules"` in `config.json`).
3. Run `dashboard-update --force` to verify it renders cleanly on the desktop.

## 8. Low-Spec Engineering Rules for Future UI Extensions

When adding new core widgets or custom Cairo visuals to `widget.py`, preserve these five rules:

1. **Keep `widget.py` import-slim and isolated:** Never import `urllib`, `ssl`, `http.client`, `xml.etree`, `logging`, `runner.py`, `hardware.py`, or `Vte` inside `widget.py`, and never merge `agent_widget.py` into `widget.py`. Spawn short-lived CLI helpers via non-blocking `_spawn_bin(...)` (`subprocess.Popen`) so `Private_Dirty` stays around `~15 MB`.
2. **Never block the GTK main thread:** Run network fetches in `runner.py` (or a daemon thread like `sysmon-ping`) and write snapshots atomically so `Gio.FileMonitor` triggers UI updates cleanly.
3. **Keep `0.0%` idle CPU:** Animation timers must return `False` at `t >= 1.0`. Periodic timers (2s `sysmon`, 3s `AABarChart` cycle) must use `GLib.timeout_add_seconds()`, mutate existing `Gtk.Label` text in-place (zero widget rebuilds), and pause when collapsed.
4. **Zero per-frame allocations or relayouts:** Pre-compute Cairo RGB tuples inside `build_draw_cache(config)` rather than calling `hex_to_rgb()` inside `_on_draw()`, and never mutate GTK margins/padding inside a 60 FPS animation tick.
5. **Use root coordinates for pointer effects:** Child widgets with native X11 sub-windows (`Gtk.DrawingArea`) emit local `event.x`/`event.y`. Always compute window-relative coordinates via `win_x, win_y = self.get_position(); nx = event.x_root - win_x; ny = event.y_root - win_y`.

## 9. Quick Maintenance & Troubleshooting Commands

```bash
# Run full 8-point health, security, cache, and RAM/CPU audit
~/.local/bin/dashboard-doctor

# Check exact RSS, PSS, and Private_Dirty RAM footprint of the main widget
grep -E '^(Rss|Pss|Private_Dirty):' /proc/$(pgrep -f "dashboard.widget" | head -n1)/smaps_rollup

# Verify zero lingering Hermes / OmniRoute processes when the agent is OFF
pgrep -af 'hermes|omniroute'

# Force an immediate refresh of all modules (Weather, News, AA Index, Hardware, Plugins)
~/.local/bin/dashboard-update --force

# Inspect or edit Today's Agenda + Multi-Day Backlog from terminal
~/.local/bin/dashboard-agenda --list
~/.local/bin/dashboard-agenda --edit 1 "Updated task title"

# Restart widget cleanly (or run without nohup to view live terminal errors)
pkill -f "dashboard.widget" || true
nohup ~/.local/bin/dashboard-widget >/dev/null 2>&1 &

# Check background systemd timer schedule and recent updater logs
systemctl --user list-timers desktop-dashboard.timer --no-pager
tail -n 30 ~/.cache/desktop-dashboard/updater.log

# Bind global Enable/Disable shortcut in Xfce (must use absolute path, never ~)
xfconf-query -c xfce4-keyboard-shortcuts -p "/commands/custom/<Primary><Shift>w" -n -t string -s "$HOME/.local/bin/dashboard-toggle"
```