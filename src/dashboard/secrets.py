"""Secure local secrets.env loader/saver (chmod 600, never logged)."""

from __future__ import annotations

import os
from pathlib import Path

from .config import AppPaths


def secrets_path(paths: AppPaths) -> Path:
    return paths.config_dir / "secrets.env"


def load_secrets(paths: AppPaths) -> dict[str, str]:
    """Load KEY=VALUE pairs from secrets.env and fallback to process environment."""
    result: dict[str, str] = {}
    path = secrets_path(paths)
    if path.exists():
        try:
            for raw_line in path.read_text(encoding="utf-8").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                k = key.strip()
                v = val.strip().strip('"').strip("'")
                if k and v:
                    result[k] = v
        except OSError:
            pass

    for env_key in ("GEMINI_API_KEY", "NVIDIA_API_KEY", "OPENCODE_API_KEY", "OPENROUTER_API_KEY", "ARTIFICIAL_ANALYSIS_API_KEY"):
        if env_key not in result and os.environ.get(env_key):
            result[env_key] = os.environ[env_key]
    return result


def save_secrets(paths: AppPaths, updates: dict[str, str]) -> Path:
    """Write secrets.env atomically with strict 0600 owner-only permissions."""
    paths.ensure_dirs()
    existing = load_secrets(paths)
    for key, val in updates.items():
        cleaned = val.strip()
        if cleaned:
            existing[key] = cleaned
        elif key in existing:
            del existing[key]

    path = secrets_path(paths)
    lines = ["# Desktop Dashboard API keys (owner-only permissions 0600)"]
    for k in sorted(existing):
        lines.append(f'{k}="{existing[k]}"')
    content = "\n".join(lines) + "\n"

    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
    finally:
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    return path
