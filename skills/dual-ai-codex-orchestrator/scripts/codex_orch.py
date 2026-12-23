#!/usr/bin/env python3
"""Global, zero-dependency orchestrator CLI (`v1.6.0`) for driving local Codex CLI.

Subcommands:
  - init:       Bootstrap dual-AI governance docs, `GEMINI.md`, `codex-orch.toml` & `.gitignore`.
  - new-task:   Scaffold `<TICKET>-<slug>.md` in the configured tasks directory
                (default `<repo>/docs/ai-orchestration/tasks/`).
  - worktree:   Manage isolated per-ticket git worktrees (`create`, `list`, `remove`).
  - run:        Start a Codex task thread (`--tier`, `--worktree`, `--image`, `--verify`, `--checkpoint`).
  - resume:     Resume an existing Codex thread with review feedback (and optional screenshots).
  - escalate:   Step up the model/effort ladder (auto fresh-thread on >=2 consecutive failures).
  - verify:     Run declarative `[gates]` commands deterministically (0 LLM tokens).
  - checkpoint: Create a `wip(<TICKET>)` rollback commit on a feature branch/worktree.
  - dag:        Validate, visualize, and run parallel worktree Task DAGs (`validate|plan|run|status|mark-done`).
  - quota:      Probe live local Codex CLI subscription remaining quota via `codex app-server`.
  - report:     Summarize runs, escalations, duration, token/cache metrics, and per-profile stats.
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# Ensure sibling modules resolve cleanly even when invoked through `~/.local/bin/codex-orch` symlink
_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import orch_config
import orch_council
import orch_dag
import orch_providers
import orch_worktree

SKILL_ROOT = _SCRIPTS_DIR.parent
RESOURCES_DIR = SKILL_ROOT / "resources"
DEFAULT_MODELS_CACHE = Path("~/.codex/models_cache.json").expanduser()
CLI_VERSION = "1.7.0"

LADDER_EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max", "ultra")
EFFORT_LEVELS = (*LADDER_EFFORT_LEVELS, "persistent")
LATEST_ASTRA_MODEL = orch_config.LATEST_ASTRA_MODEL
LATEST_SOL_MODEL = orch_config.LATEST_SOL_MODEL
TIER_PRESETS: dict[str, tuple[str, str]] = {
    "simple": (LATEST_SOL_MODEL, "xhigh"),
    "medium": (LATEST_ASTRA_MODEL, "high"),
    "hard": (LATEST_ASTRA_MODEL, "xhigh"),
}

ESCALATION_LADDER: tuple[tuple[str, str, str], ...] = (
    ("simple", LATEST_SOL_MODEL, "xhigh"),
    ("medium", LATEST_ASTRA_MODEL, "high"),
    ("hard", LATEST_ASTRA_MODEL, "xhigh"),
    ("hard", LATEST_ASTRA_MODEL, "max"),
    ("hard", LATEST_ASTRA_MODEL, "ultra"),
)

GEMINI_RULE_START = "<!-- dual-ai-codex-orchestrator:start -->"
GEMINI_RULE_END = "<!-- dual-ai-codex-orchestrator:end -->"


def utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def resolve_model_and_effort(
    tier: str | None,
    model: str | None,
    effort: str | None,
    presets: dict[str, tuple[str, str]] | None = None,
) -> tuple[str | None, str | None]:
    active_presets = presets or TIER_PRESETS
    preset_model, preset_effort = active_presets[tier] if (tier and tier in active_presets) else (None, None)
    resolved_model = orch_config.resolve_codex_model_alias(model or preset_model)
    return resolved_model, effort or preset_effort


def build_escalation_ladder(
    presets: dict[str, tuple[str, str]] | None = None,
) -> tuple[tuple[str, str, str], ...]:
    """Build the tier ladder and add higher efforts for the configured hard model."""
    if not presets:
        return ESCALATION_LADDER

    ladder = [(tier, *(presets.get(tier) or TIER_PRESETS[tier])) for tier in ("simple", "medium", "hard")]
    _, hard_model, hard_effort = ladder[-1]
    if hard_effort in LADDER_EFFORT_LEVELS:
        higher_efforts = LADDER_EFFORT_LEVELS[LADDER_EFFORT_LEVELS.index(hard_effort) + 1:]
        ladder.extend(("hard", hard_model, effort) for effort in higher_efforts)
    return tuple(ladder)


def next_escalation_step(
    tier: str | None,
    model: str | None,
    effort: str | None,
    steps: int = 1,
    presets: dict[str, tuple[str, str]] | None = None,
) -> tuple[str, str, str, bool]:
    """Return `(next_tier, next_model, next_effort, at_ceiling)` on the active ladder."""
    ladder = build_escalation_ladder(presets)
    step_delta = max(1, steps)
    idx: int | None = None

    if model and effort:
        for i, (t, m, e) in enumerate(ladder):
            if (m, e) == (model, effort) and (idx is None or t == tier):
                idx = i
                if t == tier:
                    break

    if idx is None and tier:
        for i, (t, _, _) in enumerate(ladder):
            if t == tier:
                idx = i
                break

    if idx is None:
        hard_idx = next((i for i, (t, _, _) in enumerate(ladder) if t == "hard"), min(2, len(ladder) - 1))
        target_idx = hard_idx + step_delta - 1
    else:
        target_idx = idx + step_delta

    at_ceiling = idx == len(ladder) - 1
    nt, nm, ne = ladder[min(len(ladder) - 1, target_idx)]
    return nt, nm, ne, at_ceiling


def validate_model_and_effort(
    model: str | None,
    effort: str | None,
    models_cache_path: Path = DEFAULT_MODELS_CACHE,
) -> tuple[bool, str | None]:
    """Preflight check against local Codex models_cache.json when available."""
    if not model and not effort:
        return True, None
    if effort and effort not in EFFORT_LEVELS:
        return False, f"Unsupported effort '{effort}'. Supported: {', '.join(EFFORT_LEVELS)}."
    if not models_cache_path.is_file():
        return True, None
    try:
        raw = json.loads(models_cache_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return True, None

    entries = raw.get("models") if isinstance(raw, dict) else raw
    if not isinstance(entries, list):
        return True, None

    catalog: dict[str, list[str]] = {}
    for item in entries:
        if not isinstance(item, dict):
            continue
        slug = item.get("slug") or item.get("id")
        if not isinstance(slug, str) or not slug:
            continue
        levels = item.get("supported_reasoning_levels") or item.get("reasoning_efforts") or []
        supported: list[str] = []
        for lv in levels:
            if isinstance(lv, dict) and isinstance(lv.get("effort"), str):
                supported.append(lv["effort"])
            elif isinstance(lv, str):
                supported.append(lv)
        catalog[slug] = supported

    if not catalog or not model:
        return True, None

    if model not in catalog:
        sample = ", ".join(sorted(catalog.keys())[:8])
        return (
            False,
            f"Model '{model}' not found in {models_cache_path}. Known models include: {sample}",
        )

    supported_efforts = catalog[model]
    if effort and supported_efforts and effort not in supported_efforts:
        return (
            False,
            f"Effort '{effort}' is not supported by '{model}'. Supported: {', '.join(supported_efforts)}",
        )
    return True, None


def validate_images(images: list[str] | None, base_dir: Path | None = None) -> tuple[list[Path], str | None]:
    resolved: list[Path] = []
    for raw in images or []:
        p = Path(raw).expanduser()
        if not p.is_absolute() and base_dir is not None:
            p = base_dir / p
        p = p.resolve()
        if not p.is_file():
            return [], f"Image file not found: {raw}"
        resolved.append(p)
    return resolved, None


def probe_codex_quota(codex_bin: str = "codex", timeout: float = 6.0) -> dict[str, Any]:
    """Query live Codex subscription rate limits via official `codex app-server` JSON-RPC."""
    resolved_bin = orch_providers.resolve_provider_binary("codex", codex_bin)
    if resolved_bin is None:
        return {"status": "not_installed", "message": f"'{codex_bin}' binary not found on PATH."}

    proc: subprocess.Popen[str] | None = None
    reader: threading.Thread | None = None
    try:
        proc = subprocess.Popen(
            [resolved_bin, "app-server", "--listen", "stdio://"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        assert proc.stdin is not None and proc.stdout is not None
        deadline = time.monotonic() + timeout
        line_queue: queue.Queue[str | None] = queue.Queue()

        def _read_stdout(stream: Any) -> None:
            try:
                for raw_line in stream:
                    line_queue.put(raw_line)
            except (OSError, ValueError):
                pass
            finally:
                line_queue.put(None)

        reader = threading.Thread(target=_read_stdout, args=(proc.stdout,), daemon=True)
        reader.start()

        def send(obj: dict[str, Any]) -> None:
            assert proc is not None and proc.stdin is not None
            proc.stdin.write(json.dumps(obj) + "\n")
            proc.stdin.flush()

        def read_response(req_id: int) -> dict[str, Any]:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Timed out waiting for codex app-server response")
                try:
                    line = line_queue.get(timeout=remaining)
                except queue.Empty:
                    raise TimeoutError("Timed out waiting for codex app-server response") from None
                if line is None:
                    raise RuntimeError("codex app-server closed stdout unexpectedly")
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if msg.get("id") == req_id:
                    if "error" in msg or not isinstance(msg.get("result"), dict):
                        raise RuntimeError(f"RPC error: {msg.get('error')}")
                    return msg["result"]

        send(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"clientInfo": {"name": "codex-orch", "version": CLI_VERSION}},
            }
        )
        read_response(1)
        send({"jsonrpc": "2.0", "method": "initialized", "params": {}})
        send({"jsonrpc": "2.0", "id": 2, "method": "account/rateLimits/read", "params": {}})
        result = read_response(2)
        return _normalize_quota_result(result)
    except FileNotFoundError:
        return {"status": "not_installed", "message": f"'{codex_bin}' binary not found on PATH."}
    except (OSError, TimeoutError, RuntimeError, ValueError) as exc:
        return {"status": "error", "message": str(exc)}
    finally:
        if proc is not None:
            try:
                if proc.stdin:
                    proc.stdin.close()
            except OSError:
                pass
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except (OSError, subprocess.SubprocessError):
                try:
                    proc.kill()
                    proc.wait(timeout=1.0)
                except (OSError, subprocess.SubprocessError):
                    pass
            try:
                if proc.stdout:
                    proc.stdout.close()
            except OSError:
                pass
        if reader is not None:
            reader.join(timeout=0.5)


def _normalize_quota_result(result: dict[str, Any]) -> dict[str, Any]:
    rl = result.get("rateLimits") if isinstance(result.get("rateLimits"), dict) else {}
    now = time.time()
    windows: list[dict[str, Any]] = []
    for key in ("primary", "secondary"):
        raw = rl.get(key)
        if not isinstance(raw, dict) or raw.get("usedPercent") is None:
            continue
        used = round(max(0.0, min(100.0, float(raw["usedPercent"]))), 1)
        rem = round(100.0 - used, 1)
        resets_at = raw.get("resetsAt")
        reset_iso = (
            datetime.fromtimestamp(float(resets_at), UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            if isinstance(resets_at, (int, float))
            else None
        )
        reset_in = (
            max(0, int(float(resets_at) - now)) if isinstance(resets_at, (int, float)) else None
        )
        windows.append(
            {
                "window": key,
                "remaining_percent": rem,
                "used_percent": used,
                "window_duration_mins": raw.get("windowDurationMins"),
                "reset_at": reset_iso,
                "reset_in_seconds": reset_in,
            }
        )

    lowest = min(windows, key=lambda w: w["remaining_percent"]) if windows else None
    limit_reached = bool(
        rl.get("spendControlReached")
        or rl.get("rateLimitReachedType") is not None
        or result.get("ordinaryUsageAllowed") is False
        or (lowest is not None and lowest["remaining_percent"] <= 0.0)
    )
    return {
        "status": "rate_limited" if limit_reached else "ok",
        "plan_type": rl.get("planType"),
        "remaining_percent": lowest["remaining_percent"] if lowest else None,
        "used_percent": lowest["used_percent"] if lowest else None,
        "limit_reached": limit_reached,
        "next_reset_at": lowest["reset_at"] if lowest else None,
        "reset_in_seconds": lowest["reset_in_seconds"] if lowest else None,
        "windows": windows,
    }


def apply_quota_guard(
    quota: dict[str, Any],
    effort: str | None,
    warn_threshold: float = 20.0,
) -> tuple[bool, str | None, bool, str | None]:
    if quota.get("status") == "rate_limited" or quota.get("limit_reached"):
        reset_at = quota.get("next_reset_at") or "unknown"
        return (
            False,
            effort,
            False,
            f"Codex quota exhausted (0% remaining; next reset at {reset_at}). Aborting dispatch.",
        )

    rem = quota.get("remaining_percent")
    if isinstance(rem, (int, float)) and rem < warn_threshold:
        reset_in = quota.get("reset_in_seconds")
        reset_hint = _fmt_duration(float(reset_in)) if isinstance(reset_in, (int, float)) else "?"
        if effort in ("ultra", "max"):
            msg = (
                f"[quota-guard] Low Codex quota ({rem:.1f}% remaining, resets in {reset_hint}). "
                f"Capping reasoning effort '{effort}' -> 'xhigh'."
            )
            return True, "xhigh", True, msg
        msg = f"[quota-guard] Low Codex quota warning: {rem:.1f}% remaining (resets in {reset_hint})."
        return True, effort, False, msg

    return True, effort, False, None


def build_codex_cmd(
    mode: str,
    sandbox: str,
    cwd: Path,
    last_msg_path: Path,
    model: str | None = None,
    effort: str | None = None,
    thread_id: str | None = None,
    images: list[Path] | None = None,
    codex_bin: str = "codex",
) -> list[str]:
    image_args: list[str] = []
    for img in images or []:
        image_args.extend(["-i", str(img)])

    if mode == "run":
        cmd = [
            codex_bin,
            "exec",
            "--json",
            "-s",
            sandbox,
            "-C",
            str(cwd),
            "-o",
            str(last_msg_path),
        ]
        cmd.extend(image_args)
        if model:
            cmd.extend(["-m", model])
        if effort:
            cmd.extend(["-c", f'model_reasoning_effort="{effort}"'])
        cmd.append("-")
        return cmd

    if not thread_id:
        raise ValueError("thread_id is required for resume mode")
    cmd = [
        codex_bin,
        "exec",
        "resume",
        "--json",
        "-o",
        str(last_msg_path),
        "-c",
        f'sandbox_mode="{sandbox}"',
    ]
    cmd.extend(image_args)
    if model:
        cmd.extend(["-m", model])
    if effort:
        cmd.extend(["-c", f'model_reasoning_effort="{effort}"'])
    cmd.extend([thread_id, "-"])
    return cmd


def resolve_repo_root(repo_arg: str | None = None, cwd: Path | None = None) -> Path:
    if repo_arg:
        return Path(repo_arg).expanduser().resolve()
    start = (cwd or Path.cwd()).resolve()
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=str(start),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return Path(proc.stdout.strip()).resolve()
    except (OSError, subprocess.SubprocessError):
        pass
    return start


def next_run_dir(ticket: str, runs_dir: Path) -> Path:
    ticket_dir = runs_dir / ticket
    ticket_dir.mkdir(parents=True, exist_ok=True)
    existing = sorted(
        int(p.name.split("_")[1])
        for p in ticket_dir.glob("run_*")
        if p.is_dir() and p.name.split("_")[1].isdigit()
    )
    next_idx = (existing[-1] + 1) if existing else 1
    run_dir = ticket_dir / f"run_{next_idx:02d}"
    run_dir.mkdir(parents=True, exist_ok=False)
    return run_dir


def git_diff_stat(cwd: Path) -> str:
    try:
        proc = subprocess.run(
            ["git", "status", "--short"],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
        return proc.stdout.strip()
    except (OSError, subprocess.SubprocessError) as exc:  # pragma: no cover
        return f"<git status error: {exc}>"


def parse_jsonl_events(events_path: Path) -> dict[str, Any]:
    thread_id: str | None = None
    total_usage: dict[str, int] = {
        "input_tokens": 0,
        "cached_input_tokens": 0,
        "output_tokens": 0,
    }
    turns_completed = 0
    errors: list[str] = []
    event_count = 0

    with events_path.open("r", encoding="utf-8", errors="replace") as fh:
        for raw_line in fh:
            line = raw_line.strip()
            if not line or not line.startswith("{"):
                continue
            try:
                evt = json.loads(line)
            except json.JSONDecodeError:
                continue
            event_count += 1
            evt_type = evt.get("type", "")
            if evt_type == "thread.started" and evt.get("thread_id"):
                thread_id = str(evt["thread_id"])
            elif evt_type == "turn.completed":
                turns_completed += 1
                usage = evt.get("usage") or {}
                for k in ("input_tokens", "cached_input_tokens", "output_tokens"):
                    if isinstance(usage.get(k), int):
                        total_usage[k] += usage[k]
            elif evt_type in ("error", "turn.failed"):
                msg = evt.get("message") or evt.get("error") or str(evt)
                errors.append(str(msg))

    return {
        "thread_id": thread_id,
        "event_count": event_count,
        "turns_completed": turns_completed,
        "usage": total_usage,
        "errors": errors,
    }


def read_optional_text(
    inline_arg: str | None, file_arg: str | None, base_dir: Path | None = None
) -> str:
    if file_arg:
        p = Path(file_arg).expanduser()
        if not p.is_absolute() and base_dir is not None and not p.exists():
            p = base_dir / p
        if not p.is_file():
            raise FileNotFoundError(f"File not found: {file_arg}")
        return p.read_text(encoding="utf-8")
    if inline_arg:
        return inline_arg
    return ""


def read_prompt(prompt_arg: str | None, prompt_file: str | None, base_dir: Path | None = None) -> str:
    if prompt_file:
        p = Path(prompt_file).expanduser()
        if not p.is_absolute() and base_dir is not None and not p.exists():
            p = base_dir / p
        return p.read_text(encoding="utf-8")
    if prompt_arg:
        return prompt_arg
    if not sys.stdin.isatty():
        return sys.stdin.read()
    raise SystemExit("Error: Provide --prompt, --prompt-file, or pipe prompt via stdin.")


def _execute_codex(
    *,
    ticket: str,
    mode: str,
    prompt_text: str,
    sandbox: str,
    repo_root: Path,
    cwd: Path,
    cfg: dict[str, Any],
    tier: str | None,
    model: str | None,
    effort: str | None,
    timeout: int,
    thread_id: str | None = None,
    images: list[str] | None = None,
    worktree_info: dict[str, Any] | None = None,
    verify: bool = False,
    verify_gates: list[str] | None = None,
    checkpoint: bool = False,
    skip_preflight: bool = False,
    quota_guard: bool = False,
    quota_warn_threshold: float = 20.0,
    extra_meta: dict[str, Any] | None = None,
    print_summary: bool = True,
) -> tuple[int, dict[str, Any]]:
    if not skip_preflight:
        ok, err = validate_model_and_effort(model, effort)
        if not ok:
            print(f"Preflight error: {err}", file=sys.stderr)
            return 2, {"error": err}

    resolved_images, img_err = validate_images(images, base_dir=repo_root)
    if img_err:
        print(f"Preflight error: {img_err}", file=sys.stderr)
        return 2, {"error": img_err}

    cfg_codex_bin = str(((cfg.get("providers") or {}).get("codex") or {}).get("bin") or "codex")
    resolved_codex_bin = orch_providers.resolve_provider_binary("codex", cfg_codex_bin)
    if resolved_codex_bin is None and not skip_preflight:
        err_msg = f"Codex CLI '{cfg_codex_bin}' not found on PATH or standard install locations."
        print(f"Preflight error: {err_msg}", file=sys.stderr)
        return 127, {"error": err_msg}
    effective_codex_bin = resolved_codex_bin or cfg_codex_bin

    quota_capped = False
    quota_remaining: float | None = None
    if quota_guard:
        quota = probe_codex_quota(codex_bin=effective_codex_bin)
        if quota.get("status") in ("ok", "rate_limited"):
            quota_remaining = quota.get("remaining_percent")
            allowed, adjusted_effort, was_capped, warn_msg = apply_quota_guard(
                quota, effort, warn_threshold=quota_warn_threshold
            )
            if warn_msg:
                print(warn_msg, file=sys.stderr)
            if not allowed:
                return 3, {"error": warn_msg}
            effort = adjusted_effort
            quota_capped = was_capped

    runs_dir = repo_root / ".agent_runs"
    run_dir = next_run_dir(ticket, runs_dir)
    prompt_path = run_dir / "prompt.md"
    events_path = run_dir / "events.jsonl"
    stderr_path = run_dir / "raw_stderr.log"
    last_msg_path = run_dir / "last_message.md"
    summary_path = run_dir / "summary.json"

    prompt_path.write_text(prompt_text, encoding="utf-8")
    started_at = utc_now_iso()
    t0 = time.monotonic()

    cmd = build_codex_cmd(
        mode=mode,
        sandbox=sandbox,
        cwd=cwd,
        last_msg_path=last_msg_path,
        model=model,
        effort=effort,
        thread_id=thread_id,
        images=resolved_images,
        codex_bin=effective_codex_bin,
    )

    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    for k, v in (cfg.get("env") or {}).items():
        env[str(k)] = orch_providers._expand_env_value(str(v))

    timed_out = False
    returncode = 0
    with events_path.open("w", encoding="utf-8") as stdout_fh, stderr_path.open(
        "w", encoding="utf-8"
    ) as stderr_fh:
        try:
            proc = subprocess.run(
                cmd,
                input=prompt_text,
                stdout=stdout_fh,
                stderr=stderr_fh,
                cwd=str(cwd),
                env=env,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
            )
            returncode = proc.returncode
        except FileNotFoundError:
            stderr_fh.write(f"Codex binary not found: {effective_codex_bin}\n")
            returncode = 127
        except subprocess.TimeoutExpired:
            timed_out = True
            returncode = 124

    duration_sec = round(time.monotonic() - t0, 2)
    finished_at = utc_now_iso()
    parsed = parse_jsonl_events(events_path)
    last_msg = (
        last_msg_path.read_text(encoding="utf-8", errors="replace").strip()
        if last_msg_path.exists()
        else ""
    )

    verify_report: dict[str, Any] | None = None
    if verify:
        verify_report = orch_worktree.run_verify_gates(
            repo_root=repo_root,
            cwd=cwd,
            cfg=cfg,
            ticket=ticket,
            selected_gates=verify_gates or None,
        )

    checkpoint_info: dict[str, Any] | None = None
    if checkpoint:
        profile_lbl = _fmt_profile(model, effort)
        checkpoint_info = orch_worktree.create_checkpoint_commit(
            cwd=cwd,
            ticket=ticket,
            label=f"{run_dir.name} ({profile_lbl})",
        )

    summary: dict[str, Any] = {
        "ticket": ticket,
        "mode": mode,
        "tier": tier,
        "model": model,
        "effort": effort,
        "images": [str(p) for p in resolved_images],
        "quota_capped": quota_capped,
        "quota_remaining_percent": quota_remaining,
        "repo_root": str(repo_root),
        "cwd": str(cwd),
        "worktree_path": worktree_info["worktree_path"] if worktree_info else None,
        "branch": orch_worktree.current_branch(cwd),
        "run_dir": str(run_dir.relative_to(repo_root)),
        "started_at": started_at,
        "finished_at": finished_at,
        "duration_seconds": duration_sec,
        "timed_out": timed_out,
        "exit_code": returncode,
        "sandbox": sandbox,
        "thread_id": parsed["thread_id"] or thread_id,
        "event_count": parsed["event_count"],
        "turns_completed": parsed["turns_completed"],
        "usage": parsed["usage"],
        "errors": parsed["errors"],
        "verify_passed": verify_report["passed"] if verify_report is not None else None,
        "verify_status": verify_report.get("status") if verify_report is not None else None,
        "checkpoint_commit": checkpoint_info.get("commit") if checkpoint_info else None,
        "git_status_after": git_diff_stat(cwd),
        "last_message_preview": last_msg[:1500],
    }
    if extra_meta:
        summary.update(extra_meta)

    summary_path.write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    latest_path = runs_dir / ticket / "latest.json"
    latest_path.write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    if print_summary:
        print(json.dumps(summary, indent=2, ensure_ascii=False))

    effective_rc = returncode
    if effective_rc == 0 and verify_report is not None and verify_report["passed"] is False:
        effective_rc = 1
    return effective_rc, summary


def _resolve_exec_cwd(
    repo_root: Path,
    ticket: str,
    cfg: dict[str, Any],
    cd_arg: str | None,
    use_worktree_arg: bool | None,
    branch_arg: str | None = None,
    base_ref_arg: str | None = None,
) -> tuple[Path, dict[str, Any] | None]:
    if cd_arg:
        return Path(cd_arg).expanduser().resolve(), None
    if use_worktree_arg is False:
        return repo_root, None

    existing_wt = orch_worktree.worktree_path_for(repo_root, ticket, cfg)
    use_wt = use_worktree_arg if use_worktree_arg is not None else bool((cfg.get("defaults") or {}).get("worktree", False))
    if use_wt or (existing_wt.exists() and (existing_wt / ".git").exists()):
        wt = orch_worktree.ensure_worktree(
            repo_root=repo_root,
            ticket=ticket,
            cfg=cfg,
            branch=branch_arg,
            base_ref=base_ref_arg,
        )
        return Path(wt["worktree_path"]), wt
    return repo_root, None


def run_codex(args: argparse.Namespace) -> int:
    repo_root = resolve_repo_root(args.repo)
    cfg = orch_config.load_project_config(repo_root)
    defaults = cfg.get("defaults") or {}
    presets = orch_config.get_tier_presets(cfg)

    cwd, wt_info = _resolve_exec_cwd(
        repo_root=repo_root,
        ticket=args.ticket,
        cfg=cfg,
        cd_arg=args.cd,
        use_worktree_arg=args.worktree,
        branch_arg=getattr(args, "branch", None),
        base_ref_arg=getattr(args, "base_ref", None),
    )

    prompt_text = read_prompt(args.prompt, args.prompt_file, base_dir=repo_root)
    resolved_model, resolved_effort = resolve_model_and_effort(
        args.tier, args.model, args.effort, presets=presets
    )
    sandbox = args.sandbox or str(defaults.get("sandbox") or "workspace-write")
    timeout = args.timeout if args.timeout is not None else int(defaults.get("timeout") or 900)
    verify = args.verify if args.verify is not None else bool(defaults.get("verify", False))
    checkpoint = args.checkpoint if args.checkpoint is not None else bool(defaults.get("checkpoint", False))
    quota_guard = args.quota_guard if args.quota_guard is not None else bool(defaults.get("quota_guard", False))
    threshold = (
        args.quota_warn_threshold
        if args.quota_warn_threshold is not None
        else float(defaults.get("quota_warn_threshold") or 20.0)
    )

    rc, _ = _execute_codex(
        ticket=args.ticket,
        mode=args.mode,
        prompt_text=prompt_text,
        sandbox=sandbox,
        repo_root=repo_root,
        cwd=cwd,
        cfg=cfg,
        tier=args.tier,
        model=resolved_model,
        effort=resolved_effort,
        timeout=timeout,
        thread_id=getattr(args, "thread_id", None),
        images=args.image,
        worktree_info=wt_info,
        verify=verify,
        verify_gates=args.gate,
        checkpoint=checkpoint,
        skip_preflight=args.skip_preflight,
        quota_guard=quota_guard,
        quota_warn_threshold=threshold,
    )
    return rc


def _load_ticket_runs(ticket: str, runs_dir: Path) -> list[dict[str, Any]]:
    ticket_dir = runs_dir / ticket
    if not ticket_dir.is_dir():
        return []
    records: list[dict[str, Any]] = []
    for run_dir in sorted((p for p in ticket_dir.glob("run_*") if p.is_dir()), key=lambda p: p.name):
        rec = _load_run_record(ticket, run_dir)
        if rec is not None:
            records.append(rec)
    return records


def plan_escalation(
    ticket: str,
    runs_dir: Path,
    steps: int = 1,
    force_fresh_thread: bool = False,
    presets: dict[str, tuple[str, str]] | None = None,
) -> dict[str, Any]:
    runs = _load_ticket_runs(ticket, runs_dir)
    if not runs:
        raise ValueError(f"No prior runs found for ticket '{ticket}' under {runs_dir}")

    last = runs[-1]
    prev_tier = last.get("tier")
    prev_model = last.get("model")
    prev_effort = last.get("effort")
    prev_thread = last.get("thread_id")

    consecutive_failures = 0
    for rec in reversed(runs):
        if rec.get("timed_out") or (rec.get("exit_code") not in (0, None)) or rec.get("verify_passed") is False:
            consecutive_failures += 1
        else:
            break

    next_tier, next_model, next_effort, at_ceiling = next_escalation_step(
        prev_tier, prev_model, prev_effort, steps=steps, presets=presets
    )
    doom_loop = consecutive_failures >= 2
    use_fresh = force_fresh_thread or doom_loop or not prev_thread
    reason = (
        "fresh_thread_requested"
        if force_fresh_thread
        else ("doom_loop_fresh_thread" if doom_loop else ("no_thread_id" if not prev_thread else "resume_escalated"))
    )
    return {
        "ticket": ticket,
        "previous": {
            "tier": prev_tier,
            "model": prev_model,
            "effort": prev_effort,
            "thread_id": prev_thread,
            "consecutive_failures": consecutive_failures,
        },
        "target": {
            "tier": next_tier,
            "model": next_model,
            "effort": next_effort,
            "at_ceiling": at_ceiling,
        },
        "mode": "run" if use_fresh else "resume",
        "thread_id": None if use_fresh else prev_thread,
        "doom_loop_detected": doom_loop,
        "escalation_reason": reason,
    }


def cmd_escalate(args: argparse.Namespace) -> int:
    repo_root = resolve_repo_root(args.repo)
    cfg = orch_config.load_project_config(repo_root)
    defaults = cfg.get("defaults") or {}
    runs_dir = Path(args.runs_dir).expanduser().resolve() if args.runs_dir else (repo_root / ".agent_runs")
    try:
        plan = plan_escalation(
            ticket=args.ticket,
            runs_dir=runs_dir,
            steps=args.steps,
            force_fresh_thread=args.fresh_thread,
            presets=orch_config.get_tier_presets(cfg),
        )
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.dry_run:
        print(json.dumps(plan, indent=2, ensure_ascii=False))
        return 0

    cwd, wt_info = _resolve_exec_cwd(
        repo_root=repo_root,
        ticket=args.ticket,
        cfg=cfg,
        cd_arg=args.cd,
        use_worktree_arg=args.worktree,
    )
    prompt_text = read_prompt(args.prompt, args.prompt_file, base_dir=repo_root)
    target = plan["target"]
    sandbox = args.sandbox or str(defaults.get("sandbox") or "workspace-write")
    timeout = args.timeout if args.timeout is not None else int(defaults.get("timeout") or 900)
    verify = args.verify if args.verify is not None else bool(defaults.get("verify", False))
    checkpoint = args.checkpoint if args.checkpoint is not None else bool(defaults.get("checkpoint", False))
    quota_guard = args.quota_guard if args.quota_guard is not None else bool(defaults.get("quota_guard", False))
    threshold = (
        args.quota_warn_threshold
        if args.quota_warn_threshold is not None
        else float(defaults.get("quota_warn_threshold") or 20.0)
    )

    rc, _ = _execute_codex(
        ticket=args.ticket,
        mode=plan["mode"],
        prompt_text=prompt_text,
        sandbox=sandbox,
        repo_root=repo_root,
        cwd=cwd,
        cfg=cfg,
        tier=target["tier"],
        model=target["model"],
        effort=target["effort"],
        timeout=timeout,
        thread_id=plan["thread_id"],
        images=args.image,
        worktree_info=wt_info,
        verify=verify,
        verify_gates=args.gate,
        checkpoint=checkpoint,
        skip_preflight=args.skip_preflight,
        quota_guard=quota_guard,
        quota_warn_threshold=threshold,
        extra_meta={
            "escalated": True,
            "escalated_from": plan["previous"],
            "escalation_reason": plan["escalation_reason"],
            "doom_loop_detected": plan["doom_loop_detected"],
        },
    )
    return rc


def cmd_worktree(args: argparse.Namespace) -> int:
    repo_root = resolve_repo_root(args.repo)
    cfg = orch_config.load_project_config(repo_root)
    try:
        if args.wt_action == "create":
            info = orch_worktree.ensure_worktree(
                repo_root=repo_root,
                ticket=args.ticket,
                cfg=cfg,
                branch=args.branch,
                base_ref=args.base_ref,
                run_setup=not args.no_setup,
            )
            print(json.dumps(info, indent=2, ensure_ascii=False))
            return 0
        if args.wt_action == "list":
            entries = orch_worktree.list_worktrees(repo_root, cfg)
            print(json.dumps(entries, indent=2, ensure_ascii=False))
            return 0
        if args.wt_action == "remove":
            info = orch_worktree.remove_worktree(
                repo_root=repo_root,
                ticket=args.ticket,
                cfg=cfg,
                force=args.force,
                delete_branch=args.delete_branch,
            )
            print(json.dumps(info, indent=2, ensure_ascii=False))
            return 0
    except RuntimeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 1


def cmd_verify(args: argparse.Namespace) -> int:
    repo_root = resolve_repo_root(args.repo)
    cfg = orch_config.load_project_config(repo_root)
    if args.cwd:
        cwd = Path(args.cwd).expanduser().resolve()
    elif args.ticket:
        wt = orch_worktree.worktree_path_for(repo_root, args.ticket, cfg)
        cwd = wt if (wt.exists() and (wt / ".git").exists()) else repo_root
    else:
        cwd = repo_root

    try:
        report = orch_worktree.run_verify_gates(
            repo_root=repo_root,
            cwd=cwd,
            cfg=cfg,
            ticket=args.ticket,
            selected_gates=args.gate or None,
            timeout=args.timeout,
        )
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    success = report["passed"] is True or (report["status"] == "SKIPPED" and not args.strict)
    if args.checkpoint and args.ticket and success:
        report["checkpoint"] = orch_worktree.create_checkpoint_commit(
            cwd=cwd, ticket=args.ticket, label="verified"
        )

    if args.format == "json":
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(orch_worktree.format_verify_markdown(report))
    return 0 if success else 1


def cmd_checkpoint(args: argparse.Namespace) -> int:
    repo_root = resolve_repo_root(args.repo)
    cfg = orch_config.load_project_config(repo_root)
    if args.cwd:
        cwd = Path(args.cwd).expanduser().resolve()
    else:
        wt = orch_worktree.worktree_path_for(repo_root, args.ticket, cfg)
        cwd = wt if (wt.exists() and (wt / ".git").exists()) else repo_root
    try:
        info = orch_worktree.create_checkpoint_commit(
            cwd=cwd, ticket=args.ticket, label=args.label
        )
    except RuntimeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(info, indent=2, ensure_ascii=False))
    return 0 if info.get("created") or info.get("skipped_reason") == "Working tree clean." else 1


def cmd_dag(args: argparse.Namespace) -> int:
    repo_root = resolve_repo_root(args.repo)
    cfg = orch_config.load_project_config(repo_root)
    dag_file = Path(args.dag_file).expanduser()
    if not dag_file.is_absolute() and not dag_file.exists():
        dag_file = repo_root / dag_file

    try:
        dag = orch_dag.load_dag_spec(dag_file)
        waves = orch_dag.compute_waves(dag)
    except (FileNotFoundError, ValueError, TypeError, json.JSONDecodeError) as exc:
        print(f"DAG error: {exc}", file=sys.stderr)
        return 2

    if args.dag_action == "validate":
        issues: list[str] = []
        for t in dag["tasks"]:
            if not t.get("prompt") and not t.get("prompt_file"):
                issues.append(f"Task '{t['id']}' has neither `prompt` nor `prompt_file`.")
            if t.get("prompt_file"):
                pf = Path(t["prompt_file"]).expanduser()
                if not pf.is_absolute():
                    pf = repo_root / pf
                if not pf.is_file():
                    issues.append(f"Task '{t['id']}' prompt_file not found: {t['prompt_file']}")
            _, img_err = validate_images(t.get("images"), base_dir=repo_root)
            if img_err:
                issues.append(f"Task '{t['id']}': {img_err}")
        out = {
            "valid": not issues,
            "dag_name": dag["name"],
            "task_count": len(dag["tasks"]),
            "wave_count": len(waves),
            "waves": [[t["id"] for t in w] for w in waves],
            "issues": issues,
        }
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0 if not issues else 1

    if args.dag_action == "plan":
        state_file = orch_dag.dag_state_path(repo_root, dag["name"])
        state = json.loads(state_file.read_text(encoding="utf-8")) if state_file.is_file() else None
        if args.format == "mermaid":
            print(orch_dag.format_dag_mermaid(dag, state=state))
        elif args.format == "json":
            print(
                json.dumps(
                    {
                        "dag": dag["name"],
                        "base_ref": dag["base_ref"],
                        "max_parallel": dag["max_parallel"],
                        "waves": [[t["id"] for t in w] for w in waves],
                    },
                    indent=2,
                    ensure_ascii=False,
                )
            )
        else:
            print(orch_dag.format_dag_plan_markdown(dag, state=state))
        return 0

    if args.dag_action == "status":
        state = orch_dag.load_or_init_state(repo_root, dag, reset=False)
        if args.format == "json":
            print(json.dumps(state, indent=2, ensure_ascii=False))
        else:
            print(orch_dag.format_dag_plan_markdown(dag, state=state))
        return 0

    if args.dag_action == "mark-done":
        state = orch_dag.load_or_init_state(repo_root, dag, reset=False)
        if args.task not in state["tasks"]:
            print(f"Error: unknown task '{args.task}' in DAG '{dag['name']}'.", file=sys.stderr)
            return 2
        entry = state["tasks"][args.task]
        if args.merge:
            task_spec = next((t for t in dag["tasks"] if t["id"] == args.task), {})
            branch = entry.get("branch") or task_spec.get("branch") or f"feat/{slugify(args.task)}"
            wt_path = (
                Path(entry["worktree_path"]) if entry.get("worktree_path")
                else orch_worktree.worktree_path_for(repo_root, args.task, cfg)
            )
            try:
                entry["merge"] = orch_worktree.merge_branch_into_base(
                    repo_root=repo_root,
                    branch=branch,
                    base_ref=dag["base_ref"],
                    message=f"merge(dag): {args.task} approved",
                    worktree_path=wt_path if wt_path.exists() else None,
                )
            except RuntimeError as exc:
                print(f"Error: {exc}", file=sys.stderr)
                return 1
        entry["status"] = "DONE"
        unblocked = orch_dag.unblock_downstream_tasks(dag, state)
        orch_dag.save_state(repo_root, state)
        print(
            json.dumps(
                {"task": args.task, **entry, "unblocked_tasks": unblocked},
                indent=2,
                ensure_ascii=False,
            )
        )
        return 0

    if args.dag_action == "run":
        if args.dry_run:
            print(orch_dag.format_dag_plan_markdown(dag))
            return 0

        defaults = cfg.get("defaults") or {}
        presets = orch_config.get_tier_presets(cfg)
        auto_merge = True if args.auto_merge else (False if args.review_gated else dag["auto_merge"])

        def _dag_task_runner(task: dict[str, Any], wt_path: Path) -> dict[str, Any]:
            prompt_text = read_prompt(task.get("prompt"), task.get("prompt_file"), base_dir=repo_root)
            model, effort = resolve_model_and_effort(
                task.get("tier"), task.get("model"), task.get("effort"), presets=presets
            )
            rc, summary = _execute_codex(
                ticket=task["id"],
                mode="run",
                prompt_text=prompt_text,
                sandbox=str(defaults.get("sandbox") or "workspace-write"),
                repo_root=repo_root,
                cwd=wt_path,
                cfg=cfg,
                tier=task.get("tier"),
                model=model,
                effort=effort,
                timeout=int(task.get("timeout") or defaults.get("timeout") or 900),
                images=task.get("images"),
                worktree_info={"worktree_path": str(wt_path)},
                verify=dag["auto_verify"],
                verify_gates=task.get("gates") or None,
                checkpoint=dag["auto_checkpoint"],
                quota_guard=dag["quota_guard"],
                quota_warn_threshold=float(defaults.get("quota_warn_threshold") or 20.0),
                extra_meta={"dag_name": dag["name"]},
                print_summary=False,
            )
            return {
                "ok": rc == 0,
                "exit_code": rc,
                "thread_id": summary.get("thread_id"),
                "model": summary.get("model"),
                "effort": summary.get("effort"),
                "duration_seconds": summary.get("duration_seconds"),
                "verify_passed": summary.get("verify_passed"),
                "checkpoint_commit": summary.get("checkpoint_commit"),
            }

        final_state = orch_dag.execute_dag(
            repo_root=repo_root,
            dag=dag,
            cfg=cfg,
            task_runner=_dag_task_runner,
            max_parallel=args.max_parallel,
            auto_merge=auto_merge,
            resume=args.resume,
        )
        print(orch_dag.format_dag_plan_markdown(dag, state=final_state))
        has_failure_or_blocked = any(
            t.get("status") in ("FAILED", "BLOCKED") for t in final_state["tasks"].values()
        )
        return 1 if has_failure_or_blocked else 0

    return 1


def _load_run_record(ticket: str, run_dir: Path) -> dict[str, Any] | None:
    summary_path = run_dir / "summary.json"
    if summary_path.is_file():
        try:
            data = json.loads(summary_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, json.JSONDecodeError):
            pass

    events_path = run_dir / "events.jsonl"
    if not events_path.is_file():
        return None
    parsed = parse_jsonl_events(events_path)
    return {
        "ticket": ticket,
        "mode": "unknown",
        "run_dir": str(run_dir),
        "duration_seconds": None,
        "timed_out": parsed["turns_completed"] == 0 and not parsed["errors"],
        "exit_code": 0 if parsed["turns_completed"] > 0 else None,
        "thread_id": parsed["thread_id"],
        "turns_completed": parsed["turns_completed"],
        "usage": parsed["usage"],
        "errors": parsed["errors"],
        "reconstructed_from_events": True,
    }


def _ticket_sort_key(ticket: str) -> tuple[int, str]:
    match = re.match(r"^[Tt](\d+)$", ticket)
    return (int(match.group(1)), ticket) if match else (10**9, ticket)


def _fmt_profile(model: str | None, effort: str | None) -> str:
    if model and effort:
        return f"{model} ({effort})"
    if model:
        return model
    if effort:
        return f"default ({effort})"
    return "config-default"


def collect_report(runs_dir: Path, ticket_filter: str | None = None) -> dict[str, Any]:
    tickets_summary: list[dict[str, Any]] = []
    by_profile: dict[str, dict[str, Any]] = {}
    totals: dict[str, Any] = {
        "tickets": 0,
        "runs": 0,
        "escalations": 0,
        "timeouts": 0,
        "duration_seconds": 0.0,
        "input_tokens": 0,
        "cached_input_tokens": 0,
        "uncached_input_tokens": 0,
        "output_tokens": 0,
    }

    if runs_dir.is_dir():
        ticket_dirs = sorted(
            (p for p in runs_dir.iterdir() if p.is_dir() and not p.name.startswith("_")),
            key=lambda p: _ticket_sort_key(p.name),
        )
    else:
        ticket_dirs = []

    for ticket_dir in ticket_dirs:
        ticket = ticket_dir.name
        if ticket_filter and ticket != ticket_filter:
            continue
        runs = _load_ticket_runs(ticket, runs_dir)
        if not runs:
            continue

        duration = 0.0
        duration_incomplete = False
        timeouts = 0
        escalations = 0
        input_tok = 0
        cached_tok = 0
        output_tok = 0
        latest_thread: str | None = None
        last_exit: int | None = None
        latest_model: str | None = None
        latest_effort: str | None = None

        for rec in runs:
            dur = rec.get("duration_seconds")
            dur_val = float(dur) if isinstance(dur, (int, float)) else 0.0
            if isinstance(dur, (int, float)):
                duration += dur_val
            else:
                duration_incomplete = True
            is_timeout = bool(rec.get("timed_out"))
            if is_timeout:
                timeouts += 1
            if rec.get("escalated"):
                escalations += 1
            usage = rec.get("usage") or {}
            r_in = int(usage.get("input_tokens") or 0)
            r_cached = int(usage.get("cached_input_tokens") or 0)
            r_out = int(usage.get("output_tokens") or 0)
            r_uncached = max(0, r_in - r_cached)

            input_tok += r_in
            cached_tok += r_cached
            output_tok += r_out
            if rec.get("thread_id"):
                latest_thread = str(rec["thread_id"])
            if rec.get("model"):
                latest_model = str(rec["model"])
            if rec.get("effort"):
                latest_effort = str(rec["effort"])
            last_exit = rec.get("exit_code")

            prof_key = _fmt_profile(rec.get("model"), rec.get("effort"))
            pstat = by_profile.setdefault(
                prof_key,
                {
                    "profile": prof_key,
                    "runs": 0,
                    "succeeded": 0,
                    "timeouts": 0,
                    "duration_seconds": 0.0,
                    "input_tokens": 0,
                    "cached_input_tokens": 0,
                    "uncached_input_tokens": 0,
                    "output_tokens": 0,
                },
            )
            pstat["runs"] += 1
            if rec.get("exit_code") == 0 and not is_timeout and rec.get("verify_passed") is not False:
                pstat["succeeded"] += 1
            if is_timeout:
                pstat["timeouts"] += 1
            pstat["duration_seconds"] = round(pstat["duration_seconds"] + dur_val, 2)
            pstat["input_tokens"] += r_in
            pstat["cached_input_tokens"] += r_cached
            pstat["uncached_input_tokens"] += r_uncached
            pstat["output_tokens"] += r_out

        uncached_tok = max(0, input_tok - cached_tok)
        cache_hit_pct = round((cached_tok / input_tok) * 100.0, 1) if input_tok > 0 else 0.0

        row = {
            "ticket": ticket,
            "runs": len(runs),
            "escalations": escalations,
            "timeouts": timeouts,
            "duration_seconds": round(duration, 2),
            "duration_incomplete": duration_incomplete,
            "input_tokens": input_tok,
            "cached_input_tokens": cached_tok,
            "uncached_input_tokens": uncached_tok,
            "cache_hit_pct": cache_hit_pct,
            "output_tokens": output_tok,
            "last_exit_code": last_exit,
            "model": latest_model,
            "effort": latest_effort,
            "thread_id": latest_thread,
        }
        tickets_summary.append(row)

        totals["tickets"] += 1
        totals["runs"] += len(runs)
        totals["escalations"] += escalations
        totals["timeouts"] += timeouts
        totals["duration_seconds"] = round(totals["duration_seconds"] + duration, 2)
        totals["input_tokens"] += input_tok
        totals["cached_input_tokens"] += cached_tok
        totals["uncached_input_tokens"] += uncached_tok
        totals["output_tokens"] += output_tok

    totals["cache_hit_pct"] = (
        round((totals["cached_input_tokens"] / totals["input_tokens"]) * 100.0, 1)
        if totals["input_tokens"] > 0
        else 0.0
    )

    profile_rows: list[dict[str, Any]] = []
    for pstat in sorted(by_profile.values(), key=lambda x: x["profile"]):
        p_runs = pstat["runs"]
        p_in = pstat["input_tokens"]
        pstat["success_rate_pct"] = round((pstat["succeeded"] / p_runs) * 100.0, 1) if p_runs else 0.0
        pstat["avg_duration_seconds"] = round(pstat["duration_seconds"] / p_runs, 2) if p_runs else 0.0
        pstat["cache_hit_pct"] = round((pstat["cached_input_tokens"] / p_in) * 100.0, 1) if p_in > 0 else 0.0
        profile_rows.append(pstat)

    return {
        "generated_at": utc_now_iso(),
        "runs_dir": str(runs_dir),
        "tickets": tickets_summary,
        "by_profile": profile_rows,
        "totals": totals,
    }


def _fmt_duration(seconds: float, incomplete: bool = False) -> str:
    mins, secs = divmod(round(seconds), 60)
    base = f"{mins}m {secs:02d}s" if mins else f"{secs}s"
    return f"{base}+" if incomplete else base


def _fmt_int(value: int) -> str:
    return f"{value:,}"


def format_report_markdown(report: dict[str, Any]) -> str:
    rows = report["tickets"]
    if not rows:
        return "No agent run records found."

    lines = [
        "| Ticket | Model / Effort | Runs | Escalations | Timeouts | Duration | Uncached Input | Cache Hit | Output Tokens | Last Exit | Thread ID |",
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |",
    ]
    for r in rows:
        cache_str = f"{r['cache_hit_pct']:.1f}%" if r["input_tokens"] > 0 else "-"
        exit_str = str(r["last_exit_code"]) if r["last_exit_code"] is not None else "-"
        tid = (r["thread_id"] or "-")[:18]
        profile = _fmt_profile(r.get("model"), r.get("effort"))
        lines.append(
            f"| `{r['ticket']}` | `{profile}` | {r['runs']} | {r['escalations']} | {r['timeouts']} | "
            f"{_fmt_duration(r['duration_seconds'], r['duration_incomplete'])} | "
            f"{_fmt_int(r['uncached_input_tokens'])} | {cache_str} | "
            f"{_fmt_int(r['output_tokens'])} | {exit_str} | `{tid}` |"
        )

    t = report["totals"]
    total_cache = f"{t['cache_hit_pct']:.1f}%" if t["input_tokens"] > 0 else "-"
    lines.append(
        f"| **TOTAL ({t['tickets']})** | - | **{t['runs']}** | **{t['escalations']}** | **{t['timeouts']}** | "
        f"**{_fmt_duration(t['duration_seconds'])}** | **{_fmt_int(t['uncached_input_tokens'])}** | "
        f"**{total_cache}** | **{_fmt_int(t['output_tokens'])}** | - | - |"
    )

    profiles = report.get("by_profile") or []
    if profiles:
        lines.extend(
            [
                "",
                "### By Model / Effort Profile",
                "| Profile | Runs | Success Rate | Timeouts | Avg Duration | Uncached Input | Cache Hit | Output Tokens |",
                "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for p in profiles:
            p_cache = f"{p['cache_hit_pct']:.1f}%" if p["input_tokens"] > 0 else "-"
            lines.append(
                f"| `{p['profile']}` | {p['runs']} | {p['success_rate_pct']:.1f}% | {p['timeouts']} | "
                f"{_fmt_duration(p['avg_duration_seconds'])} | {_fmt_int(p['uncached_input_tokens'])} | "
                f"{p_cache} | {_fmt_int(p['output_tokens'])} |"
            )

    return "\n".join(lines)


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip().lower()).strip("-")
    return slug or "task"


def _load_task_template(repo_root: Path, tasks_dir: Path | None = None) -> str:
    candidates: list[Path] = []
    if tasks_dir is not None:
        candidates.append(tasks_dir / "TEMPLATE.md")
    cfg = orch_config.load_project_config(repo_root)
    candidates.append(orch_config.get_docs_paths(repo_root, cfg)["tasks_dir"] / "TEMPLATE.md")
    # Legacy fallback for repositories initialized before v1.6.0
    candidates.append(repo_root / "docs" / "tasks" / "TEMPLATE.md")

    for repo_template in candidates:
        if repo_template.is_file():
            return repo_template.read_text(encoding="utf-8")
    bundled = RESOURCES_DIR / "TASK_TEMPLATE.md"
    if bundled.is_file():
        return bundled.read_text(encoding="utf-8")
    return (
        "# {{TICKET}}: {{TITLE}}\n\n"
        "- Milestone: `{{MILESTONE}}`\n"
        "- Branch: `{{BRANCH}}`\n"
        "- Worker: {{WORKER}}\n"
        "- Created: `{{CREATED_UTC}}`\n"
    )


def create_task_sheet(
    ticket: str,
    title: str,
    milestone: str,
    branch: str,
    worker: str = "Codex",
    repo_root: Path | None = None,
    tasks_dir: Path | None = None,
    force: bool = False,
) -> Path:
    root = repo_root or resolve_repo_root()
    if tasks_dir is not None:
        target_dir = tasks_dir
    else:
        cfg = orch_config.load_project_config(root)
        target_dir = orch_config.get_docs_paths(root, cfg)["tasks_dir"]
    target_dir.mkdir(parents=True, exist_ok=True)

    filename = f"{ticket}-{slugify(title)}.md"
    path = target_dir / filename
    if path.exists() and not force:
        raise FileExistsError(f"Task sheet already exists: {path}")

    template = _load_task_template(root, tasks_dir=target_dir)
    replacements = {
        "{{TICKET}}": ticket,
        "{{TITLE}}": title,
        "{{MILESTONE}}": milestone,
        "{{BRANCH}}": branch,
        "{{WORKER}}": worker,
        "{{CREATED_UTC}}": utc_now_iso(),
    }
    content = template
    for placeholder, value in replacements.items():
        content = content.replace(placeholder, value)

    if content == template:
        content = (
            content.replace("<TICKET>", ticket)
            .replace("<Short Title>", title)
            .replace("<M#>", milestone)
            .replace("feat/<ticket>-<slug>", branch)
            .replace("YYYY-MM-DDTHH:MM:SSZ", utc_now_iso())
        )

    path.write_text(content, encoding="utf-8")
    return path


def _apply_gemini_rule(
    repo_root: Path,
    force: bool,
    profile: str = "engineering",
    docs_dir: str = orch_config.DEFAULT_DOCS_DIR,
) -> tuple[list[str], list[str], list[str]]:
    created: list[str] = []
    updated: list[str] = []
    skipped: list[str] = []

    template_name = {
        "research": "GEMINI_RULE_RESEARCH_TEMPLATE.md",
        "hybrid": "GEMINI_RULE_HYBRID_TEMPLATE.md",
    }.get(profile, "GEMINI_RULE_TEMPLATE.md")
    template_path = RESOURCES_DIR / template_name
    if not template_path.is_file():
        template_path = RESOURCES_DIR / "GEMINI_RULE_TEMPLATE.md"
    rule_block = template_path.read_text(encoding="utf-8").strip()
    if docs_dir and docs_dir != orch_config.DEFAULT_DOCS_DIR:
        rule_block = rule_block.replace(orch_config.DEFAULT_DOCS_DIR, docs_dir)
    dest = repo_root / "GEMINI.md"
    if not dest.exists():
        dest.write_text(f"# Project Agent Rules\n\n{rule_block}\n", encoding="utf-8")
        created.append("GEMINI.md")
        return created, updated, skipped

    existing = dest.read_text(encoding="utf-8")
    has_markers = GEMINI_RULE_START in existing and GEMINI_RULE_END in existing
    if has_markers:
        if not force:
            skipped.append("GEMINI.md")
            return created, updated, skipped
        pattern = re.compile(
            re.escape(GEMINI_RULE_START) + r".*?" + re.escape(GEMINI_RULE_END),
            re.DOTALL,
        )
        replaced = pattern.sub(lambda _: rule_block, existing, count=1)
        dest.write_text(replaced, encoding="utf-8")
        updated.append("GEMINI.md")
        return created, updated, skipped

    sep = "" if (not existing or existing.endswith("\n")) else "\n"
    dest.write_text(f"{existing}{sep}\n{rule_block}\n", encoding="utf-8")
    updated.append("GEMINI.md")
    return created, updated, skipped


def init_repo(
    repo_root: Path,
    force: bool = False,
    enable_default_rule: bool = True,
    profile: str = "engineering",
    docs_dir: str | None = None,
) -> dict[str, Any]:
    if profile not in orch_config.VALID_PROFILES:
        raise ValueError(
            f"Unsupported profile '{profile}'. Expected one of {orch_config.VALID_PROFILES}."
        )

    created: list[str] = []
    skipped: list[str] = []
    updated: list[str] = []

    gitignore = repo_root / ".gitignore"
    markers = [".agent_runs/", ".worktrees/", "codex-orch.local.toml"]
    if gitignore.exists():
        existing = gitignore.read_text(encoding="utf-8")
        lines = {line.strip() for line in existing.splitlines()}
        missing = [m for m in markers if m not in lines]
        if missing:
            sep = "" if (not existing or existing.endswith("\n")) else "\n"
            block = "\n".join(missing)
            gitignore.write_text(
                f"{existing}{sep}\n# Dual-AI Codex orchestrator local traces & overrides\n{block}\n",
                encoding="utf-8",
            )
            updated.append(".gitignore")
        else:
            skipped.append(".gitignore")
    else:
        block = "\n".join(markers)
        gitignore.write_text(
            f"# Dual-AI Codex orchestrator local traces & overrides\n{block}\n", encoding="utf-8"
        )
        created.append(".gitignore")

    existing_cfg = orch_config.load_project_config(repo_root)
    cfg_dest = repo_root / "codex-orch.toml"
    keep_config = cfg_dest.exists() and not force
    effective_profile = orch_config.get_project_profile(existing_cfg) if keep_config else profile
    eff_docs_dir = (
        docs_dir.strip().rstrip("/")
        if (docs_dir and docs_dir.strip())
        else str((existing_cfg.get("paths") or {}).get("docs_dir") or orch_config.DEFAULT_DOCS_DIR).strip().rstrip("/")
    ) or orch_config.DEFAULT_DOCS_DIR

    if enable_default_rule:
        c, u, s = _apply_gemini_rule(repo_root, force=force, profile=effective_profile, docs_dir=eff_docs_dir)
        created.extend(c)
        updated.extend(u)
        skipped.extend(s)

    if keep_config:
        skipped.append("codex-orch.toml")
    else:
        cfg_text = (RESOURCES_DIR / "CONFIG_TEMPLATE.toml").read_text(encoding="utf-8")
        cfg_text = cfg_text.replace('profile = "engineering"', f'profile = "{effective_profile}"', 1)
        cfg_text = cfg_text.replace(
            f'docs_dir = "{orch_config.DEFAULT_DOCS_DIR}"',
            f'docs_dir = "{eff_docs_dir}"',
            1,
        )
        cfg_dest.write_text(cfg_text, encoding="utf-8")
        created.append("codex-orch.toml")

    file_map: dict[str, Path] = {}
    if effective_profile in ("engineering", "hybrid"):
        file_map.update(
            {
                f"{eff_docs_dir}/tasks/TEMPLATE.md": RESOURCES_DIR / "TASK_TEMPLATE.md",
                f"{eff_docs_dir}/BACKLOG.md": RESOURCES_DIR / "BACKLOG_TEMPLATE.md",
                f"{eff_docs_dir}/REVIEW_LOG.md": RESOURCES_DIR / "REVIEW_LOG_TEMPLATE.md",
            }
        )
    if effective_profile in ("research", "hybrid"):
        file_map[f"{eff_docs_dir}/council/IDEA_TEMPLATE.md"] = RESOURCES_DIR / "IDEA_TEMPLATE.md"

    for rel_dest, src in file_map.items():
        dest = repo_root / rel_dest
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists() and not force:
            skipped.append(rel_dest)
            continue
        dest.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
        created.append(rel_dest)

    result = {
        "repo_root": str(repo_root),
        "profile": effective_profile,
        "docs_dir": eff_docs_dir,
        "created": created,
        "updated": updated,
        "skipped": skipped,
    }
    if profile != effective_profile:
        result["profile_warning"] = (
            f"Kept profile '{effective_profile}' from existing codex-orch.toml. "
            f"Use --force to switch to '{profile}'."
        )
    return result


def cmd_init(args: argparse.Namespace) -> int:
    repo_root = resolve_repo_root(args.repo)
    result = init_repo(
        repo_root=repo_root,
        force=args.force,
        enable_default_rule=not args.no_default_rule,
        profile=args.profile,
        docs_dir=args.docs_dir,
    )
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


def cmd_providers(args: argparse.Namespace) -> int:
    repo_root = resolve_repo_root(args.repo)
    cfg = orch_config.load_project_config(repo_root)
    providers = orch_providers.detect_providers(cfg)
    docs_paths = orch_config.get_docs_paths(repo_root, cfg)
    if args.format == "json":
        print(
            json.dumps(
                {
                    "repo_root": str(repo_root),
                    "profile": orch_config.get_project_profile(cfg),
                    "auto_route": bool((cfg.get("project") or {}).get("auto_route", True)),
                    "paths": {k: str(v) for k, v in docs_paths.items()},
                    "roles": cfg.get("roles") or {},
                    "providers": providers,
                },
                indent=2,
                ensure_ascii=False,
            )
        )
    else:
        print(orch_providers.format_providers_markdown(cfg, providers))
    return 0


def cmd_council(args: argparse.Namespace) -> int:
    repo_root = resolve_repo_root(args.repo)
    cfg = orch_config.load_project_config(repo_root)
    save_to = Path(args.save_to).expanduser() if args.save_to else None

    if args.continue_session:
        if args.dry_run:
            try:
                sdir = orch_council.resolve_council_session_dir(repo_root, args.continue_session)
            except FileNotFoundError as exc:
                print(f"Council error: {exc}", file=sys.stderr)
                return 2
            print(
                json.dumps(
                    {
                        "dry_run": True,
                        "action": "continue_round_2",
                        "session_dir": str(sdir),
                        "steer": (args.steer or "").strip() or None,
                    },
                    indent=2,
                    ensure_ascii=False,
                )
            )
            return 0
        try:
            session = orch_council.continue_council(
                repo_root=repo_root,
                session_ref=args.continue_session,
                cfg=cfg,
                steer=str(args.steer or ""),
                force=args.force,
                no_save=args.no_save,
                timeout=args.timeout,
                anonymize_peers=False if args.no_anonymize else None,
                save_to=save_to,
            )
        except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
            print(f"Council error: {exc}", file=sys.stderr)
            return 2
        if args.format == "json":
            print(json.dumps(session, indent=2, ensure_ascii=False))
        else:
            print(Path(session["minutes_path"]).read_text(encoding="utf-8"))
        return 0 if session.get("ok") else 1

    if not args.topic:
        print("Council error: --topic is required unless --continue-session is provided.", file=sys.stderr)
        return 2

    council_cfg = cfg.get("council") or {}
    try:
        rounds = args.rounds if args.rounds is not None else 1
        capped_rounds = max(1, min(rounds, orch_council.resolve_max_rounds(cfg)))
        mode = orch_council.resolve_council_mode(args.council_mode, cfg)
        detail = orch_council.resolve_council_detail(
            getattr(args, "detail", None), cfg, brief=bool(getattr(args, "brief", False))
        )
        pitch_text = read_prompt(args.pitch, args.pitch_file, base_dir=repo_root)
        chair_stance_text = read_optional_text(
            getattr(args, "chair_stance", None),
            getattr(args, "chair_stance_file", None),
            base_dir=repo_root,
        )
        critics = orch_council.resolve_critics(
            args.critics, cfg, mode=mode, tier=args.tier, effort=args.effort
        )
    except (FileNotFoundError, ValueError) as exc:
        print(f"Council error: {exc}", file=sys.stderr)
        return 2

    evidence_blocks: list[str] = []
    for raw_ev in args.evidence_file or []:
        ev_path = Path(raw_ev).expanduser()
        if not ev_path.is_absolute():
            ev_path = repo_root / ev_path
        if not ev_path.is_file():
            print(f"Council error: evidence file not found: {raw_ev}", file=sys.stderr)
            return 2
        evidence_blocks.append(f"### Source: `{raw_ev}`\n{ev_path.read_text(encoding='utf-8').strip()}")
    evidence_text = "\n\n".join(evidence_blocks)

    anonymize = not args.no_anonymize if args.no_anonymize else bool(council_cfg.get("anonymize_peers", True))
    north_star = str(args.north_star or "").strip()
    early_stop = not args.no_early_stop

    if save_to is None and not args.no_save:
        save_to = orch_council.default_council_report_path(repo_root, cfg, args.topic)

    save_to_display: str | None = None
    if save_to is not None:
        resolved_save = save_to if save_to.is_absolute() else (repo_root / save_to)
        try:
            save_to_display = str(resolved_save.relative_to(repo_root))
        except ValueError:
            save_to_display = str(resolved_save)

    if args.dry_run:
        preview_critics = list(critics)
        if chair_stance_text.strip():
            preview_critics = [
                orch_council.build_chair_blind_critic(getattr(args, "chair_model", None)),
                *[
                    {**c, "peer_label": f"Peer {chr(ord('A') + (idx % 26))}"}
                    for idx, c in enumerate(critics, start=1)
                ],
            ]
        preview = {
            "dry_run": True,
            "topic": args.topic,
            "mode": mode,
            "detail": detail,
            "has_chair_stance": bool(chair_stance_text.strip()),
            "north_star": north_star or None,
            "save_to": save_to_display,
            "rounds": capped_rounds,
            "pause_after_r1": bool(args.pause_after_r1),
            "early_stop": early_stop,
            "anonymize_peers": anonymize,
            "evidence_files": args.evidence_file or [],
            "critics": preview_critics,
            "providers_status": {
                p["provider"]: {"installed": p["installed"], "enabled": p["enabled"]}
                for p in orch_providers.detect_providers(cfg)
            },
        }
        print(json.dumps(preview, indent=2, ensure_ascii=False))
        return 0

    for c in critics:
        prov = c["provider"]
        if not orch_providers.is_provider_enabled(prov, cfg):
            print(
                f"Council error: provider '{prov}' is disabled. Set enabled = true in [providers.{prov}].",
                file=sys.stderr,
            )
            return 2

    if not args.skip_preflight:
        for c in critics:
            if c["provider"] == "codex":
                ok, err = validate_model_and_effort(c.get("model"), c.get("effort"))
                if not ok:
                    print(f"Council preflight error: {err}", file=sys.stderr)
                    return 2

    session = orch_council.run_council(
        repo_root=repo_root,
        topic=args.topic,
        pitch=pitch_text,
        cfg=cfg,
        mode=mode,
        critics=critics,
        evidence=evidence_text,
        north_star=north_star,
        chair_stance=chair_stance_text,
        chair_model=getattr(args, "chair_model", None),
        detail=detail,
        rounds=capped_rounds,
        pause_after_r1=bool(args.pause_after_r1),
        early_stop=early_stop,
        timeout=args.timeout,
        anonymize_peers=anonymize,
        save_to=save_to,
    )
    if args.format == "json":
        print(json.dumps(session, indent=2, ensure_ascii=False))
    else:
        print(Path(session["minutes_path"]).read_text(encoding="utf-8"))
    return 0 if session.get("ok") else 1


def cmd_quota(args: argparse.Namespace) -> int:
    quota = probe_codex_quota(codex_bin=args.codex_bin, timeout=args.timeout)
    if args.format == "json":
        print(json.dumps(quota, indent=2, ensure_ascii=False))
        return 0 if quota.get("status") in ("ok", "rate_limited") else 1

    if quota.get("status") not in ("ok", "rate_limited"):
        print(f"Codex quota probe failed ({quota.get('status')}): {quota.get('message')}")
        return 1

    rem = quota.get("remaining_percent")
    rem_str = f"{rem:.1f}%" if isinstance(rem, (int, float)) else "-"
    reset_in = quota.get("reset_in_seconds")
    reset_str = _fmt_duration(float(reset_in)) if isinstance(reset_in, (int, float)) else "-"
    lines = [
        (
            f"Codex Plan: `{quota.get('plan_type') or 'unknown'}` | Status: `{quota['status']}` | "
            f"Remaining: **{rem_str}** | Resets in: `{reset_str}` ({quota.get('next_reset_at') or '-'})"
        )
    ]
    if isinstance(rem, (int, float)) and rem < args.warn_threshold:
        lines.append(
            f"WARNING: Remaining quota is below {args.warn_threshold:.0f}%. Consider using `--quota-guard`."
        )
    print("\n".join(lines))
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    if args.runs_dir:
        runs_dir = Path(args.runs_dir).expanduser().resolve()
    else:
        runs_dir = resolve_repo_root(args.repo) / ".agent_runs"
    report = collect_report(runs_dir=runs_dir, ticket_filter=args.ticket)
    if args.format == "json":
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(format_report_markdown(report))
    return 0


def cmd_new_task(args: argparse.Namespace) -> int:
    repo_root = resolve_repo_root(args.repo)
    tasks_dir = Path(args.tasks_dir).expanduser().resolve() if args.tasks_dir else None
    branch = args.branch or f"feat/{args.ticket.lower()}-{slugify(args.title)}"
    try:
        path = create_task_sheet(
            ticket=args.ticket,
            title=args.title,
            milestone=args.milestone,
            branch=branch,
            worker=args.worker,
            repo_root=repo_root,
            tasks_dir=tasks_dir,
            force=args.force,
        )
    except FileExistsError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(str(path))
    return 0


def _add_exec_common_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--ticket", required=True, help="Ticket ID (e.g. T1)")
    parser.add_argument("--prompt", help="Inline prompt text")
    parser.add_argument("--prompt-file", help="Path to prompt markdown file")
    parser.add_argument(
        "-i",
        "--image",
        action="append",
        default=[],
        help="Attach screenshot/image file(s) to Codex (`codex exec -i`, repeatable)",
    )
    parser.add_argument(
        "--sandbox",
        choices=["read-only", "workspace-write", "danger-full-access"],
        help="Sandbox policy (defaults to codex-orch.toml or workspace-write)",
    )
    parser.add_argument("--repo", help="Target repository root (defaults to current Git root)")
    parser.add_argument("--cd", help="Working directory override (defaults to repo or ticket worktree)")
    parser.add_argument(
        "--worktree",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Run inside an isolated git worktree under `.worktrees/<TICKET>`",
    )
    parser.add_argument(
        "--verify",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Run configured `[gates]` deterministically (0 LLM tokens) after Codex completes",
    )
    parser.add_argument(
        "--gate",
        action="append",
        default=[],
        help="Restrict `--verify` to specific gate name(s) (repeatable)",
    )
    parser.add_argument(
        "--checkpoint",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Create a `wip(<TICKET>)` rollback commit on the feature branch after the run",
    )
    parser.add_argument("--timeout", type=int, help="Timeout in seconds (default: 900)")
    parser.add_argument(
        "--skip-preflight",
        action="store_true",
        help="Skip validating model/effort against ~/.codex/models_cache.json",
    )
    parser.add_argument(
        "--quota-guard",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Abort when Codex quota is exhausted and cap max/ultra to xhigh below the threshold",
    )
    parser.add_argument(
        "--quota-warn-threshold",
        type=float,
        help="Remaining percent threshold for --quota-guard warnings/capping (default: 20.0)",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="codex-orch",
        description=f"Global orchestrator CLI (v{CLI_VERSION}) for adaptive multi-AI engineering, research & decision workflows.",
    )
    sub = parser.add_subparsers(dest="mode", required=True)

    p_init = sub.add_parser(
        "init", help="Bootstrap project profile (engineering|research|hybrid), GEMINI.md & codex-orch.toml"
    )
    p_init.add_argument("--repo", help="Target repository root (defaults to current Git root)")
    p_init.add_argument(
        "--profile",
        default="engineering",
        choices=orch_config.VALID_PROFILES,
        help="Project workflow profile: engineering (default), research (lightweight), or hybrid",
    )
    p_init.add_argument(
        "--docs-dir",
        help=f"Unified directory for Git-tracked AI orchestration docs (default: {orch_config.DEFAULT_DOCS_DIR})",
    )
    p_init.add_argument("--force", action="store_true", help="Overwrite existing governance docs")
    p_init.add_argument(
        "--no-default-rule",
        action="store_true",
        help="Skip creating/updating project GEMINI.md always-on routing rule",
    )

    p_prov = sub.add_parser(
        "providers", help="Show active project profile, role bindings, and available CLI providers"
    )
    p_prov.add_argument("--repo", help="Target repository root")
    p_prov.add_argument("--format", default="markdown", choices=["markdown", "json"])

    p_cn = sub.add_parser(
        "council",
        help="Run blind-first multi-model Council (research/architecture/decision/debug) and emit human-readable minutes",
    )
    p_cn.add_argument("--topic", help="Short topic slug/title (required for a new council session)")
    p_cn.add_argument("--pitch", help="Inline proposal / problem statement text")
    p_cn.add_argument("--pitch-file", help="Path to proposal / pitch Markdown file")
    p_cn.add_argument(
        "--north-star",
        help="Explicit core objective & non-negotiables anchored in every round to prevent topic drift",
    )
    p_cn.add_argument(
        "--continue-session",
        help="Resume a previous council session (`latest`, session_id, or path) into Round 2",
    )
    p_cn.add_argument(
        "--steer",
        help="Human Moderator course-correction injected into Round 2 when using --continue-session",
    )
    p_cn.add_argument(
        "--evidence-file",
        action="append",
        default=[],
        help="Grounding literature/logs/context file(s) to anchor critique (repeatable)",
    )
    p_cn.add_argument(
        "--chair-stance",
        help="Inline blind Round 1 critique written by the host Chair (Antigravity) BEFORE invoking external critics",
    )
    p_cn.add_argument(
        "--chair-stance-file",
        help="Path to host Chair's blind Round 1 critique Markdown file (enables true cross-family dual-core panels with 1 external critic)",
    )
    p_cn.add_argument(
        "--chair-model",
        help="Optional model label displayed for the host Chair's blind stance (default: host-chair)",
    )
    p_cn.add_argument(
        "--detail",
        choices=orch_council.VALID_COUNCIL_DETAILS,
        help="Output density: `full` (7-section ADR Council Minutes) or `brief` (3-block rapid second-opinion brief)",
    )
    p_cn.add_argument(
        "--brief",
        action="store_true",
        help="Shorthand for `--detail brief` (skips Mermaid/matrix ceremony for fast second-opinion checks)",
    )
    p_cn.add_argument(
        "--mode",
        dest="council_mode",
        choices=orch_council.VALID_COUNCIL_MODES,
        help="Evaluation rubric: research | architecture | decision | debug (defaults by project profile)",
    )
    p_cn.add_argument(
        "--critics",
        help="Comma-separated critics `<provider>[:<role>[:<model>[:<effort>]]]` (e.g. codex:reviewer2,codex:premortem or claude:reviewer2,codex:theory_critic)",
    )
    p_cn.add_argument(
        "--tier",
        choices=tuple(TIER_PRESETS.keys()),
        help="Council difficulty tier for Codex critics (default: research->hard [astra/xhigh], others->medium [astra/high])",
    )
    p_cn.add_argument(
        "--effort",
        choices=EFFORT_LEVELS,
        help="Override reasoning effort for council critics (e.g. xhigh|max|ultra; auto-capped to max for Claude)",
    )
    p_cn.add_argument(
        "--rounds",
        type=int,
        default=1,
        help="Debate rounds (1=blind critique only, 2=add anonymized shuffled cross-exam; hard-capped at 2)",
    )
    p_cn.add_argument(
        "--pause-after-r1",
        action="store_true",
        help="Pause after Round 1 so the human can review minutes and inject --steer before Round 2",
    )
    p_cn.add_argument(
        "--no-early-stop",
        action="store_true",
        help="Run Round 2 even if the full Round 1 panel unanimously returned GO or KILL",
    )
    p_cn.add_argument(
        "--no-anonymize",
        action="store_true",
        help="Show provider/role labels during Round 2 cross-examination (default: anonymized Peer A/B)",
    )
    p_cn.add_argument("--timeout", type=int, help="Per-critic call timeout in seconds (default: 300)")
    p_cn.add_argument(
        "--save-to",
        help="Custom path to write the Markdown Council Minutes (defaults to `<council_dir>/<YYYYMMDD>-<topic>.md`)",
    )
    p_cn.add_argument(
        "--no-save",
        action="store_true",
        help="Keep Council Minutes only in git-ignored `.agent_runs/_council/` without writing to `<council_dir>`",
    )
    p_cn.add_argument("--repo", help="Target repository root")
    p_cn.add_argument("--force", action="store_true", help="Allow continuing a completed session")
    p_cn.add_argument("--dry-run", action="store_true", help="Preview council panel without calling models")
    p_cn.add_argument(
        "--skip-preflight",
        action="store_true",
        help="Skip validating Codex critic model/effort against ~/.codex/models_cache.json",
    )
    p_cn.add_argument("--format", default="markdown", choices=["markdown", "json"])

    p_wt = sub.add_parser("worktree", help="Manage isolated per-ticket git worktrees")
    p_wt.add_argument("--repo", help="Target repository root")
    wt_sub = p_wt.add_subparsers(dest="wt_action", required=True)
    p_wt_c = wt_sub.add_parser("create", help="Create (or reuse) a ticket worktree & run setup hooks")
    p_wt_c.add_argument("--ticket", required=True)
    p_wt_c.add_argument("--branch", help="Branch name (default: feat/<ticket>)")
    p_wt_c.add_argument("--base-ref", help="Base ref/commit (default: HEAD or config)")
    p_wt_c.add_argument("--no-setup", action="store_true", help="Skip `[worktree].setup` hooks")
    wt_sub.add_parser("list", help="List active git worktrees and dirty file counts")
    p_wt_r = wt_sub.add_parser("remove", help="Remove a ticket worktree")
    p_wt_r.add_argument("--ticket", required=True)
    p_wt_r.add_argument("--delete-branch", action="store_true", help="Also delete the ticket branch")
    p_wt_r.add_argument("--force", action="store_true", help="Force removal even if dirty")

    p_run = sub.add_parser("run", help="Start a new Codex task thread")
    _add_exec_common_args(p_run)
    p_run.add_argument("--branch", help="Branch name when using --worktree")
    p_run.add_argument("--base-ref", help="Base ref when using --worktree")
    p_run.add_argument(
        "--tier",
        choices=tuple(TIER_PRESETS.keys()),
        help=f"Difficulty preset: simple={LATEST_SOL_MODEL}(xhigh), medium={LATEST_ASTRA_MODEL}(high), hard={LATEST_ASTRA_MODEL}(xhigh; override with --effort max|ultra|persistent)",
    )
    p_run.add_argument("--model", help="Explicit Codex model slug override")
    p_run.add_argument("--effort", choices=EFFORT_LEVELS, help="Explicit reasoning effort override")

    p_resume = sub.add_parser("resume", help="Resume a Codex thread with review feedback")
    _add_exec_common_args(p_resume)
    p_resume.add_argument("--thread-id", required=True, help="Codex session thread_id")
    p_resume.add_argument("--tier", choices=tuple(TIER_PRESETS.keys()))
    p_resume.add_argument("--model", help="Explicit Codex model slug override")
    p_resume.add_argument("--effort", choices=EFFORT_LEVELS, help="Explicit reasoning effort override")

    p_esc = sub.add_parser(
        "escalate",
        help="Step up one rung on the escalation ladder (auto fresh-thread on >=2 consecutive failures)",
    )
    _add_exec_common_args(p_esc)
    p_esc.add_argument("--steps", type=int, default=1, help="Ladder rungs to step up (default: 1)")
    p_esc.add_argument(
        "--fresh-thread",
        action="store_true",
        help="Start a fresh Codex thread with a compact handoff brief instead of resuming",
    )
    p_esc.add_argument("--dry-run", action="store_true", help="Preview escalation plan without running")
    p_esc.add_argument("--runs-dir", help="Override .agent_runs directory")

    p_ver = sub.add_parser("verify", help="Run declarative `[gates]` deterministically (0 LLM tokens)")
    p_ver.add_argument("--ticket", help="Ticket ID (auto-selects its worktree if present)")
    p_ver.add_argument("--gate", action="append", default=[], help="Specific gate(s) to run")
    p_ver.add_argument("--repo", help="Target repository root")
    p_ver.add_argument("--cwd", help="Explicit directory to run gates in")
    p_ver.add_argument("--timeout", type=int, help="Per-gate timeout in seconds")
    p_ver.add_argument("--strict", action="store_true", help="Fail with exit code 1 if no gates run")
    p_ver.add_argument("--checkpoint", action="store_true", help="Create a checkpoint if verify exits successfully")
    p_ver.add_argument("--format", default="markdown", choices=["markdown", "json"])

    p_cp = sub.add_parser("checkpoint", help="Create a rollback `wip(<TICKET>)` commit on feature branch")
    p_cp.add_argument("--ticket", required=True)
    p_cp.add_argument("--label", default="checkpoint", help="Short checkpoint label")
    p_cp.add_argument("--repo", help="Target repository root")
    p_cp.add_argument("--cwd", help="Explicit directory override")

    p_dag = sub.add_parser("dag", help="Validate, plan, and run parallel worktree Task DAGs")
    p_dag.add_argument("--repo", help="Target repository root")
    dag_sub = p_dag.add_subparsers(dest="dag_action", required=True)
    for act in ("validate", "plan", "status", "run", "mark-done"):
        p_a = dag_sub.add_parser(act, help=f"DAG action: {act}")
        p_a.add_argument("dag_file", help="Path to DAG `.toml` or `.json` file")
        if act == "plan":
            p_a.add_argument("--format", default="markdown", choices=["markdown", "mermaid", "json"])
        elif act == "status":
            p_a.add_argument("--format", default="markdown", choices=["markdown", "json"])
        elif act == "run":
            p_a.add_argument("--max-parallel", type=int, help="Override max parallel Codex workers")
            p_a.add_argument(
                "--auto-merge",
                action="store_true",
                help="Auto-merge passing worktree branches into base_ref to unlock downstream waves",
            )
            p_a.add_argument(
                "--review-gated",
                action="store_true",
                help="Stop completed tasks at AWAITING_REVIEW before unlocking downstream waves",
            )
            p_a.add_argument("--resume", action="store_true", help="Resume from saved DAG state")
            p_a.add_argument("--dry-run", action="store_true", help="Print wave plan without executing")
        elif act == "mark-done":
            p_a.add_argument("--task", required=True, help="Task ID to mark DONE after review")
            p_a.add_argument(
                "--merge",
                action="store_true",
                help="Also merge the task branch into DAG base_ref with --no-ff",
            )

    p_quota = sub.add_parser("quota", help="Probe live Codex CLI subscription remaining quota")
    p_quota.add_argument("--format", default="markdown", choices=["markdown", "json"])
    p_quota.add_argument("--codex-bin", default="codex")
    p_quota.add_argument("--timeout", type=float, default=6.0)
    p_quota.add_argument("--warn-threshold", type=float, default=20.0)

    p_report = sub.add_parser(
        "report", help="Summarize Codex run duration, escalations, and token/cache metrics"
    )
    p_report.add_argument("--ticket", help="Optional ticket filter (e.g. T2)")
    p_report.add_argument("--format", default="markdown", choices=["markdown", "json"])
    p_report.add_argument("--repo", help="Target repository root")
    p_report.add_argument("--runs-dir", help="Override .agent_runs directory")

    p_new = sub.add_parser(
        "new-task",
        help=f"Scaffold a per-task sheet under `<tasks_dir>` (default: {orch_config.DEFAULT_DOCS_DIR}/tasks/)",
    )
    p_new.add_argument("--ticket", required=True)
    p_new.add_argument("--title", required=True)
    p_new.add_argument("--milestone", default="M1")
    p_new.add_argument("--branch")
    p_new.add_argument("--worker", default="Codex")
    p_new.add_argument("--repo")
    p_new.add_argument("--tasks-dir")
    p_new.add_argument("--force", action="store_true")

    return parser


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass
    parser = build_parser()
    args = parser.parse_args()
    handlers = {
        "init": cmd_init,
        "providers": cmd_providers,
        "council": cmd_council,
        "worktree": cmd_worktree,
        "run": run_codex,
        "resume": run_codex,
        "escalate": cmd_escalate,
        "verify": cmd_verify,
        "checkpoint": cmd_checkpoint,
        "dag": cmd_dag,
        "quota": cmd_quota,
        "report": cmd_report,
        "new-task": cmd_new_task,
    }
    fn = handlers.get(args.mode)
    if fn is None:
        raise SystemExit(f"Unknown mode: {args.mode}")
    return fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
