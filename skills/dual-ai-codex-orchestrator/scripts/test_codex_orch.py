"""Stdlib-only unit tests for global codex_orch CLI & v1.2.0 modules."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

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
            cfg = orch_config.deep_merge(
                orch_config.DEFAULT_CONFIG,
                {
                    "worktree": {"setup": ["echo setup_ok > .setup_marker"]},
                    "gates": {"pass_gate": "test -f .setup_marker", "fail_gate": "exit 1"},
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
            codex_orch.next_escalation_step("simple", "gpt-6.2-sol", "xhigh"),
            ("medium", "gpt-6.2-astra", "high", False),
        )
        self.assertEqual(
            codex_orch.next_escalation_step("hard", "gpt-6.2-astra", "ultra"),
            ("hard", "gpt-6.2-astra", "ultra", True),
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

            # 1) Research mode defaults to hard (gpt-6.2-astra / xhigh); architecture defaults to medium (high)
            c_res = orch_council.resolve_critics("codex:reviewer2", cfg, mode="research")
            self.assertEqual((c_res[0]["model"], c_res[0]["effort"]), ("gpt-6.2-astra", "xhigh"))

            c_arch = orch_council.resolve_critics("codex:architect", cfg, mode="architecture")
            self.assertEqual((c_arch[0]["model"], c_arch[0]["effort"]), ("gpt-6.2-astra", "high"))

            # 2) --tier simple routes codex -> gpt-6.2-sol(xhigh), WITHOUT overwriting claude's model!
            c_mix = orch_council.resolve_critics(
                "codex:reviewer2,claude:product_critic",
                cfg,
                mode="decision",
                tier="simple",
                effort="max",
            )
            self.assertEqual((c_mix[0]["model"], c_mix[0]["effort"]), ("gpt-6.2-sol", "max"))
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


if __name__ == "__main__":
    unittest.main()
