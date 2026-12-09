#!/usr/bin/env python3
"""Repository health audit: strict compile, module imports, shell syntax, GTK3 CSS, and unit tests."""

from __future__ import annotations

import argparse
import importlib
import pathlib
import py_compile
import subprocess
import sys
import unittest
import warnings

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = ROOT / "src"


def check_py_compile() -> int:
    py_files = sorted(
        p for p in ROOT.rglob("*.py")
        if ".git" not in p.parts and "__pycache__" not in p.parts
    )
    with warnings.catch_warnings():
        warnings.simplefilter("error", SyntaxWarning)
        for path in py_files:
            py_compile.compile(str(path), doraise=True)
    print(f"[PASS] Strict py_compile: {len(py_files)}/{len(py_files)} Python files")
    return len(py_files)


def check_imports() -> int:
    if str(SRC) not in sys.path:
        sys.path.insert(0, str(SRC))
    pkg_dir = SRC / "dashboard"
    mod_names: list[str] = []
    for path in sorted(pkg_dir.rglob("*.py")):
        rel = path.relative_to(SRC).with_suffix("")
        parts = list(rel.parts)
        if parts[-1] == "__init__":
            parts = parts[:-1]
        mod_names.append(".".join(parts))
    for name in mod_names:
        importlib.import_module(name)
    print(f"[PASS] Module imports: {len(mod_names)}/{len(mod_names)} dashboard modules")
    return len(mod_names)


def check_shell_syntax() -> None:
    install_sh = ROOT / "install.sh"
    res = subprocess.run(["bash", "-n", str(install_sh)], capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"bash -n install.sh failed:\n{res.stderr}")
    print("[PASS] Shell syntax: install.sh")


def check_gtk3_css() -> None:
    if str(SRC) not in sys.path:
        sys.path.insert(0, str(SRC))
    try:
        import gi  # type: ignore[import-not-found]
        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk  # type: ignore[import-not-found]
    except Exception:
        print("[SKIP] GTK3 CSS check (PyGObject/GTK3 not available in this Python)")
        return

    from dashboard.config import DEFAULT_CONFIG
    from dashboard.themes import THEME_PRESETS
    from dashboard.widget import _build_css as build_widget_css
    from dashboard.settings_app import _build_settings_css
    from dashboard.study_overlay import _build_study_css
    import copy

    checked = 0
    for preset in THEME_PRESETS:
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["theme"]["preset"] = preset
        for css_bytes in (build_widget_css(cfg), _build_settings_css(cfg), _build_study_css(cfg)):
            prov = Gtk.CssProvider()
            prov.load_from_data(css_bytes if isinstance(css_bytes, bytes) else css_bytes.encode("utf-8"))
            checked += 1
    print(f"[PASS] GTK3 CSS validation: {checked}/{checked} theme builds")


def check_tests() -> int:
    if str(SRC) not in sys.path:
        sys.path.insert(0, str(SRC))
    suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"))
    runner = unittest.TextTestRunner(verbosity=1)
    result = runner.run(suite)
    if not result.wasSuccessful():
        raise SystemExit(1)
    print(f"[PASS] Unit tests: {result.testsRun}/{result.testsRun} passed")
    return result.testsRun


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Desktop Dashboard repository audit.")
    parser.add_argument(
        "--no-tests",
        action="store_true",
        help="Run strict compile, module imports, and shell syntax checks only (skip GTK3 CSS & unittest).",
    )
    args = parser.parse_args(argv)
    check_py_compile()
    check_imports()
    check_shell_syntax()
    if not args.no_tests:
        check_gtk3_css()
        check_tests()
    print("ALL AUDIT CHECKS PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
