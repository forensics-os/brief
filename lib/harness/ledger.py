"""4-state ToolLedger tracking every tool invocation across retries and checkpoints."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any


class ToolAccess(StrEnum):
    READ = "read"
    WRITE = "write"


class LedgerState(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


_ALLOWED_TRANSITIONS: dict[LedgerState, frozenset[LedgerState]] = {
    LedgerState.PENDING: frozenset({LedgerState.RUNNING, LedgerState.FAILED}),
    LedgerState.RUNNING: frozenset({LedgerState.SUCCEEDED, LedgerState.FAILED}),
    LedgerState.SUCCEEDED: frozenset(),
    LedgerState.FAILED: frozenset(),
}


class LedgerTransitionError(ValueError):
    """Raised when an invalid state transition is attempted on a ledger entry."""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


@dataclass
class LedgerEntry:
    call_id: str
    tool_name: str
    tool_access: ToolAccess
    arguments: dict[str, Any] = field(default_factory=dict)
    state: LedgerState = LedgerState.PENDING
    policy_decision: str | None = None
    result: Any = None
    error_code: str | None = None
    error_message: str | None = None
    created_at: str = field(default_factory=_utc_now_iso)
    started_at: str | None = None
    finished_at: str | None = None
    latency_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "call_id": self.call_id,
            "tool_name": self.tool_name,
            "tool_access": self.tool_access.value,
            "arguments": self.arguments,
            "state": self.state.value,
            "policy_decision": self.policy_decision,
            "result": self.result,
            "error_code": self.error_code,
            "error_message": self.error_message,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "latency_ms": self.latency_ms,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LedgerEntry:
        return cls(
            call_id=str(data["call_id"]),
            tool_name=str(data["tool_name"]),
            tool_access=ToolAccess(data["tool_access"]),
            arguments=dict(data.get("arguments") or {}),
            state=LedgerState(data["state"]),
            policy_decision=data.get("policy_decision"),
            result=data.get("result"),
            error_code=data.get("error_code"),
            error_message=data.get("error_message"),
            created_at=str(data.get("created_at") or _utc_now_iso()),
            started_at=data.get("started_at"),
            finished_at=data.get("finished_at"),
            latency_ms=int(data.get("latency_ms", 0)),
        )


class ToolLedger:
    """In-memory and checkpoint-serializable 4-state ledger for tool calls."""

    def __init__(self, entries: list[LedgerEntry] | None = None) -> None:
        self._entries: dict[str, LedgerEntry] = {}
        self._order: list[str] = []
        for entry in entries or []:
            self._entries[entry.call_id] = entry
            self._order.append(entry.call_id)

    def register(
        self,
        call_id: str,
        tool_name: str,
        tool_access: ToolAccess,
        arguments: dict[str, Any] | None = None,
    ) -> LedgerEntry:
        if call_id in self._entries:
            return self._entries[call_id]
        entry = LedgerEntry(
            call_id=call_id,
            tool_name=tool_name,
            tool_access=tool_access,
            arguments=dict(arguments or {}),
            state=LedgerState.PENDING,
        )
        self._entries[call_id] = entry
        self._order.append(call_id)
        return entry

    def get(self, call_id: str) -> LedgerEntry | None:
        return self._entries.get(call_id)

    def entries(self) -> list[LedgerEntry]:
        return [self._entries[cid] for cid in self._order]

    def _require_transition(self, call_id: str, target: LedgerState) -> LedgerEntry:
        entry = self._entries.get(call_id)
        if entry is None:
            raise KeyError(f"unknown ledger call_id: {call_id}")
        allowed = _ALLOWED_TRANSITIONS[entry.state]
        if target not in allowed:
            raise LedgerTransitionError(
                f"invalid transition for {call_id}: {entry.state.value} -> {target.value}"
            )
        return entry

    def mark_running(self, call_id: str, policy_decision: str | None = None) -> LedgerEntry:
        entry = self._require_transition(call_id, LedgerState.RUNNING)
        entry.state = LedgerState.RUNNING
        if policy_decision is not None:
            entry.policy_decision = policy_decision
        entry.started_at = _utc_now_iso()
        return entry

    def mark_succeeded(
        self,
        call_id: str,
        result: Any,
        latency_ms: int = 0,
    ) -> LedgerEntry:
        entry = self._require_transition(call_id, LedgerState.SUCCEEDED)
        entry.state = LedgerState.SUCCEEDED
        entry.result = result
        entry.finished_at = _utc_now_iso()
        entry.latency_ms = max(0, int(latency_ms))
        return entry

    def mark_failed(
        self,
        call_id: str,
        error_code: str,
        error_message: str,
        policy_decision: str | None = None,
        latency_ms: int = 0,
    ) -> LedgerEntry:
        entry = self._require_transition(call_id, LedgerState.FAILED)
        entry.state = LedgerState.FAILED
        entry.error_code = error_code
        entry.error_message = error_message
        if policy_decision is not None:
            entry.policy_decision = policy_decision
        entry.finished_at = _utc_now_iso()
        entry.latency_ms = max(0, int(latency_ms))
        return entry

    def to_list(self) -> list[dict[str, Any]]:
        return [entry.to_dict() for entry in self.entries()]

    @classmethod
    def from_list(cls, items: list[dict[str, Any]]) -> ToolLedger:
        return cls([LedgerEntry.from_dict(raw) for raw in items])
