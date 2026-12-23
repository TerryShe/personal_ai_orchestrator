"""Two-layer TOML project configuration loader (`codex-orch.toml` + `codex-orch.local.toml`).

Uses Python 3.12+ standard library `tomllib` so zero third-party packages are required.
"""

from __future__ import annotations

import copy
import json
import re
import tomllib
from pathlib import Path
from typing import Any

VALID_PROFILES = ("engineering", "research", "hybrid")
DEFAULT_DOCS_DIR = "docs/ai-orchestration"
FALLBACK_ASTRA_MODEL = "gpt-6.3-astra"
FALLBACK_SOL_MODEL = "gpt-6.2-sol"
AUTO_ASTRA_ALIASES = ("auto-astra", "latest-astra", "astra", "auto-flagship", "latest-flagship")
AUTO_SOL_ALIASES = ("auto-sol", "latest-sol", "sol")
DEFAULT_MODELS_CACHE = Path("~/.codex/models_cache.json").expanduser()
_ASTRA_SLUG_RE = re.compile(r"^gpt-(\d+(?:\.\d+)*)-astra$", re.IGNORECASE)
_SOL_SLUG_RE = re.compile(r"^gpt-(\d+(?:\.\d+)*)-sol$", re.IGNORECASE)
_GENERIC_GPT_SLUG_RE = re.compile(r"^gpt-(\d+(?:\.\d+)*)(?:-([a-z0-9]+))?$", re.IGNORECASE)
_NON_FLAGSHIP_FAMILIES = frozenset({"sol", "luna", "terra", "mini", "nano", "reserve", "instant"})


def _load_models_cache_entries(models_cache_path: Path | None = None) -> list[dict[str, Any]]:
    cache_path = DEFAULT_MODELS_CACHE if models_cache_path is None else models_cache_path
    if not cache_path.is_file():
        return []
    try:
        raw = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    entries = raw.get("models") if isinstance(raw, dict) else raw
    if not isinstance(entries, list):
        return []
    return [item for item in entries if isinstance(item, dict)]


def detect_latest_astra_model(
    models_cache_path: Path | None = None,
    fallback: str = FALLBACK_ASTRA_MODEL,
) -> str:
    """Auto-detect the highest-version `gpt-*-astra` (or newer-generation flagship) from `models_cache.json`."""
    entries = _load_models_cache_entries(models_cache_path)
    if not entries:
        return fallback

    visible: list[tuple[tuple[int, ...], str]] = []
    all_matches: list[tuple[tuple[int, ...], str]] = []
    flagship_visible: list[tuple[tuple[int, ...], str]] = []
    for item in entries:
        slug = item.get("slug") or item.get("id") or item.get("name")
        if not isinstance(slug, str):
            continue
        clean = slug.strip()
        is_visible = str(item.get("visibility") or "").lower() != "hide"
        m = _ASTRA_SLUG_RE.match(clean)
        if m:
            ver = tuple(int(part) for part in m.group(1).split("."))
            pair = (ver, clean)
            all_matches.append(pair)
            if is_visible:
                visible.append(pair)
                flagship_visible.append(pair)
            continue
        if is_visible:
            gm = _GENERIC_GPT_SLUG_RE.match(clean)
            if gm:
                family = (gm.group(2) or "").lower()
                if family not in _NON_FLAGSHIP_FAMILIES:
                    ver = tuple(int(part) for part in gm.group(1).split("."))
                    flagship_visible.append((ver, clean))

    pool = visible or all_matches
    best_astra = max(pool, key=lambda item: item[0]) if pool else None
    best_flagship = max(flagship_visible, key=lambda item: item[0]) if flagship_visible else None

    if best_astra and best_flagship and best_flagship[0] > best_astra[0]:
        return best_flagship[1]
    if best_astra:
        return best_astra[1]
    if best_flagship:
        fb_m = _GENERIC_GPT_SLUG_RE.match(fallback)
        fb_ver = tuple(int(p) for p in fb_m.group(1).split(".")) if fb_m else (0,)
        if best_flagship[0] >= fb_ver:
            return best_flagship[1]
    return fallback


def detect_latest_sol_model(
    models_cache_path: Path | None = None,
    fallback: str = FALLBACK_SOL_MODEL,
) -> str:
    """Auto-detect the highest-version `gpt-*-sol` fast coding slug from `models_cache.json`."""
    entries = _load_models_cache_entries(models_cache_path)
    if not entries:
        return fallback

    visible: list[tuple[tuple[int, ...], str]] = []
    all_matches: list[tuple[tuple[int, ...], str]] = []
    for item in entries:
        slug = item.get("slug") or item.get("id") or item.get("name")
        if not isinstance(slug, str):
            continue
        clean = slug.strip()
        m = _SOL_SLUG_RE.match(clean)
        if not m:
            continue
        ver = tuple(int(part) for part in m.group(1).split("."))
        pair = (ver, clean)
        all_matches.append(pair)
        if str(item.get("visibility") or "").lower() != "hide":
            visible.append(pair)

    pool = visible or all_matches
    if not pool:
        return fallback
    pool.sort(key=lambda item: item[0])
    return pool[-1][1]


def resolve_codex_model_alias(
    model: str | None,
    latest_astra: str | None = None,
    latest_sol: str | None = None,
    models_cache_path: Path | None = None,
) -> str | None:
    """Resolve `auto-astra` / `auto-flagship` and `auto-sol` sentinels dynamically."""
    if not model:
        return model
    stripped = str(model).strip()
    lowered = stripped.lower()
    if lowered in AUTO_ASTRA_ALIASES:
        return latest_astra or detect_latest_astra_model(models_cache_path)
    if lowered in AUTO_SOL_ALIASES:
        return latest_sol or detect_latest_sol_model(models_cache_path)
    return stripped


def resolve_astra_model_alias(
    model: str | None,
    latest_astra: str | None = None,
    latest_sol: str | None = None,
) -> str | None:
    """Backward-compatible alias resolver supporting both `auto-astra` and `auto-sol`."""
    return resolve_codex_model_alias(model, latest_astra=latest_astra, latest_sol=latest_sol)


LATEST_ASTRA_MODEL = detect_latest_astra_model()
LATEST_SOL_MODEL = detect_latest_sol_model()

DEFAULT_CONFIG: dict[str, Any] = {
    "project": {
        "profile": "engineering",
        "auto_route": True,
    },
    "paths": {
        "docs_dir": DEFAULT_DOCS_DIR,
        # Empty strings inherit `<docs_dir>/tasks` and `<docs_dir>/council` automatically.
        # Set explicitly only if an existing repository needs a custom override.
        "tasks_dir": "",
        "council_dir": "",
    },
    "defaults": {
        "sandbox": "workspace-write",
        "timeout": 900,
        "worktree": False,
        "verify": False,
        "checkpoint": False,
        "quota_guard": False,
        "quota_warn_threshold": 20.0,
        "gate_timeout": 300,
    },
    "env": {},
    "worktree": {
        "dir": ".worktrees",
        "base_ref": "HEAD",
        "setup": [],
    },
    "gates": {},
    "tiers": {
        "simple": {"model": LATEST_SOL_MODEL, "effort": "xhigh"},
        "medium": {"model": LATEST_ASTRA_MODEL, "effort": "high"},
        "hard": {"model": LATEST_ASTRA_MODEL, "effort": "xhigh"},
    },
    "providers": {
        "codex": {
            "bin": "codex",
            "enabled": True,
            "default_model": LATEST_ASTRA_MODEL,
            "default_effort": "high",
        },
        "claude": {
            "bin": "claude",
            "enabled": False,
            "default_model": "opus",
            "default_effort": "high",
        },
        "gemini": {
            "bin": "gemini",
            "enabled": False,
            "default_model": "",
            "default_effort": "",
        },
    },
    "roles": {
        "coder": "codex",
        "research_critic": "codex",
        "council_critics": ["codex:reviewer2"],
    },
    "council": {
        "default_mode": "auto",
        "default_detail": "full",
        "max_rounds": 2,
        "anonymize_peers": True,
        "timeout": 300,
    },
}


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, val in override.items():
        if isinstance(val, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], val)
        else:
            merged[key] = copy.deepcopy(val)
    return merged


def _load_toml_file(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise TypeError(f"Expected TOML table at root of {path}")
    return raw


def _normalize_codex_models_in_config(
    cfg: dict[str, Any], latest_astra: str, latest_sol: str
) -> None:
    tiers = cfg.get("tiers")
    if isinstance(tiers, dict):
        for spec in tiers.values():
            if isinstance(spec, dict) and isinstance(spec.get("model"), str):
                spec["model"] = resolve_codex_model_alias(
                    spec["model"], latest_astra=latest_astra, latest_sol=latest_sol
                )
    codex_prov = (cfg.get("providers") or {}).get("codex")
    if isinstance(codex_prov, dict) and isinstance(codex_prov.get("default_model"), str):
        codex_prov["default_model"] = resolve_codex_model_alias(
            codex_prov["default_model"], latest_astra=latest_astra, latest_sol=latest_sol
        )


def load_project_config(
    repo_root: Path,
    models_cache_path: Path | None = None,
) -> dict[str, Any]:
    """Load built-in defaults -> `codex-orch.toml` -> `codex-orch.local.toml`."""
    latest_astra = detect_latest_astra_model(models_cache_path)
    latest_sol = detect_latest_sol_model(models_cache_path)
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["tiers"]["simple"]["model"] = latest_sol
    cfg["tiers"]["medium"]["model"] = latest_astra
    cfg["tiers"]["hard"]["model"] = latest_astra
    cfg["providers"]["codex"]["default_model"] = latest_astra
    shared = _load_toml_file(repo_root / "codex-orch.toml")
    if shared:
        cfg = deep_merge(cfg, shared)
    local = _load_toml_file(repo_root / "codex-orch.local.toml")
    if local:
        cfg = deep_merge(cfg, local)
    _normalize_codex_models_in_config(cfg, latest_astra, latest_sol)
    return cfg


def get_project_profile(cfg: dict[str, Any]) -> str:
    prof = str((cfg.get("project") or {}).get("profile") or "engineering").strip().lower()
    return prof if prof in VALID_PROFILES else "engineering"


def _resolve_repo_rel(repo_root: Path, raw_path: str) -> Path:
    p = Path(raw_path).expanduser()
    return p if p.is_absolute() else (repo_root / p)


def get_docs_paths(repo_root: Path, cfg: dict[str, Any]) -> dict[str, Path]:
    """Resolve unified Git-tracked AI orchestration document directories."""
    paths_cfg = cfg.get("paths") or {}
    docs_rel = str(paths_cfg.get("docs_dir") or DEFAULT_DOCS_DIR).strip().rstrip("/") or DEFAULT_DOCS_DIR
    docs_dir = _resolve_repo_rel(repo_root, docs_rel)

    tasks_raw = str(paths_cfg.get("tasks_dir") or "").strip()
    council_raw = str(paths_cfg.get("council_dir") or "").strip()

    tasks_dir = _resolve_repo_rel(repo_root, tasks_raw) if tasks_raw else (docs_dir / "tasks")
    council_dir = _resolve_repo_rel(repo_root, council_raw) if council_raw else (docs_dir / "council")
    return {
        "docs_dir": docs_dir,
        "tasks_dir": tasks_dir,
        "council_dir": council_dir,
    }


def get_tier_presets(cfg: dict[str, Any]) -> dict[str, tuple[str, str]]:
    tiers_raw = cfg.get("tiers") or {}
    presets: dict[str, tuple[str, str]] = {}
    for tier_name, spec in tiers_raw.items():
        if isinstance(spec, dict) and spec.get("model") and spec.get("effort"):
            presets[str(tier_name)] = (str(spec["model"]), str(spec["effort"]))
    return presets
