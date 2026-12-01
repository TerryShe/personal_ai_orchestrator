"""Thin, zero-dependency multi-CLI provider adapter layer (`codex`, `claude`, `gemini`).

Unifies read-only deliberation/critique calls across heterogeneous local AI CLIs so
`codex` works out-of-the-box today and `claude` (or `gemini`) plugs in seamlessly
without rewriting orchestration protocols.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

SUPPORTED_PROVIDERS = ("codex", "claude", "gemini")
CLAUDE_EFFORTS = ("low", "medium", "high", "xhigh", "max")


def is_provider_enabled(provider: str, cfg: dict[str, Any]) -> bool:
    prov = provider.strip().lower()
    spec = (cfg.get("providers") or {}).get(prov)
    spec = spec if isinstance(spec, dict) else {}
    return bool(spec.get("enabled", prov == "codex"))


def _probe_binary_version(bin_path: str) -> str | None:
    try:
        proc = subprocess.run(
            [bin_path, "--version"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    out = (proc.stdout or proc.stderr or "").strip()
    return out.splitlines()[0].strip() if out else None


def detect_providers(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """Inspect configured providers, binary availability, and default model settings."""
    providers_cfg = cfg.get("providers") or {}
    rows: list[dict[str, Any]] = []
    for name in SUPPORTED_PROVIDERS:
        spec = providers_cfg.get(name) if isinstance(providers_cfg.get(name), dict) else {}
        bin_name = str(spec.get("bin") or name)
        resolved = shutil.which(bin_name)
        version = _probe_binary_version(resolved) if resolved else None
        rows.append(
            {
                "provider": name,
                "bin": bin_name,
                "resolved_path": resolved,
                "installed": resolved is not None,
                "enabled": is_provider_enabled(name, cfg),
                "version": version,
                "default_model": spec.get("default_model") or None,
                "default_effort": spec.get("default_effort") or None,
            }
        )
    return rows


def format_providers_markdown(
    cfg: dict[str, Any], providers: list[dict[str, Any]]
) -> str:
    proj = cfg.get("project") or {}
    paths = cfg.get("paths") or {}
    roles = cfg.get("roles") or {}
    docs_root = str(paths.get("docs_dir") or "docs/ai-orchestration")
    lines = [
        (
            f"### Orchestrator Profile: `{proj.get('profile', 'engineering')}` "
            f"(auto_route: `{bool(proj.get('auto_route', True))}`, docs: `{docs_root}`)"
        ),
        "",
        "| Provider | Installed | Enabled | Default Model / Effort | Version |",
        "| :--- | :---: | :---: | :--- | :--- |",
    ]
    for p in providers:
        inst = "yes" if p["installed"] else "no"
        en = "yes" if p["enabled"] else "reserved"
        model = p["default_model"] or "-"
        effort = f" ({p['default_effort']})" if p["default_effort"] else ""
        ver = p["version"] or "-"
        lines.append(f"| `{p['provider']}` | {inst} | {en} | `{model}{effort}` | {ver} |")

    critics = roles.get("council_critics") or ["codex:reviewer2"]
    lines.extend(
        [
            "",
            "### Active Role Bindings (`codex-orch.toml` / `codex-orch.local.toml`)",
            f"- `coder`: `{roles.get('coder', 'codex')}`",
            f"- `research_critic`: `{roles.get('research_critic', 'codex')}`",
            f"- `council_critics`: `{', '.join(str(c) for c in critics)}`",
        ]
    )
    return "\n".join(lines)


def _normalize_claude_effort(effort: str | None) -> str | None:
    if not effort:
        return None
    eff = effort.strip().lower()
    if eff == "ultra":
        return "max"
    return eff if eff in CLAUDE_EFFORTS else None


def build_readonly_cmd(
    provider: str,
    cwd: Path,
    cfg: dict[str, Any],
    *,
    model: str | None = None,
    effort: str | None = None,
    system_prompt: str | None = None,
    last_msg_path: Path | None = None,
) -> list[str]:
    """Build a non-interactive, read-only CLI invocation for deliberation/critique."""
    prov = provider.strip().lower()
    if prov not in SUPPORTED_PROVIDERS:
        raise ValueError(f"Unsupported provider '{provider}'. Expected one of {SUPPORTED_PROVIDERS}.")

    spec = (cfg.get("providers") or {}).get(prov) or {}
    bin_name = str(spec.get("bin") or prov)
    eff_model = model or (spec.get("default_model") or None)
    eff_level = effort or (spec.get("default_effort") or None)

    if prov == "codex":
        cmd = [
            bin_name,
            "exec",
            "--ephemeral",
            "--json",
            "--sandbox",
            "read-only",
            "--skip-git-repo-check",
            "-C",
            str(cwd),
        ]
        if eff_model:
            cmd.extend(["-m", str(eff_model)])
        if eff_level:
            cmd.extend(["-c", f'model_reasoning_effort="{eff_level}"'])
        if last_msg_path is not None:
            cmd.extend(["-o", str(last_msg_path)])
        cmd.append("-")
        return cmd

    if prov == "claude":
        # Uses Claude Code CLI non-interactive print mode (`claude -p`), read-only (`plan` + `--restricted`),
        # zero session side effects (`--no-session-persistence`), structured JSON output.
        cmd = [
            bin_name,
            "-p",
            "--output-format",
            "json",
            "--permission-mode",
            "plan",
            "--restricted",
            "--no-session-persistence",
        ]
        if eff_model:
            cmd.extend(["--model", str(eff_model)])
        norm_eff = _normalize_claude_effort(str(eff_level) if eff_level else None)
        if norm_eff:
            cmd.extend(["--effort", norm_eff])
        if system_prompt:
            cmd.extend(["--system-prompt", system_prompt])
        return cmd

    # Optional future `gemini` CLI adapter (non-interactive prompt via stdin)
    cmd = [bin_name, "-p", "-"]
    if eff_model:
        cmd.extend(["-m", str(eff_model)])
    return cmd


def parse_provider_output(
    provider: str,
    stdout_text: str,
    last_msg_path: Path | None = None,
) -> dict[str, Any]:
    """Extract normalized response text, session/thread ID, usage, and errors."""
    prov = provider.strip().lower()
    usage: dict[str, int] = {
        "input_tokens": 0,
        "cached_input_tokens": 0,
        "output_tokens": 0,
    }
    errors: list[str] = []
    session_id: str | None = None
    text = ""

    if prov == "codex":
        for raw_line in stdout_text.splitlines():
            line = raw_line.strip()
            if not line or not line.startswith("{"):
                continue
            try:
                evt = json.loads(line)
            except json.JSONDecodeError:
                continue
            etype = evt.get("type")
            if etype == "thread.started" and evt.get("thread_id"):
                session_id = str(evt["thread_id"])
            elif etype == "turn.completed":
                u = evt.get("usage") or {}
                usage["input_tokens"] += int(u.get("input_tokens") or 0)
                usage["cached_input_tokens"] += int(u.get("cached_input_tokens") or 0)
                usage["output_tokens"] += int(u.get("output_tokens") or 0)
            elif etype == "item.completed":
                item = evt.get("item") or {}
                if item.get("type") == "agent_message" and item.get("text"):
                    text = str(item["text"])
            elif etype in ("error", "turn.failed"):
                errors.append(str(evt.get("message") or evt.get("error") or evt))

        if last_msg_path is not None and last_msg_path.is_file():
            file_text = last_msg_path.read_text(encoding="utf-8", errors="replace").strip()
            if file_text:
                text = file_text

    elif prov == "claude":
        stripped = stdout_text.strip()
        if stripped:
            try:
                payload = json.loads(stripped)
            except json.JSONDecodeError:
                payload = None
            if isinstance(payload, dict):
                session_id = str(payload["session_id"]) if payload.get("session_id") else None
                text = str(payload.get("result") or "").strip()
                if payload.get("is_error"):
                    errors.append(text or "Claude CLI reported is_error=true")
                u = payload.get("usage") or {}
                usage["input_tokens"] = int(u.get("input_tokens") or 0)
                usage["cached_input_tokens"] = int(
                    u.get("cache_read_input_tokens") or u.get("cached_input_tokens") or 0
                )
                usage["output_tokens"] = int(u.get("output_tokens") or 0)
            else:
                text = stripped
    else:
        text = stdout_text.strip()

    return {
        "text": text.strip(),
        "session_id": session_id,
        "usage": usage,
        "errors": errors,
    }


def invoke_readonly_provider(
    provider: str,
    prompt_text: str,
    cwd: Path,
    cfg: dict[str, Any],
    *,
    model: str | None = None,
    effort: str | None = None,
    system_prompt: str | None = None,
    timeout: int = 300,
    artifact_dir: Path | None = None,
    tag: str = "call",
) -> dict[str, Any]:
    """Execute a single read-only provider turn and return normalized metadata + response."""
    prov = provider.strip().lower()
    spec = (cfg.get("providers") or {}).get(prov) or {}
    bin_name = str(spec.get("bin") or prov)
    if not is_provider_enabled(prov, cfg):
        error = f"Provider '{prov}' is disabled. Set enabled = true in [providers.{prov}]."
        exit_code = 2
    elif shutil.which(bin_name) is None:
        error = f"Provider CLI '{bin_name}' not found on PATH."
        exit_code = 127
    else:
        error = None
    if error:
        return {
            "ok": False,
            "provider": prov,
            "exit_code": exit_code,
            "duration_seconds": 0.0,
            "timed_out": False,
            "model": model or spec.get("default_model"),
            "effort": effort or spec.get("default_effort"),
            "session_id": None,
            "usage": {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0},
            "errors": [error],
            "text": "",
        }

    last_msg_path: Path | None = None
    if artifact_dir is not None:
        artifact_dir.mkdir(parents=True, exist_ok=True)
        last_msg_path = artifact_dir / f"{tag}_last_message.md"

    # For providers without a separate --system-prompt flag (e.g. codex), prepend cleanly
    stdin_payload = prompt_text
    cmd_sys_prompt = system_prompt if prov == "claude" else None
    if system_prompt and prov != "claude":
        stdin_payload = f"{system_prompt.strip()}\n\n---\n\n{prompt_text}"

    cmd = build_readonly_cmd(
        provider=prov,
        cwd=cwd,
        cfg=cfg,
        model=model,
        effort=effort,
        system_prompt=cmd_sys_prompt,
        last_msg_path=last_msg_path,
    )

    env = os.environ.copy()
    for k, v in (cfg.get("env") or {}).items():
        env[str(k)] = os.path.expandvars(os.path.expanduser(str(v)))

    t0 = time.monotonic()
    timed_out = False
    stdout_text = ""
    stderr_text = ""
    rc = 0
    try:
        proc = subprocess.run(
            cmd,
            input=stdin_payload,
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        rc = proc.returncode
        stdout_text = proc.stdout or ""
        stderr_text = proc.stderr or ""
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        rc = 124
        stdout_text = (
            exc.stdout.decode("utf-8", errors="replace")
            if isinstance(exc.stdout, bytes)
            else (exc.stdout or "")
        )
        stderr_text = (
            exc.stderr.decode("utf-8", errors="replace")
            if isinstance(exc.stderr, bytes)
            else (exc.stderr or "")
        )
    duration = round(time.monotonic() - t0, 2)

    if artifact_dir is not None:
        (artifact_dir / f"{tag}_raw_stdout.log").write_text(stdout_text, encoding="utf-8")
        if stderr_text.strip():
            (artifact_dir / f"{tag}_stderr.log").write_text(stderr_text, encoding="utf-8")

    parsed = parse_provider_output(prov, stdout_text, last_msg_path=last_msg_path)
    errors = list(parsed["errors"])
    if timed_out:
        errors.append(f"Timed out after {timeout}s.")
    elif rc != 0 and not errors:
        snippet = (stderr_text.strip() or stdout_text.strip())[:400]
        errors.append(f"Exited with code {rc}: {snippet}" if snippet else f"Exited with code {rc}")

    return {
        "ok": rc == 0 and not timed_out and bool(parsed["text"]),
        "provider": prov,
        "exit_code": rc,
        "duration_seconds": duration,
        "timed_out": timed_out,
        "model": model or spec.get("default_model"),
        "effort": effort or spec.get("default_effort"),
        "session_id": parsed["session_id"],
        "usage": parsed["usage"],
        "errors": errors,
        "text": parsed["text"],
    }
