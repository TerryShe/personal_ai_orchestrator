#!/usr/bin/env python3
"""Global, zero-dependency orchestrator CLI for driving local Codex CLI across any repo.

Subcommands:
  - init:     Bootstrap dual-AI governance docs, project GEMINI.md default rule & .gitignore.
  - new-task: Scaffold a per-task record under `<repo>/docs/tasks/<TICKET>-<slug>.md`.
  - run:      Start a new Codex task thread (`codex exec --json`) and capture local run traces.
  - resume:   Resume an existing Codex thread with review feedback (`codex exec resume --json`).
  - escalate: Step up one rung on the model/effort ladder (auto fresh-thread on doom loops).
  - quota:    Probe live local Codex CLI subscription remaining quota via `codex app-server`.
  - report:   Summarize runs, escalations, duration, token/cache metrics, and per-profile stats.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SKILL_ROOT = Path(__file__).resolve().parent.parent
RESOURCES_DIR = SKILL_ROOT / "resources"
DEFAULT_MODELS_CACHE = Path("~/.codex/models_cache.json").expanduser()

EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max", "ultra")
TIER_PRESETS: dict[str, tuple[str, str]] = {
    "simple": ("gpt-6.2-sol", "xhigh"),
    "medium": ("gpt-6.2-astra", "high"),
    "hard": ("gpt-6.2-astra", "xhigh"),
}

# Monotonic difficulty escalation ladder: (tier, model, effort)
ESCALATION_LADDER: tuple[tuple[str, str, str], ...] = (
    ("simple", "gpt-6.2-sol", "xhigh"),
    ("medium", "gpt-6.2-astra", "high"),
    ("hard", "gpt-6.2-astra", "xhigh"),
    ("hard", "gpt-6.2-astra", "max"),
    ("hard", "gpt-6.2-astra", "ultra"),
)

GEMINI_RULE_START = "<!-- dual-ai-codex-orchestrator:start -->"
GEMINI_RULE_END = "<!-- dual-ai-codex-orchestrator:end -->"


def utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def resolve_model_and_effort(
    tier: str | None, model: str | None, effort: str | None
) -> tuple[str | None, str | None]:
    preset_model, preset_effort = TIER_PRESETS[tier] if tier else (None, None)
    return model or preset_model, effort or preset_effort


def next_escalation_step(
    tier: str | None,
    model: str | None,
    effort: str | None,
    steps: int = 1,
) -> tuple[str, str, str, bool]:
    """Return `(next_tier, next_model, next_effort, at_ceiling)` on ESCALATION_LADDER."""
    step_delta = max(1, steps)
    idx: int | None = None

    if model and effort:
        for i, (_, m, e) in enumerate(ESCALATION_LADDER):
            if m == model and e == effort:
                idx = i
                break

    if idx is None and tier:
        for i, (t, _, _) in enumerate(ESCALATION_LADDER):
            if t == tier:
                idx = i
                break

    if idx is None:
        # Unknown/config-default prior run: jump cleanly to hard/xhigh (index 2)
        target_idx = min(len(ESCALATION_LADDER) - 1, 2 + (step_delta - 1))
    else:
        target_idx = min(len(ESCALATION_LADDER) - 1, idx + step_delta)

    at_ceiling = idx == len(ESCALATION_LADDER) - 1
    nt, nm, ne = ESCALATION_LADDER[target_idx]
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


def probe_codex_quota(codex_bin: str = "codex", timeout: float = 6.0) -> dict[str, Any]:
    """Query live Codex subscription rate limits via official `codex app-server` JSON-RPC."""
    proc: subprocess.Popen[str] | None = None
    try:
        proc = subprocess.Popen(
            [codex_bin, "app-server", "--listen", "stdio://"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        assert proc.stdin is not None and proc.stdout is not None
        deadline = time.monotonic() + timeout

        def send(obj: dict[str, Any]) -> None:
            assert proc is not None and proc.stdin is not None
            proc.stdin.write(json.dumps(obj) + "\n")
            proc.stdin.flush()

        def read_response(req_id: int) -> dict[str, Any]:
            assert proc is not None and proc.stdout is not None
            import select

            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Timed out waiting for codex app-server response")
                ready, _, _ = select.select([proc.stdout], [], [], remaining)
                if not ready:
                    raise TimeoutError("Timed out waiting for codex app-server response")
                line = proc.stdout.readline()
                if not line:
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
                "params": {"clientInfo": {"name": "codex-orch", "version": "1.1.0"}},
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
                proc.terminate()
                proc.wait(timeout=1.5)
            except (OSError, subprocess.SubprocessError):
                try:
                    proc.kill()
                    proc.wait(timeout=1.0)
                except (OSError, subprocess.SubprocessError):
                    pass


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
    """Evaluate quota before launching heavy runs.

    Returns `(allowed, adjusted_effort, was_capped, warning_message)`.
    """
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
) -> list[str]:
    if mode == "run":
        cmd = [
            "codex",
            "exec",
            "--json",
            "-s",
            sandbox,
            "-C",
            str(cwd),
            "-o",
            str(last_msg_path),
        ]
        if model:
            cmd.extend(["-m", model])
        if effort:
            cmd.extend(["-c", f'model_reasoning_effort="{effort}"'])
        cmd.append("-")
        return cmd

    if not thread_id:
        raise ValueError("thread_id is required for resume mode")
    cmd = [
        "codex",
        "exec",
        "resume",
        "--json",
        "-o",
        str(last_msg_path),
        "-c",
        f'sandbox_mode="{sandbox}"',
    ]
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


def read_prompt(prompt_arg: str | None, prompt_file: str | None) -> str:
    if prompt_file:
        return Path(prompt_file).read_text(encoding="utf-8")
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
    tier: str | None,
    model: str | None,
    effort: str | None,
    timeout: int,
    thread_id: str | None = None,
    skip_preflight: bool = False,
    quota_guard: bool = False,
    quota_warn_threshold: float = 20.0,
    extra_meta: dict[str, Any] | None = None,
) -> int:
    if not skip_preflight:
        ok, err = validate_model_and_effort(model, effort)
        if not ok:
            print(f"Preflight error: {err}", file=sys.stderr)
            return 2

    quota_capped = False
    quota_remaining: float | None = None
    if quota_guard:
        quota = probe_codex_quota()
        if quota.get("status") in ("ok", "rate_limited"):
            quota_remaining = quota.get("remaining_percent")
            allowed, adjusted_effort, was_capped, warn_msg = apply_quota_guard(
                quota, effort, warn_threshold=quota_warn_threshold
            )
            if warn_msg:
                print(warn_msg, file=sys.stderr)
            if not allowed:
                return 3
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
    )

    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"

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
                timeout=timeout,
                check=False,
            )
            returncode = proc.returncode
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

    summary: dict[str, Any] = {
        "ticket": ticket,
        "mode": mode,
        "tier": tier,
        "model": model,
        "effort": effort,
        "quota_capped": quota_capped,
        "quota_remaining_percent": quota_remaining,
        "repo_root": str(repo_root),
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
        "git_status_after": git_diff_stat(repo_root),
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

    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return returncode


def run_codex(args: argparse.Namespace) -> int:
    repo_root = resolve_repo_root(args.repo)
    cwd = Path(args.cd).expanduser().resolve() if args.cd else repo_root
    prompt_text = read_prompt(args.prompt, args.prompt_file)
    resolved_model, resolved_effort = resolve_model_and_effort(
        args.tier, args.model, args.effort
    )
    return _execute_codex(
        ticket=args.ticket,
        mode=args.mode,
        prompt_text=prompt_text,
        sandbox=args.sandbox,
        repo_root=repo_root,
        cwd=cwd,
        tier=args.tier,
        model=resolved_model,
        effort=resolved_effort,
        timeout=args.timeout,
        thread_id=getattr(args, "thread_id", None),
        skip_preflight=args.skip_preflight,
        quota_guard=args.quota_guard,
        quota_warn_threshold=args.quota_warn_threshold,
    )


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
        if rec.get("timed_out") or (rec.get("exit_code") not in (0, None)):
            consecutive_failures += 1
        else:
            break

    next_tier, next_model, next_effort, at_ceiling = next_escalation_step(
        prev_tier, prev_model, prev_effort, steps=steps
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
    runs_dir = Path(args.runs_dir).expanduser().resolve() if args.runs_dir else (repo_root / ".agent_runs")
    try:
        plan = plan_escalation(
            ticket=args.ticket,
            runs_dir=runs_dir,
            steps=args.steps,
            force_fresh_thread=args.fresh_thread,
        )
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.dry_run:
        print(json.dumps(plan, indent=2, ensure_ascii=False))
        return 0

    prompt_text = read_prompt(args.prompt, args.prompt_file)
    cwd = Path(args.cd).expanduser().resolve() if args.cd else repo_root
    target = plan["target"]
    return _execute_codex(
        ticket=args.ticket,
        mode=plan["mode"],
        prompt_text=prompt_text,
        sandbox=args.sandbox,
        repo_root=repo_root,
        cwd=cwd,
        tier=target["tier"],
        model=target["model"],
        effort=target["effort"],
        timeout=args.timeout,
        thread_id=plan["thread_id"],
        skip_preflight=args.skip_preflight,
        quota_guard=args.quota_guard,
        quota_warn_threshold=args.quota_warn_threshold,
        extra_meta={
            "escalated": True,
            "escalated_from": plan["previous"],
            "escalation_reason": plan["escalation_reason"],
            "doom_loop_detected": plan["doom_loop_detected"],
        },
    )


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
            (p for p in runs_dir.iterdir() if p.is_dir()),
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
            if rec.get("exit_code") == 0 and not is_timeout:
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


def _load_task_template(repo_root: Path) -> str:
    repo_template = repo_root / "docs" / "tasks" / "TEMPLATE.md"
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
    target_dir = tasks_dir or (root / "docs" / "tasks")
    target_dir.mkdir(parents=True, exist_ok=True)

    filename = f"{ticket}-{slugify(title)}.md"
    path = target_dir / filename
    if path.exists() and not force:
        raise FileExistsError(f"Task sheet already exists: {path}")

    template = _load_task_template(root)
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
    repo_root: Path, force: bool
) -> tuple[list[str], list[str], list[str]]:
    created: list[str] = []
    updated: list[str] = []
    skipped: list[str] = []

    rule_block = (RESOURCES_DIR / "GEMINI_RULE_TEMPLATE.md").read_text(encoding="utf-8").strip()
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
        replaced = pattern.sub(rule_block, existing, count=1)
        dest.write_text(replaced, encoding="utf-8")
        updated.append("GEMINI.md")
        return created, updated, skipped

    sep = "" if (not existing or existing.endswith("\n")) else "\n"
    dest.write_text(f"{existing}{sep}\n{rule_block}\n", encoding="utf-8")
    updated.append("GEMINI.md")
    return created, updated, skipped


def init_repo(
    repo_root: Path, force: bool = False, enable_default_rule: bool = True
) -> dict[str, Any]:
    created: list[str] = []
    skipped: list[str] = []
    updated: list[str] = []

    gitignore = repo_root / ".gitignore"
    marker = ".agent_runs/"
    if gitignore.exists():
        existing = gitignore.read_text(encoding="utf-8")
        lines = {line.strip() for line in existing.splitlines()}
        if marker not in lines:
            sep = "" if (not existing or existing.endswith("\n")) else "\n"
            gitignore.write_text(
                f"{existing}{sep}\n# Dual-AI Codex orchestrator local traces\n{marker}\n",
                encoding="utf-8",
            )
            updated.append(".gitignore")
        else:
            skipped.append(".gitignore")
    else:
        gitignore.write_text(
            f"# Dual-AI Codex orchestrator local traces\n{marker}\n", encoding="utf-8"
        )
        created.append(".gitignore")

    if enable_default_rule:
        c, u, s = _apply_gemini_rule(repo_root, force=force)
        created.extend(c)
        updated.extend(u)
        skipped.extend(s)

    file_map = {
        "docs/tasks/TEMPLATE.md": RESOURCES_DIR / "TASK_TEMPLATE.md",
        "docs/ORCHESTRATION.md": RESOURCES_DIR / "ORCHESTRATION_TEMPLATE.md",
        "docs/BACKLOG.md": RESOURCES_DIR / "BACKLOG_TEMPLATE.md",
        "docs/REVIEW_LOG.md": RESOURCES_DIR / "REVIEW_LOG_TEMPLATE.md",
    }

    for rel_dest, src in file_map.items():
        dest = repo_root / rel_dest
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists() and not force:
            skipped.append(rel_dest)
            continue
        dest.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
        created.append(rel_dest)

    return {
        "repo_root": str(repo_root),
        "created": created,
        "updated": updated,
        "skipped": skipped,
    }


def cmd_init(args: argparse.Namespace) -> int:
    repo_root = resolve_repo_root(args.repo)
    result = init_repo(
        repo_root=repo_root,
        force=args.force,
        enable_default_rule=not args.no_default_rule,
    )
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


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
        "--sandbox",
        default="workspace-write",
        choices=["read-only", "workspace-write", "danger-full-access"],
    )
    parser.add_argument("--repo", help="Target repository root (defaults to current Git root)")
    parser.add_argument("--cd", help="Working directory override (defaults to repo root)")
    parser.add_argument("--timeout", type=int, default=900, help="Timeout in seconds")
    parser.add_argument(
        "--skip-preflight",
        action="store_true",
        help="Skip validating model/effort against ~/.codex/models_cache.json",
    )
    parser.add_argument(
        "--quota-guard",
        action="store_true",
        help="Check Codex quota first; abort if 0% and cap max/ultra -> xhigh below threshold",
    )
    parser.add_argument(
        "--quota-warn-threshold",
        type=float,
        default=20.0,
        help="Remaining percent threshold for --quota-guard warnings/capping (default: 20.0)",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="codex-orch",
        description="Global orchestrator CLI for driving local Codex CLI across any repository.",
    )
    sub = parser.add_subparsers(dest="mode", required=True)

    p_init = sub.add_parser(
        "init", help="Bootstrap dual-AI governance docs, project GEMINI.md default rule & .gitignore"
    )
    p_init.add_argument("--repo", help="Target repository root (defaults to current Git root)")
    p_init.add_argument("--force", action="store_true", help="Overwrite existing governance docs")
    p_init.add_argument(
        "--no-default-rule",
        action="store_true",
        help="Skip creating/updating project GEMINI.md always-on dual-AI rule",
    )

    p_run = sub.add_parser("run", help="Start a new Codex task thread")
    _add_exec_common_args(p_run)
    p_run.add_argument(
        "--tier",
        choices=tuple(TIER_PRESETS.keys()),
        help="Difficulty preset: simple=gpt-6.2-sol(xhigh), medium=gpt-6.2-astra(high), hard=gpt-6.2-astra(xhigh; override with --effort max|ultra)",
    )
    p_run.add_argument("--model", help="Explicit Codex model slug override")
    p_run.add_argument(
        "--effort",
        choices=EFFORT_LEVELS,
        help="Explicit Codex model_reasoning_effort override",
    )

    p_resume = sub.add_parser("resume", help="Resume a Codex thread with review feedback")
    _add_exec_common_args(p_resume)
    p_resume.add_argument("--thread-id", required=True, help="Codex session thread_id")
    p_resume.add_argument(
        "--tier",
        choices=tuple(TIER_PRESETS.keys()),
        help="Difficulty preset override for this resume round",
    )
    p_resume.add_argument("--model", help="Explicit Codex model slug override")
    p_resume.add_argument(
        "--effort",
        choices=EFFORT_LEVELS,
        help="Explicit Codex model_reasoning_effort override",
    )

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
    p_esc.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the planned escalation rung and thread strategy without running Codex",
    )
    p_esc.add_argument("--runs-dir", help="Override .agent_runs directory")

    p_quota = sub.add_parser("quota", help="Probe live Codex CLI subscription remaining quota")
    p_quota.add_argument(
        "--format", default="markdown", choices=["markdown", "json"], help="Output format"
    )
    p_quota.add_argument("--codex-bin", default="codex", help="Path to codex binary")
    p_quota.add_argument("--timeout", type=float, default=6.0, help="RPC timeout seconds")
    p_quota.add_argument(
        "--warn-threshold", type=float, default=20.0, help="Low-quota warning threshold %"
    )

    p_report = sub.add_parser(
        "report", help="Summarize Codex run duration, escalations, and token/cache metrics"
    )
    p_report.add_argument("--ticket", help="Optional ticket filter (e.g. T2)")
    p_report.add_argument(
        "--format",
        default="markdown",
        choices=["markdown", "json"],
        help="Output format (default: markdown)",
    )
    p_report.add_argument("--repo", help="Target repository root (defaults to current Git root)")
    p_report.add_argument("--runs-dir", help="Override .agent_runs directory")

    p_new = sub.add_parser("new-task", help="Scaffold a per-task sheet under docs/tasks/")
    p_new.add_argument("--ticket", required=True, help="Ticket ID (e.g. T1)")
    p_new.add_argument("--title", required=True, help="Short task title (ASCII slug recommended)")
    p_new.add_argument("--milestone", default="M1", help="Milestone ID (default: M1)")
    p_new.add_argument("--branch", help="Feature branch name (defaults to feat/<ticket>-<slug>)")
    p_new.add_argument("--worker", default="Codex", help="Assigned worker (default: Codex)")
    p_new.add_argument("--repo", help="Target repository root (defaults to current Git root)")
    p_new.add_argument("--tasks-dir", help="Override docs/tasks directory")
    p_new.add_argument("--force", action="store_true", help="Overwrite existing task file")

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if args.mode == "init":
        return cmd_init(args)
    if args.mode in ("run", "resume"):
        return run_codex(args)
    if args.mode == "escalate":
        return cmd_escalate(args)
    if args.mode == "quota":
        return cmd_quota(args)
    if args.mode == "report":
        return cmd_report(args)
    if args.mode == "new-task":
        return cmd_new_task(args)
    raise SystemExit(f"Unknown mode: {args.mode}")


if __name__ == "__main__":
    raise SystemExit(main())
