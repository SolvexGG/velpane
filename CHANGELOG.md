# Changelog

All notable changes to **Desktop Dashboard** are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- **Repository Reorganization**: Standardized GitHub layout with `packaging/`, `docs/`, `pyproject.toml`, `Makefile`, `scripts/audit.py`, GitHub Actions CI, and community health files (`CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `SECURITY.md`, issue & PR templates).
- **FX & Motion Studio** (`fx_engine.py`, Settings Studio): 3D perspective card tilt, click jelly physics, mouse water ripples & caustics, 7 procedural Cairo backdrop shaders, custom image/GIF/video/sticker backdrops, interactive Cubic Bézier & Spring curve editor, and per-section style studio (all OFF by default for 0% idle overhead).
- **Study Mode Enhancements**: Collapsible Agenda panel inside Study Overlay, 5-minute Save Grace Period before minimizing non-whitelisted apps, utility/screenshot app whitelisting (CopyQ, EasyEffects, HW monitors), LaTeX math rendering in study notes, one-click Resume Study Session, and live same-day schedule extension (`+15m`, `+30m`, `+1h`, `Until`).

## [9.0.0] - 2026-12-01

### Added
- Atomic versioned installer (`install.sh`) with `current`/`previous` symlink rollback (`dashboard-updater`).
- Modular GTK3 + Cairo desktop widget with Weather, AI News, PC Hardware price tracker, Today's Agenda + Backlog, System Monitor, AI Intelligence Index, and on-demand Prism CLI Agent.
- Dedicated Settings Studio (`dashboard-settings`), Study Mode overlay (`dashboard-study`), Obsidian Diary overlay (`dashboard-diary`), and 8-point health audit (`dashboard-doctor`).
