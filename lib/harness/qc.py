"""Two-stage DualGateQC: cheap deterministic gates before optional LLM audit."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Callable, Sequence


class GateSeverity(StrEnum):
    ERROR = "error"
    WARNING = "warning"


@dataclass(frozen=True)
class GateCheckResult:
    name: str
    passed: bool
    message: str = ""
    severity: GateSeverity = GateSeverity.ERROR
    issue_type: str = ""


@dataclass(frozen=True)
class LLMAuditResult:
    passed: bool
    score: float
    issues: tuple[dict[str, Any], ...] = ()
    blocked_excerpts: tuple[str, ...] = ()
    rationale: str = ""
    method: str = ""


@dataclass(frozen=True)
class DualGateReport:
    passed: bool
    stage_reached: str
    deterministic_results: tuple[GateCheckResult, ...]
    llm_audit: LLMAuditResult | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "stage_reached": self.stage_reached,
            "deterministic_results": [
                {
                    "name": r.name,
                    "passed": r.passed,
                    "message": r.message,
                    "severity": r.severity.value,
                    "issue_type": r.issue_type,
                }
                for r in self.deterministic_results
            ],
            "llm_audit": (
                {
                    "passed": self.llm_audit.passed,
                    "score": self.llm_audit.score,
                    "issues": list(self.llm_audit.issues),
                    "blocked_excerpts": list(self.llm_audit.blocked_excerpts),
                    "rationale": self.llm_audit.rationale,
                    "method": self.llm_audit.method,
                }
                if self.llm_audit is not None
                else None
            ),
        }


DeterministicGate = Callable[[Any], GateCheckResult]
LLMAuditor = Callable[[Any, list[GateCheckResult]], LLMAuditResult]


class DualGateQC:
    """Runs deterministic structural gates first and short-circuits before LLM audit on hard failures."""

    def __init__(
        self,
        *,
        deterministic_gates: Sequence[DeterministicGate] = (),
        llm_auditor: LLMAuditor | None = None,
    ) -> None:
        self._deterministic_gates = list(deterministic_gates)
        self._llm_auditor = llm_auditor

    def run_deterministic_gates(self, artifact: Any) -> list[GateCheckResult]:
        return [gate(artifact) for gate in self._deterministic_gates]

    def run_llm_audit(
        self,
        artifact: Any,
        deterministic_results: list[GateCheckResult],
    ) -> LLMAuditResult:
        if self._llm_auditor is None:
            return LLMAuditResult(passed=True, score=1.0, rationale="no llm auditor configured")
        return self._llm_auditor(artifact, deterministic_results)

    def evaluate(self, artifact: Any) -> DualGateReport:
        det_results = self.run_deterministic_gates(artifact)
        hard_failed = any(
            (not r.passed) and r.severity == GateSeverity.ERROR for r in det_results
        )
        if hard_failed:
            return DualGateReport(
                passed=False,
                stage_reached="deterministic",
                deterministic_results=tuple(det_results),
                llm_audit=None,
            )

        audit = self.run_llm_audit(artifact, det_results)
        return DualGateReport(
            passed=audit.passed,
            stage_reached="llm_audit",
            deterministic_results=tuple(det_results),
            llm_audit=audit,
        )
