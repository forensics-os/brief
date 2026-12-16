"""PolicyGate and composable PermissionRule algebra with GrantKey and untrusted taint guard."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Callable

from .ledger import ToolAccess


class PolicyDecision(StrEnum):
    ALLOW = "allow"
    DENY = "deny"
    HITL_APPROVED = "hitl_approved"
    HITL_REJECTED = "hitl_rejected"


class PermissionEffect(StrEnum):
    ALLOW = "allow"
    DENY = "deny"
    ASK = "ask"


@dataclass(frozen=True)
class GrantKey:
    tool_name: str
    scope: str = ""

    def key(self) -> str:
        tool = self.tool_name.strip()
        scope = self.scope.strip()
        return f"{tool}:{scope}" if scope else tool


@dataclass(frozen=True)
class PermissionContext:
    tool_name: str
    tool_access: ToolAccess
    scope: str = ""
    untrusted_taint: bool = False
    grants: frozenset[str] = frozenset()

    def has_grant(self) -> bool:
        if not self.grants:
            return False
        if self.scope and GrantKey(self.tool_name, self.scope).key() in self.grants:
            return True
        return GrantKey(self.tool_name).key() in self.grants


RuleFn = Callable[[PermissionContext], PermissionEffect | None]


class PermissionRule:
    """Composable permission rule supporting override and fallback combinators."""

    def __init__(self, fn: RuleFn) -> None:
        self._fn = fn

    def evaluate(self, ctx: PermissionContext) -> PermissionEffect | None:
        return self._fn(ctx)

    def override(self, base: PermissionRule) -> PermissionRule:
        """If self matches, its effect wins unconditionally; else delegate to base."""
        return override(self, base)

    def fallback(self, default: PermissionRule) -> PermissionRule:
        """If self returns allow or deny, keep it; if None or ask, consult default."""
        return fallback(self, default)

    @classmethod
    def allow(cls, tool_name: str) -> PermissionRule:
        return cls(
            lambda ctx: PermissionEffect.ALLOW
            if tool_name == "*" or ctx.tool_name == tool_name
            else None
        )

    @classmethod
    def deny(cls, tool_name: str) -> PermissionRule:
        return cls(
            lambda ctx: PermissionEffect.DENY
            if tool_name == "*" or ctx.tool_name == tool_name
            else None
        )

    @classmethod
    def ask(cls, tool_name: str) -> PermissionRule:
        return cls(
            lambda ctx: PermissionEffect.ASK
            if tool_name == "*" or ctx.tool_name == tool_name
            else None
        )

    @classmethod
    def untrusted_taint_guard(cls) -> PermissionRule:
        def _guard(ctx: PermissionContext) -> PermissionEffect | None:
            if not ctx.untrusted_taint or ctx.tool_access != ToolAccess.WRITE:
                return None
            if ctx.has_grant():
                return PermissionEffect.ALLOW
            return PermissionEffect.ASK

        return cls(_guard)

    @classmethod
    def default_access(cls) -> PermissionRule:
        def _default(ctx: PermissionContext) -> PermissionEffect:
            if ctx.tool_access == ToolAccess.READ:
                return PermissionEffect.ALLOW
            if ctx.tool_access == ToolAccess.WRITE:
                return PermissionEffect.ALLOW if ctx.has_grant() else PermissionEffect.ASK
            return PermissionEffect.DENY

        return cls(_default)


def override(primary: PermissionRule, base: PermissionRule) -> PermissionRule:
    def _combined(ctx: PermissionContext) -> PermissionEffect | None:
        res = primary.evaluate(ctx)
        if res is not None:
            return res
        return base.evaluate(ctx)

    return PermissionRule(_combined)


def fallback(primary: PermissionRule, default: PermissionRule) -> PermissionRule:
    def _combined(ctx: PermissionContext) -> PermissionEffect | None:
        res = primary.evaluate(ctx)
        if res is not None and res != PermissionEffect.ASK:
            return res
        return default.evaluate(ctx)

    return PermissionRule(_combined)


@dataclass(frozen=True)
class PolicyRequest:
    tool_name: str
    tool_access: ToolAccess
    arguments: dict[str, Any]
    run_id: str = ""
    trace_id: str = ""


# Returns True (approved), False (rejected), or None (defer to waiting_hitl)
HITLCallback = Callable[[PolicyRequest], bool | None]


class PolicyGate:
    """Enforces read/write separation and human-in-the-loop approval for writes."""

    def __init__(
        self,
        *,
        hitl_callback: HITLCallback | None = None,
        allowed_tools: set[str] | None = None,
        denied_tools: set[str] | None = None,
        auto_approve_writes: bool = False,
    ) -> None:
        self._hitl_callback = hitl_callback
        self._allowed_tools = set(allowed_tools) if allowed_tools is not None else None
        self._denied_tools = set(denied_tools) if denied_tools is not None else set()
        self._auto_approve_writes = auto_approve_writes

    def evaluate(self, request: PolicyRequest) -> PolicyDecision | None:
        """Evaluate tool execution policy.

        Returns a PolicyDecision, or None when HITL callback defers approval
        so the caller can pause the run in `waiting_hitl` status.
        """
        if request.tool_name in self._denied_tools:
            return PolicyDecision.DENY

        if self._allowed_tools is not None and request.tool_name not in self._allowed_tools:
            return PolicyDecision.DENY

        if request.tool_access == ToolAccess.READ:
            return PolicyDecision.ALLOW

        if self._auto_approve_writes:
            return PolicyDecision.ALLOW

        if self._hitl_callback is None:
            return PolicyDecision.DENY

        verdict = self._hitl_callback(request)
        if verdict is None:
            return None
        return PolicyDecision.HITL_APPROVED if verdict else PolicyDecision.HITL_REJECTED
