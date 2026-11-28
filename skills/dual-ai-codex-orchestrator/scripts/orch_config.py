"""Two-layer TOML project configuration loader (`codex-orch.toml` + `codex-orch.local.toml`).

Uses Python 3.12+ standard library `tomllib` so zero third-party packages are required.
"""

from __future__ import annotations

import copy
import tomllib
from pathlib import Path
from typing import Any

VALID_PROFILES = ("engineering", "research", "hybrid")

DEFAULT_CONFIG: dict[str, Any] = {
    "project": {
        "profile": "engineering",
        "auto_route": True,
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
        "simple": {"model": "gpt-6.2-sol", "effort": "xhigh"},
        "medium": {"model": "gpt-6.2-astra", "effort": "high"},
        "hard": {"model": "gpt-6.2-astra", "effort": "xhigh"},
    },
    "providers": {
        "codex": {
            "bin": "codex",
            "enabled": True,
            "default_model": "gpt-6.2-astra",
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
        "default_mode": "research",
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


def load_project_config(repo_root: Path) -> dict[str, Any]:
    """Load built-in defaults -> `codex-orch.toml` -> `codex-orch.local.toml`."""
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    shared = _load_toml_file(repo_root / "codex-orch.toml")
    if shared:
        cfg = deep_merge(cfg, shared)
    local = _load_toml_file(repo_root / "codex-orch.local.toml")
    if local:
        cfg = deep_merge(cfg, local)
    return cfg


def get_project_profile(cfg: dict[str, Any]) -> str:
    prof = str((cfg.get("project") or {}).get("profile") or "engineering").strip().lower()
    return prof if prof in VALID_PROFILES else "engineering"


def get_tier_presets(cfg: dict[str, Any]) -> dict[str, tuple[str, str]]:
    tiers_raw = cfg.get("tiers") or {}
    presets: dict[str, tuple[str, str]] = {}
    for tier_name, spec in tiers_raw.items():
        if isinstance(spec, dict) and spec.get("model") and spec.get("effort"):
            presets[str(tier_name)] = (str(spec["model"]), str(spec["effort"]))
    return presets
