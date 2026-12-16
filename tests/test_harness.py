"""Offline unit and Golden Eval suite for python-brief L1 harness and pipeline primitives."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import qc as qc_module
from lib.fetcher import html_to_text_and_images
from lib.harness import (
    AgentLoop,
    Budget,
    Checkpoint,
    GoldenRunner,
    GrantKey,
    JsonBoundary,
    JsonBoundaryError,
    LLMAuditResult,
    Layer,
    LedgerState,
    LedgerTransitionError,
    ModelResponse,
    PermissionContext,
    PermissionEffect,
    PermissionRule,
    PolicyDecision,
    PolicyGate,
    PolicyRequest,
    Prompt,
    Role,
    RunStatus,
    ScriptedModel,
    ToolAccess,
    ToolCall,
    ToolLedger,
    ToolSpec,
    TraceRecorder,
    compose_prompt,
    validate_trace_schema,
)
from lib.wechat import _normalize_doonsec_rows


FIXTURE_PATH = ROOT / "tests" / "fixtures" / "brief_golden.json"


class HarnessTestCase(unittest.TestCase):
    def test_json_boundary_extraction_and_errors(self) -> None:
        raw = "前置解释文本 [2026]\n```json\n{\"status\": \"ok\", \"items\": [1, 2]}\n```\n后记"
        parsed = JsonBoundary.extract_object(raw)
        self.assertEqual(parsed, {"status": "ok", "items": [1, 2]})

        arr_raw = "Prefix [tag] before payload: [{\"id\": \"a1\"}, {\"id\": \"b2\"}] tail"
        arr = JsonBoundary.extract_array(arr_raw)
        self.assertEqual(arr, [{"id": "a1"}, {"id": "b2"}])

        with self.assertRaises(JsonBoundaryError) as ctx:
            JsonBoundary.extract("{\"broken\": [1, 2")
        self.assertIn(ctx.exception.reason_code, ("unbalanced_delimiters", "truncated_json", "invalid_json", "no_json_object"))

    def test_prompt_composer_ordering_and_role_rendering(self) -> None:
        role = Role(
            identity="审稿专家",
            directives=("先验原文", "不编造数据"),
            output_contract="仅输出 JSON",
        )
        prompt = Prompt(
            layers=[
                Layer("前置层", "第一段"),
                Layer("空层", "   "),
                Layer("后置层", "第三段"),
            ]
        )
        rendered = compose_prompt(role=role, layers=prompt.layers)
        self.assertIn("审稿专家", rendered)
        self.assertLess(rendered.index("第一段"), rendered.index("第三段"))
        self.assertNotIn("空层", rendered)

    def test_dual_gate_qc_short_circuits_before_llm(self) -> None:
        llm_calls = 0

        def _fake_auditor(_artifact, _det):
            nonlocal llm_calls
            llm_calls += 1
            return LLMAuditResult(passed=True, score=9.0)

        dual_qc = qc_module.build_dual_gate_qc(llm_auditor=_fake_auditor)
        orig_text = " ".join(["forensic"] * 500)
        zh_text = "取证分析流程展示完整步骤。" * 100
        bad_summary = "这是重磅发布内容，仅供参考。" + ("通过提取完整镜像分析设备日志中的时间戳与进程树。" * 45)
        entry = {"id": "item001", "title": "Test", "audio": False}

        report = dual_qc.evaluate(
            {
                "entry": entry,
                "orig_text": orig_text,
                "summary_text": bad_summary,
                "zh_text": zh_text,
            }
        )
        self.assertFalse(report.passed)
        self.assertEqual(report.stage_reached, "deterministic")
        self.assertEqual(llm_calls, 0)
        failed_names = {r.name for r in report.deterministic_results if not r.passed}
        self.assertIn("banned_phrases", failed_names)

        clean_summary = "Magnet AXIOM 更新了日志解析引擎。" + ("报告对比了三个版本的数据库结构与时间戳误差范围。" * 35)
        clean_report = dual_qc.evaluate(
            {
                "entry": entry,
                "orig_text": orig_text,
                "summary_text": clean_summary,
                "zh_text": zh_text,
            }
        )
        self.assertTrue(clean_report.passed)
        self.assertEqual(clean_report.stage_reached, "llm_audit")
        self.assertEqual(llm_calls, 1)

    def test_tool_ledger_and_hitl_checkpoint_resume(self) -> None:
        ledger = ToolLedger()
        ledger.register("c1", "fetch", ToolAccess.READ, {"url": "https://a.test"})
        ledger.mark_running("c1", policy_decision="allow")
        ledger.mark_succeeded("c1", {"ok": True}, latency_ms=12)
        with self.assertRaises(LedgerTransitionError):
            ledger.mark_running("c1")

        executed_writes: list[str] = []

        def _write_tool(args: dict) -> dict:
            executed_writes.append(args["target"])
            return {"written": args["target"]}

        model = ScriptedModel(
            [
                ModelResponse(
                    tool_calls=[
                        ToolCall(
                            call_id="deploy_1",
                            tool_name="deploy_gh_pages",
                            arguments={"target": "gh-pages"},
                        )
                    ],
                    input_tokens=100,
                    output_tokens=20,
                ),
                ModelResponse(
                    output_text="deployed",
                    input_tokens=110,
                    output_tokens=10,
                ),
            ]
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            ckpt_path = Path(tmpdir) / "run_ckpt.json"
            loop = AgentLoop(
                model_fn=model,
                tools={
                    "deploy_gh_pages": ToolSpec(
                        name="deploy_gh_pages",
                        access=ToolAccess.WRITE,
                        handler=_write_tool,
                    )
                },
                policy_gate=PolicyGate(hitl_callback=lambda _req: None),
                checkpoint_path=ckpt_path,
                budget=Budget(max_steps=5, max_input_tokens=5000),
            )
            paused = loop.run("deploy now", run_id="r1", trace_id="t1")
            self.assertEqual(paused.trace.status, RunStatus.WAITING_HITL)
            self.assertEqual(executed_writes, [])

            loaded = Checkpoint.load(ckpt_path)
            resumed_ckpt, decision = loaded.resume_hitl(
                approved=True,
                grant_key=GrantKey("deploy_gh_pages"),
            )
            self.assertEqual(decision, PolicyDecision.HITL_APPROVED)
            resumed_ckpt.save(ckpt_path)

            resumed_loop = AgentLoop(
                model_fn=model,
                tools={
                    "deploy_gh_pages": ToolSpec(
                        name="deploy_gh_pages",
                        access=ToolAccess.WRITE,
                        handler=_write_tool,
                    )
                },
                permission_rules=[PermissionRule.untrusted_taint_guard().fallback(PermissionRule.default_access())],
                checkpoint_path=ckpt_path,
            )
            finished = resumed_loop.resume(ckpt_path)
            self.assertEqual(finished.trace.status, RunStatus.COMPLETED)
            self.assertEqual(finished.output, "deployed")
            self.assertEqual(executed_writes, ["gh-pages"])
            self.assertEqual(finished.ledger.get("deploy_1").state, LedgerState.SUCCEEDED)
            self.assertEqual(validate_trace_schema(finished.trace.to_dict()), [])

    def test_policy_rule_taint_guard_and_grant_key(self) -> None:
        rule = PermissionRule.untrusted_taint_guard().fallback(PermissionRule.default_access())
        ctx_no_grant = PermissionContext(
            tool_name="feishu_push",
            tool_access=ToolAccess.WRITE,
            untrusted_taint=True,
            grants=frozenset(),
        )
        self.assertEqual(rule.evaluate(ctx_no_grant), PermissionEffect.ASK)

        ctx_with_grant = PermissionContext(
            tool_name="feishu_push",
            tool_access=ToolAccess.WRITE,
            scope="brief-group",
            untrusted_taint=True,
            grants=frozenset({GrantKey("feishu_push", "brief-group").key()}),
        )
        self.assertEqual(rule.evaluate(ctx_with_grant), PermissionEffect.ALLOW)

        gate = PolicyGate(denied_tools={"danger_rm"})
        req = PolicyRequest(tool_name="danger_rm", tool_access=ToolAccess.WRITE, arguments={})
        self.assertEqual(gate.evaluate(req), PolicyDecision.DENY)

    def test_trace_recorder_writes_valid_schema_and_blocks_ungranted_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            rec = TraceRecorder(agent_name="unit", prompt_version="v2", granted_keys=[])
            rec.record_model_call(latency_ms=42, input_tokens=500, output_tokens=120)
            out = rec.run_tool("fetch_feed", ToolAccess.READ, lambda: {"items": 3})
            self.assertEqual(out, {"items": 3})
            with self.assertRaises(PermissionError):
                rec.run_tool("deploy_gh_pages", ToolAccess.WRITE, lambda: None)
            trace = rec.finalize(RunStatus.COMPLETED, save_dir=tmpdir)
            trace_file = Path(tmpdir) / f"{trace.run_id}.json"
            self.assertTrue(trace_file.exists())
            saved = json.loads(trace_file.read_text(encoding="utf-8"))
            self.assertEqual(validate_trace_schema(saved["trace"]), [])
            self.assertEqual(saved["ledger"][0]["state"], "succeeded")
            self.assertEqual(saved["ledger"][1]["state"], "failed")

    def test_golden_runner_suite(self) -> None:
        report = GoldenRunner().run_file(FIXTURE_PATH)
        self.assertEqual(report.passed_count, 3)
        self.assertTrue(report.all_passed, msg=f"failures: {[r.failures for r in report.results if not r.passed]}")

    def test_domain_wechat_and_html_extractors(self) -> None:
        accounts = [{"biz": "MzAw", "name": "取证研究", "topic": "技术研究"}]
        rows = {
            "MzAw": {
                "code": 0,
                "data": [
                    {
                        "title": "iOS &amp; Android Forensic Update",
                        "short_url": "https://mp.weixin.qq.com/s/abc",
                        "digest": "Details",
                        "publish_time": "2026-12-16 08:00:00",
                    },
                    {
                        "title": "Duplicate",
                        "short_url": "https://mp.weixin.qq.com/s/abc",
                    },
                ],
            }
        }
        normalized = _normalize_doonsec_rows(rows, accounts, per_account=5)
        self.assertEqual(len(normalized), 1)
        self.assertEqual(normalized[0]["title"], "iOS & Android Forensic Update")
        self.assertEqual(normalized[0]["account"], "取证研究")

        sample_html = (
            "<html><head><title>DFIR Note</title></head><body><article>"
            "<h1>DFIR Note</h1>"
            "<p>Paragraph with technical telemetry.</p>"
            "<img data-src=\"/assets/evidence.png\" />"
            "<img src=\"/assets/avatar_icon.png\" />"
            "<img src=\"data:image/png;base64,AAAA\" />"
            "</article></body></html>"
        )
        title, text, imgs = html_to_text_and_images(sample_html, base_url="https://blog.example.com/posts/1")
        self.assertEqual(title, "DFIR Note")
        self.assertIn("Paragraph with technical telemetry.", text)
        self.assertEqual(imgs, ["https://blog.example.com/assets/evidence.png"])


if __name__ == "__main__":
    unittest.main()
