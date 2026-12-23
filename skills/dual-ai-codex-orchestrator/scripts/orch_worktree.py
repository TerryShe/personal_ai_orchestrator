"""Git worktree lifecycle, setup hooks, 0-token verification gates, and checkpoint commits."""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

PROTECTED_BRANCHES = frozenset({"main", "master", "develop", "HEAD"})


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip().lower()).strip("-")
    return slug or "task"


def _run_git(
    repo_or_wt: Path, args: list[str], timeout: int = 30
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(repo_or_wt),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


def current_branch(cwd: Path) -> str:
    proc = _run_git(cwd, ["rev-parse", "--abbrev-ref", "HEAD"])
    return proc.stdout.strip() if proc.returncode == 0 else ""


def head_commit(cwd: Path) -> str:
    try:
        proc = _run_git(cwd, ["rev-parse", "HEAD"])
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return proc.stdout.strip() if proc.returncode == 0 else ""


def is_working_tree_clean(cwd: Path) -> tuple[bool, str]:
    proc = _run_git(cwd, ["status", "--short"])
    if proc.returncode != 0:
        raise RuntimeError(f"Cannot check working tree in {cwd}: {proc.stderr.strip()}")
    status_out = proc.stdout.rstrip()
    return not bool(status_out), status_out


def is_ancestor(repo_or_wt: Path, ancestor_sha: str, descendant_ref: str = "HEAD") -> bool:
    if not ancestor_sha:
        return False
    try:
        proc = _run_git(repo_or_wt, ["merge-base", "--is-ancestor", ancestor_sha, descendant_ref])
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0


def worktree_path_for(repo_root: Path, ticket: str, cfg: dict[str, Any]) -> Path:
    wt_rel = str((cfg.get("worktree") or {}).get("dir") or ".worktrees")
    safe_ticket = re.sub(r"[^a-zA-Z0-9._-]+", "-", ticket.strip())
    return (repo_root / wt_rel / safe_ticket).resolve()


def _merged_env(cfg: dict[str, Any], repo_root: Path, worktree_path: Path) -> dict[str, str]:
    env = os.environ.copy()
    for k, v in (cfg.get("env") or {}).items():
        raw = str(v)
        expanded = os.path.expandvars(os.path.expanduser(raw))
        if os.name == "nt" and raw.startswith("~"):
            expanded = os.path.normpath(expanded)
        env[str(k)] = expanded
    env["CODEX_ORCH_REPO_ROOT"] = str(repo_root)
    env["CODEX_ORCH_WORKTREE"] = str(worktree_path)
    return env


def run_setup_hooks(
    repo_root: Path,
    worktree_path: Path,
    cfg: dict[str, Any],
    timeout: int = 300,
) -> list[dict[str, Any]]:
    setup_cmds = list((cfg.get("worktree") or {}).get("setup") or [])
    if not setup_cmds:
        return []
    env = _merged_env(cfg, repo_root, worktree_path)
    results: list[dict[str, Any]] = []
    for cmd in setup_cmds:
        t0 = time.monotonic()
        proc = subprocess.run(
            str(cmd),
            shell=True,
            cwd=str(worktree_path),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        results.append(
            {
                "command": str(cmd),
                "exit_code": proc.returncode,
                "duration_seconds": round(time.monotonic() - t0, 2),
                "output_tail": (proc.stdout + "\n" + proc.stderr).strip()[-1000:],
            }
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"Worktree setup hook failed (exit {proc.returncode}): {cmd}\n"
                f"{results[-1]['output_tail']}"
            )
    return results


def ensure_worktree(
    repo_root: Path,
    ticket: str,
    cfg: dict[str, Any],
    branch: str | None = None,
    base_ref: str | None = None,
    run_setup: bool = True,
) -> dict[str, Any]:
    """Create or reuse an isolated git worktree under `<repo>/.worktrees/<TICKET>`."""
    wt_path = worktree_path_for(repo_root, ticket, cfg)
    wt_path.parent.mkdir(parents=True, exist_ok=True)

    if wt_path.exists() and (wt_path / ".git").exists():
        return {
            "ticket": ticket,
            "worktree_path": str(wt_path),
            "branch": current_branch(wt_path),
            "created": False,
            "setup_results": [],
        }

    branch_name = branch or f"feat/{_slugify(ticket)}"
    base = base_ref or str((cfg.get("worktree") or {}).get("base_ref") or "HEAD")

    branch_exists = _run_git(
        repo_root, ["show-ref", "--verify", "--quiet", f"refs/heads/{branch_name}"]
    ).returncode == 0

    if branch_exists:
        proc = _run_git(repo_root, ["worktree", "add", str(wt_path), branch_name])
    else:
        proc = _run_git(repo_root, ["worktree", "add", "-b", branch_name, str(wt_path), base])

    if proc.returncode != 0:
        raise RuntimeError(f"git worktree add failed: {proc.stderr.strip() or proc.stdout.strip()}")

    setup_results = run_setup_hooks(repo_root, wt_path, cfg) if run_setup else []
    return {
        "ticket": ticket,
        "worktree_path": str(wt_path),
        "branch": branch_name,
        "base_ref": base,
        "created": True,
        "setup_results": setup_results,
    }


def list_worktrees(repo_root: Path, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    wt_root = (repo_root / str((cfg.get("worktree") or {}).get("dir") or ".worktrees")).resolve()
    proc = _run_git(repo_root, ["worktree", "list", "--porcelain"])
    if proc.returncode != 0:
        return []

    entries: list[dict[str, Any]] = []
    cur: dict[str, str] = {}
    for line in proc.stdout.splitlines() + [""]:
        if not line.strip():
            if cur.get("worktree"):
                p = Path(cur["worktree"]).resolve()
                managed = wt_root in p.parents
                dirty = 0
                if p.is_dir():
                    st = _run_git(p, ["status", "--short"])
                    dirty = len([ln for ln in st.stdout.splitlines() if ln.strip()])
                entries.append(
                    {
                        "path": str(p),
                        "ticket": p.name if managed else None,
                        "managed": managed,
                        "branch": cur.get("branch", "").removeprefix("refs/heads/") or "(detached)",
                        "head": cur.get("HEAD", "")[:12],
                        "dirty_files": dirty,
                    }
                )
            cur = {}
            continue
        k, _, v = line.partition(" ")
        cur[k] = v
    return entries


def remove_worktree(
    repo_root: Path,
    ticket: str,
    cfg: dict[str, Any],
    force: bool = False,
    delete_branch: bool = False,
) -> dict[str, Any]:
    wt_path = worktree_path_for(repo_root, ticket, cfg)
    branch_name = current_branch(wt_path) if wt_path.exists() else ""

    args = ["worktree", "remove"]
    if force:
        args.append("--force")
    args.append(str(wt_path))
    proc = _run_git(repo_root, args)
    if proc.returncode != 0:
        raise RuntimeError(f"git worktree remove failed: {proc.stderr.strip() or proc.stdout.strip()}")

    branch_deleted = False
    if delete_branch and branch_name and branch_name not in PROTECTED_BRANCHES:
        del_flag = "-D" if force else "-d"
        dproc = _run_git(repo_root, ["branch", del_flag, branch_name])
        branch_deleted = dproc.returncode == 0

    return {
        "ticket": ticket,
        "removed_path": str(wt_path),
        "branch": branch_name,
        "branch_deleted": branch_deleted,
    }


def merge_branch_into_base(
    repo_root: Path,
    branch: str,
    base_ref: str,
    message: str,
    worktree_path: Path | None = None,
) -> dict[str, Any]:
    """Merge a completed ticket branch into base_ref with --no-ff."""
    if worktree_path is not None and worktree_path.exists():
        clean, status = is_working_tree_clean(worktree_path)
        if not clean:
            raise RuntimeError(
                f"Worktree {worktree_path} has uncommitted changes. "
                f"Commit or checkpoint them before merging.\n{status}"
            )
    branch_head = _run_git(repo_root, ["rev-parse", "--verify", branch])
    if branch_head.returncode != 0:
        raise RuntimeError(f"Cannot resolve branch '{branch}': {branch_head.stderr.strip()}")
    merged_head = branch_head.stdout.strip()

    tracked = _run_git(repo_root, ["status", "--porcelain", "--untracked-files=no"])
    if tracked.returncode != 0:
        raise RuntimeError(f"Cannot check tracked changes in {repo_root}: {tracked.stderr.strip()}")
    if tracked.stdout:
        raise RuntimeError(f"Repository {repo_root} has uncommitted tracked changes. Refusing to merge.")

    untracked = _run_git(repo_root, ["ls-files", "--others", "--exclude-standard", "-z"])
    if untracked.returncode != 0:
        raise RuntimeError(f"Cannot list untracked files in {repo_root}: {untracked.stderr.strip()}")
    incoming = _run_git(repo_root, ["diff", "--name-only", "-z", f"{base_ref}...{merged_head}", "--"])
    if incoming.returncode != 0:
        raise RuntimeError(f"Cannot list incoming changes from '{branch}': {incoming.stderr.strip()}")
    collisions = set(untracked.stdout.split("\0")).intersection(incoming.stdout.split("\0"))
    collisions.discard("")
    if collisions:
        paths = ", ".join(sorted(collisions))
        raise RuntimeError(f"Untracked files in {repo_root} collide with incoming changes: {paths}. Refusing to merge.")

    orig_branch = current_branch(repo_root)
    switched_branches = orig_branch != base_ref
    if switched_branches:
        co = _run_git(repo_root, ["checkout", base_ref])
        if co.returncode != 0:
            raise RuntimeError(f"Failed to checkout {base_ref}: {co.stderr.strip()}")
    mg = _run_git(repo_root, ["merge", "--no-ff", merged_head, "-m", message])
    if mg.returncode != 0:
        _run_git(repo_root, ["merge", "--abort"])
        details = mg.stderr.strip() or mg.stdout.strip()
        if switched_branches and orig_branch and orig_branch != "HEAD":
            restore = _run_git(repo_root, ["checkout", orig_branch])
            if restore.returncode != 0:
                details += f"\nFailed to restore branch '{orig_branch}': {restore.stderr.strip()}"
        raise RuntimeError(f"Merge conflict merging '{branch}' into '{base_ref}': {details}")
    sha = _run_git(repo_root, ["rev-parse", "--short", "HEAD"]).stdout.strip()
    return {"merged_branch": branch, "into": base_ref, "commit": sha, "merged_head": merged_head}


def create_checkpoint_commit(
    cwd: Path,
    ticket: str,
    label: str = "checkpoint",
    allow_protected: bool = False,
) -> dict[str, Any]:
    """Stage & commit uncommitted changes on a feature branch/worktree as a rollback point."""
    branch = current_branch(cwd)
    if not allow_protected and branch in PROTECTED_BRANCHES:
        return {
            "created": False,
            "skipped_reason": f"Refused to auto-checkpoint on protected branch '{branch}'.",
            "branch": branch,
            "commit": None,
        }

    status = _run_git(cwd, ["status", "--short"]).stdout.strip()
    if not status:
        return {
            "created": False,
            "skipped_reason": "Working tree clean.",
            "branch": branch,
            "commit": _run_git(cwd, ["rev-parse", "--short", "HEAD"]).stdout.strip(),
        }

    add_proc = _run_git(cwd, ["add", "-A"])
    if add_proc.returncode != 0:
        raise RuntimeError(f"git add failed: {add_proc.stderr.strip()}")

    msg = f"wip({ticket}): {label}"
    commit_proc = _run_git(cwd, ["commit", "-m", msg])
    if commit_proc.returncode != 0:
        raise RuntimeError(f"git commit failed: {commit_proc.stderr.strip() or commit_proc.stdout.strip()}")

    sha = _run_git(cwd, ["rev-parse", "--short", "HEAD"]).stdout.strip()
    return {
        "created": True,
        "branch": branch,
        "commit": sha,
        "message": msg,
    }


def run_verify_gates(
    repo_root: Path,
    cwd: Path,
    cfg: dict[str, Any],
    ticket: str | None = None,
    selected_gates: list[str] | None = None,
    timeout: int | None = None,
) -> dict[str, Any]:
    """Execute declarative `[gates]` commands deterministically (0 LLM tokens)."""
    gates_map: dict[str, Any] = dict(cfg.get("gates") or {})
    if selected_gates:
        missing = [g for g in selected_gates if g not in gates_map]
        if missing:
            raise ValueError(f"Unknown gate(s): {', '.join(missing)}. Configured: {', '.join(gates_map) or '(none)'}")
        ordered = [(g, gates_map[g]) for g in selected_gates]
    else:
        ordered = list(gates_map.items())

    gate_timeout = timeout or int((cfg.get("defaults") or {}).get("gate_timeout") or 300)
    env = _merged_env(cfg, repo_root, cwd)
    results: list[dict[str, Any]] = []
    all_passed = True

    for name, raw_cmd in ordered:
        cmd = str(raw_cmd)
        t0 = time.monotonic()
        timed_out = False
        try:
            proc = subprocess.run(
                cmd,
                shell=True,
                cwd=str(cwd),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=gate_timeout,
                check=False,
            )
            exit_code = proc.returncode
            combined = (proc.stdout + ("\n" + proc.stderr if proc.stderr else "")).strip()
        except subprocess.TimeoutExpired as exc:
            timed_out = True
            exit_code = 124
            out_s = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
            err_s = (exc.stderr or "") if isinstance(exc.stderr, str) else ""
            combined = (out_s + "\n" + err_s).strip()

        passed = exit_code == 0 and not timed_out
        if not passed:
            all_passed = False

        results.append(
            {
                "name": name,
                "command": cmd,
                "passed": passed,
                "exit_code": exit_code,
                "timed_out": timed_out,
                "duration_seconds": round(time.monotonic() - t0, 2),
                "output_tail": combined[-2000:] if not passed else combined[-400:],
            }
        )

    diff_stat = _run_git(cwd, ["diff", "--stat"]).stdout.strip()
    base_ref = (cfg.get("worktree") or {}).get("base_ref") or "HEAD"
    branch_diff = _run_git(cwd, ["diff", "--stat", f"{base_ref}...HEAD", "--"])
    status_short = _run_git(cwd, ["status", "--short"]).stdout.strip()
    report = {
        "ticket": ticket,
        "cwd": str(cwd),
        "branch": current_branch(cwd),
        "checked_at": _utc_now_iso(),
        "status": ("PASS" if all_passed else "FAIL") if results else "SKIPPED",
        "passed": all_passed if results else None,
        "head_commit": head_commit(cwd),
        "git_branch_diff_stat": branch_diff.stdout.strip() if branch_diff.returncode == 0 else "",
        "gates_run": len(results),
        "gates_passed": sum(1 for r in results if r["passed"]),
        "results": results,
        "git_status_short": status_short,
        "git_diff_stat": diff_stat,
    }

    if ticket:
        tdir = repo_root / ".agent_runs" / ticket
        tdir.mkdir(parents=True, exist_ok=True)
        (tdir / "verify_latest.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    return report


def format_verify_markdown(report: dict[str, Any]) -> str:
    verdict = report.get("status") or ("PASS" if report.get("passed") else "FAIL")
    lines = [
        f"### Verification Gates: **{verdict}** ({report['gates_passed']}/{report['gates_run']}) — `{report['branch']}`",
    ]
    if report["results"]:
        lines.extend(
            [
                "| Gate | Status | Exit | Duration | Command |",
                "| :--- | :---: | ---: | ---: | :--- |",
            ]
        )
        for r in report["results"]:
            st = "PASS" if r["passed"] else ("TIMEOUT" if r["timed_out"] else "FAIL")
            lines.append(
                f"| `{r['name']}` | **{st}** | {r['exit_code']} | {r['duration_seconds']:.2f}s | `{r['command']}` |"
            )
        for r in report["results"]:
            if not r["passed"] and r["output_tail"]:
                lines.extend(["", f"#### Failure Output: `{r['name']}`", "```text", r["output_tail"], "```"])
    else:
        lines.append("*(No gates configured in `codex-orch.toml` `[gates]`)*")
    return "\n".join(lines)
