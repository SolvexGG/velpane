"""Unified zero-bloat OpenAI-compatible multi-provider LLM router ('auto-best-free').

Features:
- 0 MB resident RAM (pure stdlib urllib.request)
- Built-in 'auto-best-free' ranked free-model ladders for Gemini, NVIDIA NIM, OpenCode Zen, and OpenRouter
- RAM-backed (tmpfs) 15-minute cooldown cache for rate-limited (429/503) models so refreshes stay instant
- Optional provider rotation ('ai_routing_mode': 'auto_best_free' | 'rotate_providers')
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from typing import Any

from .config import AppPaths, read_json_safe, write_json_atomic
from .secrets import load_secrets

COOLDOWN_SEC = 900  # Skip a 429/503 model for 15 minutes

# Ranked best-free model ladders per provider (strongest -> fastest/lowest contention)
BEST_FREE_LADDERS: dict[str, list[str]] = {
    "gemini": [
        "gemini-4-hydrogen",
        "gemini-3.8-flash",
        "gemini-3.6-flash",
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
    ],
    "nvidia_nim": [
        "meta/llama-3.3-70b-instruct",
        "qwen/qwen2.5-72b-instruct",
        "mistralai/mistral-small-24b-instruct",
        "nvidia/llama-3.1-nemotron-70b-instruct",
    ],
    "opencode_zen": [
        "x-preview-f-free",
        "nemotron-3-ultra-free",
        "nemotron-3.5-lightning-free",
        "hy3-free",
        "laguna-s-2.1-free",
    ],
    "openrouter": [
        "openrouter/free",
        "google/gemma-4-31b-it:free",
        "meta-llama/llama-3.3-70b-instruct:free",
    ],
}

PROVIDER_PRESETS: dict[str, dict[str, str]] = {
    "Google Gemini": {
        "id": "gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        "model": "auto-best-free",
        "secret_key": "GEMINI_API_KEY",
    },
    "NVIDIA NIM": {
        "id": "nvidia_nim",
        "base_url": "https://integrate.api.nvidia.com/v1/chat/completions",
        "model": "auto-best-free",
        "secret_key": "NVIDIA_API_KEY",
    },
    "OpenCode Zen": {
        "id": "opencode_zen",
        "base_url": "https://opencode.ai/zen/v1/chat/completions",
        "model": "auto-best-free",
        "secret_key": "OPENCODE_API_KEY",
    },
    "OpenRouter": {
        "id": "openrouter",
        "base_url": "https://openrouter.ai/api/v1/chat/completions",
        "model": "auto-best-free",
        "secret_key": "OPENROUTER_API_KEY",
    },
    "Custom OpenAI-Compatible": {
        "id": "custom",
        "base_url": "https://api.example.com/v1/chat/completions",
        "model": "your-model-id",
        "secret_key": "CUSTOM_API_KEY",
    },
}


def default_providers_list() -> list[dict[str, Any]]:
    return [
        {
            "id": "gemini",
            "name": "Google Gemini",
            "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
            "model": "auto-best-free",
            "secret_key": "GEMINI_API_KEY",
            "enabled": True,
        },
        {
            "id": "nvidia_nim",
            "name": "NVIDIA NIM",
            "base_url": "https://integrate.api.nvidia.com/v1/chat/completions",
            "model": "auto-best-free",
            "secret_key": "NVIDIA_API_KEY",
            "enabled": True,
        },
        {
            "id": "opencode_zen",
            "name": "OpenCode Zen",
            "base_url": "https://opencode.ai/zen/v1/chat/completions",
            "model": "auto-best-free",
            "secret_key": "OPENCODE_API_KEY",
            "enabled": True,
        },
        {
            "id": "openrouter",
            "name": "OpenRouter",
            "base_url": "https://openrouter.ai/api/v1/chat/completions",
            "model": "auto-best-free",
            "secret_key": "OPENROUTER_API_KEY",
            "enabled": True,
        },
    ]


def normalize_completions_url(raw_url: str) -> str:
    url = raw_url.strip().rstrip("/")
    if not url:
        return ""
    if url.endswith("/chat/completions"):
        return url
    return f"{url}/chat/completions"


def _detect_provider_family(endpoint: str, prov_id: str) -> str:
    low = endpoint.lower()
    if "generativelanguage.googleapis.com" in low or prov_id == "gemini":
        return "gemini"
    if "nvidia.com" in low or prov_id == "nvidia_nim":
        return "nvidia_nim"
    if "opencode.ai" in low or prov_id == "opencode_zen":
        return "opencode_zen"
    if "openrouter.ai" in low or prov_id == "openrouter":
        return "openrouter"
    return "custom"


def resolve_models_for_provider(prov: dict[str, Any], endpoint: str) -> list[str]:
    """Expand 'auto-best-free' into the ranked free-model ladder for this provider."""
    raw_model = str(prov.get("model", "")).strip()
    family = _detect_provider_family(endpoint, str(prov.get("id", "")))
    ladder = BEST_FREE_LADDERS.get(family, [])

    if not raw_model or raw_model.lower() in ("auto", "auto-best-free", "omni-best-free"):
        return list(ladder)

    # Support comma-separated custom model list (e.g. "model-a, model-b")
    explicit = [m.strip() for m in raw_model.split(",") if m.strip()]
    # Always append remaining free ladder models as automatic fallbacks
    for m in ladder:
        if m not in explicit:
            explicit.append(m)
    return explicit


def extract_json_dict(text: str) -> dict[str, Any] | None:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        m = re.search(r"\{[\s\S]*\}", cleaned)
        if m:
            try:
                parsed = json.loads(m.group(0))
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                return None
    return None


def _post_chat_completion(
    endpoint: str,
    api_key: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    *,
    max_tokens: int = 500,
    timeout_sec: float = 14.0,
) -> dict[str, Any] | None:
    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "max_tokens": max_tokens,
        "temperature": 0.15,
    }
    if "generativelanguage.googleapis.com" in endpoint:
        payload["reasoning_effort"] = "minimal"

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": "xfce-desktop-dashboard/7.2",
    }
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    content = data.get("choices", [{}])[0].get("message", {}).get("content", "")
    return extract_json_dict(str(content))


def chat_json_failover(
    paths: AppPaths,
    config: dict[str, Any],
    system_prompt: str,
    user_prompt: str,
    *,
    max_tokens: int = 500,
    poster_fn: Any | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """Smart 'auto-best-free' multi-provider router with 15-min tmpfs cooldowns and optional rotation."""
    secrets = load_secrets(paths)
    providers = config.get("ai_providers")
    if not isinstance(providers, list) or not providers:
        providers = default_providers_list()

    rt_state_file = paths.runtime_dir / "llm_router_state.json"
    rt_state = read_json_safe(rt_state_file, {"cooldowns": {}, "rr_index": 0})
    now = time.time()
    cooldowns: dict[str, float] = {
        k: float(v) for k, v in rt_state.get("cooldowns", {}).items() if float(v) > now
    }

    # Optional provider rotation so load spreads evenly across all configured free keys
    routing_mode = str(config.get("ai_routing_mode", "auto_best_free"))
    active_provs = [p for p in providers if isinstance(p, dict) and p.get("enabled", True)]
    if routing_mode == "rotate_providers" and len(active_provs) > 1:
        idx = int(rt_state.get("rr_index", 0)) % len(active_provs)
        active_provs = active_provs[idx:] + active_provs[:idx]
        rt_state["rr_index"] = (idx + 1) % len(active_provs)

    call = poster_fn or _post_chat_completion
    attempted = 0
    cooldown_changed = False

    for prov in active_provs:
        endpoint = normalize_completions_url(str(prov.get("base_url", "")))
        secret_key = str(prov.get("secret_key", "")).strip()
        api_key = secrets.get(secret_key, "").strip() if secret_key else ""
        if not api_key and "opencode.ai/zen" in endpoint:
            api_key = "public"
        if not endpoint or not api_key:
            continue

        models_to_try = resolve_models_for_provider(prov, endpoint)
        for model_id in models_to_try:
            cd_key = f"{endpoint}|{model_id}"
            if cd_key in cooldowns:
                continue
            attempted += 1
            try:
                parsed = call(
                    endpoint,
                    api_key,
                    model_id,
                    system_prompt,
                    user_prompt,
                    max_tokens=max_tokens,
                )
                if isinstance(parsed, dict) and parsed:
                    if cooldown_changed or routing_mode == "rotate_providers":
                        rt_state["cooldowns"] = cooldowns
                        write_json_atomic(rt_state_file, rt_state, fsync=False)
                    short_m = model_id.split("/")[-1]
                    label = f"{prov.get('name', 'AI')}:{short_m}"
                    return parsed, label
            except (urllib.error.HTTPError, urllib.error.URLError, OSError, json.JSONDecodeError, ValueError):
                cooldowns[cd_key] = now + COOLDOWN_SEC
                cooldown_changed = True
                continue

    if cooldown_changed:
        rt_state["cooldowns"] = cooldowns
        write_json_atomic(rt_state_file, rt_state, fsync=False)

    if attempted == 0:
        return None, "No API key"
    return None, "Providers busy"
