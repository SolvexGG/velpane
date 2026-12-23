"""Multi-Provider + OmniRoute/Pi Agent Backend with live model catalog & custom providers."""

from __future__ import annotations

import base64
import json
import os
import shlex
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import AppPaths, load_config, read_json_safe, save_config, write_json_atomic
from .llm import default_providers_list, normalize_completions_url
from .secrets import load_secrets, save_secrets

OMNIROUTE_HOST = "127.0.0.1"
OMNIROUTE_PORT = 20128
OMNIROUTE_BASE = f"http://{OMNIROUTE_HOST}:{OMNIROUTE_PORT}/v1"
OMNIROUTE_CHAT_URL = f"{OMNIROUTE_BASE}/chat/completions"
OMNIROUTE_MODELS_URL = f"{OMNIROUTE_BASE}/models"
DEFAULT_MODEL = "omni-best-free"

DEFAULT_AGENT_CLIS: list[dict[str, Any]] = [
    {
        "id": "pi",
        "name": "Pi",
        "command": "pi",
        "needs_omniroute": True,
        "workdir": "",
        "env": {},
        "enabled": True,
    },
    {
        "id": "hermes",
        "name": "Hermes",
        "command": "hermes --tui || hermes",
        "needs_omniroute": True,
        "workdir": "",
        "env": {},
        "enabled": True,
    },
]

PRESET_AGENT_CLIS: list[dict[str, Any]] = [
    {"id": "claude", "name": "Claude", "command": "claude", "needs_omniroute": False, "workdir": "", "env": {}, "enabled": True},
    {"id": "codex", "name": "Codex", "command": "codex", "needs_omniroute": False, "workdir": "", "env": {}, "enabled": True},
    {"id": "opencode", "name": "OpenCode", "command": "opencode", "needs_omniroute": False, "workdir": "", "env": {}, "enabled": True},
    {"id": "goose", "name": "Goose", "command": "goose session", "needs_omniroute": False, "workdir": "", "env": {}, "enabled": True},
    {"id": "cursor", "name": "Cursor", "command": "cursor-agent", "needs_omniroute": False, "workdir": "", "env": {}, "enabled": True},
    {"id": "gemini", "name": "Gemini", "command": "gemini", "needs_omniroute": False, "workdir": "", "env": {}, "enabled": True},
    {"id": "antigravity", "name": "Antigravity", "command": "antigravity", "needs_omniroute": False, "workdir": "", "env": {}, "enabled": True},
]

_PROTECTED_SHELLS: set[str] = {"sh", "bash", "zsh", "fish", "dash", "env", "sudo", "python", "python3", "node", "npx"}


def slugify_cli_id(name: str, existing_ids: set[str] | None = None) -> str:
    base = "".join(ch if ch.isalnum() else "-" for ch in name.strip().lower()).strip("-")
    while "--" in base:
        base = base.replace("--", "-")
    base = base or "custom-cli"
    if not existing_ids or base not in existing_ids:
        return base
    idx = 2
    while f"{base}-{idx}" in existing_ids:
        idx += 1
    return f"{base}-{idx}"


def parse_env_lines(raw: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in (raw or "").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        k = k.strip()
        if k:
            out[k] = v.strip()
    return out


def format_env_lines(env: dict[str, Any] | None) -> str:
    if not isinstance(env, dict):
        return ""
    return "\n".join(f"{k}={v}" for k, v in env.items() if str(k).strip())


def get_configured_clis(config: dict[str, Any], *, only_enabled: bool = False) -> list[dict[str, Any]]:
    raw = config.get("agent", {}).get("clis")
    source = raw if isinstance(raw, list) and raw else DEFAULT_AGENT_CLIS
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in source:
        if not isinstance(item, dict):
            continue
        cmd = str(item.get("command", "")).strip()
        name = str(item.get("name", "")).strip()
        cid = str(item.get("id", "")).strip().lower() or slugify_cli_id(name or cmd, seen)
        if not cmd or cid in seen:
            continue
        seen.add(cid)
        env_raw = item.get("env", {})
        env_clean = {str(k).strip(): str(v) for k, v in env_raw.items() if str(k).strip()} if isinstance(env_raw, dict) else {}
        entry = {
            "id": cid,
            "name": name or cid.title(),
            "command": cmd,
            "desktop_app": str(item.get("desktop_app", "")).strip(),
            "needs_omniroute": bool(item.get("needs_omniroute", cid in ("pi", "hermes"))),
            "workdir": str(item.get("workdir", "")).strip(),
            "env": env_clean,
            "enabled": bool(item.get("enabled", True)),
        }
        if only_enabled and not entry["enabled"]:
            continue
        out.append(entry)
    if not out:
        return [dict(c, env=dict(c["env"])) for c in DEFAULT_AGENT_CLIS]
    return out


def resolve_cli_profile(config: dict[str, Any], cli_id: str | None) -> dict[str, Any]:
    clis = get_configured_clis(config, only_enabled=False)
    wanted = (cli_id or str(config.get("agent", {}).get("default_cli", "pi"))).strip().lower()
    for item in clis:
        if item["id"].lower() == wanted:
            return item
    for item in clis:
        if item.get("enabled", True):
            return item
    return clis[0]



DESKTOP_APP_CANDIDATES: dict[str, tuple[str, ...]] = {
    "hermes": ("hermes-desktop", "hermes-app", "hermes-agent"),
    "goose": ("goose-desktop", "goose-app", "Goose", "block-goose"),
    "pi": ("pi-desktop", "pi-app"),
    "opencode": ("opencode-desktop", "opencode-app", "OpenCode"),
    "claude": ("claude-desktop", "claude"),
    "cursor": ("cursor",),
    "antigravity": ("antigravity",),
}


def _find_desktop_entry_id(candidate: str) -> str | None:
    """Return a matching .desktop filename stem if installed in standard XDG dirs."""
    stem = candidate[:-8] if candidate.endswith(".desktop") else candidate
    if not stem or "/" in stem or "\\" in stem:
        return None
    search_dirs = (
        Path.home() / ".local/share/applications",
        Path("/usr/local/share/applications"),
        Path("/usr/share/applications"),
        Path("/var/lib/flatpak/exports/share/applications"),
    )
    for app_dir in search_dirs:
        if (app_dir / f"{stem}.desktop").is_file():
            return stem
    return None


def find_desktop_app_launcher(target: dict[str, Any]) -> list[str] | None:
    """Resolve an executable argv list for launching an agent's desktop app, or None."""
    cid = str(target.get("id") or "").strip().lower()
    configured = str(target.get("desktop_app") or "").strip()
    candidates: list[str] = []
    if configured:
        candidates.append(configured)
    for built_in in DESKTOP_APP_CANDIDATES.get(cid, ()):
        if built_in not in candidates:
            candidates.append(built_in)

    gtk_launch = shutil.which("gtk-launch")
    for cand in candidates:
        tokens = shlex.split(cand) if " " in cand else [cand]
        if not tokens:
            continue
        exe = tokens[0]
        if exe.endswith(".desktop"):
            if gtk_launch and _find_desktop_entry_id(exe):
                return [gtk_launch, exe]
            continue
        if Path(exe).is_file() and os.access(exe, os.X_OK):
            return tokens
        resolved = shutil.which(exe)
        if resolved:
            return [resolved, *tokens[1:]]
        if len(tokens) == 1 and gtk_launch:
            desk_id = _find_desktop_entry_id(exe)
            if desk_id:
                return [gtk_launch, desk_id]
    return None


def list_local_agent_targets(config: dict[str, Any]) -> list[dict[str, Any]]:
    """Return enabled Agent Service harnesses plus core local MCP presets (Hermes, Goose, Pi, OpenCode)."""
    configured = get_configured_clis(config, only_enabled=True)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in configured:
        cid = str(item.get("id") or "").strip().lower()
        if not cid or cid in seen:
            continue
        seen.add(cid)
        entry = dict(item)
        entry["configured"] = True
        entry["has_desktop_app"] = find_desktop_app_launcher(entry) is not None
        out.append(entry)

    core_presets = [p for p in (*DEFAULT_AGENT_CLIS, *PRESET_AGENT_CLIS) if p["id"] in ("hermes", "goose", "pi", "opencode")]
    for preset in core_presets:
        cid = preset["id"].lower()
        if cid in seen:
            continue
        seen.add(cid)
        entry = dict(preset, env=dict(preset.get("env") or {}), desktop_app="", configured=False)
        entry["has_desktop_app"] = find_desktop_app_launcher(entry) is not None
        out.append(entry)
    return out


def launch_local_agent_target(
    target: dict[str, Any],
    *,
    launch_mode: str = "terminal",
    mcp_endpoint: str = "",
    auth_token: str = "",
) -> dict[str, Any]:
    """Launch a local CLI harness or its desktop app with optional Coaching MCP env vars."""
    name = str(target.get("name") or target.get("id") or "Agent").strip()
    cid = str(target.get("id") or "").strip().lower()
    mode = str(launch_mode or "terminal").strip().lower()

    child_env = os.environ.copy()
    if isinstance(target.get("env"), dict):
        for k, v in target["env"].items():
            if str(k).strip():
                child_env[str(k).strip()] = str(v)
    if mcp_endpoint:
        child_env["VELPANE_MCP_URL"] = mcp_endpoint
    if auth_token:
        child_env["VELPANE_MCP_TOKEN"] = auth_token

    workdir = str(target.get("workdir") or "").strip()
    cwd = workdir if (workdir and Path(workdir).is_dir()) else None

    if mode == "desktop":
        launcher = find_desktop_app_launcher(target)
        if not launcher:
            return {
                "ok": False,
                "error": f"No desktop app found for {name}. Set 'desktop_app' in Agent config or launch in Terminal.",
            }
        try:
            subprocess.Popen(
                launcher,
                env=child_env,
                cwd=cwd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return {"ok": True, "mode": "desktop", "argv": launcher, "name": name}
        except OSError as exc:
            return {"ok": False, "error": f"Failed to launch {name} desktop app: {exc}"}

    # Terminal / CLI harness mode
    if target.get("configured") and cid:
        argv = [sys.executable, "-m", "dashboard.agent_widget", "--cli", cid]
        try:
            subprocess.Popen(
                argv,
                env=child_env,
                cwd=cwd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return {"ok": True, "mode": "terminal", "argv": argv, "name": name}
        except OSError as exc:
            return {"ok": False, "error": f"Failed to launch {name} widget: {exc}"}

    cmd_str = str(target.get("command") or "").strip()
    term = shutil.which("xfce4-terminal") or shutil.which("x-terminal-emulator")
    if not term:
        return {"ok": False, "error": "No terminal emulator found (xfce4-terminal / x-terminal-emulator)."}
    shell_cmd = f"{cmd_str}; exec bash"
    if Path(term).name == "xfce4-terminal":
        argv = [term, f"--title=Velpane · {name}", "-e", f"bash -lc {shlex.quote(shell_cmd)}"]
    else:
        argv = [term, "-e", "bash", "-lc", shell_cmd]
    try:
        subprocess.Popen(
            argv,
            env=child_env,
            cwd=cwd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return {"ok": True, "mode": "terminal", "argv": argv, "name": name}
    except OSError as exc:
        return {"ok": False, "error": f"Failed to open terminal for {name}: {exc}"}


def _atomic_write_text(path: Path, text: str, *, mode: int = 0o600) -> None:
    """Atomically write a UTF-8 config file with owner-only permissions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        backup = path.with_name(f"{path.name}.bak.velpane")
        if not backup.exists():
            try:
                shutil.copy2(path, backup)
            except OSError:
                pass
    tmp = path.with_name(f".{path.name}.velpane.tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    os.replace(tmp, path)


def _upsert_yaml_section_entry(raw_text: str, section: str, entry_key: str, entry_lines: list[str]) -> str:
    """Insert or replace a 2-space-indented entry under a top-level YAML mapping without PyYAML."""
    lines = raw_text.splitlines()
    sec_header = f"{section}:"
    sec_idx: int | None = None
    for idx, line in enumerate(lines):
        if line.rstrip() == sec_header:
            sec_idx = idx
            break

    block = [f"  {entry_key}:", *entry_lines]
    if sec_idx is None:
        out = list(lines)
        if out and out[-1].strip():
            out.append("")
        out.append(sec_header)
        out.extend(block)
        return "\n".join(out) + "\n"

    # Find the end of the top-level section
    sec_end = len(lines)
    for idx in range(sec_idx + 1, len(lines)):
        s = lines[idx]
        if s and not s[0].isspace() and not s.lstrip().startswith("#"):
            sec_end = idx
            break

    # Check if entry_key already exists inside [sec_idx+1, sec_end)
    key_prefix = f"  {entry_key}:"
    entry_start: int | None = None
    for idx in range(sec_idx + 1, sec_end):
        if lines[idx].rstrip() == key_prefix or lines[idx].startswith(key_prefix + " "):
            entry_start = idx
            break

    if entry_start is not None:
        entry_end = sec_end
        for idx in range(entry_start + 1, sec_end):
            s = lines[idx]
            if s.strip() and not s.startswith("    ") and not s.lstrip().startswith("#"):
                entry_end = idx
                break
        new_lines = lines[:entry_start] + block + lines[entry_end:]
    else:
        insert_at = sec_end
        while insert_at > sec_idx + 1 and not lines[insert_at - 1].strip():
            insert_at -= 1
        new_lines = lines[:insert_at] + block + lines[insert_at:]

    return "\n".join(new_lines) + "\n"


def configure_local_agent_mcp(
    agent_id: str,
    mcp_endpoint: str,
    *,
    config_path: Path | None = None,
    server_name: str = "velpane",
) -> dict[str, Any]:
    """Register Velpane Coaching MCP in a local agent's config using env-var auth (never hardcoded tokens)."""
    cid = str(agent_id or "").strip().lower()
    endpoint = str(mcp_endpoint or "").strip() or "http://127.0.0.1:17421/mcp"
    sname = str(server_name or "velpane").strip() or "velpane"

    if cid == "opencode":
        cfg_file = config_path or (Path.home() / ".config/opencode/opencode.json")
        data: dict[str, Any] = {}
        if cfg_file.is_file():
            try:
                loaded = json.loads(cfg_file.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    data = loaded
            except (OSError, json.JSONDecodeError) as exc:
                return {"ok": False, "error": f"Could not parse {cfg_file}: {exc}"}
        mcp_root = data.setdefault("mcp", {})
        if not isinstance(mcp_root, dict):
            mcp_root = {}
            data["mcp"] = mcp_root
        entry = {
            "type": "remote",
            "url": endpoint,
            "oauth": False,
            "protocol": "legacy",
            "headers": {
                "Authorization": "Bearer {env:VELPANE_MCP_TOKEN}",
            },
        }
        # Support OpenCode v2 ("mcp.servers.<name>") by default; preserve v1 layout if already populated without "servers".
        if "servers" in mcp_root or not any(
            isinstance(v, dict) and "type" in v for v in mcp_root.values()
        ):
            servers = mcp_root.setdefault("servers", {})
            if not isinstance(servers, dict):
                servers = {}
                mcp_root["servers"] = servers
            servers[sname] = entry
        else:
            mcp_root[sname] = entry
        try:
            _atomic_write_text(cfg_file, json.dumps(data, indent=2) + "\n", mode=0o600)
        except OSError as exc:
            return {"ok": False, "error": f"Failed writing {cfg_file}: {exc}"}
        return {
            "ok": True,
            "agent": "opencode",
            "config_path": str(cfg_file),
            "message": f"Configured '{sname}' MCP in {cfg_file.name} (env-var auth).",
        }

    if cid == "goose":
        cfg_file = config_path or (Path.home() / ".config/goose/config.yaml")
        raw = cfg_file.read_text(encoding="utf-8") if cfg_file.is_file() else ""
        entry_lines = [
            "    enabled: true",
            "    type: streamable_http",
            f"    name: {sname}",
            "    description: Velpane Coaching Mode MCP server",
            f"    uri: {endpoint}",
            "    headers:",
            '      Authorization: "Bearer ${VELPANE_MCP_TOKEN}"',
        ]
        updated = _upsert_yaml_section_entry(raw, "extensions", sname, entry_lines)
        try:
            _atomic_write_text(cfg_file, updated, mode=0o600)
        except OSError as exc:
            return {"ok": False, "error": f"Failed writing {cfg_file}: {exc}"}
        return {
            "ok": True,
            "agent": "goose",
            "config_path": str(cfg_file),
            "message": f"Configured '{sname}' extension in {cfg_file.name} (env-var auth).",
        }

    if cid == "hermes":
        cfg_file = config_path or (Path.home() / ".hermes/config.yaml")
        raw = cfg_file.read_text(encoding="utf-8") if cfg_file.is_file() else ""
        entry_lines = [
            f"    url: {endpoint}",
            "    headers:",
            '      Authorization: "Bearer ${VELPANE_MCP_TOKEN}"',
        ]
        updated = _upsert_yaml_section_entry(raw, "mcp_servers", sname, entry_lines)
        try:
            _atomic_write_text(cfg_file, updated, mode=0o600)
        except OSError as exc:
            return {"ok": False, "error": f"Failed writing {cfg_file}: {exc}"}
        return {
            "ok": True,
            "agent": "hermes",
            "config_path": str(cfg_file),
            "message": f"Configured '{sname}' MCP in ~/.hermes/{cfg_file.name} (env-var auth).",
        }

    return {
        "ok": True,
        "agent": cid or "custom",
        "config_path": "",
        "message": f"{cid or 'Agent'} receives VELPANE_MCP_URL & VELPANE_MCP_TOKEN via env on Open.",
    }


def chats_file(paths: AppPaths) -> Path:
    return paths.data_dir / "agent_chats.json"


def _pid_file(paths: AppPaths) -> Path:
    return paths.runtime_dir / "agent_services.json"


def _discover_omniroute_key(paths: AppPaths) -> str:
    sec = load_secrets(paths)
    if sec.get("OMNIROUTE_API_KEY"):
        return sec["OMNIROUTE_API_KEY"]
    if os.environ.get("OMNIROUTE_API_KEY"):
        return os.environ["OMNIROUTE_API_KEY"]
    for cand in (
        Path.home() / ".pi/agent/models.json",
        Path.home() / ".config/omniroute/config.json",
    ):
        if cand.exists():
            try:
                data = json.loads(cand.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    for k in ("apiKey", "api_key", "key"):
                        if isinstance(data.get(k), str) and data[k].strip():
                            return data[k].strip()
            except (OSError, json.JSONDecodeError):
                pass
    return "local"


def is_omniroute_up(timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection((OMNIROUTE_HOST, OMNIROUTE_PORT), timeout=timeout):
            return True
    except OSError:
        return False


def start_omniroute_if_needed(paths: AppPaths) -> tuple[bool, str]:
    if is_omniroute_up():
        return True, "Ready"
    log_file = open(paths.cache_dir / "omniroute.log", "w", encoding="utf-8")
    proc = subprocess.Popen(
        ["/bin/bash", "-lic", "exec omniroute"],
        stdout=log_file,
        stderr=log_file,
        start_new_session=True,
        env=os.environ.copy(),
    )
    log_file.close()
    pids = read_json_safe(_pid_file(paths), {})
    pids["omniroute_pid"] = proc.pid
    write_json_atomic(_pid_file(paths), pids, fsync=False)
    for _ in range(40):
        if is_omniroute_up(0.25):
            return True, "Ready"
        time.sleep(0.25)
    return False, "Starting…"


def stop_agent_services(paths: AppPaths) -> None:
    """Shut down OmniRoute, Pi, Hermes (including detached gateway), and Agent UI cleanly."""
    import os as _os
    subprocess.run(["pkill", "-f", "omniroute"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["pkill", "-x", "pi"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["pkill", "-f", "hermes_cli\\.main"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["pkill", "-x", "hermes"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        cfg = load_config(paths)
        for cli in get_configured_clis(cfg, only_enabled=False):
            tok = cli["command"].strip().split()[0] if cli["command"].strip() else ""
            exe = os.path.basename(tok)
            if exe and exe not in _PROTECTED_SHELLS and exe not in ("pi", "hermes"):
                subprocess.run(["pkill", "-x", exe], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass
    pf = _pid_file(paths)
    if pf.exists():
        try:
            pf.unlink()
        except OSError:
            pass
    # Kill agent_widget LAST so in-process callers finish stopping OmniRoute & Hermes first!
    my_pid = str(_os.getpid())
    try:
        out = subprocess.check_output(["pgrep", "-f", "dashboard\\.agent_widget"], text=True, stderr=subprocess.DEVNULL)
        for line in out.splitlines():
            pid = line.strip()
            if pid and pid != my_pid:
                subprocess.run(["kill", pid], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (subprocess.CalledProcessError, OSError):
        pass


def list_all_selectable_models(paths: AppPaths) -> list[dict[str, str]]:
    """Build unified Goose/OpenCode-style catalog: OmniRoute/Pi models + all custom/direct providers."""
    entries: list[dict[str, str]] = [
        {"provider": "OmniRoute", "model": DEFAULT_MODEL, "base_url": OMNIROUTE_CHAT_URL, "secret_key": "OMNIROUTE_API_KEY"}
    ]
    seen: set[tuple[str, str]] = {("OmniRoute", DEFAULT_MODEL)}

    # 1. Live OmniRoute / Pi catalog (/v1/models)
    if is_omniroute_up(0.3):
        key = _discover_omniroute_key(paths)
        req = urllib.request.Request(
            OMNIROUTE_MODELS_URL,
            headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=3.5) as resp:
                payload = json.loads(resp.read(500_000).decode("utf-8", errors="replace"))
            for item in payload.get("data", []):
                mid = str(item.get("id", "")).strip() if isinstance(item, dict) else ""
                if mid and ("OmniRoute", mid) not in seen:
                    seen.add(("OmniRoute", mid))
                    entries.append(
                        {"provider": "OmniRoute", "model": mid, "base_url": OMNIROUTE_CHAT_URL, "secret_key": "OMNIROUTE_API_KEY"}
                    )
        except (OSError, urllib.error.URLError, json.JSONDecodeError, ValueError):
            pass

    # 2. Direct & Custom Providers from config.json (Gemini, NVIDIA NIM, OpenCode Zen, OpenRouter, Custom)
    cfg = load_config(paths)
    providers = cfg.get("ai_providers") or default_providers_list()
    for prov in providers:
        if not isinstance(prov, dict) or not prov.get("enabled", True):
            continue
        pname = str(prov.get("name", "Custom")).strip()
        burl = normalize_completions_url(str(prov.get("base_url", "")))
        skey = str(prov.get("secret_key", "")).strip()
        raw_m = str(prov.get("model", "")).strip()
        if not burl:
            continue
        models = [m.strip() for m in raw_m.split(",") if m.strip()] or ["auto-best-free"]
        # Expand auto-best-free into concrete top pick for direct chat
        if models == ["auto-best-free"]:
            if "googleapis.com" in burl:
                models = ["gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-4-hydrogen"]
            elif "nvidia.com" in burl:
                models = ["meta/llama-3.3-70b-instruct", "qwen/qwen2.5-72b-instruct"]
            elif "opencode.ai" in burl:
                models = ["nemotron-3.5-lightning-free", "x-preview-f-free"]
            elif "openrouter.ai" in burl:
                models = ["openrouter/free"]
        for mid in models:
            if (pname, mid) not in seen:
                seen.add((pname, mid))
                entries.append({"provider": pname, "model": mid, "base_url": burl, "secret_key": skey})

    return entries


def add_custom_provider(paths: AppPaths, name: str, base_url: str, model: str, api_key: str) -> dict[str, str]:
    """Save a custom OpenAI-compatible provider + model (Goose/OpenCode style) into config.json + secrets.env."""
    clean_name = name.strip() or "Custom AI"
    clean_url = normalize_completions_url(base_url)
    clean_model = model.strip()
    slug = "".join(ch if ch.isalnum() else "_" for ch in clean_name.lower()).strip("_") or "custom"
    skey = f"PROVIDER_KEY_{slug.upper()}"

    cfg = load_config(paths)
    provs = cfg.setdefault("ai_providers", default_providers_list())
    updated = False
    for p in provs:
        if p.get("id") == slug or p.get("name") == clean_name:
            p["base_url"] = clean_url
            p["model"] = clean_model
            p["secret_key"] = skey
            p["enabled"] = True
            updated = True
            break
    if not updated:
        provs.append(
            {"id": slug, "name": clean_name, "base_url": clean_url, "model": clean_model, "secret_key": skey, "enabled": True}
        )
    save_config(paths, cfg, fsync=False)
    if api_key.strip():
        save_secrets(paths, {skey: api_key.strip()})
    return {"provider": clean_name, "model": clean_model, "base_url": clean_url, "secret_key": skey}


def load_chats(paths: AppPaths) -> list[dict[str, Any]]:
    data = read_json_safe(chats_file(paths), {"chats": []})
    chats = data.get("chats", [])
    return chats if isinstance(chats, list) else []


def save_chats(paths: AppPaths, chats: list[dict[str, Any]]) -> None:
    write_json_atomic(chats_file(paths), {"chats": chats[:40]}, fsync=False)


def create_new_chat(paths: AppPaths) -> dict[str, Any]:
    chat = {
        "id": uuid.uuid4().hex[:10],
        "title": "New conversation",
        "updated": datetime.now().strftime("%b %d %I:%M %p"),
        "messages": [],
    }
    chats = load_chats(paths)
    chats.insert(0, chat)
    save_chats(paths, chats)
    return chat


def send_to_agent(
    messages: list[dict[str, str]],
    paths: AppPaths,
    *,
    target: dict[str, str],
) -> tuple[str, str]:
    endpoint = target.get("base_url", OMNIROUTE_CHAT_URL)
    model = target.get("model", DEFAULT_MODEL)
    prov_name = target.get("provider", "OmniRoute")
    skey = target.get("secret_key", "OMNIROUTE_API_KEY")

    if "127.0.0.1:20128" in endpoint:
        ok, st = start_omniroute_if_needed(paths)
        if not ok:
            return f"OmniRoute offline ({st}). Pick a direct provider or start OmniRoute.", "offline"
        api_key = _discover_omniroute_key(paths)
    else:
        sec = load_secrets(paths)
        api_key = sec.get(skey, "").strip()
        if not api_key and "opencode.ai/zen" in endpoint:
            api_key = "public"
        if not api_key:
            return f"No API key saved for {prov_name}. Add it via '+ Custom Provider' or Settings.", "no_key"

    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": "You are Velpane Agent, a concise and helpful desktop assistant."}
        ] + messages[-14:],
        "max_tokens": 900,
        "temperature": 0.4,
        "stream": False,
    }
    if "generativelanguage.googleapis.com" in endpoint:
        payload["reasoning_effort"] = "minimal"

    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=90.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        content = data.get("choices", [{}])[0].get("message", {}).get("content", "")
        if content:
            return str(content).strip(), f"{prov_name}: {data.get('model', model)}"
        return "Empty response (try another model from the upward picker).", "empty"
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")[:160]
        return f"{prov_name} HTTP {exc.code}: {err_body}", "error"
    except (urllib.error.URLError, OSError, json.JSONDecodeError, ValueError) as exc:
        return f"{prov_name} error: {exc}", "error"


def transcribe_wav_audio(wav_path: Path, paths: AppPaths) -> str:
    secrets = load_secrets(paths)
    api_key = secrets.get("GEMINI_API_KEY", "").strip()
    if not api_key or not wav_path.exists():
        return ""
    audio_b64 = base64.b64encode(wav_path.read_bytes()).decode("ascii")
    url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent"
    payload = {
        "contents": [
            {
                "parts": [
                    {"text": "Transcribe the spoken words accurately. Return ONLY plain text."},
                    {"inline_data": {"mime_type": "audio/wav", "data": audio_b64}},
                ]
            }
        ],
        "generationConfig": {"temperature": 0.0, "maxOutputTokens": 250},
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=18.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
        return "".join(str(p.get("text", "")) for p in parts).strip()
    except (OSError, urllib.error.URLError, json.JSONDecodeError, ValueError):
        return ""


def speak_text_async(text: str) -> None:
    cleaned = " ".join(text.replace("*", "").replace("`", "").replace("#", "").split())[:500]
    if not cleaned:
        return
    tts = shutil.which("spd-say") or shutil.which("espeak-ng") or shutil.which("espeak")
    if tts:
        subprocess.Popen([tts, cleaned], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
