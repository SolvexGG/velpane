# Velpane

[![CI](https://github.com/SolvexGG/velpane/actions/workflows/ci.yml/badge.svg)](https://github.com/SolvexGG/velpane/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](pyproject.toml)
[![Platform: Linux Xfce](https://img.shields.io/badge/Platform-Linux%20Xfce%20%28GTK3%29-success.svg)](install.sh)

A modular, low-overhead **GTK3 + Cairo desktop dashboard**, **Motion & FX studio**, **Study overlay**, and **on-demand CLI agent** built for Linux Mint / Xfce—engineered to stay featherweight on 4 GB RAM systems while unlocking rich optional visual customization on higher-end PCs.

## Highlights

- **Modular Desktop Widget**: Weather, News, Hardware price tracking, Tasks & Backlog, live System monitor, AI Index, and a drop-in plugin loader.
- **FX & Motion Studio** *(optional, 0% idle overhead when OFF)*: 3D perspective card tilt, click jelly physics, mouse water ripples & caustics, 7 procedural Cairo shaders, custom image/GIF/video/sticker backdrops, interactive Bézier & Spring curve graph editor, and per-section style overrides. See [docs/FX_STUDIO.md](docs/FX_STUDIO.md).
- **Focus & Study Mode**: Fullscreen distraction blocker with a 5-minute save grace period, utility/screenshot app whitelisting, collapsible Agenda, LaTeX math rendering, one-click session resume, and live schedule extension.
- **Atomic Installer & Rollback**: Versioned staging in `~/.local/share/desktop-dashboard-app/versions/` with `current`/`previous` symlink rollback via `dashboard-updater`.

## Quick Start

### 1. Install System Dependencies (Linux Mint / Ubuntu / Debian)

```bash
sudo apt update
sudo apt install -y python3-gi python3-cairo gir1.2-gtk-3.0 gir1.2-vte-2.91 pulseaudio-utils
```

*(Optional: install `ffmpeg` only if you plan to enable looping `.mp4`/`.webm` video backdrops in FX & Motion Studio.)*

### 2. Install Dashboard, Settings Studio & Systemd Timers

```bash
./install.sh --dry-run   # preview every action first
./install.sh             # atomic install + autostart + systemd timers
```

### 3. Launch & Verify

```bash
nohup ~/.local/bin/dashboard-widget >/dev/null 2>&1 &
~/.local/bin/dashboard-settings &
~/.local/bin/dashboard-doctor
```

Add API keys inside **Velpane Settings → AI** (stored privately in `~/.config/desktop-dashboard/secrets.env` with `chmod 600`).

## CLI Commands

| Command | Purpose |
| :--- | :--- |
| `dashboard-widget` | Launch the GTK3 + Cairo desktop widget |
| `dashboard-settings` | Open the Settings & FX Studio GUI |
| `dashboard-study` | Launch the Study Mode overlay |
| `dashboard-diary` | Launch the Obsidian Diary overlay |
| `dashboard-agent` | Launch the on-demand embedded CLI agent |
| `dashboard-doctor` | Run the 8-point health, security & RAM audit |
| `dashboard-updater` | Check for updates or roll back installed versions |
| `dashboard-upgrade` | Pull latest `main` and run `install.sh` atomically |

## Repository Structure

```text
desktop-dashboard/
├── .github/            # GitHub Actions CI, issue forms, and PR template
├── docs/               # Architecture, plugin guide, and FX Studio docs
├── packaging/          # Linux desktop entries, autostart, and systemd user units
├── plugins/            # Optional standalone plugins (e.g. Study Mode intermission videos)
├── scripts/            # Userscripts and repo audit runner (scripts/audit.py)
├── src/dashboard/      # Core Python package, modules, and native C helper
├── tests/              # Automated unittest suite
├── install.sh          # Atomic versioned installer
├── Makefile            # Developer shortcuts (make test, make audit, make dry-run)
└── pyproject.toml      # PEP 621 package metadata & tooling configuration
```

## Optional Plugins

- **[Study Mode Intermission Video Plugin](plugins/intermission/README.md)** — plays fullscreen, borderless break-start and break-end `.mp4` clips (bring your own media in `~/.config/desktop-dashboard/intermission/`) with `mpv`/`vlc`/`ffplay` and a toggleable `systemd --user` service.

## Documentation & Contributing

- [Architecture & Plugin Guide](docs/ARCHITECTURE.md)
- [FX & Motion Studio Guide](docs/FX_STUDIO.md)
- [Contributing Guidelines](CONTRIBUTING.md)
- [Changelog](CHANGELOG.md)
- [Security Policy](SECURITY.md)

## Note

This started as a fun personal project for my own Linux desktop before I decided to make it public. Most of the code was vibe-coded with AI while I came up with the features, tested everything on my own PC, and reported/fixed bugs along the way.

I'm not going to be super active here. updates and PR reviews will be rare and only happen when I have free time. Feel free to fork it and make it your own.

## License

Released under the [MIT License](LICENSE).
