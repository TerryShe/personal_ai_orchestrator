"""Two-layer TOML project configuration loader (`codex-orch.toml` + `codex-orch.local.toml`).

Uses Python 3.12+ standard library `tomllib` so zero third-party packages are required.
"""

from __future__ import annotations

import copy
import tomllib
from pathlib import Path
from typing import Any

VALID_PROFILES = ("engineering", "research", "hybrid")
DEFAULT_DOCS_DIR = "docs/ai-orchestration"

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
        "default_mode": "auto",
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
