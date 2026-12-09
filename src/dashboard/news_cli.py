"""Dedicated short-lived CLI for refreshing diverse AI news immediately (dashboard-news)."""

from __future__ import annotations

import argparse
import fcntl
import sys

from .config import AppPaths, load_config
from .modules.news import fetch_news
from .runner import run_update


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Refresh diverse AI News immediately.")
    parser.add_argument("--refresh", action="store_true", help="Force-fetch fresh unseen news stories.")
    args = parser.parse_args(argv)

    paths = AppPaths.detect()
    paths.ensure_dirs()
    _lf = open(paths.runtime_dir / 'news_cli.lock', 'w', encoding='utf-8')
    try:
        fcntl.flock(_lf.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        _lf.close()
        return 0
    cfg = load_config(paths)
    fetch_news(paths, cfg, force_ai=True)
    run_update(paths, render_only=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
