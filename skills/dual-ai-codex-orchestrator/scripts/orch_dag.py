"""Task Dependency DAG validator, topological wave planner, and parallel worktree runner."""

from __future__ import annotations

import json
import threading
import tomllib
from collections import deque
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import orch_worktree


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_dag_spec(dag_path: Path) -> dict[str, Any]:
    """Load a DAG spec from `.toml` or `.json`."""
    if not dag_path.is_file():
        raise FileNotFoundError(f"DAG file not found: {dag_path}")
    text = dag_path.read_text(encoding="utf-8")
    if dag_path.suffix.lower() == ".json":
        raw = json.loads(text)
    else:
        raw = tomllib.loads(text)
    if not isinstance(raw, dict):
        raise TypeError("DAG spec root must be an object/table.")

    meta = raw.get("dag") if isinstance(raw.get("dag"), dict) else {}
    tasks = raw.get("tasks")
    if not isinstance(tasks, list) or not tasks:
        raise ValueError("DAG spec must define a non-empty `[[tasks]]` list.")

    normalized_tasks: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(tasks):
        if not isinstance(item, dict):
            raise TypeError(f"Task entry #{idx + 1} must be a table/object.")
        tid = str(item.get("id") or "").strip()
        if not tid:
            raise ValueError(f"Task entry #{idx + 1} is missing required field `id`.")
        if tid in seen_ids:
            raise ValueError(f"Duplicate task id in DAG: '{tid}'.")
        seen_ids.add(tid)

        deps = [str(d).strip() for d in (item.get("depends_on") or []) if str(d).strip()]
        normalized_tasks.append(
            {
                "id": tid,
                "title": str(item.get("title") or tid),
                "tier": item.get("tier"),
                "model": item.get("model"),
                "effort": item.get("effort"),
                "prompt": item.get("prompt"),
                "prompt_file": item.get("prompt_file"),
                "images": [str(p) for p in (item.get("images") or [])],
                "gates": [str(g) for g in (item.get("gates") or [])],
                "branch": item.get("branch"),
                "timeout": item.get("timeout"),
                "depends_on": deps,
            }
        )

    for t in normalized_tasks:
        unknown = [d for d in t["depends_on"] if d not in seen_ids]
        if unknown:
            raise ValueError(f"Task '{t['id']}' depends on unknown task(s): {', '.join(unknown)}.")
        if t["id"] in t["depends_on"]:
            raise ValueError(f"Task '{t['id']}' cannot depend on itself.")

    return {
        "name": str(meta.get("name") or dag_path.stem),
        "base_ref": str(meta.get("base_ref") or "main"),
        "max_parallel": max(1, int(meta.get("max_parallel") or 2)),
        "auto_verify": bool(meta.get("auto_verify", True)),
        "auto_checkpoint": bool(meta.get("auto_checkpoint", True)),
        "auto_merge": bool(meta.get("auto_merge", False)),
        "quota_guard": bool(meta.get("quota_guard", False)),
        "dag_path": str(dag_path.resolve()),
        "tasks": normalized_tasks,
    }


def compute_waves(dag: dict[str, Any]) -> list[list[dict[str, Any]]]:
    """Kahn's topological sort grouped into parallel execution waves. Raises ValueError on cycle."""
    tasks_by_id = {t["id"]: t for t in dag["tasks"]}
    in_degree: dict[str, int] = {t["id"]: len(t["depends_on"]) for t in dag["tasks"]}
    dependents: dict[str, list[str]] = {t["id"]: [] for t in dag["tasks"]}
    for t in dag["tasks"]:
        for dep in t["depends_on"]:
            dependents[dep].append(t["id"])

    ready = deque(sorted(tid for tid, deg in in_degree.items() if deg == 0))
    waves: list[list[dict[str, Any]]] = []
    visited = 0

    while ready:
        wave_ids = list(ready)
        ready.clear()
        waves.append([tasks_by_id[tid] for tid in wave_ids])
        visited += len(wave_ids)
        next_ready: list[str] = []
        for tid in wave_ids:
            for child in dependents[tid]:
                in_degree[child] -= 1
                if in_degree[child] == 0:
                    next_ready.append(child)
        ready.extend(sorted(next_ready))

    if visited != len(tasks_by_id):
        stuck = sorted(tid for tid, deg in in_degree.items() if deg > 0)
        raise ValueError(f"Cycle detected in task DAG involving: {', '.join(stuck)}")
    return waves


def dag_state_path(repo_root: Path, dag_name: str) -> Path:
    return repo_root / ".agent_runs" / "_dag" / dag_name / "state.json"


def load_or_init_state(repo_root: Path, dag: dict[str, Any], reset: bool = False) -> dict[str, Any]:
    path = dag_state_path(repo_root, dag["name"])
    if not reset and path.is_file():
        state = json.loads(path.read_text(encoding="utf-8"))
        # Ensure newly added tasks in DAG appear cleanly
        for t in dag["tasks"]:
            state["tasks"].setdefault(t["id"], {"status": "PENDING"})
        return state

    return {
        "dag_name": dag["name"],
        "dag_path": dag["dag_path"],
        "base_ref": dag["base_ref"],
        "updated_at": _utc_now_iso(),
        "tasks": {t["id"]: {"status": "PENDING"} for t in dag["tasks"]},
    }


def save_state(repo_root: Path, state: dict[str, Any]) -> Path:
    state["updated_at"] = _utc_now_iso()
    path = dag_state_path(repo_root, state["dag_name"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def format_dag_plan_markdown(dag: dict[str, Any], state: dict[str, Any] | None = None) -> str:
    waves = compute_waves(dag)
    lines = [
        f"### Task DAG Plan: `{dag['name']}` (base: `{dag['base_ref']}`, max_parallel: `{dag['max_parallel']}`)",
        "",
        "| Wave | Task | Title | Tier / Effort | Depends On | Status |",
        "| :---: | :--- | :--- | :--- | :--- | :--- |",
    ]
    for w_idx, wave in enumerate(waves, start=1):
        for t in wave:
            tier_s = t["tier"] or "default"
            if t["effort"]:
                tier_s = f"{tier_s} ({t['effort']})"
            deps_s = ", ".join(f"`{d}`" for d in t["depends_on"]) or "-"
            st = (state["tasks"].get(t["id"], {}).get("status") if state else None) or "PENDING"
            lines.append(
                f"| {w_idx} | `{t['id']}` | {t['title']} | `{tier_s}` | {deps_s} | `{st}` |"
            )
    return "\n".join(lines)


def format_dag_mermaid(dag: dict[str, Any], state: dict[str, Any] | None = None) -> str:
    compute_waves(dag)  # validates acyclicity
    lines = ["```mermaid", "flowchart LR"]
    for t in dag["tasks"]:
        st = (state["tasks"].get(t["id"], {}).get("status") if state else None) or "PENDING"
        tier_s = t["tier"] or "default"
        label = f"{t['id']}: {t['title']} [{tier_s} | {st}]"
        lines.append(f'    {t["id"]}["{label}"]')
    for t in dag["tasks"]:
        for dep in t["depends_on"]:
            lines.append(f"    {dep} --> {t['id']}")
    lines.append("```")
    return "\n".join(lines)


def unblock_downstream_tasks(dag: dict[str, Any], state: dict[str, Any]) -> list[str]:
    """Reset `BLOCKED` tasks back to `PENDING` when none of their dependencies remain `FAILED`/`BLOCKED`."""
    waves = compute_waves(dag)
    tasks_state = state.setdefault("tasks", {})
    unblocked: list[str] = []
    for wave in waves:
        for task in wave:
            tid = task["id"]
            entry = tasks_state.get(tid)
            if not isinstance(entry, dict) or entry.get("status") != "BLOCKED":
                continue
            dep_statuses = [
                (tasks_state.get(dep) or {}).get("status", "PENDING")
                for dep in task["depends_on"]
            ]
            if not any(ds in ("FAILED", "BLOCKED") for ds in dep_statuses):
                entry["status"] = "PENDING"
                unblocked.append(tid)
    return unblocked


def execute_dag(
    *,
    repo_root: Path,
    dag: dict[str, Any],
    cfg: dict[str, Any],
    task_runner: Callable[[dict[str, Any], Path], dict[str, Any]],
    max_parallel: int | None = None,
    auto_merge: bool | None = None,
    resume: bool = False,
) -> dict[str, Any]:
    """Execute ready tasks concurrently in isolated git worktrees respecting DAG dependencies.

    - In default review-gated mode (`auto_merge=False`): tasks with no upstream blockers run in
      parallel worktrees, verify gates, and transition to `AWAITING_REVIEW`. Downstream
      waves stay `PENDING` until approved
      and marked `DONE` via `codex-orch dag mark-done`.
    - In `--auto-merge` mode (`auto_merge=True`): passed tasks are merged `--no-ff` under a git
      lock into `base_ref`, marking them `DONE` and immediately unlocking downstream waves.
    """
    waves = compute_waves(dag)
    ordered_tasks = [task for wave in waves for task in wave]
    state = load_or_init_state(repo_root, dag, reset=not resume)
    workers = max(1, max_parallel or dag["max_parallel"])
    do_merge = dag["auto_merge"] if auto_merge is None else auto_merge
    base_ref = dag["base_ref"]

    # On resume, reset FAILED/RUNNING/BLOCKED tasks back to PENDING so retries can unblock downstream
    if resume:
        for tid, info in state["tasks"].items():
            if info.get("status") in ("FAILED", "RUNNING", "BLOCKED"):
                state["tasks"][tid]["status"] = "PENDING"
        save_state(repo_root, state)

    git_lock = threading.Lock()

    def _run_one(task: dict[str, Any]) -> dict[str, Any]:
        tid = task["id"]
        with git_lock:
            wt = orch_worktree.ensure_worktree(
                repo_root=repo_root,
                ticket=tid,
                cfg=cfg,
                branch=task.get("branch"),
                base_ref=base_ref,
            )
            wt_path = Path(wt["worktree_path"])
            base = orch_worktree._run_git(repo_root, ["rev-parse", base_ref])
            required = []
            for dep in task["depends_on"]:
                dep_info = state["tasks"].get(dep) or {}
                merge = dep_info.get("merge")
                head = dep_info.get("head_commit")
                if isinstance(merge, dict):
                    head = merge.get("merged_head") or head or merge.get("commit")
                elif not (head and orch_worktree.is_ancestor(repo_root, head, base_ref)):
                    continue
                if head:
                    required.append(head)
            if not wt["created"] and base.returncode == 0:
                required.append(base.stdout.strip())
            for sha in dict.fromkeys(required):
                if not orch_worktree.is_ancestor(wt_path, sha, "HEAD"):
                    raise RuntimeError(f"Task '{tid}' worktree HEAD is missing prerequisite {sha}.")

        run_res = task_runner(task, wt_path)
        clean, _ = orch_worktree.is_working_tree_clean(wt_path)
        run_res["head_commit"] = orch_worktree.head_commit(wt_path)
        run_res["dirty_after"] = not clean
        run_res["worktree_path"] = str(wt_path)
        run_res["branch"] = wt["branch"]

        if run_res.get("ok") and do_merge:
            if not clean:
                run_res["ok"] = False
                run_res["error"] = (
                    f"Refusing to auto-merge task '{tid}': worktree has uncommitted changes "
                    "(auto_checkpoint disabled or dirty tree)."
                )
                return run_res
            with git_lock:
                merge_info = orch_worktree.merge_branch_into_base(
                    repo_root=repo_root,
                    branch=wt["branch"],
                    base_ref=base_ref,
                    message=f"merge(dag): {tid} {task['title']}",
                    worktree_path=wt_path,
                )
            run_res["merge"] = merge_info
        return run_res

    in_flight: dict[Future[dict[str, Any]], str] = {}

    with ThreadPoolExecutor(max_workers=workers) as pool:
        while True:
            # Schedule ready tasks & propagate BLOCKED in topological wave order
            for task in ordered_tasks:
                tid = task["id"]
                st = state["tasks"][tid]["status"]
                if st != "PENDING":
                    continue
                dep_statuses = [state["tasks"][d]["status"] for d in task["depends_on"]]
                if any(ds in ("FAILED", "BLOCKED") for ds in dep_statuses):
                    state["tasks"][tid]["status"] = "BLOCKED"
                    save_state(repo_root, state)
                    continue
                if all(ds == "DONE" for ds in dep_statuses) and len(in_flight) < workers:
                    state["tasks"][tid]["status"] = "RUNNING"
                    save_state(repo_root, state)
                    fut = pool.submit(_run_one, task)
                    in_flight[fut] = tid

            if not in_flight:
                break

            done_futs, _ = wait(in_flight.keys(), return_when=FIRST_COMPLETED)
            for fut in done_futs:
                tid = in_flight.pop(fut)
                try:
                    res = fut.result()
                except Exception as exc:  # noqa: BLE001
                    state["tasks"][tid] = {
                        "status": "FAILED",
                        "error": str(exc),
                        "finished_at": _utc_now_iso(),
                    }
                else:
                    if not res.get("ok"):
                        new_status = "FAILED"
                    else:
                        new_status = "DONE" if do_merge else "AWAITING_REVIEW"
                    state["tasks"][tid] = {
                        **res,
                        "status": new_status,
                        "finished_at": _utc_now_iso(),
                    }
                save_state(repo_root, state)

    save_state(repo_root, state)
    return state
