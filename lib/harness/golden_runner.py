"""Offline Golden Eval runner executing deterministic assertions against fixture JSON files."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .json_boundary import JsonBoundary, JsonBoundaryError
from .ledger import ToolAccess
from .loop import (
    AgentLoop,
    Budget,
    ModelResponse,
    ToolCall,
    ToolSpec,
    validate_trace_schema,
)
from .policy import PolicyGate


@dataclass(frozen=True)
class GoldenCaseResult:
    case_id: str
    passed: bool
    failures: list[str] = field(default_factory=list)
    trace: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class GoldenSuiteReport:
    suite_name: str
    results: list[GoldenCaseResult]

    @property
    def passed_count(self) -> int:
        return sum(1 for r in self.results if r.passed)

    @property
    def failed_count(self) -> int:
        return sum(1 for r in self.results if not r.passed)

    @property
    def all_passed(self) -> bool:
        return self.failed_count == 0


class GoldenRunner:
    """Runs offline scripted agent cases from a fixture JSON file and checks assertions."""

    def run_file(self, fixture_path: str | Path) -> GoldenSuiteReport:
        data = json.loads(Path(fixture_path).read_text(encoding="utf-8"))
        return self.run_suite(data)

    def run_suite(self, suite: dict[str, Any]) -> GoldenSuiteReport:
        suite_name = str(suite.get("suite_name") or "unnamed-suite")
        results = [self._run_case(case) for case in suite.get("cases", [])]
        return GoldenSuiteReport(suite_name=suite_name, results=results)

    def _run_case(self, case: dict[str, Any]) -> GoldenCaseResult:
        case_id = str(case["id"])
        failures: list[str] = []

        tools: dict[str, ToolSpec] = {}
        for name, spec_cfg in (case.get("tools") or {}).items():
            access = ToolAccess(spec_cfg.get("access", "read"))
            canned_result = spec_cfg.get("response")
            canned_error = spec_cfg.get("error")

            def _make_handler(res: Any, err: str | None):
                def _handler(args: dict[str, Any]) -> Any:
                    if err is not None:
                        raise RuntimeError(err)
                    if isinstance(res, dict):
                        return {**res, "_echo_args": args}
                    return res

                return _handler

            tools[name] = ToolSpec(
                name=name,
                access=access,
                handler=_make_handler(canned_result, canned_error),
            )

        policy_cfg = case.get("policy") or {}
        hitl_decision = policy_cfg.get("hitl_approve")
        hitl_cb = None
        if hitl_decision is not None:
            hitl_cb = lambda _req, d=hitl_decision: d

        policy_gate = PolicyGate(
            hitl_callback=hitl_cb,
            allowed_tools=set(policy_cfg["allowed_tools"]) if "allowed_tools" in policy_cfg else None,
            denied_tools=set(policy_cfg.get("denied_tools") or []),
            auto_approve_writes=bool(policy_cfg.get("auto_approve_writes", False)),
        )

        budget_cfg = case.get("budget") or {}
        budget = Budget(
            max_steps=int(budget_cfg.get("max_steps", 10)),
            max_input_tokens=int(budget_cfg.get("max_input_tokens", 100_000)),
            max_cost_micro_usd=int(budget_cfg.get("max_cost_micro_usd", 1_000_000)),
        )

        scripted_turns = list(case.get("scripted_turns") or [])

        def _model_fn(_messages: list[dict[str, Any]], turn_idx: int) -> ModelResponse:
            if turn_idx >= len(scripted_turns):
                raise RuntimeError(f"no scripted turn for index {turn_idx}")
            turn = scripted_turns[turn_idx]
            tcs = [
                ToolCall(
                    call_id=str(tc["call_id"]),
                    tool_name=str(tc["tool_name"]),
                    arguments=dict(tc.get("arguments") or {}),
                )
                for tc in turn.get("tool_calls", [])
            ]
            usage = turn.get("usage") or {}
            return ModelResponse(
                output_text=turn.get("output_text"),
                tool_calls=tcs,
                input_tokens=int(usage.get("input_tokens", 0)),
                cached_input_tokens=int(usage.get("cached_input_tokens", 0)),
                output_tokens=int(usage.get("output_tokens", 0)),
                cost_micro_usd=int(usage.get("cost_micro_usd", 0)),
            )

        loop = AgentLoop(
            model_fn=_model_fn,
            tools=tools,
            policy_gate=policy_gate,
            budget=budget,
            agent_name=str(case.get("agent_name", "golden-agent")),
            prompt_version=str(case.get("prompt_version", "v1")),
            model=str(case.get("model", "fixture-model")),
        )

        run_result = loop.run(
            str(case.get("prompt", "")),
            run_id=f"golden_{case_id}",
            trace_id=f"trace_{case_id}",
        )
        trace_dict = run_result.trace.to_dict()
        assertions = case.get("assertions") or {}

        if assertions.get("validate_trace_schema", True):
            schema_errors = validate_trace_schema(trace_dict)
            for err in schema_errors:
                failures.append(f"schema: {err}")

        if "expected_status" in assertions:
            expected_status = assertions["expected_status"]
            if trace_dict["status"] != expected_status:
                failures.append(
                    f"expected status {expected_status!r}, got {trace_dict['status']!r}"
                )

        if "expected_output_contains" in assertions:
            needle = str(assertions["expected_output_contains"])
            if not run_result.output or needle not in run_result.output:
                failures.append(f"output missing substring {needle!r}")

        if "expected_json_fields" in assertions:
            if not run_result.output:
                failures.append("expected JSON output but output was empty")
            else:
                try:
                    parsed = JsonBoundary.extract_object(run_result.output)
                    for k, expected_v in assertions["expected_json_fields"].items():
                        if parsed.get(k) != expected_v:
                            failures.append(
                                f"json field {k!r}: expected {expected_v!r}, got {parsed.get(k)!r}"
                            )
                except JsonBoundaryError as exc:
                    failures.append(f"JsonBoundary failed: {exc.reason_code}: {exc}")

        if "max_cost_micro_usd" in assertions:
            limit = int(assertions["max_cost_micro_usd"])
            actual = trace_dict["usage"]["cost_micro_usd"]
            if actual > limit:
                failures.append(f"cost {actual} exceeded max_cost_micro_usd {limit}")

        if "expected_tool_states" in assertions:
            entries = {e.tool_name: e.state.value for e in run_result.ledger.entries()}
            for tool_name, expected_state in assertions["expected_tool_states"].items():
                actual_state = entries.get(tool_name)
                if actual_state != expected_state:
                    failures.append(
                        f"tool {tool_name!r}: expected state {expected_state!r}, got {actual_state!r}"
                    )

        return GoldenCaseResult(
            case_id=case_id,
            passed=len(failures) == 0,
            failures=failures,
            trace=trace_dict,
        )
