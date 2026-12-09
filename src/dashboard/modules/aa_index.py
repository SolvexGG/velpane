"""Artificial Analysis Intelligence Index Top-10 Module (24h cache, exact creator palette).

Uses the official Artificial Analysis API v2 (/api/v2/language/models) with x-api-key header.
Requires attribution to Artificial Analysis (https://artificialanalysis.ai/).
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from datetime import datetime
from typing import Any

from ..config import AppPaths, read_json_safe, write_json_atomic
from ..secrets import load_secrets

AA_ENDPOINTS: tuple[str, ...] = (
    "https://artificialanalysis.ai/api/v2/language/models",
    "https://artificialanalysis.ai/api/v2/language/models/free",
    "https://artificialanalysis.ai/api/v2/data/llms/models",
)

AA_LEADERBOARD_URL = "https://artificialanalysis.ai/leaderboards/models"

# Brand bar colors matched directly to Artificial Analysis Intelligence Index chart
CREATOR_COLORS: dict[str, str] = {
    "anthropic": "#B27B63",
    "openai": "#23262B",
    "google": "#5A9B56",
    "meta": "#4A89F3",
    "minimax": "#D6336C",
    "moonshot": "#3B7AF2",
    "kimi": "#3B7AF2",
    "alibaba": "#E66C24",
    "qwen": "#E66C24",
    "zhipu": "#4272EC",
    "z.ai": "#4272EC",
    "glm": "#4272EC",
    "stepfun": "#68F0DC",
    "amazon": "#E59A1A",
    "xai": "#7A70C7",
    "deepseek": "#2B44E3",
    "mistral": "#CC2E0A",
    "baidu": "#2F45E6",
    "tencent": "#6CB2F8",
    "cohere": "#39594D",
    "nvidia": "#76B900",
}


def creator_bar_color(creator_name: str, model_name: str = "") -> str:
    """Return exact hex color for an AI model creator matching Artificial Analysis."""
    haystack = f"{creator_name} {model_name}".lower()
    for key, hex_col in CREATOR_COLORS.items():
        if key in haystack:
            return hex_col
    return "#64748B"


def _aa_file(paths: AppPaths) -> Any:
    return paths.data_dir / "aa_index.json"


REASONING_SUFFIX_RE = re.compile(r"\s*\([^)]*\)\s*$")
VERSION_NUM_RE = re.compile(r"\b\d+(?:\.\d+)*\b")


def _model_family_key(creator: str, name: str) -> str:
    """Group reasoning tiers and older point releases (e.g. Fable 5.1 vs 5.2) into one family."""
    base = name.strip()
    while True:
        nxt = REASONING_SUFFIX_RE.sub("", base).strip()
        if nxt == base:
            break
        base = nxt
    fam = VERSION_NUM_RE.sub("", base).lower()
    fam = re.sub(r"[-_]+", " ", fam)
    fam = " ".join(fam.split())
    return f"{creator.lower().strip()}|{fam}"


def parse_aa_models(raw_items: list[dict[str, Any]], top_n: int = 20, max_per_creator: int = 3) -> list[dict[str, Any]]:
    """Keep only the highest-scoring latest release per model family, using official API bar colors."""
    scored: list[dict[str, Any]] = []

    for item in raw_items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "")).strip()
        if not name:
            continue
        evals = item.get("evaluations")
        if not isinstance(evals, dict):
            continue
        raw_score = evals.get("artificial_analysis_intelligence_index")
        if raw_score is None:
            continue
        try:
            score = float(raw_score)
        except (TypeError, ValueError):
            continue
        if score <= 0:
            continue

        creator_obj = item.get("model_creator")
        if isinstance(creator_obj, dict):
            creator = str(creator_obj.get("name", "Unknown")).strip()
            api_color = str(creator_obj.get("color", "")).strip()
        else:
            creator = "Unknown"
            api_color = ""
        bar_color = api_color if (api_color.startswith("#") and len(api_color) == 7) else creator_bar_color(creator, name)

        slug = str(item.get("slug", "")).strip()
        rel_date = str(item.get("release_date") or "")
        url = f"https://artificialanalysis.ai/models/{slug}" if slug else AA_LEADERBOARD_URL
        scored.append(
            {
                "name": name,
                "creator": creator,
                "score": round(score, 1),
                "score_int": int(round(score)),
                "color": bar_color,
                "release_date": rel_date,
                "slug": slug,
                "url": url,
            }
        )

    # Sort by highest score (breaking ties with newest release_date)
    scored.sort(key=lambda m: (m["score"], m["release_date"]), reverse=True)
    deduped: list[dict[str, Any]] = []
    seen_families: set[str] = set()
    creator_counts: dict[str, int] = {}

    for m in scored:
        fam_key = _model_family_key(m["creator"], m["name"])
        if fam_key in seen_families:
            continue
        c_key = m["creator"].lower()
        if creator_counts.get(c_key, 0) >= max_per_creator:
            continue
        seen_families.add(fam_key)
        creator_counts[c_key] = creator_counts.get(c_key, 0) + 1
        deduped.append(m)
        if len(deduped) >= max(1, top_n):
            break
    return deduped


def load_aa_index(paths: AppPaths) -> dict[str, Any]:
    return read_json_safe(
        _aa_file(paths),
        {
            "status": "Set AA API key",
            "version": "",
            "updated_at": "--:--",
            "stale": True,
            "models": [],
        },
    )


def fetch_aa_index(paths: AppPaths, config: dict[str, Any], timeout_sec: float = 12.0) -> dict[str, Any]:
    """Fetch Top-10 Artificial Analysis Intelligence Index models and cache for 24h."""
    secrets = load_secrets(paths)
    api_key = secrets.get("ARTIFICIAL_ANALYSIS_API_KEY", "").strip()
    if not api_key:
        cached = load_aa_index(paths)
        cached["status"] = "Set AA API key in Settings"
        return cached

    top_n = int(config.get("aa_index", {}).get("top_n", 10))
    all_raw: list[dict[str, Any]] = []
    version_str = ""

    for base_url in AA_ENDPOINTS:
        collected: list[dict[str, Any]] = []
        page = 1
        success = False
        while page <= 4:
            url = f"{base_url}?page={page}" if page > 1 else base_url
            req = urllib.request.Request(
                url,
                headers={
                    "x-api-key": api_key,
                    "Accept": "application/json",
                    "User-Agent": "xfce-desktop-dashboard/7.3",
                },
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                    payload = json.loads(resp.read(2_500_000).decode("utf-8", errors="replace"))
                data = payload.get("data", [])
                if isinstance(data, list) and data:
                    collected.extend(data)
                    success = True
                if not version_str and payload.get("intelligence_index_version") is not None:
                    version_str = f"v{payload['intelligence_index_version']}"
                pag = payload.get("pagination", {})
                if isinstance(pag, dict) and pag.get("has_more"):
                    page += 1
                    continue
                break
            except (urllib.error.HTTPError, urllib.error.URLError, OSError, json.JSONDecodeError, ValueError):
                break
        if success and collected:
            all_raw = collected
            break

    if not all_raw:
        cached = load_aa_index(paths)
        cached["stale"] = True
        return cached

    top_models = parse_aa_models(all_raw, top_n=top_n)
    if not top_models:
        cached = load_aa_index(paths)
        cached["stale"] = True
        return cached

    result = {
        "status": f"Top {len(top_models)} {version_str}".strip(),
        "version": version_str,
        "updated_at": datetime.now().strftime("%b %d %I:%M %p"),
        "stale": False,
        "models": top_models,
    }
    write_json_atomic(_aa_file(paths), result)
    return result
