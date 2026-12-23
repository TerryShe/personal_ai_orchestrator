"""Stdlib-only unit tests for global codex_orch CLI & v1.2.0 modules."""

from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_orch
import orch_config
import orch_council
import orch_dag
import orch_providers
import orch_worktree


def _init_git_repo(root: Path) -> None:
    subprocess.run(["git", "init", "-b", "main", "-q"], cwd=str(root), check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(root), check=True)
    subprocess.run(["git", "config", "user.email", "test@local.dev"], cwd=str(root), check=True)
    (root / "README.md").write_text("# test\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=str(root), check=True)
    subprocess.run(["git", "commit", "-m", "init", "-q"], cwd=str(root), check=True)


class CodexOrchTests(unittest.TestCase):
    def test_resolve_repo_root_detects_git_toplevel_from_subdir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            _init_git_repo(root)
            sub = root / "nested" / "pkg"
            sub.mkdir(parents=True)
            self.assertEqual(codex_orch.resolve_repo_root(cwd=sub), root)

    def test_init_repo_bootstraps_config_gemini_and_gitignore(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = codex_orch.init_repo(root)
            self.assertIn(".gitignore", first["created"])
            self.assertIn("GEMINI.md", first["created"])
            self.assertIn("codex-orch.toml", first["created"])
            self.assertEqual(first["docs_dir"], "docs/ai-orchestration")
            self.assertIn("docs/ai-orchestration/tasks/TEMPLATE.md", first["created"])
            self.assertIn("docs/ai-orchestration/BACKLOG.md", first["created"])
            self.assertIn("docs/ai-orchestration/REVIEW_LOG.md", first["created"])
            # Must NOT pollute project top-level `docs/` or create redundant ORCHESTRATION.md
            self.assertFalse((root / "docs" / "BACKLOG.md").exists())
            self.assertFalse((root / "docs" / "ai-orchestration" / "ORCHESTRATION.md").exists())
            gi = (root / ".gitignore").read_text(encoding="utf-8")
            self.assertIn(".agent_runs/", gi)
            self.assertIn(".worktrees/", gi)
            self.assertIn("codex-orch.local.toml", gi)

            # `new-task` defaults cleanly to `docs/ai-orchestration/tasks/`
            sheet = codex_orch.create_task_sheet(
                ticket="T1", title="auth-api", milestone="M1", branch="feat/t1-auth-api", repo_root=root
            )
            self.assertEqual(sheet, root / "docs" / "ai-orchestration" / "tasks" / "T1-auth-api.md")
            self.assertTrue(sheet.is_file())

            second = codex_orch.init_repo(root)
            self.assertEqual(second["created"], [])
            self.assertEqual(second["updated"], [])
            self.assertIn("codex-orch.toml", second["skipped"])

    def test_init_preserves_existing_gemini_md_and_respects_no_default_rule(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "GEMINI.md").write_text("# Existing Custom Rules\n- Keep style\n", encoding="utf-8")
            res = codex_orch.init_repo(root)
            self.assertIn("GEMINI.md", res["updated"])
            body = (root / "GEMINI.md").read_text(encoding="utf-8")
            self.assertIn("# Existing Custom Rules", body)
            self.assertIn(codex_orch.GEMINI_RULE_START, body)
            res2 = codex_orch.init_repo(root)
            self.assertIn("GEMINI.md", res2["skipped"])

        with tempfile.TemporaryDirectory() as tmp2:
            root2 = Path(tmp2)
            res_opt_out = codex_orch.init_repo(root2, enable_default_rule=False)
            self.assertNotIn("GEMINI.md", res_opt_out["created"])

    def test_project_config_and_local_override_deep_merge(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "codex-orch.toml").write_text(
                '[defaults]\ntimeout = 600\nworktree = true\n'
                '[gates]\nlint = "echo lint"\ntest = "echo test"\n'
                '[env]\nAPP_ENV = "ci"\n',
                encoding="utf-8",
            )
            (root / "codex-orch.local.toml").write_text(
                '[defaults]\ntimeout = 1200\n'
                '[env]\nLOCAL_ONLY = "yes"\n',
                encoding="utf-8",
            )
            cfg = orch_config.load_project_config(root)
            self.assertEqual(cfg["defaults"]["timeout"], 1200)
            self.assertTrue(cfg["defaults"]["worktree"])
            self.assertEqual(cfg["gates"]["lint"], "echo lint")
            self.assertEqual(cfg["env"]["APP_ENV"], "ci")
            self.assertEqual(cfg["env"]["LOCAL_ONLY"], "yes")
            presets = orch_config.get_tier_presets(cfg)
            self.assertEqual(presets["simple"], ("gpt-6.2-sol", "xhigh"))

    def test_worktree_lifecycle_setup_hooks_verify_and_checkpoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            _init_git_repo(root)
            pass_cmd = (
                f'"{sys.executable}" -c '
                '"import pathlib, sys; sys.exit(0 if pathlib.Path(\'.setup_marker\').is_file() else 1)"'
            )
            cfg = orch_config.deep_merge(
                orch_config.DEFAULT_CONFIG,
                {
                    "worktree": {"setup": ["echo setup_ok > .setup_marker"]},
                    "gates": {"pass_gate": pass_cmd, "fail_gate": "exit 1"},
                },
            )

            wt = orch_worktree.ensure_worktree(root, "T1", cfg, branch="feat/t1-demo")
            wt_path = Path(wt["worktree_path"])
            self.assertTrue(wt["created"])
            self.assertEqual(wt["branch"], "feat/t1-demo")
            self.assertTrue((wt_path / ".setup_marker").is_file())
            # Main working directory stayed on main!
            self.assertEqual(orch_worktree.current_branch(root), "main")

            listed = orch_worktree.list_worktrees(root, cfg)
            managed = [e for e in listed if e["managed"]]
            self.assertEqual(len(managed), 1)
            self.assertEqual(managed[0]["ticket"], "T1")

            # Verify selective passing gate & failing gate
            rep_ok = orch_worktree.run_verify_gates(
                root, wt_path, cfg, ticket="T1", selected_gates=["pass_gate"]
            )
            self.assertTrue(rep_ok["passed"])
            self.assertTrue((root / ".agent_runs" / "T1" / "verify_latest.json").is_file())

            rep_fail = orch_worktree.run_verify_gates(root, wt_path, cfg, ticket="T1")
            self.assertFalse(rep_fail["passed"])
            self.assertEqual(rep_fail["gates_passed"], 1)

            # Checkpoint refused on protected `main`, succeeds on feature worktree
            cp_main = orch_worktree.create_checkpoint_commit(root, "T1")
            self.assertFalse(cp_main["created"])
            self.assertIn("protected branch", cp_main["skipped_reason"])

            cp_wt = orch_worktree.create_checkpoint_commit(wt_path, "T1", label="round 1")
            self.assertTrue(cp_wt["created"])
            self.assertIsNotNone(cp_wt["commit"])

            # Remove worktree cleanly
            removed = orch_worktree.remove_worktree(root, "T1", cfg, delete_branch=True, force=True)
            self.assertTrue(removed["branch_deleted"])
            self.assertFalse(wt_path.exists())

    def test_image_preflight_and_cli_flags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            img = root / "ui.png"
            img.write_bytes(b"\x89PNG\r\n")
            imgs, err = codex_orch.validate_images(["ui.png"], base_dir=root)
            self.assertIsNone(err)
            self.assertEqual(imgs, [img])

            _, missing_err = codex_orch.validate_images(["nope.png"], base_dir=root)
            self.assertIn("not found", missing_err or "")

            cmd = codex_orch.build_codex_cmd(
                mode="resume",
                sandbox="workspace-write",
                cwd=root,
                last_msg_path=root / "last.md",
                model="gpt-6.2-astra",
                effort="high",
                thread_id="tid-1",
                images=imgs,
            )
            self.assertIn("-i", cmd)
            self.assertIn(str(img), cmd)

    def test_dag_validation_cycle_detection_waves_and_mermaid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dag_toml = root / "dag.toml"
            dag_toml.write_text(
                '[dag]\nname = "demo"\nbase_ref = "main"\nmax_parallel = 2\n'
                '[[tasks]]\nid = "T1"\ntitle = "contract"\ntier = "simple"\nprompt = "a"\ndepends_on = []\n'
                '[[tasks]]\nid = "T2"\ntitle = "server"\ntier = "medium"\nprompt = "b"\ndepends_on = ["T1"]\n'
                '[[tasks]]\nid = "T3"\ntitle = "android"\ntier = "medium"\nprompt = "c"\ndepends_on = ["T1"]\n'
                '[[tasks]]\nid = "T4"\ntitle = "e2e"\ntier = "hard"\neffort = "max"\nprompt = "d"\ndepends_on = ["T2", "T3"]\n',
                encoding="utf-8",
            )
            dag = orch_dag.load_dag_spec(dag_toml)
            waves = orch_dag.compute_waves(dag)
            self.assertEqual([[t["id"] for t in w] for w in waves], [["T1"], ["T2", "T3"], ["T4"]])
            mermaid = orch_dag.format_dag_mermaid(dag)
            self.assertIn("T1 --> T2", mermaid)
            self.assertIn("T2 --> T4", mermaid)

            # Cycle detection
            cyc = root / "cycle.toml"
            cyc.write_text(
                '[[tasks]]\nid = "A"\ndepends_on = ["B"]\n'
                '[[tasks]]\nid = "B"\ndepends_on = ["A"]\n',
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                orch_dag.compute_waves(orch_dag.load_dag_spec(cyc))

    def test_dag_parallel_worktree_execution_auto_merge_and_review_gated_resume(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            _init_git_repo(root)
            cfg = orch_config.load_project_config(root)

            dag_toml = root / "dag.toml"
            dag_toml.write_text(
                '[dag]\nname = "parallel-test"\nbase_ref = "main"\nmax_parallel = 2\n'
                '[[tasks]]\nid = "T1"\ntitle = "base"\nprompt = "p1"\ndepends_on = []\n'
                '[[tasks]]\nid = "T2"\ntitle = "left"\nprompt = "p2"\ndepends_on = ["T1"]\n'
                '[[tasks]]\nid = "T3"\ntitle = "right"\nprompt = "p3"\ndepends_on = ["T1"]\n'
                '[[tasks]]\nid = "T4"\ntitle = "join"\nprompt = "p4"\ndepends_on = ["T2", "T3"]\n',
                encoding="utf-8",
            )
            dag = orch_dag.load_dag_spec(dag_toml)

            # 1) Auto-merge full autonomous DAG run: proves T2 & T3 run concurrently and T4 sees both files!
            concurrent_peak = 0
            active = 0
            lock = threading.Lock()
            t4_saw_both = False

            def fake_runner(task: dict, wt_path: Path) -> dict:
                nonlocal active, concurrent_peak, t4_saw_both
                tid = task["id"]
                with lock:
                    active += 1
                    concurrent_peak = max(concurrent_peak, active)
                time.sleep(0.08)
                if tid == "T4":
                    t4_saw_both = (wt_path / "T2.txt").is_file() and (wt_path / "T3.txt").is_file()
                (wt_path / f"{tid}.txt").write_text(f"done {tid}\n", encoding="utf-8")
                orch_worktree.create_checkpoint_commit(wt_path, tid, label="done")
                with lock:
                    active -= 1
                return {"ok": True, "exit_code": 0}

            state = orch_dag.execute_dag(
                repo_root=root,
                dag=dag,
                cfg=cfg,
                task_runner=fake_runner,
                max_parallel=2,
                auto_merge=True,
                resume=False,
            )
            self.assertTrue(all(info["status"] == "DONE" for info in state["tasks"].values()))
            self.assertGreaterEqual(concurrent_peak, 2)
            self.assertTrue(t4_saw_both)
            self.assertTrue((root / "T4.txt").is_file())

    def test_dag_review_gated_pauses_before_downstream_and_resumes_after_mark_done(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            _init_git_repo(root)
            cfg = orch_config.load_project_config(root)

            dag_toml = root / "gated.toml"
            dag_toml.write_text(
                '[dag]\nname = "gated"\nbase_ref = "main"\nmax_parallel = 2\nauto_merge = false\n'
                '[[tasks]]\nid = "T1"\ntitle = "spec"\nprompt = "p1"\ndepends_on = []\n'
                '[[tasks]]\nid = "T2"\ntitle = "impl"\nprompt = "p2"\ndepends_on = ["T1"]\n',
                encoding="utf-8",
            )
            dag = orch_dag.load_dag_spec(dag_toml)
            ran: list[str] = []

            def runner(task: dict, wt_path: Path) -> dict:
                ran.append(task["id"])
                (wt_path / f"{task['id']}.txt").write_text("ok\n", encoding="utf-8")
                orch_worktree.create_checkpoint_commit(wt_path, task["id"], label="done")
                return {"ok": True, "exit_code": 0}

            s1 = orch_dag.execute_dag(
                repo_root=root, dag=dag, cfg=cfg, task_runner=runner, auto_merge=False, resume=False
            )
            self.assertEqual(ran, ["T1"])
            self.assertEqual(s1["tasks"]["T1"]["status"], "AWAITING_REVIEW")
            self.assertEqual(s1["tasks"]["T2"]["status"], "PENDING")

            # Master Reviewer approves & marks T1 done -> resume unlocks T2
            s1["tasks"]["T1"]["status"] = "DONE"
            orch_dag.save_state(root, s1)
            s2 = orch_dag.execute_dag(
                repo_root=root, dag=dag, cfg=cfg, task_runner=runner, auto_merge=False, resume=True
            )
            self.assertEqual(ran, ["T1", "T2"])
            self.assertEqual(s2["tasks"]["T2"]["status"], "AWAITING_REVIEW")

    def test_dag_failed_upstream_recovery_unblocks_downstream_and_returns_nonzero_when_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            _init_git_repo(root)
            cfg = orch_config.load_project_config(root)

            # Intentionally list T3 before T2 to also test topological BLOCKED propagation
            dag_toml = root / "recovery.toml"
            dag_toml.write_text(
                '[dag]\nname = "recovery"\nbase_ref = "main"\nmax_parallel = 2\nauto_merge = false\n'
                '[[tasks]]\nid = "T3"\ntitle = "final"\nprompt = "p3"\ndepends_on = ["T2"]\n'
                '[[tasks]]\nid = "T1"\ntitle = "root"\nprompt = "p1"\ndepends_on = []\n'
                '[[tasks]]\nid = "T2"\ntitle = "mid"\nprompt = "p2"\ndepends_on = ["T1"]\n',
                encoding="utf-8",
            )
            dag = orch_dag.load_dag_spec(dag_toml)
            attempts: dict[str, int] = {"T1": 0, "T2": 0, "T3": 0}

            def flaky_runner(task: dict, wt_path: Path) -> dict:
                tid = task["id"]
                attempts[tid] += 1
                if tid == "T1" and attempts[tid] == 1:
                    return {"ok": False, "exit_code": 1}
                (wt_path / f"{tid}.txt").write_text("ok\n", encoding="utf-8")
                orch_worktree.create_checkpoint_commit(wt_path, tid, label="done")
                return {"ok": True, "exit_code": 0}

            # 1) First run: T1 fails -> both T2 and transitive T3 become BLOCKED
            s1 = orch_dag.execute_dag(
                repo_root=root, dag=dag, cfg=cfg, task_runner=flaky_runner, auto_merge=False, resume=False
            )
            self.assertEqual(s1["tasks"]["T1"]["status"], "FAILED")
            self.assertEqual(s1["tasks"]["T2"]["status"], "BLOCKED")
            self.assertEqual(s1["tasks"]["T3"]["status"], "BLOCKED")

            # 2) Verify `unblock_downstream_tasks` clears transitive BLOCKED after manual mark-done
            s_manual = orch_dag.load_or_init_state(root, dag, reset=False)
            s_manual["tasks"]["T1"]["status"] = "DONE"
            unblocked = orch_dag.unblock_downstream_tasks(dag, s_manual)
            self.assertEqual(unblocked, ["T2", "T3"])
            self.assertEqual(s_manual["tasks"]["T2"]["status"], "PENDING")
            self.assertEqual(s_manual["tasks"]["T3"]["status"], "PENDING")

            # 3) Real retry flow from FAILED/BLOCKED state: resume retries T1 and unblocks T2/T3
            s2 = orch_dag.execute_dag(
                repo_root=root, dag=dag, cfg=cfg, task_runner=flaky_runner, auto_merge=False, resume=True
            )
            self.assertEqual(s2["tasks"]["T1"]["status"], "AWAITING_REVIEW")
            self.assertEqual(s2["tasks"]["T2"]["status"], "PENDING")
            self.assertEqual(s2["tasks"]["T3"]["status"], "PENDING")

            # Approve T1 -> resume runs T2 -> approve T2 -> resume runs T3
            s2["tasks"]["T1"]["status"] = "DONE"
            orch_dag.save_state(root, s2)
            s3 = orch_dag.execute_dag(
                repo_root=root, dag=dag, cfg=cfg, task_runner=flaky_runner, auto_merge=False, resume=True
            )
            self.assertEqual(s3["tasks"]["T2"]["status"], "AWAITING_REVIEW")

            s3["tasks"]["T2"]["status"] = "DONE"
            orch_dag.save_state(root, s3)
            s4 = orch_dag.execute_dag(
                repo_root=root, dag=dag, cfg=cfg, task_runner=flaky_runner, auto_merge=False, resume=True
            )
            self.assertEqual(s4["tasks"]["T3"]["status"], "AWAITING_REVIEW")
            self.assertEqual(attempts, {"T1": 2, "T2": 1, "T3": 1})

            # 4) Verify CLI `cmd_dag` returns exit code 1 whenever any task remains BLOCKED (even with 0 FAILED)
            parser = codex_orch.build_parser()
            args = parser.parse_args(["dag", "--repo", str(root), "run", str(dag_toml), "--resume"])
            orig_exec = orch_dag.execute_dag
            try:
                orch_dag.execute_dag = lambda **_kw: {
                    "dag_name": "recovery",
                    "tasks": {
                        "T1": {"status": "DONE"},
                        "T2": {"status": "BLOCKED"},
                        "T3": {"status": "BLOCKED"},
                    },
                }
                rc = codex_orch.cmd_dag(args)
                self.assertEqual(rc, 1)
            finally:
                orch_dag.execute_dag = orig_exec

    def test_escalation_preflight_quota_guard_and_report(self) -> None:
        self.assertEqual(
            codex_orch.next_escalation_step("simple", orch_config.LATEST_SOL_MODEL, "xhigh"),
            ("medium", orch_config.LATEST_ASTRA_MODEL, "high", False),
        )
        self.assertEqual(
            codex_orch.next_escalation_step("hard", orch_config.LATEST_ASTRA_MODEL, "ultra"),
            ("hard", orch_config.LATEST_ASTRA_MODEL, "ultra", True),
        )
        allowed, eff, capped, _ = codex_orch.apply_quota_guard(
            {"status": "ok", "remaining_percent": 14.0, "limit_reached": False, "reset_in_seconds": 3600},
            effort="ultra",
        )
        self.assertTrue(allowed and capped and eff == "xhigh")

        with tempfile.TemporaryDirectory() as tmp:
            runs = Path(tmp)
            # `_dag` directory must be ignored by `collect_report`
            (runs / "_dag" / "demo").mkdir(parents=True)
            r1 = runs / "T1" / "run_01"
            r1.mkdir(parents=True)
            (r1 / "summary.json").write_text(
                json.dumps(
                    {
                        "ticket": "T1",
                        "model": "gpt-6.2-astra",
                        "effort": "high",
                        "escalated": True,
                        "duration_seconds": 60.0,
                        "timed_out": False,
                        "exit_code": 0,
                        "thread_id": "tid-1",
                        "usage": {"input_tokens": 2000, "cached_input_tokens": 1800, "output_tokens": 100},
                    }
                ),
                encoding="utf-8",
            )
            rep = codex_orch.collect_report(runs_dir=runs)
            self.assertEqual([r["ticket"] for r in rep["tickets"]], ["T1"])
            self.assertEqual(rep["tickets"][0]["escalations"], 1)
            self.assertIn("### By Model / Effort Profile", codex_orch.format_report_markdown(rep))

    def test_init_profiles_research_vs_hybrid_keep_research_lightweight(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            res_root = Path(tmp) / "research_proj"
            res_root.mkdir()
            r = codex_orch.init_repo(res_root, profile="research")
            self.assertEqual(r["profile"], "research")
            self.assertIn("docs/ai-orchestration/council/IDEA_TEMPLATE.md", r["created"])
            # Lightweight research profile must NOT create heavy software-engineering boilerplate
            self.assertNotIn("docs/ai-orchestration/BACKLOG.md", r["created"])
            self.assertNotIn("docs/ai-orchestration/tasks/TEMPLATE.md", r["created"])
            cfg = orch_config.load_project_config(res_root)
            self.assertEqual(orch_config.get_project_profile(cfg), "research")
            self.assertIn("Project Profile: `research`", (res_root / "GEMINI.md").read_text(encoding="utf-8"))

            hyb_root = Path(tmp) / "hybrid_proj"
            hyb_root.mkdir()
            h = codex_orch.init_repo(hyb_root, profile="hybrid", docs_dir="docs/custom-orch")
            self.assertEqual(h["profile"], "hybrid")
            self.assertEqual(h["docs_dir"], "docs/custom-orch")
            self.assertIn("docs/custom-orch/council/IDEA_TEMPLATE.md", h["created"])
            self.assertIn("docs/custom-orch/BACKLOG.md", h["created"])
            self.assertIn("docs/custom-orch", (hyb_root / "GEMINI.md").read_text(encoding="utf-8"))
            hyb_cfg = orch_config.load_project_config(hyb_root)
            paths = orch_config.get_docs_paths(hyb_root, hyb_cfg)
            self.assertEqual(paths["tasks_dir"], hyb_root / "docs" / "custom-orch" / "tasks")
            self.assertEqual(paths["council_dir"], hyb_root / "docs" / "custom-orch" / "council")
            # Default council report path uses custom council_dir & avoids same-day collision
            p1 = orch_council.default_council_report_path(hyb_root, hyb_cfg, "my-topic")
            self.assertEqual(p1.parent, paths["council_dir"])
            p1.parent.mkdir(parents=True, exist_ok=True)
            p1.write_text("first\n", encoding="utf-8")
            p2 = orch_council.default_council_report_path(hyb_root, hyb_cfg, "my-topic")
            self.assertTrue(p2.name.endswith("-my-topic-2.md"))

    def test_provider_adapter_commands_and_claude_reserved_protocol(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cwd = Path(tmp)
            cfg = orch_config.DEFAULT_CONFIG

            codex_cmd = orch_providers.build_readonly_cmd(
                "codex", cwd, cfg, model="gpt-6.2-astra", effort="high", last_msg_path=cwd / "out.md"
            )
            self.assertIn("--sandbox", codex_cmd)
            self.assertIn("read-only", codex_cmd)
            self.assertIn("gpt-6.2-astra", codex_cmd)

            claude_cmd = orch_providers.build_readonly_cmd(
                "claude",
                cwd,
                cfg,
                model="opus",
                effort="ultra",  # must normalize ultra -> max for Claude Code CLI
                system_prompt="Be harsh.",
            )
            self.assertEqual(claude_cmd[:4], ["claude", "-p", "--output-format", "json"])
            self.assertIn("--restricted", claude_cmd)
            self.assertIn("plan", claude_cmd)
            self.assertIn("--effort", claude_cmd)
            self.assertEqual(claude_cmd[claude_cmd.index("--effort") + 1], "max")
            self.assertIn("--system-prompt", claude_cmd)

            parsed_claude = orch_providers.parse_provider_output(
                "claude",
                json.dumps(
                    {
                        "result": "Verdict: PIVOT — missing baseline.",
                        "session_id": "claude-sess-42",
                        "is_error": False,
                        "usage": {
                            "input_tokens": 1200,
                            "cache_read_input_tokens": 800,
                            "output_tokens": 250,
                        },
                    }
                ),
            )
            self.assertEqual(parsed_claude["session_id"], "claude-sess-42")
            self.assertIn("PIVOT", parsed_claude["text"])
            self.assertEqual(parsed_claude["usage"]["cached_input_tokens"], 800)
            self.assertEqual(parsed_claude["errors"], [])

    def test_council_blind_round1_anonymized_round2_cap_and_report_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            cfg = orch_config.load_project_config(root)
            critics = orch_council.resolve_critics("codex:theory_critic,claude:reviewer2", cfg)

            seen_r1_prompts: list[str] = []
            seen_r1_sys: list[str] = []
            seen_r2_prompts: list[str] = []
            concurrent_peak = 0
            active = 0
            lock = threading.Lock()

            def fake_invoker(**kwargs: object) -> dict:
                nonlocal active, concurrent_peak
                tag = str(kwargs["tag"])
                prompt_text = str(kwargs["prompt_text"])
                sys_text = str(kwargs.get("system_prompt") or "")
                prov = str(kwargs["provider"])
                if tag.startswith("r1_"):
                    with lock:
                        active += 1
                        concurrent_peak = max(concurrent_peak, active)
                        seen_r1_prompts.append(prompt_text)
                        seen_r1_sys.append(sys_text)
                    time.sleep(0.06)
                    with lock:
                        active -= 1
                    # Divergent verdicts so Round 2 cross-exam triggers (no early stop)
                    verdict = "PIVOT" if prov == "codex" else "GO"
                    return {
                        "ok": True,
                        "provider": prov,
                        "exit_code": 0,
                        "duration_seconds": 0.06,
                        "timed_out": False,
                        "model": "mock-model",
                        "effort": "high",
                        "session_id": f"sess-{tag}",
                        "usage": {"input_tokens": 100, "cached_input_tokens": 0, "output_tokens": 50},
                        "errors": [],
                        "text": f"## Steelman\nStrong case.\n\nCritique from {tag}.\nVerdict: {verdict}",
                    }
                seen_r2_prompts.append(prompt_text)
                return {
                    "ok": True,
                    "provider": prov,
                    "exit_code": 0,
                    "duration_seconds": 0.04,
                    "timed_out": False,
                    "model": "mock-model",
                    "effort": "high",
                    "session_id": f"sess-{tag}",
                    "usage": {"input_tokens": 120, "cached_input_tokens": 0, "output_tokens": 60},
                    "errors": [],
                    "text": f"Rebuttal from {tag}: HELD_FIRM.\nVerdict: PIVOT",
                }

            save_path = root / "docs" / "council" / "test-minutes.md"
            north_star = "Keep latency under 50ms while handling OOD shift without retraining."
            session = orch_council.run_council(
                repo_root=root,
                topic="ood-routing",
                pitch="We propose dynamic routing for OOD tasks.",
                evidence="Baseline paper X (2025) achieves 84%.",
                north_star=north_star,
                cfg=cfg,
                mode="decision",
                critics=critics,
                rounds=5,  # must be hard-capped at 2
                anonymize_peers=True,
                save_to=save_path,
                invoker=fake_invoker,
            )
            self.assertTrue(session["ok"])
            self.assertEqual(session["rounds_executed"], 2)
            self.assertFalse(session["early_stopped"])
            self.assertGreaterEqual(concurrent_peak, 2)
            self.assertTrue(save_path.is_file())
            self.assertTrue(Path(session["minutes_path"]).is_file())
            self.assertEqual(session["decision_card_path"], session["minutes_path"])

            # Verify Steelman-first guardrail & North Star anchor propagated to both rounds
            self.assertTrue(all("STEELMAN FIRST" in s for s in seen_r1_sys))
            self.assertTrue(all(north_star in p for p in seen_r1_prompts))
            self.assertTrue(all(north_star in p for p in seen_r2_prompts))

            # Verify Round 2 anonymized shuffled peer headers (no raw provider names leaked)
            self.assertEqual(len(seen_r2_prompts), 2)
            for p_text in seen_r2_prompts:
                self.assertIn("### Peer #1", p_text)
                self.assertNotIn("(claude/", p_text)
                self.assertNotIn("(codex/", p_text)

            # Verify human-readable minutes structure: Drift Check, Mermaid, Contention Matrix, Minority Report, ADR
            minutes_body = save_path.read_text(encoding="utf-8")
            self.assertIn("核心目标锚点与防跑偏检查", minutes_body)
            self.assertIn(north_star, minutes_body)
            self.assertIn("```mermaid", minutes_body)
            self.assertIn("核心关注点与争论焦点矩阵", minutes_body)
            self.assertIn("未被反驳的少数派保留意见", minutes_body)
            self.assertIn("立场演变与防奉承审计", minutes_body)
            self.assertIn("Revisit Triggers", minutes_body)
            self.assertIn("<details>", minutes_body)
            self.assertIn("`PIVOT`", minutes_body)

            # Verify profile-aware auto mode resolution & verdict extraction
            self.assertEqual(
                orch_council.resolve_council_mode(None, {"project": {"profile": "engineering"}, "council": {"default_mode": "auto"}}),
                "architecture",
            )
            self.assertEqual(
                orch_council.resolve_council_mode(None, {"project": {"profile": "research"}, "council": {"default_mode": "auto"}}),
                "research",
            )
            self.assertEqual(
                orch_council.resolve_council_mode(None, {"project": {"profile": "hybrid"}, "council": {"default_mode": "auto"}}),
                "decision",
            )
            self.assertEqual(orch_council.resolve_council_mode("debug", cfg), "debug")
            self.assertEqual(orch_council.extract_verdict("Conclusion\nVerdict: NEED_INFO"), "NEED_INFO")

            # Verify `collect_report` ignores `_council`
            rep = codex_orch.collect_report(runs_dir=root / ".agent_runs")
            self.assertEqual(rep["tickets"], [])

    def test_council_early_stop_and_human_steering_pause_continue(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            cfg = orch_config.load_project_config(root)
            critics = orch_council.resolve_critics("codex:reviewer2,codex:premortem", cfg)

            # 1) Unanimous Round 1 verdict triggers automatic Early Stopping (skips Round 2)
            calls: list[str] = []

            def unanimous_invoker(**kwargs: object) -> dict:
                calls.append(str(kwargs["tag"]))
                return {
                    "ok": True,
                    "provider": str(kwargs["provider"]),
                    "exit_code": 0,
                    "duration_seconds": 0.01,
                    "timed_out": False,
                    "model": "mock",
                    "effort": "high",
                    "session_id": "s1",
                    "usage": {"input_tokens": 10, "cached_input_tokens": 0, "output_tokens": 10},
                    "errors": [],
                    "text": "## Steelman\nClear.\n\nFatal flaw.\nVerdict: KILL",
                }

            s_es = orch_council.run_council(
                repo_root=root,
                topic="early-stop-check",
                pitch="Bad idea.",
                cfg=cfg,
                mode="research",
                critics=critics,
                rounds=2,
                early_stop=True,
                invoker=unanimous_invoker,
            )
            self.assertTrue(s_es["early_stopped"])
            self.assertEqual(s_es["rounds_executed"], 1)
            self.assertEqual(len(calls), 2)
            self.assertIn("自动早停", Path(s_es["minutes_path"]).read_text(encoding="utf-8"))

            # 2) Co-STORM pause_after_r1 -> Human Moderator steering -> continue_council Round 2
            r2_received_prompts: list[str] = []
            r1_sys_seen: list[str] = []

            def steering_invoker(**kwargs: object) -> dict:
                tag = str(kwargs["tag"])
                if tag.startswith("r1_"):
                    r1_sys_seen.append(str(kwargs.get("system_prompt") or ""))
                else:
                    r2_received_prompts.append(str(kwargs["prompt_text"]))
                return {
                    "ok": True,
                    "provider": str(kwargs["provider"]),
                    "exit_code": 0,
                    "duration_seconds": 0.01,
                    "timed_out": False,
                    "model": "mock",
                    "effort": "high",
                    "session_id": tag,
                    "usage": {"input_tokens": 10, "cached_input_tokens": 0, "output_tokens": 10},
                    "errors": [],
                    "text": f"## Steelman\nUnderstood.\n\nReply {tag}.\nVerdict: PIVOT",
                }

            save_md = root / "docs" / "council" / "steered.md"
            s_paused = orch_council.run_council(
                repo_root=root,
                topic="steered-arch",
                pitch="Switch to SQLite.",
                north_star="Single-node local durability.",
                cfg=cfg,
                mode="architecture",
                critics=critics,
                rounds=2,
                pause_after_r1=True,
                save_to=save_md,
                invoker=steering_invoker,
            )
            self.assertEqual(s_paused["status"], "PAUSED_AFTER_R1")
            self.assertEqual(s_paused["rounds_executed"], 1)
            self.assertTrue(any("Premortem Risk Analyst" in s for s in r1_sys_seen))
            self.assertIn("等待人类中途纠偏", save_md.read_text(encoding="utf-8"))

            steer_msg = "Ignore multi-node sharding; focus strictly on crash recovery."
            s_done = orch_council.continue_council(
                repo_root=root,
                session_ref="latest",
                cfg=cfg,
                steer=steer_msg,
                invoker=steering_invoker,
            )
            self.assertEqual(s_done["status"], "COMPLETED")
            self.assertEqual(s_done["rounds_executed"], 2)
            self.assertEqual(len(r2_received_prompts), 2)
            self.assertTrue(all(steer_msg in p for p in r2_received_prompts))
            final_md = save_md.read_text(encoding="utf-8")
            self.assertIn(steer_msg, final_md)
            self.assertIn("Round 2 交叉质询", final_md)
            self.assertIn("(high)", final_md)

    def test_council_tier_and_effort_routing_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = orch_config.load_project_config(Path(tmp))

            # 1) Research mode defaults to hard (latest gpt-*-astra / xhigh); architecture defaults to medium (high)
            c_res = orch_council.resolve_critics("codex:reviewer2", cfg, mode="research")
            self.assertEqual((c_res[0]["model"], c_res[0]["effort"]), (orch_config.LATEST_ASTRA_MODEL, "xhigh"))

            c_arch = orch_council.resolve_critics("codex:architect", cfg, mode="architecture")
            self.assertEqual((c_arch[0]["model"], c_arch[0]["effort"]), (orch_config.LATEST_ASTRA_MODEL, "high"))

            # 1b) Dynamic auto-astra & auto-sol discovery + next-gen flagship forward fallback
            fake_cache = Path(tmp) / "models_cache.json"
            fake_cache.write_text(
                json.dumps(
                    {
                        "models": [
                            {"slug": "gpt-6-astra", "visibility": "list"},
                            {"slug": "gpt-6.2-astra", "visibility": "list"},
                            {"slug": "gpt-6.3-astra", "visibility": "list"},
                            {"slug": "gpt-6.10-astra", "visibility": "list"},
                            {"slug": "gpt-9.9-astra", "visibility": "hide"},
                            {"slug": "gpt-6.2-sol", "visibility": "list"},
                            {"slug": "gpt-6.4-sol", "visibility": "list"},
                            {"slug": "gpt-9.9-sol", "visibility": "hide"},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            self.assertEqual(orch_config.detect_latest_astra_model(fake_cache), "gpt-6.10-astra")
            self.assertEqual(orch_config.detect_latest_sol_model(fake_cache), "gpt-6.4-sol")
            (Path(tmp) / "codex-orch.toml").write_text(
                '[tiers.simple]\nmodel = "auto-sol"\neffort = "xhigh"\n'
                '[tiers.medium]\nmodel = "auto-astra"\neffort = "high"\n',
                encoding="utf-8",
            )
            auto_cfg = orch_config.load_project_config(Path(tmp), models_cache_path=fake_cache)
            self.assertEqual(auto_cfg["tiers"]["simple"]["model"], "gpt-6.4-sol")
            self.assertEqual(auto_cfg["tiers"]["medium"]["model"], "gpt-6.10-astra")
            self.assertEqual(auto_cfg["providers"]["codex"]["default_model"], "gpt-6.10-astra")

            nextgen_cache = Path(tmp) / "nextgen_cache.json"
            nextgen_cache.write_text(
                json.dumps(
                    {
                        "models": [
                            {"slug": "gpt-6.3-astra", "visibility": "list"},
                            {"slug": "gpt-7.0-sol", "visibility": "list"},
                            {"slug": "gpt-7.0-luna", "visibility": "list"},
                            {"slug": "gpt-7.0-zenith", "visibility": "list"},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            self.assertEqual(orch_config.detect_latest_astra_model(nextgen_cache), "gpt-7.0-zenith")
            self.assertEqual(orch_config.detect_latest_sol_model(nextgen_cache), "gpt-7.0-sol")

            # 2) --tier simple routes codex -> latest sol(xhigh), WITHOUT overwriting claude's model!
            c_mix = orch_council.resolve_critics(
                "codex:reviewer2,claude:product_critic",
                cfg,
                mode="decision",
                tier="simple",
                effort="max",
            )
            self.assertEqual((c_mix[0]["model"], c_mix[0]["effort"]), (orch_config.LATEST_SOL_MODEL, "max"))
            self.assertEqual((c_mix[1]["model"], c_mix[1]["effort"]), ("opus", "max"))

            # 3) Per-critic explicit model:effort beats --tier and --effort
            c_exp = orch_council.resolve_critics(
                "codex:reviewer2:gpt-6.2-astra:ultra",
                cfg,
                mode="research",
                tier="simple",
                effort="medium",
            )
            self.assertEqual((c_exp[0]["model"], c_exp[0]["effort"]), ("gpt-6.2-astra", "ultra"))


class WorktreeInvariantTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        _init_git_repo(self.root)
        self.cfg = orch_config.load_project_config(self.root)
        self.cfg["worktree"]["base_ref"] = "main"

    def worktree(self, ticket: str, branch: str | None = None) -> Path:
        info = orch_worktree.ensure_worktree(self.root, ticket, self.cfg, branch=branch)
        return Path(info["worktree_path"])

    def dag(self) -> dict:
        path = self.root / "dag.json"
        path.write_text(json.dumps({
            "dag": {"auto_checkpoint": False},
            "tasks": [{"id": "parent", "branch": "custom-parent"},
                      {"id": "child", "depends_on": ["parent"]}],
        }))
        return orch_dag.load_dag_spec(path)

    def test_empty_verify_status_branch_diff_and_strict_checkpoint(self) -> None:
        wt = self.worktree("T1")
        (wt / "change.txt").write_text("change")
        orch_worktree.create_checkpoint_commit(wt, "T1")
        report = orch_worktree.run_verify_gates(self.root, wt, self.cfg)
        self.assertEqual(report["status"], "SKIPPED")
        self.assertIsNone(report["passed"])
        self.assertIn("**SKIPPED** (0/0)", orch_worktree.format_verify_markdown(report))
        self.assertEqual(report["head_commit"], orch_worktree.head_commit(wt))
        self.assertIn("change.txt", report["git_branch_diff_stat"])
        self.assertEqual(report["git_diff_stat"], "")
        for ref in ("HEAD", "nonexistent-base"):
            self.cfg["worktree"]["base_ref"] = ref
            self.assertEqual(orch_worktree.run_verify_gates(self.root, wt, self.cfg)["git_branch_diff_stat"], "")

        (wt / "next.txt").write_text("next")
        args = ["verify", "--ticket", "T1", "--repo", str(self.root), "--checkpoint"]
        parser = codex_orch.build_parser()
        with redirect_stdout(io.StringIO()):
            self.assertEqual(codex_orch.cmd_verify(parser.parse_args([*args, "--strict"])), 1)
            self.assertEqual(orch_worktree.head_commit(wt), report["head_commit"])
            self.assertEqual(codex_orch.cmd_verify(parser.parse_args(args)), 0)
        self.assertNotEqual(orch_worktree.head_commit(wt), report["head_commit"])
        self.assertEqual(orch_worktree.is_working_tree_clean(wt), (True, ""))

    def test_run_summary_and_exit_status_for_skipped_passed_failed_gates(self) -> None:
        args = codex_orch.build_parser().parse_args([
            "run", "--repo", str(self.root), "--ticket", "T", "--prompt", "test",
            "--verify", "--skip-preflight",
        ])
        # Replace only the external model command. Exercise the real gates and Git telemetry
        # even on headless CI runners where `codex` is not installed (`resolve_provider_binary` -> None).
        with (
            patch.object(orch_providers, "resolve_provider_binary", return_value=None),
            patch.object(codex_orch, "build_codex_cmd", return_value=[sys.executable, "-c", "pass"]),
        ):
            for cmd, status, passed, rc in [
                (None, "SKIPPED", None, 0), ("exit 0", "PASS", True, 0), ("exit 1", "FAIL", False, 1),
            ]:
                with self.subTest(status=status), redirect_stdout(io.StringIO()) as output:
                    config = "[gates]\n" + (f'check = "{cmd}"\n' if cmd else "")
                    (self.root / "codex-orch.toml").write_text(config)
                    self.assertEqual(codex_orch.run_codex(args), rc)
                    summary = json.loads(output.getvalue())
                    self.assertEqual(summary["verify_status"], status)
                    self.assertIs(summary["verify_passed"], passed)

    def test_dirty_auto_merge_blocks_child(self) -> None:
        initial = orch_worktree.head_commit(self.root)
        calls = []

        def runner(task, wt):
            calls.append(task["id"])
            (wt / "result").write_text("uncommitted")
            return {"ok": True}

        state = orch_dag.execute_dag(repo_root=self.root, dag=self.dag(), cfg=self.cfg,
                                     task_runner=runner, auto_merge=True)
        parent = state["tasks"]["parent"]
        self.assertEqual(calls, ["parent"])
        self.assertEqual(parent["status"], "FAILED")
        self.assertIn("uncommitted changes", parent["error"])
        self.assertIs(parent["dirty_after"], True)
        self.assertEqual(parent["head_commit"], initial)
        self.assertNotIn("merge", parent)
        self.assertEqual(state["tasks"]["child"]["status"], "BLOCKED")
        self.assertEqual(orch_worktree.head_commit(self.root), initial)

    def test_stale_child_rejected_before_worker_runs(self) -> None:
        child = self.worktree("child")
        calls = []

        def runner(task, wt):
            calls.append(task["id"])
            (wt / "result").write_text("done")
            orch_worktree.create_checkpoint_commit(wt, task["id"])
            return {"ok": True}

        state = orch_dag.execute_dag(repo_root=self.root, dag=self.dag(), cfg=self.cfg,
                                     task_runner=runner, auto_merge=True)
        parent = state["tasks"]["parent"]
        sha = parent["head_commit"]
        self.assertEqual(parent["status"], "DONE")
        self.assertEqual(parent["merge"]["merged_head"], sha)
        self.assertTrue(orch_worktree.is_ancestor(self.root, sha))
        self.assertFalse(orch_worktree.is_ancestor(child, sha))
        self.assertEqual(calls, ["parent"])
        self.assertEqual(state["tasks"]["child"]["status"], "FAILED")
        self.assertIn(sha, state["tasks"]["child"]["error"])

    def test_reused_worktree_requires_current_base_even_without_dependencies(self) -> None:
        self.worktree("parent", "custom-parent")
        subprocess.run(["git", "commit", "--allow-empty", "-qm", "advance main"], cwd=self.root, check=True)
        runner = Mock()
        state = orch_dag.execute_dag(repo_root=self.root, dag=self.dag(), cfg=self.cfg, task_runner=runner)
        self.assertEqual(state["tasks"]["parent"]["status"], "FAILED")
        self.assertIn(orch_worktree.head_commit(self.root), state["tasks"]["parent"]["error"])
        runner.assert_not_called()

    def test_new_worktree_on_old_branch_checks_legacy_dependency_state(self) -> None:
        dag = self.dag()
        subprocess.run(["git", "branch", "feat/child"], cwd=self.root, check=True)
        subprocess.run(["git", "commit", "--allow-empty", "-qm", "parent"], cwd=self.root, check=True)
        head = orch_worktree.head_commit(self.root)
        for metadata in ({"merge": {"commit": head[:12]}}, {"merge": {}, "head_commit": head}, {"head_commit": head}):
            with self.subTest(metadata=metadata):
                state = orch_dag.load_or_init_state(self.root, dag, reset=True)
                state["tasks"]["parent"] = {"status": "DONE", **metadata}
                orch_dag.save_state(self.root, state)
                runner = Mock()
                state = orch_dag.execute_dag(repo_root=self.root, dag=dag, cfg=self.cfg, task_runner=runner, resume=True)
                self.assertEqual(state["tasks"]["child"]["status"], "FAILED")
                self.assertIn(head[:12], state["tasks"]["child"]["error"])
                runner.assert_not_called()
                orch_worktree.remove_worktree(self.root, "child", self.cfg)

    def test_mark_done_checks_dirty_worktree_and_uses_configured_branch(self) -> None:
        dag = self.dag()
        wt = self.worktree("parent", "custom-parent")
        (wt / "result").write_text("review me")
        args = codex_orch.build_parser().parse_args([
            "dag", "--repo", str(self.root), "mark-done", dag["dag_path"], "--task", "parent", "--merge",
        ])
        with redirect_stderr(io.StringIO()) as err:
            self.assertEqual(codex_orch.cmd_dag(args), 1)
        self.assertIn("uncommitted changes", err.getvalue())
        self.assertEqual(orch_dag.load_or_init_state(self.root, dag)["tasks"]["parent"]["status"], "PENDING")
        orch_worktree.create_checkpoint_commit(wt, "parent")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(codex_orch.cmd_dag(args), 0)
        self.assertEqual((self.root / "result").read_text(), "review me")


class CouncilInvariantTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.cfg = orch_config.load_project_config(self.root)
        self.critics = orch_council.resolve_critics("codex:architect,codex:premortem", self.cfg)

    @staticmethod
    def critique(**kwargs) -> dict:
        return {"ok": True, "duration_seconds": 1.2, "text": f"Reply to {kwargs['tag']}\nVerdict: GO"}

    def open_session(self, **options) -> dict:
        args = dict(repo_root=self.root, cfg=self.cfg, critics=self.critics, rounds=2,
                    topic="review", pitch="proposal", evidence="sample measurement", invoker=self.critique)
        return orch_council.run_council(**(args | options))

    def test_degraded_panel_go_still_cross_examines_successful_critics(self) -> None:
        critics = [*self.critics, orch_council.parse_critic_spec("codex:debugger", idx=2)]

        def invoker(**kwargs):
            if kwargs["tag"] == f"r1_{critics[-1]['id']}":
                return {"ok": False, "timed_out": True, "errors": ["timeout"], "text": ""}
            return self.critique(**kwargs)

        session = self.open_session(critics=critics, invoker=invoker)
        self.assertFalse(session["early_stopped"])
        self.assertEqual(session["rounds_executed"], 2)
        self.assertEqual(set(session["rounds"]["round_2"]), {c["id"] for c in self.critics})
        minutes = Path(session["minutes_path"]).read_text()
        self.assertIn("2/3", minutes)
        self.assertIn("R2 状态 | R2 结论 | R2 耗时", minutes)
        self.assertIn("| OK | `GO` | 1.2s | OK | `GO` | 1.2s |", minutes)

    def test_early_stop_only_for_decisive_full_panel(self) -> None:
        for verdict in ("GO", "KILL", "PIVOT", "NEED_INFO"):
            with self.subTest(verdict=verdict):
                results = {c["id"]: {"verdict": verdict} for c in self.critics}
                stop, reason = orch_council.should_early_stop(results, self.critics, total_requested=2)
                if verdict in ("GO", "KILL"):
                    self.assertTrue(stop)
                    self.assertIn("2/2 requested critics", reason)
                else:
                    self.assertEqual((stop, reason), (False, None))

    def test_peer_files_outside_repo_until_both_rounds_finish(self) -> None:
        fast = self.critics[0]["id"]
        fast_transcript_written = threading.Event()
        original_write = Path.write_text

        def signal_after_write(path, *args, **kwargs):
            result = original_write(path, *args, **kwargs)
            if path.name == f"round1_{fast}.md":
                fast_transcript_written.set()
            return result

        def invoker(**kwargs):
            tag = kwargs["tag"]
            self.assertEqual(kwargs["cwd"], self.root)
            staging = kwargs["artifact_dir"]
            self.assertFalse(staging.resolve().is_relative_to(self.root))
            if tag.startswith("r1_") and tag != f"r1_{fast}":
                self.assertTrue(fast_transcript_written.wait(timeout=5))
                self.assertTrue((staging / f"round1_{fast}.md").is_file())
            self.assertFalse((self.root / ".agent_runs" / "_council").exists())
            self.assertEqual(list(self.root.rglob("*_raw_stdout.log")), [])
            (staging / f"{tag}_raw_stdout.log").write_text(tag)
            if tag.startswith("r2_"):
                self.assertIn("sample measurement", kwargs["prompt_text"])
                self.assertNotIn("STEELMAN FIRST", kwargs["system_prompt"])
            return self.critique(**kwargs)

        with patch.object(Path, "write_text", signal_after_write), patch.object(tempfile, "tempdir", str(self.root)):
            session = self.open_session(invoker=invoker, early_stop=False)
        archive = Path(session["session_dir"])
        for i in (1, 2):
            for c in self.critics:
                self.assertTrue((archive / f"round{i}_{c['id']}.md").is_file())
                self.assertTrue((archive / f"r{i}_{c['id']}_raw_stdout.log").is_file())

    def test_disabled_provider_rejected_before_lookup_or_any_critic_launch(self) -> None:
        with patch.object(orch_providers.shutil, "which") as which, patch.object(subprocess, "run") as run:
            result = orch_providers.invoke_readonly_provider("claude", "prompt", self.root, orch_config.DEFAULT_CONFIG)
            self.assertFalse(result["ok"])
            self.assertEqual((result["exit_code"], result["text"]), (2, ""))
            self.assertIn("[providers.claude]", result["errors"][0])
            which.assert_not_called()
            run.assert_not_called()
        args = codex_orch.build_parser().parse_args([
            "council", "--repo", str(self.root), "--topic", "test", "--pitch", "idea",
            "--critics", "codex:architect,claude:premortem",
        ])
        with patch.object(orch_providers, "invoke_readonly_provider") as invoke, redirect_stderr(io.StringIO()) as err:
            self.assertEqual(codex_orch.cmd_council(args), 2)
        self.assertIn("[providers.claude]", err.getvalue())
        invoke.assert_not_called()

    def test_provider_ephemeral_failed_turn_and_env_expansion(self) -> None:
        self.assertIn("--ephemeral", orch_providers.build_readonly_cmd("codex", self.root, self.cfg))
        failure = json.dumps({"type": "turn.failed", "error": "interrupted"})
        self.assertEqual(orch_providers.parse_provider_output("codex", failure)["errors"], ["interrupted"])
        self.cfg["env"] = {"DATA_ROOT": "~/$COUNCIL_DATA"}
        proc = subprocess.CompletedProcess([], 1, stdout=failure, stderr="")
        with (patch.dict(os.environ, {"COUNCIL_DATA": "data"}),
              patch.object(orch_providers.shutil, "which", return_value="codex"),
              patch.object(subprocess, "run", return_value=proc) as run):
            result = orch_providers.invoke_readonly_provider("codex", "prompt", self.root, self.cfg)
        self.assertEqual(run.call_args.kwargs["env"]["DATA_ROOT"], str(Path.home() / "data"))
        self.assertFalse(result["ok"])

    def test_continuation_preserves_independent_chair_edits_and_refreshes_evidence(self) -> None:
        dest = self.root / "archived.md"
        session = self.open_session(pause_after_r1=True, save_to=dest)
        local = Path(session["minutes_path"])
        start = orch_council.CHAIR_SYNTHESIS_START.encode()
        end = orch_council.CHAIR_SYNTHESIS_END.encode()
        panel_heading = "### 审稿席位速览（Panel Verdicts）".encode()
        fields = {
            "方向偏离自检（Drift Check）": "未偏离核心目标",
            "Steelman 理解核对": "准确复述了约束",
            "跑偏/越界提示": "已隔离无关讨论",
        }
        edits = {}
        for path in (local, dest):
            header, remainder = path.read_bytes().split(start)
            chair, transcripts = remainder.split(end)
            self.assertIn(panel_heading, header)
            self.assertNotIn("R2 耗时".encode(), header)
            self.assertIn("## 1. 核心目标锚点与防跑偏检查".encode(), chair)
            self.assertIn("## 2. 30 秒决策摘要".encode(), chair)
            self.assertEqual(hashlib.sha256(chair).hexdigest(), session["generated_chair_hash"])
            edits[path] = chair
            for label, note in fields.items():
                prefix = f"- **{label}**: ".encode()
                self.assertNotIn(prefix, header)
                field = next(line for line in chair.splitlines() if line.startswith(prefix))
                replacement = prefix + f"{note}（{path.name}）  ".encode()
                edits[path] = edits[path].replace(field, replacement, 1)
            edits[path] = edits[path].replace(b"\n", b"\r\n")
            path.write_bytes(header + start + edits[path] + end + transcripts)

        (local.parent / "evidence.md").write_text("updated measurement")

        def invoker(**kwargs):
            self.assertEqual(kwargs["cwd"], self.root)
            self.assertFalse(kwargs["artifact_dir"].resolve().is_relative_to(self.root))
            self.assertEqual(list(local.parent.glob("round2_*.md")), [])
            self.assertIn("## Grounding Evidence & Context (Shared Reference)\nupdated measurement", kwargs["prompt_text"])
            self.assertNotIn("STEELMAN FIRST", kwargs["system_prompt"])
            return self.critique(**kwargs)

        orch_council.continue_council(repo_root=self.root, session_ref="latest", cfg=self.cfg,
                                      steer="measure latency", invoker=invoker)
        for path in (local, dest):
            header, remainder = path.read_bytes().split(start)
            chair, transcripts = remainder.split(end)
            self.assertEqual(chair, edits[path])
            self.assertIn("**人类中途纠偏指令（Round 1 -> Round 2 Steering）**: measure latency".encode(), header)
            self.assertIn(panel_heading, header)
            self.assertIn("R2 状态 | R2 结论 | R2 耗时".encode(), header)
            self.assertIn(b"| OK | `GO` | 1.2s | OK | `GO` | 1.2s |", header)
            self.assertIn("## 7. 完整原始发言存档（按需展开）".encode(), transcripts)
            for c in self.critics:
                self.assertIn(f"Reply to r2_{c['id']}".encode(), transcripts)

    def test_completed_session_guard_force_and_no_save(self) -> None:
        dest = self.root / "archived.md"
        session = self.open_session(save_to=dest)
        archive = dest.read_bytes()
        invoker = Mock(side_effect=self.critique)
        args = dict(repo_root=self.root, session_ref=session["session_id"], cfg=self.cfg, invoker=invoker)
        # The full panel reached GO in Round 1. COMPLETED alone must guard this session.
        self.assertNotIn("round_2", session["rounds"])
        with self.assertRaisesRegex(ValueError, "force"):
            orch_council.continue_council(**args)
        invoker.assert_not_called()
        cli = codex_orch.build_parser().parse_args([
            "council", "--repo", str(self.root), "--continue-session", session["session_id"],
            "--force", "--no-save", "--steer", "rerun", "--format", "json",
        ])
        with patch.object(orch_providers, "invoke_readonly_provider", invoker), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(codex_orch.cmd_council(cli), 0)
        done = json.loads(out.getvalue())
        self.assertEqual(invoker.call_count, 2)
        self.assertEqual(dest.read_bytes(), archive)
        self.assertIn("rerun", Path(done["minutes_path"]).read_text())
        # A legacy/inconsistent status must not bypass an existing Round 2.
        done["status"] = "PAUSED_AFTER_R1"
        (Path(done["session_dir"]) / "session.json").write_text(json.dumps(done))
        invoker.reset_mock()
        with self.assertRaisesRegex(ValueError, "force"):
            orch_council.continue_council(**args)
        invoker.assert_not_called()

    def test_legacy_minutes_keep_human_text_and_append_update(self) -> None:
        dest = self.root / "legacy.md"
        session = self.open_session(save_to=dest, pause_after_r1=True)
        legacy = "旧版会议纪要\r\nHuman decision  \r\n".encode()
        dest.write_bytes(legacy)
        local = Path(session["minutes_path"])
        start = orch_council.CHAIR_SYNTHESIS_START.encode()
        end = orch_council.CHAIR_SYNTHESIS_END.encode()
        drift_fields = (
            "- **方向偏离自检（Drift Check）**: 审核通过  \r\n"
            "- **Steelman 理解核对**: 目标与提案一致  \r\n"
            "- **跑偏/越界提示**: 无\r\n\r\n"
        ).encode()
        old_chair = "\r\n\r\n- **主席综合建议**: 继续验证  \r\n\r\n".encode()
        local.write_bytes(
            "# Council 会议纪要\r\n\r\n".encode() + drift_fields
            + "## 2. 30 秒决策摘要（Executive Brief）\r\n\r\n".encode()
            + b"| R1 |\r\n\r\n" + start + old_chair + end
        )
        orch_council.continue_council(repo_root=self.root, session_ref=session["session_id"],
                                      cfg=self.cfg, invoker=self.critique)
        header, remainder = local.read_bytes().split(start)
        chair, _ = remainder.split(end)
        self.assertNotIn(drift_fields, header)
        self.assertIn("R2 耗时".encode(), header)
        self.assertIn(drift_fields, chair)
        self.assertTrue(chair.endswith(old_chair))
        updated = dest.read_bytes()
        self.assertTrue(updated.startswith(legacy))
        self.assertIn("## Round 2 增量更新".encode(), updated)
        self.assertIn("R2 耗时".encode(), updated)
        self.assertIn(b"Reply to r2_", updated)


class SkillContractTests(unittest.TestCase):
    def test_profile_review_and_council_scratch_guidance(self) -> None:
        skill = Path(__file__).resolve().parents[1]
        rules = ["GEMINI_RULE_TEMPLATE.md", "GEMINI_RULE_RESEARCH_TEMPLATE.md", "GEMINI_RULE_HYBRID_TEMPLATE.md"]
        for path in [skill / "SKILL.md", *(skill / "resources" / rule for rule in rules)]:
            with self.subTest(path=path.name):
                guide = path.read_text()
                self.assertRegex(guide, r"git diff <base(?:_ref)?>\.\.\.HEAD")
                self.assertIn("--checkpoint", guide)
        profiles = (skill / "SKILL.md").read_text().split("### Profile Behavior")[1].split("## Step 2")[0]
        for term in ("engineering", "research", "hybrid", "new-task", "BACKLOG.md", "REVIEW_LOG.md",
                     "Scientific Integrity Review"):
            self.assertIn(term, profiles)
        council = (skill.parent / "ai-council" / "SKILL.md").read_text()
        self.assertIn("--pitch-file /tmp/pitch.md --evidence-file /tmp/evidence.md", council)
        self.assertIn("scratch directory", council)


class ConfigConsistencyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.config_path = self.root / "codex-orch.toml"
        self.parser = codex_orch.build_parser()

    def _run_args(self, command: str, *options: str):
        return self.parser.parse_args([
            command, "--repo", str(self.root), "--ticket", "T1", "--prompt", "review", *options,
        ])

    def _write_prior_run(self, tier: str, model: str, effort: str) -> Path:
        runs_dir = self.root / ".agent_runs"
        run = runs_dir / "T1" / "run_01"
        run.mkdir(parents=True)
        (run / "summary.json").write_text(
            json.dumps({"tier": tier, "model": model, "effort": effort, "thread_id": "prior", "exit_code": 0}),
            encoding="utf-8",
        )
        return runs_dir

    def test_configured_tiers_drive_escalation_and_preview(self) -> None:
        self.config_path.write_text(
            '[tiers.simple]\nmodel = "custom-sol"\neffort = "low"\n'
            '[tiers.medium]\nmodel = "custom-astra"\neffort = "high"\n'
            '[tiers.hard]\nmodel = "custom-astra"\neffort = "high"\n',
            encoding="utf-8",
        )
        presets = orch_config.get_tier_presets(orch_config.load_project_config(self.root))
        self.assertEqual(
            codex_orch.build_escalation_ladder(presets),
            (
                ("simple", "custom-sol", "low"),
                ("medium", "custom-astra", "high"),
                ("hard", "custom-astra", "high"),
                ("hard", "custom-astra", "xhigh"),
                ("hard", "custom-astra", "max"),
                ("hard", "custom-astra", "ultra"),
            ),
        )
        for defaults in (None, {}, codex_orch.TIER_PRESETS):
            self.assertEqual(codex_orch.build_escalation_ladder(defaults), codex_orch.ESCALATION_LADDER)
        partial = codex_orch.build_escalation_ladder({"hard": ("custom-astra", "max")})
        self.assertEqual(partial[:2], codex_orch.ESCALATION_LADDER[:2])
        self.assertEqual(partial[2:], (("hard", "custom-astra", "max"), ("hard", "custom-astra", "ultra")))

        self.assertEqual(
            codex_orch.next_escalation_step(None, "old-model", "low", presets=presets),
            ("hard", "custom-astra", "high", False),
        )
        self.assertEqual(
            codex_orch.next_escalation_step("hard", "custom-astra", "high", presets=presets),
            ("hard", "custom-astra", "xhigh", False),
        )
        runs_dir = self._write_prior_run("hard", "custom-astra", "high")
        plan = codex_orch.plan_escalation("T1", runs_dir, presets=presets)
        self.assertEqual(plan["target"], {
            "tier": "hard", "model": "custom-astra", "effort": "xhigh", "at_ceiling": False,
        })
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(codex_orch.cmd_escalate(self._run_args("escalate", "--dry-run")), 0)
        self.assertEqual(json.loads(output.getvalue()), plan)

    def test_council_round_limit_matches_preview(self) -> None:
        self.assertEqual(orch_council.resolve_max_rounds({}), 2)
        self.assertEqual(orch_council.resolve_max_rounds({"council": {"max_rounds": ""}}), 2)
        self.assertEqual(orch_council.resolve_max_rounds({"council": {"max_rounds": 0}}), 1)
        for limit, requested, expected in ((1, 2, 1), (99, 99, 2)):
            with self.subTest(limit=limit):
                self.config_path.write_text(f"[council]\nmax_rounds = {limit}\n", encoding="utf-8")
                cfg = orch_config.load_project_config(self.root)
                critics = orch_council.resolve_critics("codex:architect,codex:premortem", cfg)
                invoker = Mock(return_value={"ok": True, "text": "Verdict: NEED_INFO"})
                session = orch_council.run_council(
                    repo_root=self.root, topic="review", pitch="proposal", cfg=cfg, critics=critics,
                    rounds=requested, early_stop=False, invoker=invoker,
                )
                self.assertEqual(session["rounds_executed"], expected)
                self.assertEqual(invoker.call_count, expected * len(critics))
                args = self.parser.parse_args([
                    "council", "--repo", str(self.root), "--topic", "review", "--pitch", "proposal",
                    "--rounds", str(requested), "--dry-run",
                ])
                with redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(codex_orch.cmd_council(args), 0)
                self.assertEqual(json.loads(output.getvalue())["rounds"], expected)

    def _git(self, *args: str) -> str:
        result = subprocess.run(
            ["git", *args], cwd=self.root, check=True, capture_output=True, text=True,
        )
        return result.stdout.strip()

    def _prepare_merge(self, filename: str) -> Path:
        _init_git_repo(self.root)
        cfg = orch_config.load_project_config(self.root)
        worktree = orch_worktree.ensure_worktree(self.root, "T1", cfg)
        path = Path(worktree["worktree_path"])
        (path / filename).write_text("incoming change\n", encoding="utf-8")
        self._git("-C", str(path), "add", "--", filename)
        self._git("-C", str(path), "commit", "-qm", "incoming change")
        self._git("checkout", "-qb", "original")
        return path

    def _merge(self, worktree: Path) -> dict:
        return orch_worktree.merge_branch_into_base(
            self.root, "feat/t1", "main", "merge T1", worktree_path=worktree,
        )

    def test_merge_rejects_staged_and_unstaged_changes_before_checkout(self) -> None:
        worktree = self._prepare_merge("incoming.txt")
        readme = self.root / "README.md"
        readme.write_text("local edit\n", encoding="utf-8")
        for staged in (False, True):
            with self.subTest(staged=staged):
                if staged:
                    self._git("add", "README.md")
                with self.assertRaisesRegex(RuntimeError, "uncommitted tracked changes"):
                    self._merge(worktree)
                self.assertEqual(orch_worktree.current_branch(self.root), "original")
                self.assertEqual(readme.read_text(encoding="utf-8"), "local edit\n")

    def test_merge_rejects_colliding_untracked_file_before_checkout(self) -> None:
        filename = "incoming data Δ.txt"
        worktree = self._prepare_merge(filename)
        untracked = self.root / filename
        untracked.write_text("local data\n", encoding="utf-8")
        with self.assertRaises(RuntimeError) as err:
            self._merge(worktree)
        self.assertIn("Untracked files", str(err.exception))
        self.assertIn(filename, str(err.exception))
        self.assertEqual(orch_worktree.current_branch(self.root), "original")
        self.assertEqual(untracked.read_text(encoding="utf-8"), "local data\n")

    def test_merge_conflict_restores_original_branch(self) -> None:
        worktree = self._prepare_merge("README.md")
        original_head = self._git("rev-parse", "HEAD")
        self._git("checkout", "-q", "main")
        readme = self.root / "README.md"
        readme.write_text("conflicting base change\n", encoding="utf-8")
        self._git("commit", "-qam", "base change")
        base_head = self._git("rev-parse", "HEAD")
        self._git("checkout", "-q", "original")
        with self.assertRaisesRegex(RuntimeError, "Merge conflict"):
            self._merge(worktree)
        self.assertEqual(orch_worktree.current_branch(self.root), "original")
        self.assertEqual(self._git("rev-parse", "HEAD"), original_head)
        self.assertEqual(self._git("rev-parse", "main"), base_head)
        self.assertEqual(readme.read_text(encoding="utf-8"), "# test\n")
        self.assertEqual(self._git("status", "--porcelain", "--untracked-files=no"), "")
        self.assertFalse((self.root / ".git" / "MERGE_HEAD").exists())

    def test_merge_permits_unrelated_untracked_file(self) -> None:
        worktree = self._prepare_merge("incoming.txt")
        dag_file = self.root / "dag.toml"
        dag_file.write_text('name = "local plan"\n', encoding="utf-8")
        merged = self._merge(worktree)
        self.assertEqual(orch_worktree.current_branch(self.root), "main")
        self.assertTrue(orch_worktree.is_ancestor(self.root, merged["merged_head"]))
        self.assertEqual((self.root / "incoming.txt").read_text(encoding="utf-8"), "incoming change\n")
        self.assertEqual(dag_file.read_text(encoding="utf-8"), 'name = "local plan"\n')

    def test_force_replacement_keeps_gemini_rule_backslashes_literal(self) -> None:
        docs_dir = r"docs\1\n_orch"
        rule_file = self.root / "GEMINI.md"
        prefix, suffix = "# My rules\n\n", "\n\nKeep this footer.\n"
        rule_file.write_text(
            f"{prefix}{codex_orch.GEMINI_RULE_START}\nOld rule\n{codex_orch.GEMINI_RULE_END}{suffix}",
            encoding="utf-8",
        )
        _, updated, _ = codex_orch._apply_gemini_rule(self.root, force=True, docs_dir=docs_dir)
        template = (codex_orch.RESOURCES_DIR / "GEMINI_RULE_TEMPLATE.md").read_text(encoding="utf-8").strip()
        expected = template.replace(orch_config.DEFAULT_DOCS_DIR, docs_dir)
        self.assertEqual(updated, ["GEMINI.md"])
        self.assertEqual(rule_file.read_text(encoding="utf-8"), f"{prefix}{expected}{suffix}")

    def test_init_uses_retained_profile_until_force_switch(self) -> None:
        codex_orch.init_repo(self.root, profile="engineering")
        existing_config = self.config_path.read_bytes()
        rule_file = self.root / "GEMINI.md"
        engineering_rule = rule_file.read_bytes()
        docs_dir = self.root / orch_config.DEFAULT_DOCS_DIR
        idea_template = docs_dir / "council" / "IDEA_TEMPLATE.md"
        rule_file.unlink()
        (docs_dir / "BACKLOG.md").unlink()

        result = codex_orch.init_repo(self.root, profile="research")
        self.assertEqual(result["profile"], "engineering")
        for text in ("engineering", "codex-orch.toml", "--force"):
            self.assertIn(text, result["profile_warning"])
        self.assertEqual(self.config_path.read_bytes(), existing_config)
        self.assertTrue((docs_dir / "BACKLOG.md").is_file())
        self.assertFalse(idea_template.exists())
        self.assertEqual(rule_file.read_bytes(), engineering_rule)

        forced = codex_orch.init_repo(self.root, profile="research", force=True)
        self.assertEqual(forced["profile"], "research")
        self.assertNotIn("profile_warning", forced)
        self.assertEqual(orch_config.get_project_profile(orch_config.load_project_config(self.root)), "research")
        self.assertTrue(idea_template.is_file())
        self.assertIn("Project Profile: `research`", rule_file.read_text(encoding="utf-8"))

    def test_negative_exec_flags_override_config_and_existing_worktree(self) -> None:
        _init_git_repo(self.root)
        self.config_path.write_text(
            "[defaults]\nworktree = true\nverify = true\ncheckpoint = true\nquota_guard = true\n",
            encoding="utf-8",
        )
        self._write_prior_run("simple", "gpt-6.2-sol", "xhigh")
        cfg = orch_config.load_project_config(self.root)
        worktree = orch_worktree.ensure_worktree(self.root, "T1", cfg)
        commands = (
            ("run", codex_orch.run_codex, ()),
            ("resume", codex_orch.run_codex, ("--thread-id", "prior")),
            ("escalate", codex_orch.cmd_escalate, ()),
        )
        negations = ("--no-worktree", "--no-verify", "--no-checkpoint", "--no-quota-guard")
        for command, handler, options in commands:
            for use_defaults in (True, False):
                with self.subTest(command=command, use_defaults=use_defaults):
                    flags = () if use_defaults else negations
                    args = self._run_args(command, *options, *flags)
                    with patch.object(codex_orch, "_execute_codex", return_value=(0, {})) as execute:
                        self.assertEqual(handler(args), 0)
                    execute.assert_called_once()
                    kwargs = execute.call_args.kwargs
                    self.assertEqual(kwargs["cwd"], Path(worktree["worktree_path"]) if use_defaults else self.root)
                    self.assertEqual(kwargs["worktree_info"] is not None, use_defaults)
                    for flag in ("verify", "checkpoint", "quota_guard"):
                        self.assertIs(kwargs[flag], use_defaults)

    def test_council_preflight_checks_codex_critics_and_can_be_skipped(self) -> None:
        self.config_path.write_text("[providers.claude]\nenabled = true\n", encoding="utf-8")
        cache = self.root / "models_cache.json"
        cache.write_text(
            json.dumps({"models": [{"slug": "available", "reasoning_efforts": ["high"]}]}),
            encoding="utf-8",
        )
        args = [
            "council", "--repo", str(self.root), "--topic", "review", "--pitch", "proposal",
            "--critics", "claude:reviewer2,codex:architect:available:high,codex:premortem:unavailable:high",
            "--no-save", "--format", "json",
        ]
        validate_model = codex_orch.validate_model_and_effort
        with (
            patch.object(
                codex_orch, "validate_model_and_effort",
                side_effect=lambda model, effort: validate_model(model, effort, cache),
            ) as validate,
            patch.object(
                orch_providers, "invoke_readonly_provider", return_value={"ok": True, "text": "Verdict: GO"},
            ) as invoke,
            redirect_stdout(io.StringIO()),
            redirect_stderr(io.StringIO()) as error,
        ):
            self.assertEqual(codex_orch.cmd_council(self.parser.parse_args([*args, "--dry-run"])), 0)
            validate.assert_not_called()
            self.assertEqual(codex_orch.cmd_council(self.parser.parse_args(args)), 2)
            self.assertIn("Council preflight error: Model 'unavailable' not found", error.getvalue())
            self.assertEqual(
                [call.args for call in validate.call_args_list], [("available", "high"), ("unavailable", "high")],
            )
            invoke.assert_not_called()

            validate.reset_mock()
            self.assertEqual(codex_orch.cmd_council(self.parser.parse_args([*args, "--skip-preflight"])), 0)
            validate.assert_not_called()
            self.assertEqual(invoke.call_count, 3)

    def test_cross_platform_quota_probe_and_binary_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            mock_py = root / "mock_codex_server.py"
            mock_py.write_text(
                "import json, sys\n"
                "for line in sys.stdin:\n"
                "    msg = json.loads(line)\n"
                "    mid = msg.get('id')\n"
                "    if msg.get('method') == 'initialize':\n"
                "        print(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': {'ok': True}}), flush=True)\n"
                "    elif msg.get('method') == 'account/rateLimits/read':\n"
                "        print(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': {\n"
                "            'ordinaryUsageAllowed': True,\n"
                "            'rateLimits': {'planType': 'pro', 'primary': {'usedPercent': 25, 'windowDurationMins': 300, 'resetsAt': 1893456000}}\n"
                "        }}), flush=True)\n",
                encoding="utf-8",
            )
            if sys.platform == "win32":
                shim = root / "mock_codex.cmd"
                shim.write_text(f'@echo off\r\n"{sys.executable}" "{mock_py}" %*\r\n', encoding="utf-8")
            else:
                shim = root / "mock_codex.sh"
                shim.write_text(f'#!/usr/bin/env sh\nexec "{sys.executable}" "{mock_py}" "$@"\n', encoding="utf-8")
                shim.chmod(0o755)

            self.assertEqual(
                orch_providers.resolve_provider_binary("codex", str(shim)),
                str(shim),
            )
            quota = codex_orch.probe_codex_quota(codex_bin=str(shim), timeout=5.0)
            self.assertEqual(quota["status"], "ok")
            self.assertEqual(quota["plan_type"], "pro")
            self.assertEqual(quota["remaining_percent"], 75.0)

            cmd = codex_orch.build_codex_cmd(
                mode="run",
                sandbox="workspace-write",
                cwd=root,
                last_msg_path=root / "last.md",
                codex_bin=str(shim),
            )
            self.assertEqual(cmd[0], str(shim))

    def test_unshackled_prompt_dual_core_chair_stance_and_brief_minutes(self) -> None:
        sys_p, user_p = orch_council.build_round1_prompt(
            topic="kv-quant",
            mode="research",
            pitch="Quantize KV cache.",
            evidence="src/kv.py",
            role="reviewer2",
            north_star="Zero recall drop.",
        )
        self.assertNotIn("700 words", sys_p)
        self.assertIn("ACTIVE REPO VERIFICATION", sys_p)
        self.assertIn("CONSTRUCTIVE SALVAGE", sys_p)
        self.assertIn("Constructive Salvage", user_p)

        critics = orch_council.resolve_critics("codex:reviewer2", orch_config.load_project_config(self.root))

        # 1) Unanimous cross-family R1 (Chair blind GO + 1 external Codex GO) early-stops in 1 CLI call
        unanimous_calls: list[str] = []

        def agree_invoker(**kwargs: object) -> dict:
            unanimous_calls.append(str(kwargs["tag"]))
            return {
                "ok": True,
                "provider": str(kwargs["provider"]),
                "exit_code": 0,
                "duration_seconds": 0.2,
                "timed_out": False,
                "model": "gpt-6.3-astra",
                "effort": "xhigh",
                "session_id": "s1",
                "usage": {"input_tokens": 5, "cached_input_tokens": 0, "output_tokens": 5},
                "errors": [],
                "text": "## Steelman\nClear.\n\nVerified against repo.\nVerdict: GO",
            }

        s_agree = orch_council.run_council(
            repo_root=self.root,
            topic="dual-core-agree",
            pitch="Proposal",
            cfg=orch_config.load_project_config(self.root),
            mode="research",
            critics=critics,
            chair_stance="## Steelman\nHost blind stance.\n\nIndependent Gemini check.\nVerdict: GO",
            chair_model="gemini-carbon-high",
            detail="brief",
            rounds=2,
            invoker=agree_invoker,
        )
        self.assertEqual(len(unanimous_calls), 1)
        self.assertTrue(s_agree["early_stopped"])
        self.assertEqual(s_agree["rounds_executed"], 1)
        brief_md = Path(s_agree["minutes_path"]).read_text(encoding="utf-8")
        self.assertIn("`antigravity/gemini-carbon-high` (`independent_blind`)", brief_md)
        self.assertIn("## 1. 结论与异构盲审核心分歧", brief_md)
        self.assertIn("## 2. 未被击破的致命风险与建设性修正", brief_md)
        self.assertIn("## 3. 最小决胜验证动作", brief_md)
        self.assertNotIn("```mermaid", brief_md)
        self.assertNotIn("核心关注点与争论焦点矩阵", brief_md)

        # 2) Disagreement (Chair blind GO vs external Codex PIVOT) triggers anonymized R2 cross-exam on 1 external critic
        r2_prompts: list[str] = []

        def disagree_invoker(**kwargs: object) -> dict:
            tag = str(kwargs["tag"])
            if tag.startswith("r2_"):
                r2_prompts.append(str(kwargs["prompt_text"]))
            return {
                "ok": True,
                "provider": str(kwargs["provider"]),
                "exit_code": 0,
                "duration_seconds": 0.3,
                "timed_out": False,
                "model": "gpt-6.3-astra",
                "effort": "xhigh",
                "session_id": tag,
                "usage": {"input_tokens": 5, "cached_input_tokens": 0, "output_tokens": 5},
                "errors": [],
                "text": f"## Steelman\nCounterexample found ({tag}).\nVerdict: PIVOT",
            }

        chair_file = self.root / "chair_r1.md"
        chair_file.write_text("Blind host analysis: lock-free ring buffer holds.\nVerdict: GO\n", encoding="utf-8")
        cli_args = self.parser.parse_args(
            [
                "council",
                "--repo",
                str(self.root),
                "--topic",
                "dual-core-clash",
                "--pitch",
                "Use lock-free ring buffer.",
                "--chair-stance-file",
                str(chair_file),
                "--critics",
                "codex:architect",
                "--rounds",
                "2",
                "--brief",
                "--skip-preflight",
                "--format",
                "json",
            ]
        )
        with patch.object(orch_providers, "invoke_readonly_provider", side_effect=disagree_invoker) as mocked_inv, redirect_stdout(io.StringIO()) as out:
            self.assertEqual(codex_orch.cmd_council(cli_args), 0)
        self.assertEqual(mocked_inv.call_count, 2)  # 1 R1 call + 1 R2 call!
        self.assertEqual(len(r2_prompts), 1)
        self.assertIn("### Peer #1", r2_prompts[0])
        self.assertIn("Blind host analysis: lock-free ring buffer holds.", r2_prompts[0])
        self.assertNotIn("antigravity", r2_prompts[0])
        clash_session = json.loads(out.getvalue())
        self.assertEqual(clash_session["rounds_executed"], 2)
        self.assertEqual(clash_session["detail"], "brief")
        self.assertTrue(clash_session["has_chair_stance"])


if __name__ == "__main__":
    unittest.main()
