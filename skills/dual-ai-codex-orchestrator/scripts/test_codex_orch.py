"""Stdlib-only unit tests for global codex_orch CLI (v1.1.0)."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_orch


class CodexOrchTests(unittest.TestCase):
    def test_resolve_repo_root_detects_git_toplevel_from_subdir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            subprocess.run(["git", "init", "-q"], cwd=str(root), check=True)
            sub = root / "nested" / "pkg"
            sub.mkdir(parents=True)
            self.assertEqual(codex_orch.resolve_repo_root(cwd=sub), root)

    def test_init_repo_bootstraps_and_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = codex_orch.init_repo(root)
            self.assertIn(".gitignore", first["created"])
            self.assertIn("GEMINI.md", first["created"])
            self.assertIn("docs/tasks/TEMPLATE.md", first["created"])
            self.assertIn("docs/ORCHESTRATION.md", first["created"])
            self.assertIn(".agent_runs/", (root / ".gitignore").read_text(encoding="utf-8"))
            self.assertIn(
                codex_orch.GEMINI_RULE_START, (root / "GEMINI.md").read_text(encoding="utf-8")
            )

            second = codex_orch.init_repo(root)
            self.assertEqual(second["created"], [])
            self.assertEqual(second["updated"], [])
            self.assertIn(".gitignore", second["skipped"])
            self.assertIn("GEMINI.md", second["skipped"])
            self.assertIn("docs/tasks/TEMPLATE.md", second["skipped"])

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
            self.assertEqual(
                (root / "GEMINI.md").read_text(encoding="utf-8").count(codex_orch.GEMINI_RULE_START),
                1,
            )

        with tempfile.TemporaryDirectory() as tmp2:
            root2 = Path(tmp2)
            res_opt_out = codex_orch.init_repo(root2, enable_default_rule=False)
            self.assertNotIn("GEMINI.md", res_opt_out["created"])
            self.assertFalse((root2 / "GEMINI.md").exists())

    def test_new_task_uses_custom_repo_template_and_guards_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            codex_orch.init_repo(root)
            sheet = codex_orch.create_task_sheet(
                ticket="T1",
                title="Setup Auth API",
                milestone="M1",
                branch="feat/t1-setup-auth-api",
                repo_root=root,
            )
            self.assertEqual(sheet.name, "T1-setup-auth-api.md")
            text = sheet.read_text(encoding="utf-8")
            self.assertIn("# T1: Setup Auth API", text)
            self.assertIn("`feat/t1-setup-auth-api`", text)
            self.assertIn("codex-orch report --ticket T1 --format markdown", text)

            with self.assertRaises(FileExistsError):
                codex_orch.create_task_sheet(
                    ticket="T1",
                    title="Setup Auth API",
                    milestone="M1",
                    branch="feat/t1-setup-auth-api",
                    repo_root=root,
                )

    def test_tiered_model_and_effort_resolution_and_cli_flags(self) -> None:
        self.assertEqual(
            codex_orch.resolve_model_and_effort("simple", None, None),
            ("gpt-6.2-sol", "xhigh"),
        )
        self.assertEqual(
            codex_orch.resolve_model_and_effort("medium", None, None),
            ("gpt-6.2-astra", "high"),
        )
        self.assertEqual(
            codex_orch.resolve_model_and_effort("hard", None, None),
            ("gpt-6.2-astra", "xhigh"),
        )
        self.assertEqual(
            codex_orch.resolve_model_and_effort("hard", None, "max"),
            ("gpt-6.2-astra", "max"),
        )
        self.assertEqual(
            codex_orch.resolve_model_and_effort("hard", None, "ultra"),
            ("gpt-6.2-astra", "ultra"),
        )
        self.assertEqual(
            codex_orch.resolve_model_and_effort(None, None, None),
            (None, None),
        )

        run_cmd = codex_orch.build_codex_cmd(
            mode="run",
            sandbox="workspace-write",
            cwd=Path("/tmp"),
            last_msg_path=Path("/tmp/last.md"),
            model="gpt-6.2-sol",
            effort="xhigh",
        )
        self.assertIn("-m", run_cmd)
        self.assertIn("gpt-6.2-sol", run_cmd)
        self.assertIn('model_reasoning_effort="xhigh"', run_cmd)

        resume_cmd = codex_orch.build_codex_cmd(
            mode="resume",
            sandbox="workspace-write",
            cwd=Path("/tmp"),
            last_msg_path=Path("/tmp/last.md"),
            model="gpt-6.2-astra",
            effort="max",
            thread_id="tid-abc",
        )
        self.assertEqual(resume_cmd[:4], ["codex", "exec", "resume", "--json"])
        self.assertIn("gpt-6.2-astra", resume_cmd)
        self.assertIn('model_reasoning_effort="max"', resume_cmd)
        self.assertEqual(resume_cmd[-2:], ["tid-abc", "-"])

    def test_escalation_ladder_and_doom_loop_detection(self) -> None:
        self.assertEqual(
            codex_orch.next_escalation_step("simple", "gpt-6.2-sol", "xhigh"),
            ("medium", "gpt-6.2-astra", "high", False),
        )
        self.assertEqual(
            codex_orch.next_escalation_step("medium", "gpt-6.2-astra", "high"),
            ("hard", "gpt-6.2-astra", "xhigh", False),
        )
        self.assertEqual(
            codex_orch.next_escalation_step("hard", "gpt-6.2-astra", "xhigh"),
            ("hard", "gpt-6.2-astra", "max", False),
        )
        self.assertEqual(
            codex_orch.next_escalation_step("hard", "gpt-6.2-astra", "max"),
            ("hard", "gpt-6.2-astra", "ultra", False),
        )
        self.assertEqual(
            codex_orch.next_escalation_step("hard", "gpt-6.2-astra", "ultra"),
            ("hard", "gpt-6.2-astra", "ultra", True),
        )

        with tempfile.TemporaryDirectory() as tmp:
            runs = Path(tmp)
            # Single failure -> resume escalated on same thread
            r1 = runs / "T9" / "run_01"
            r1.mkdir(parents=True)
            (r1 / "summary.json").write_text(
                json.dumps(
                    {
                        "ticket": "T9",
                        "tier": "simple",
                        "model": "gpt-6.2-sol",
                        "effort": "xhigh",
                        "timed_out": False,
                        "exit_code": 1,
                        "thread_id": "tid-9",
                    }
                ),
                encoding="utf-8",
            )
            plan1 = codex_orch.plan_escalation("T9", runs)
            self.assertEqual(plan1["mode"], "resume")
            self.assertFalse(plan1["doom_loop_detected"])
            self.assertEqual(plan1["target"]["model"], "gpt-6.2-astra")
            self.assertEqual(plan1["target"]["effort"], "high")

            # Second consecutive failure (timeout) -> doom loop forces fresh thread + next rung
            r2 = runs / "T9" / "run_02"
            r2.mkdir(parents=True)
            (r2 / "summary.json").write_text(
                json.dumps(
                    {
                        "ticket": "T9",
                        "tier": "medium",
                        "model": "gpt-6.2-astra",
                        "effort": "high",
                        "timed_out": True,
                        "exit_code": 124,
                        "thread_id": "tid-9",
                    }
                ),
                encoding="utf-8",
            )
            plan2 = codex_orch.plan_escalation("T9", runs)
            self.assertEqual(plan2["mode"], "run")
            self.assertIsNone(plan2["thread_id"])
            self.assertTrue(plan2["doom_loop_detected"])
            self.assertEqual(plan2["target"]["tier"], "hard")
            self.assertEqual(plan2["target"]["effort"], "xhigh")

    def test_preflight_model_capability_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "models_cache.json"
            cache.write_text(
                json.dumps(
                    {
                        "models": [
                            {
                                "slug": "gpt-6.2-sol",
                                "supported_reasoning_levels": [{"effort": "high"}, {"effort": "xhigh"}],
                            },
                            {
                                "slug": "gpt-6.2-astra",
                                "supported_reasoning_levels": [{"effort": "high"}, {"effort": "max"}],
                            },
                        ]
                    }
                ),
                encoding="utf-8",
            )
            ok, err = codex_orch.validate_model_and_effort("gpt-6.2-sol", "xhigh", cache)
            self.assertTrue(ok)
            self.assertIsNone(err)

            ok2, err2 = codex_orch.validate_model_and_effort("gpt-6.2-sol", "ultra", cache)
            self.assertFalse(ok2)
            self.assertIn("not supported", err2 or "")

            ok3, err3 = codex_orch.validate_model_and_effort("nonexistent-model", "high", cache)
            self.assertFalse(ok3)
            self.assertIn("not found", err3 or "")

    def test_quota_guard_capping_and_exhaustion(self) -> None:
        allowed, eff, capped, msg = codex_orch.apply_quota_guard(
            {"status": "ok", "remaining_percent": 14.0, "limit_reached": False, "reset_in_seconds": 3600},
            effort="ultra",
            warn_threshold=20.0,
        )
        self.assertTrue(allowed)
        self.assertEqual(eff, "xhigh")
        self.assertTrue(capped)
        self.assertIn("Capping", msg or "")

        allowed2, _, _, msg2 = codex_orch.apply_quota_guard(
            {"status": "rate_limited", "remaining_percent": 0.0, "limit_reached": True, "next_reset_at": "2026-11-26T20:00:00Z"},
            effort="high",
        )
        self.assertFalse(allowed2)
        self.assertIn("exhausted", msg2 or "")

    def test_report_aggregates_summary_escalations_and_profile_breakdown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runs = Path(tmp)
            r1 = runs / "T1" / "run_01"
            r1.mkdir(parents=True)
            (r1 / "events.jsonl").write_text(
                json.dumps({"type": "thread.started", "thread_id": "tid-1"}) + "\n",
                encoding="utf-8",
            )
            r2 = runs / "T1" / "run_02"
            r2.mkdir(parents=True)
            (r2 / "summary.json").write_text(
                json.dumps(
                    {
                        "ticket": "T1",
                        "model": "gpt-6.2-astra",
                        "effort": "high",
                        "escalated": True,
                        "duration_seconds": 95.0,
                        "timed_out": False,
                        "exit_code": 0,
                        "thread_id": "tid-1",
                        "usage": {
                            "input_tokens": 5000,
                            "cached_input_tokens": 4500,
                            "output_tokens": 400,
                        },
                    }
                ),
                encoding="utf-8",
            )
            report = codex_orch.collect_report(runs_dir=runs)
            self.assertEqual(len(report["tickets"]), 1)
            row = report["tickets"][0]
            self.assertEqual(row["runs"], 2)
            self.assertEqual(row["escalations"], 1)
            self.assertEqual(row["timeouts"], 1)
            self.assertEqual(row["model"], "gpt-6.2-astra")
            self.assertEqual(row["effort"], "high")
            self.assertEqual(row["uncached_input_tokens"], 500)
            self.assertEqual(row["cache_hit_pct"], 90.0)
            self.assertEqual(len(report["by_profile"]), 2)

            md = codex_orch.format_report_markdown(report)
            self.assertIn("| `T1` | `gpt-6.2-astra (high)` |", md)
            self.assertIn("### By Model / Effort Profile", md)
            self.assertIn("| **TOTAL (1)** |", md)


if __name__ == "__main__":
    unittest.main()
