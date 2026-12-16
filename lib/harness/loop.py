"""Deterministic AgentLoop, schema-valid AgentTrace, Checkpoint, ScriptedModel, and TraceRecorder."""

from __future__ import annotations

import copy
import json
import os
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any, Callable, Sequence

from .ledger import LedgerState, ToolAccess, ToolLedger
from .policy import (
    GrantKey,
    PermissionContext,
    PermissionEffect,
    PermissionRule,
    PolicyDecision,
    PolicyGate,
    PolicyRequest,
    override,
)

CHECKPOINT_VERSION = 1


class RunStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    BUDGET_EXCEEDED = "budget_exceeded"
    FAILED = "failed"
    WAITING_HITL = "waiting_hitl"


class StepKind(StrEnum):
    MODEL_CALL = "model_call"
    TOOL_CALL = "tool_call"
    COMPACTION = "compaction"
    GUARDRAIL = "guardrail"
    CHECKPOINT = "checkpoint"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


@dataclass(frozen=True)
class Budget:
    max_steps: int = 10
    max_input_tokens: int = 100_000
    max_cost_micro_usd: int = 1_000_000

    def __post_init__(self) -> None:
        if self.max_steps < 1:
            raise ValueError("max_steps must be >= 1")
        if self.max_input_tokens < 1:
            raise ValueError("max_input_tokens must be >= 1")
        if self.max_cost_micro_usd < 0:
            raise ValueError("max_cost_micro_usd must be >= 0")

    def to_dict(self) -> dict[str, int]:
        return {
            "max_steps": self.max_steps,
            "max_input_tokens": self.max_input_tokens,
            "max_cost_micro_usd": self.max_cost_micro_usd,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Budget:
        return cls(
            max_steps=int(data["max_steps"]),
            max_input_tokens=int(data["max_input_tokens"]),
            max_cost_micro_usd=int(data["max_cost_micro_usd"]),
        )


@dataclass
class Usage:
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    cost_micro_usd: int = 0

    def add(
        self,
        *,
        input_tokens: int = 0,
        cached_input_tokens: int = 0,
        output_tokens: int = 0,
        cost_micro_usd: int = 0,
    ) -> None:
        self.input_tokens += max(0, int(input_tokens))
        self.cached_input_tokens += max(0, int(cached_input_tokens))
        self.output_tokens += max(0, int(output_tokens))
        self.cost_micro_usd += max(0, int(cost_micro_usd))

    def to_dict(self) -> dict[str, int]:
        return {
            "input_tokens": self.input_tokens,
            "cached_input_tokens": self.cached_input_tokens,
            "output_tokens": self.output_tokens,
            "cost_micro_usd": self.cost_micro_usd,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Usage:
        return cls(
            input_tokens=int(data.get("input_tokens", 0)),
            cached_input_tokens=int(data.get("cached_input_tokens", 0)),
            output_tokens=int(data.get("output_tokens", 0)),
            cost_micro_usd=int(data.get("cost_micro_usd", 0)),
        )


class CancellationToken:
    """Thread-safe cooperative cancellation signal for an agent run."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._reason: str = ""

    def cancel(self, reason: str = "cancelled") -> None:
        self._reason = reason
        self._event.set()

    @property
    def is_cancelled(self) -> bool:
        return self._event.is_set()

    @property
    def reason(self) -> str:
        return self._reason


@dataclass(frozen=True)
class ToolSpec:
    name: str
    access: ToolAccess
    handler: Callable[[dict[str, Any]], Any]


@dataclass(frozen=True)
class ToolCall:
    call_id: str
    tool_name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ModelResponse:
    output_text: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    cost_micro_usd: int = 0


@dataclass
class TraceStep:
    index: int
    kind: StepKind
    latency_ms: int
    tool_name: str | None = None
    tool_access: ToolAccess | None = None
    ledger_state: LedgerState | None = None
    policy_decision: PolicyDecision | None = None
    error_code: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "index": self.index,
            "kind": self.kind.value,
            "latency_ms": max(0, int(self.latency_ms)),
        }
        if self.tool_name is not None:
            payload["tool_name"] = self.tool_name
        if self.tool_access is not None:
            payload["tool_access"] = self.tool_access.value
        if self.ledger_state is not None:
            payload["ledger_state"] = self.ledger_state.value
        if self.policy_decision is not None:
            payload["policy_decision"] = self.policy_decision.value
        if self.error_code is not None:
            payload["error_code"] = self.error_code
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TraceStep:
        return cls(
            index=int(data["index"]),
            kind=StepKind(data["kind"]),
            latency_ms=int(data["latency_ms"]),
            tool_name=data.get("tool_name"),
            tool_access=ToolAccess(data["tool_access"]) if data.get("tool_access") else None,
            ledger_state=LedgerState(data["ledger_state"]) if data.get("ledger_state") else None,
            policy_decision=(
                PolicyDecision(data["policy_decision"]) if data.get("policy_decision") else None
            ),
            error_code=data.get("error_code"),
        )


@dataclass
class AgentTrace:
    run_id: str
    trace_id: str
    agent_name: str
    prompt_version: str
    model: str
    status: RunStatus
    started_at: str
    finished_at: str | None
    budget: Budget
    usage: Usage
    steps: list[TraceStep] = field(default_factory=list)
    schema_version: int = 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "trace_id": self.trace_id,
            "agent_name": self.agent_name,
            "prompt_version": self.prompt_version,
            "model": self.model,
            "status": self.status.value,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "budget": self.budget.to_dict(),
            "usage": self.usage.to_dict(),
            "steps": [step.to_dict() for step in self.steps],
        }


_TRACE_ALLOWED_TOP_KEYS = frozenset(
    {
        "schema_version",
        "run_id",
        "trace_id",
        "agent_name",
        "prompt_version",
        "model",
        "status",
        "started_at",
        "finished_at",
        "budget",
        "usage",
        "steps",
    }
)
_TRACE_REQUIRED_TOP_KEYS = frozenset(
    {
        "schema_version",
        "run_id",
        "trace_id",
        "agent_name",
        "prompt_version",
        "model",
        "status",
        "started_at",
        "usage",
        "steps",
    }
)
_STEP_ALLOWED_KEYS = frozenset(
    {
        "index",
        "kind",
        "latency_ms",
        "tool_name",
        "tool_access",
        "ledger_state",
        "policy_decision",
        "error_code",
    }
)


def _is_iso_datetime(value: Any) -> bool:
    if not isinstance(value, str) or not value:
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
        return True
    except ValueError:
        return False


def validate_trace_schema(trace: dict[str, Any]) -> list[str]:
    """Validate a trace dictionary strictly against the L1 AgentTrace schema."""
    errors: list[str] = []
    if not isinstance(trace, dict):
        return ["trace must be a JSON object"]

    missing = _TRACE_REQUIRED_TOP_KEYS - set(trace.keys())
    if missing:
        errors.append(f"missing required keys: {sorted(missing)}")

    extra = set(trace.keys()) - _TRACE_ALLOWED_TOP_KEYS
    if extra:
        errors.append(f"unexpected additionalProperties: {sorted(extra)}")

    if trace.get("schema_version") != 1:
        errors.append("schema_version must be integer 1")

    for str_key in ("run_id", "trace_id", "agent_name", "prompt_version", "model"):
        val = trace.get(str_key)
        if not isinstance(val, str) or len(val) < 1:
            errors.append(f"{str_key} must be a non-empty string")

    valid_statuses = {s.value for s in RunStatus}
    if trace.get("status") not in valid_statuses:
        errors.append(f"invalid status: {trace.get('status')!r}")

    if not _is_iso_datetime(trace.get("started_at")):
        errors.append("started_at must be a valid ISO-8601 date-time string")

    finished_at = trace.get("finished_at")
    if finished_at is not None and not _is_iso_datetime(finished_at):
        errors.append("finished_at must be null or a valid ISO-8601 date-time string")

    if "budget" in trace:
        budget = trace["budget"]
        if not isinstance(budget, dict):
            errors.append("budget must be an object")
        else:
            if "max_steps" in budget:
                v = budget["max_steps"]
                if not isinstance(v, int) or isinstance(v, bool) or v < 1:
                    errors.append("budget.max_steps must be an integer >= 1")
            if "max_input_tokens" in budget:
                v = budget["max_input_tokens"]
                if not isinstance(v, int) or isinstance(v, bool) or v < 1:
                    errors.append("budget.max_input_tokens must be an integer >= 1")
            if "max_cost_micro_usd" in budget:
                v = budget["max_cost_micro_usd"]
                if not isinstance(v, int) or isinstance(v, bool) or v < 0:
                    errors.append("budget.max_cost_micro_usd must be an integer >= 0")

    usage = trace.get("usage")
    if not isinstance(usage, dict):
        errors.append("usage must be an object")
    else:
        for k in ("input_tokens", "cached_input_tokens", "output_tokens", "cost_micro_usd"):
            v = usage.get(k)
            if not isinstance(v, int) or isinstance(v, bool) or v < 0:
                errors.append(f"usage.{k} must be an integer >= 0")

    steps = trace.get("steps")
    if not isinstance(steps, list):
        errors.append("steps must be an array")
    else:
        valid_kinds = {k.value for k in StepKind}
        valid_access = {a.value for a in ToolAccess}
        valid_ledger = {s.value for s in LedgerState}
        valid_policy = {p.value for p in PolicyDecision}
        for i, step in enumerate(steps):
            if not isinstance(step, dict):
                errors.append(f"steps[{i}] must be an object")
                continue
            extra_step = set(step.keys()) - _STEP_ALLOWED_KEYS
            if extra_step:
                errors.append(f"steps[{i}] has unexpected keys: {sorted(extra_step)}")
            if not isinstance(step.get("index"), int) or step["index"] < 0:
                errors.append(f"steps[{i}].index must be integer >= 0")
            if step.get("kind") not in valid_kinds:
                errors.append(f"steps[{i}].kind invalid: {step.get('kind')!r}")
            if not isinstance(step.get("latency_ms"), int) or step["latency_ms"] < 0:
                errors.append(f"steps[{i}].latency_ms must be integer >= 0")
            if "tool_access" in step and step["tool_access"] not in valid_access:
                errors.append(f"steps[{i}].tool_access invalid")
            if "ledger_state" in step and step["ledger_state"] not in valid_ledger:
                errors.append(f"steps[{i}].ledger_state invalid")
            if "policy_decision" in step and step["policy_decision"] not in valid_policy:
                errors.append(f"steps[{i}].policy_decision invalid")

    return errors


def _atomic_write_json(target: Path, payload: dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".trace-", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, target)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


@dataclass
class Checkpoint:
    run_id: str
    trace_id: str
    agent_name: str
    prompt_version: str
    model: str
    status: RunStatus
    started_at: str
    turn_count: int
    messages: list[dict[str, Any]]
    budget: Budget
    usage: Usage
    steps: list[TraceStep]
    ledger: ToolLedger
    pending_tool_calls: list[ToolCall] = field(default_factory=list)
    granted_keys: list[str] = field(default_factory=list)
    final_output: str | None = None
    version: int = CHECKPOINT_VERSION

    def save(self, path: str | Path) -> None:
        payload = {
            "schema_version": self.version,
            "run_id": self.run_id,
            "trace_id": self.trace_id,
            "agent_name": self.agent_name,
            "prompt_version": self.prompt_version,
            "model": self.model,
            "status": self.status.value,
            "started_at": self.started_at,
            "turn_count": self.turn_count,
            "messages": copy.deepcopy(self.messages),
            "budget": self.budget.to_dict(),
            "usage": self.usage.to_dict(),
            "steps": [s.to_dict() for s in self.steps],
            "ledger": self.ledger.to_list(),
            "granted_keys": list(self.granted_keys),
            "pending_tool_calls": [
                {
                    "call_id": tc.call_id,
                    "tool_name": tc.tool_name,
                    "arguments": tc.arguments,
                }
                for tc in self.pending_tool_calls
            ],
            "final_output": self.final_output,
        }
        _atomic_write_json(Path(path), payload)

    @classmethod
    def load(cls, path: str | Path) -> Checkpoint:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        version = int(raw.get("schema_version", 1))
        if version < 1 or version > CHECKPOINT_VERSION:
            raise ValueError(f"unsupported checkpoint version: {version}")
        return cls(
            version=version,
            run_id=str(raw["run_id"]),
            trace_id=str(raw["trace_id"]),
            agent_name=str(raw["agent_name"]),
            prompt_version=str(raw["prompt_version"]),
            model=str(raw["model"]),
            status=RunStatus(raw["status"]),
            started_at=str(raw["started_at"]),
            turn_count=int(raw["turn_count"]),
            messages=list(raw["messages"]),
            budget=Budget.from_dict(raw["budget"]),
            usage=Usage.from_dict(raw["usage"]),
            steps=[TraceStep.from_dict(s) for s in raw["steps"]],
            ledger=ToolLedger.from_list(raw["ledger"]),
            granted_keys=[str(k) for k in raw.get("granted_keys", [])],
            pending_tool_calls=[
                ToolCall(
                    call_id=str(tc["call_id"]),
                    tool_name=str(tc["tool_name"]),
                    arguments=dict(tc.get("arguments") or {}),
                )
                for tc in raw.get("pending_tool_calls", [])
            ],
            final_output=raw.get("final_output"),
        )

    def resume_hitl(
        self,
        *,
        approved: bool,
        grant_key: GrantKey | None = None,
    ) -> tuple[Checkpoint, PolicyDecision]:
        if self.status != RunStatus.WAITING_HITL or not self.pending_tool_calls:
            raise ValueError("checkpoint is not in waiting_hitl state")
        grants = list(self.granted_keys)
        if approved and grant_key is not None:
            key = grant_key.key()
            if key and key not in grants:
                grants.append(key)
        resumed = copy.deepcopy(self)
        resumed.status = RunStatus.RUNNING
        resumed.granted_keys = grants
        decision = PolicyDecision.HITL_APPROVED if approved else PolicyDecision.HITL_REJECTED
        return resumed, decision


class ScriptedModel:
    """Zero-network deterministic model for offline replay and AgentLoop testing."""

    def __init__(self, turns: Sequence[ModelResponse]) -> None:
        self._turns = list(turns)
        self._index = 0
        self.recorded_requests: list[list[dict[str, Any]]] = []

    def __call__(self, messages: list[dict[str, Any]], turn_idx: int) -> ModelResponse:
        self.recorded_requests.append(copy.deepcopy(messages))
        idx = turn_idx if turn_idx < len(self._turns) else self._index
        if idx >= len(self._turns):
            raise RuntimeError(f"ScriptedModel exhausted at turn {turn_idx}")
        self._index = idx + 1
        return self._turns[idx]


@dataclass
class RunResult:
    output: str | None
    trace: AgentTrace
    ledger: ToolLedger
    messages: list[dict[str, Any]]


ModelFn = Callable[[list[dict[str, Any]], int], ModelResponse]


class AgentLoop:
    """Deterministic tool-using agent loop with strict budgets, HITL gate, and checkpoints."""

    def __init__(
        self,
        *,
        model_fn: ModelFn,
        tools: dict[str, ToolSpec] | None = None,
        policy_gate: PolicyGate | None = None,
        permission_rules: Sequence[PermissionRule] | None = None,
        untrusted_taint: bool = False,
        granted_keys: Sequence[str] | None = None,
        budget: Budget | None = None,
        agent_name: str = "onecat-agent",
        prompt_version: str = "v1",
        model: str = "mock-model",
        checkpoint_path: str | Path | None = None,
    ) -> None:
        self._model_fn = model_fn
        self._tools = dict(tools or {})
        self._explicit_policy_gate = policy_gate is not None
        self._policy_gate = policy_gate or PolicyGate()
        self._permission_rules = list(permission_rules) if permission_rules else []
        self._untrusted_taint = bool(untrusted_taint)
        self._granted_keys = frozenset(str(k) for k in (granted_keys or ()))
        self._budget = budget or Budget()
        self._agent_name = agent_name
        self._prompt_version = prompt_version
        self._model = model
        self._checkpoint_path = Path(checkpoint_path) if checkpoint_path else None

    def run(
        self,
        user_prompt: str,
        *,
        run_id: str | None = None,
        trace_id: str | None = None,
        cancel_token: CancellationToken | None = None,
        granted_keys: Sequence[str] | None = None,
    ) -> RunResult:
        state = Checkpoint(
            run_id=run_id or f"run_{uuid.uuid4().hex[:12]}",
            trace_id=trace_id or f"tr_{uuid.uuid4().hex[:12]}",
            agent_name=self._agent_name,
            prompt_version=self._prompt_version,
            model=self._model,
            status=RunStatus.RUNNING,
            started_at=_utc_now_iso(),
            turn_count=0,
            messages=[{"role": "user", "content": user_prompt}],
            budget=self._budget,
            usage=Usage(),
            steps=[],
            ledger=ToolLedger(),
            granted_keys=sorted(self._granted_keys | frozenset(str(k) for k in (granted_keys or ()))),
        )
        grants = frozenset(state.granted_keys)
        return self._execute(state, cancel_token=cancel_token, grants=grants)

    def resume(
        self,
        checkpoint_path: str | Path,
        *,
        cancel_token: CancellationToken | None = None,
        granted_keys: Sequence[str] | None = None,
    ) -> RunResult:
        state = Checkpoint.load(checkpoint_path)
        self._checkpoint_path = Path(checkpoint_path)
        state.status = RunStatus.RUNNING
        grants = self._granted_keys | frozenset(state.granted_keys) | frozenset(str(k) for k in (granted_keys or ()))
        return self._execute(state, cancel_token=cancel_token, grants=grants)

    def _evaluate_tool_policy(
        self,
        state: Checkpoint,
        spec: ToolSpec,
        tc: ToolCall,
        grants: frozenset[str],
    ) -> PolicyDecision | None:
        if self._permission_rules:
            composed = self._permission_rules[-1]
            for rule in reversed(self._permission_rules[:-1]):
                composed = override(rule, composed)

            effect = composed.evaluate(
                PermissionContext(
                    tool_name=spec.name,
                    tool_access=spec.access,
                    untrusted_taint=self._untrusted_taint,
                    grants=grants,
                )
            )
            if effect == PermissionEffect.ASK:
                return None
            if effect != PermissionEffect.ALLOW:
                return PolicyDecision.DENY
            if not self._explicit_policy_gate:
                return PolicyDecision.ALLOW

        return self._policy_gate.evaluate(
            PolicyRequest(
                tool_name=spec.name,
                tool_access=spec.access,
                arguments=tc.arguments,
                run_id=state.run_id,
                trace_id=state.trace_id,
            )
        )

    def _execute(
        self,
        state: Checkpoint,
        *,
        cancel_token: CancellationToken | None,
        grants: frozenset[str] = frozenset(),
    ) -> RunResult:
        token = cancel_token or CancellationToken()

        if state.pending_tool_calls:
            paused = self._process_tool_calls(state, list(state.pending_tool_calls), token, grants=grants)
            if paused is not None:
                return paused

        while True:
            if token.is_cancelled:
                return self._finalize(state, RunStatus.CANCELLED)

            if self._is_budget_exceeded(state):
                state.steps.append(
                    TraceStep(
                        index=len(state.steps),
                        kind=StepKind.GUARDRAIL,
                        latency_ms=0,
                        error_code="budget_exceeded",
                    )
                )
                return self._finalize(state, RunStatus.BUDGET_EXCEEDED)

            t0 = time.monotonic()
            try:
                response = self._model_fn(list(state.messages), state.turn_count)
            except Exception as exc:
                latency_ms = int((time.monotonic() - t0) * 1000)
                state.steps.append(
                    TraceStep(
                        index=len(state.steps),
                        kind=StepKind.MODEL_CALL,
                        latency_ms=latency_ms,
                        error_code=type(exc).__name__,
                    )
                )
                return self._finalize(state, RunStatus.FAILED)

            latency_ms = int((time.monotonic() - t0) * 1000)
            state.turn_count += 1
            state.usage.add(
                input_tokens=response.input_tokens,
                cached_input_tokens=response.cached_input_tokens,
                output_tokens=response.output_tokens,
                cost_micro_usd=response.cost_micro_usd,
            )
            state.steps.append(
                TraceStep(
                    index=len(state.steps),
                    kind=StepKind.MODEL_CALL,
                    latency_ms=latency_ms,
                )
            )

            if token.is_cancelled:
                return self._finalize(state, RunStatus.CANCELLED)

            if (
                state.usage.input_tokens > state.budget.max_input_tokens
                or state.usage.cost_micro_usd > state.budget.max_cost_micro_usd
            ):
                state.steps.append(
                    TraceStep(
                        index=len(state.steps),
                        kind=StepKind.GUARDRAIL,
                        latency_ms=0,
                        error_code="budget_exceeded",
                    )
                )
                return self._finalize(state, RunStatus.BUDGET_EXCEEDED)

            if response.tool_calls:
                state.messages.append(
                    {
                        "role": "assistant",
                        "content": response.output_text or "",
                        "tool_calls": [
                            {
                                "id": tc.call_id,
                                "type": "function",
                                "function": {
                                    "name": tc.tool_name,
                                    "arguments": json.dumps(tc.arguments, ensure_ascii=False),
                                },
                            }
                            for tc in response.tool_calls
                        ],
                    }
                )
                state.pending_tool_calls = list(response.tool_calls)
                paused = self._process_tool_calls(state, list(response.tool_calls), token, grants=grants)
                if paused is not None:
                    return paused

                self._maybe_checkpoint(state)
                continue

            if response.output_text is not None:
                state.messages.append({"role": "assistant", "content": response.output_text})

            state.final_output = response.output_text
            self._maybe_checkpoint(state)
            return self._finalize(state, RunStatus.COMPLETED)

    def _process_tool_calls(
        self,
        state: Checkpoint,
        calls: list[ToolCall],
        token: CancellationToken,
        *,
        grants: frozenset[str] = frozenset(),
    ) -> RunResult | None:
        remaining = list(calls)
        for tc in calls:
            if token.is_cancelled:
                state.pending_tool_calls = remaining
                return self._finalize(state, RunStatus.CANCELLED)

            existing = state.ledger.get(tc.call_id)
            if existing is not None and existing.state == LedgerState.SUCCEEDED:
                remaining.pop(0)
                state.pending_tool_calls = remaining
                continue

            spec = self._tools.get(tc.tool_name)
            if spec is None:
                state.ledger.register(tc.call_id, tc.tool_name, ToolAccess.READ, tc.arguments)
                state.ledger.mark_failed(
                    tc.call_id,
                    error_code="unknown_tool",
                    error_message=f"tool not registered: {tc.tool_name}",
                    policy_decision=PolicyDecision.DENY.value,
                )
                state.steps.append(
                    TraceStep(
                        index=len(state.steps),
                        kind=StepKind.TOOL_CALL,
                        latency_ms=0,
                        tool_name=tc.tool_name,
                        tool_access=ToolAccess.READ,
                        ledger_state=LedgerState.FAILED,
                        policy_decision=PolicyDecision.DENY,
                        error_code="unknown_tool",
                    )
                )
                state.messages.append(
                    {
                        "role": "tool",
                        "call_id": tc.call_id,
                        "tool_name": tc.tool_name,
                        "content": json.dumps({"error": "unknown_tool"}),
                    }
                )
                remaining.pop(0)
                state.pending_tool_calls = remaining
                continue

            state.ledger.register(tc.call_id, spec.name, spec.access, tc.arguments)
            decision = self._evaluate_tool_policy(state, spec, tc, grants)

            if decision is None:
                state.pending_tool_calls = remaining
                state.status = RunStatus.WAITING_HITL
                self._maybe_checkpoint(state)
                return self._finalize(state, RunStatus.WAITING_HITL, finished=False)

            if decision in (PolicyDecision.DENY, PolicyDecision.HITL_REJECTED):
                err_code = "hitl_rejected" if decision == PolicyDecision.HITL_REJECTED else "policy_denied"
                state.ledger.mark_failed(
                    tc.call_id,
                    error_code=err_code,
                    error_message=f"blocked by policy: {decision.value}",
                    policy_decision=decision.value,
                )
                state.steps.append(
                    TraceStep(
                        index=len(state.steps),
                        kind=StepKind.TOOL_CALL,
                        latency_ms=0,
                        tool_name=spec.name,
                        tool_access=spec.access,
                        ledger_state=LedgerState.FAILED,
                        policy_decision=decision,
                        error_code=err_code,
                    )
                )
                state.messages.append(
                    {
                        "role": "tool",
                        "call_id": tc.call_id,
                        "tool_name": spec.name,
                        "content": json.dumps({"error": err_code}),
                    }
                )
                remaining.pop(0)
                state.pending_tool_calls = remaining
                continue

            state.ledger.mark_running(tc.call_id, policy_decision=decision.value)
            t0 = time.monotonic()
            try:
                result = spec.handler(tc.arguments)
                latency_ms = int((time.monotonic() - t0) * 1000)
                state.ledger.mark_succeeded(tc.call_id, result=result, latency_ms=latency_ms)
                state.steps.append(
                    TraceStep(
                        index=len(state.steps),
                        kind=StepKind.TOOL_CALL,
                        latency_ms=latency_ms,
                        tool_name=spec.name,
                        tool_access=spec.access,
                        ledger_state=LedgerState.SUCCEEDED,
                        policy_decision=decision,
                    )
                )
                state.messages.append(
                    {
                        "role": "tool",
                        "call_id": tc.call_id,
                        "tool_name": spec.name,
                        "content": json.dumps(result, ensure_ascii=False),
                    }
                )
            except Exception as exc:
                latency_ms = int((time.monotonic() - t0) * 1000)
                err_code = "tool_execution_error"
                state.ledger.mark_failed(
                    tc.call_id,
                    error_code=err_code,
                    error_message=str(exc),
                    policy_decision=decision.value,
                    latency_ms=latency_ms,
                )
                state.steps.append(
                    TraceStep(
                        index=len(state.steps),
                        kind=StepKind.TOOL_CALL,
                        latency_ms=latency_ms,
                        tool_name=spec.name,
                        tool_access=spec.access,
                        ledger_state=LedgerState.FAILED,
                        policy_decision=decision,
                        error_code=err_code,
                    )
                )
                state.messages.append(
                    {
                        "role": "tool",
                        "call_id": tc.call_id,
                        "tool_name": spec.name,
                        "content": json.dumps({"error": err_code, "message": str(exc)}),
                    }
                )

            remaining.pop(0)
            state.pending_tool_calls = remaining

        return None

    def _is_budget_exceeded(self, state: Checkpoint) -> bool:
        return (
            state.turn_count >= state.budget.max_steps
            or state.usage.input_tokens >= state.budget.max_input_tokens
            or state.usage.cost_micro_usd >= state.budget.max_cost_micro_usd
        )

    def _maybe_checkpoint(self, state: Checkpoint) -> None:
        if self._checkpoint_path is None:
            return
        t0 = time.monotonic()
        state.save(self._checkpoint_path)
        latency_ms = int((time.monotonic() - t0) * 1000)
        state.steps.append(
            TraceStep(
                index=len(state.steps),
                kind=StepKind.CHECKPOINT,
                latency_ms=latency_ms,
            )
        )
        state.save(self._checkpoint_path)

    def _finalize(
        self,
        state: Checkpoint,
        status: RunStatus,
        *,
        finished: bool = True,
    ) -> RunResult:
        state.status = status
        trace = AgentTrace(
            run_id=state.run_id,
            trace_id=state.trace_id,
            agent_name=state.agent_name,
            prompt_version=state.prompt_version,
            model=state.model,
            status=status,
            started_at=state.started_at,
            finished_at=_utc_now_iso() if finished else None,
            budget=state.budget,
            usage=state.usage,
            steps=list(state.steps),
        )
        return RunResult(
            output=state.final_output,
            trace=trace,
            ledger=state.ledger,
            messages=list(state.messages),
        )


class TraceRecorder:
    """Thread-safe execution trace, budget, policy, and tool-ledger recorder for batch pipeline roles."""

    def __init__(
        self,
        *,
        agent_name: str,
        prompt_version: str = "v1",
        model: str = "deepseek-v4.1-flash",
        budget: Budget | None = None,
        permission_rules: Sequence[PermissionRule] | None = None,
        granted_keys: Sequence[str] | None = None,
        untrusted_taint: bool = False,
    ) -> None:
        self._lock = threading.Lock()
        self.run_id = f"{agent_name}_{uuid.uuid4().hex[:10]}"
        self.trace_id = f"tr_{uuid.uuid4().hex[:12]}"
        self.agent_name = agent_name
        self.prompt_version = prompt_version
        self.model = model
        self.budget = budget or Budget(max_steps=500, max_input_tokens=5_000_000, max_cost_micro_usd=50_000_000)
        self.usage = Usage()
        self.steps: list[TraceStep] = []
        self.ledger = ToolLedger()
        self.started_at = _utc_now_iso()
        self._rules = list(permission_rules or [PermissionRule.untrusted_taint_guard().fallback(PermissionRule.default_access())])
        self._grants = frozenset(str(k) for k in (granted_keys or ()))
        self._untrusted_taint = bool(untrusted_taint)

    def record_model_call(
        self,
        *,
        latency_ms: int,
        input_tokens: int = 0,
        cached_input_tokens: int = 0,
        output_tokens: int = 0,
        error_code: str | None = None,
    ) -> None:
        with self._lock:
            self.usage.add(
                input_tokens=input_tokens,
                cached_input_tokens=cached_input_tokens,
                output_tokens=output_tokens,
            )
            self.steps.append(
                TraceStep(
                    index=len(self.steps),
                    kind=StepKind.MODEL_CALL,
                    latency_ms=max(0, int(latency_ms)),
                    error_code=error_code,
                )
            )

    def check_policy(self, tool_name: str, access: ToolAccess, scope: str = "") -> PolicyDecision:
        composed = self._rules[-1]
        for rule in reversed(self._rules[:-1]):
            composed = override(rule, composed)
        effect = composed.evaluate(
            PermissionContext(
                tool_name=tool_name,
                tool_access=access,
                scope=scope,
                untrusted_taint=self._untrusted_taint,
                grants=self._grants,
            )
        )
        if effect == PermissionEffect.ALLOW:
            return PolicyDecision.ALLOW
        return PolicyDecision.DENY

    def run_tool(
        self,
        tool_name: str,
        access: ToolAccess,
        fn: Callable[[], Any],
        *,
        arguments: dict[str, Any] | None = None,
        scope: str = "",
    ) -> Any:
        call_id = f"{tool_name}_{uuid.uuid4().hex[:8]}"
        decision = self.check_policy(tool_name, access, scope=scope)
        with self._lock:
            self.ledger.register(call_id, tool_name, access, arguments)
            if decision != PolicyDecision.ALLOW:
                self.ledger.mark_failed(
                    call_id,
                    error_code="policy_denied",
                    error_message=f"blocked by policy for {tool_name}",
                    policy_decision=decision.value,
                )
                self.steps.append(
                    TraceStep(
                        index=len(self.steps),
                        kind=StepKind.TOOL_CALL,
                        latency_ms=0,
                        tool_name=tool_name,
                        tool_access=access,
                        ledger_state=LedgerState.FAILED,
                        policy_decision=decision,
                        error_code="policy_denied",
                    )
                )
                raise PermissionError(f"工具 {tool_name} 未获写权限授权（需要 GrantKey）")
            self.ledger.mark_running(call_id, policy_decision=decision.value)

        t0 = time.monotonic()
        try:
            res = fn()
        except Exception as exc:
            latency_ms = int((time.monotonic() - t0) * 1000)
            with self._lock:
                self.ledger.mark_failed(
                    call_id,
                    error_code=type(exc).__name__,
                    error_message=str(exc),
                    policy_decision=decision.value,
                    latency_ms=latency_ms,
                )
                self.steps.append(
                    TraceStep(
                        index=len(self.steps),
                        kind=StepKind.TOOL_CALL,
                        latency_ms=latency_ms,
                        tool_name=tool_name,
                        tool_access=access,
                        ledger_state=LedgerState.FAILED,
                        policy_decision=decision,
                        error_code=type(exc).__name__,
                    )
                )
            raise

        latency_ms = int((time.monotonic() - t0) * 1000)
        with self._lock:
            self.ledger.mark_succeeded(call_id, result={"ok": True}, latency_ms=latency_ms)
            self.steps.append(
                TraceStep(
                    index=len(self.steps),
                    kind=StepKind.TOOL_CALL,
                    latency_ms=latency_ms,
                    tool_name=tool_name,
                    tool_access=access,
                    ledger_state=LedgerState.SUCCEEDED,
                    policy_decision=decision,
                )
            )
        return res

    def finalize(self, status: RunStatus = RunStatus.COMPLETED, save_dir: Path | str | None = None) -> AgentTrace:
        with self._lock:
            trace = AgentTrace(
                run_id=self.run_id,
                trace_id=self.trace_id,
                agent_name=self.agent_name,
                prompt_version=self.prompt_version,
                model=self.model,
                status=status,
                started_at=self.started_at,
                finished_at=_utc_now_iso(),
                budget=self.budget,
                usage=self.usage,
                steps=list(self.steps),
            )
        if save_dir is not None:
            out_dir = Path(save_dir)
            payload = {
                "trace": trace.to_dict(),
                "ledger": self.ledger.to_list(),
            }
            _atomic_write_json(out_dir / f"{self.run_id}.json", payload)
        return trace
