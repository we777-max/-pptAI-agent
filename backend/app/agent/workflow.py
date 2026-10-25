from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from time import monotonic
from typing import Any, TypeVar

T = TypeVar("T")
EventCallback = Callable[[str, dict[str, Any]], None]


class WorkflowError(RuntimeError):
    """Base error for failures owned by the orchestration layer."""


class WorkflowFatalError(WorkflowError):
    """A contract, cancellation, or budget error that must not be retried."""


class WorkflowCancelled(WorkflowFatalError):
    pass


class WorkflowLimitExceeded(WorkflowFatalError):
    pass


@dataclass(frozen=True)
class WorkflowPolicy:
    max_tasks: int
    token_budget: int
    token_reserve_per_task: int = 128


class WorkflowRuntime:
    """Small, declarative runtime for observable PPT-agent phases.

    The model may choose a validated RunPlan, but it never executes arbitrary
    workflow code. Every phase has paired lifecycle events and a checkpoint.
    """

    def __init__(
        self,
        *,
        run_id: str,
        emit: EventCallback,
        checkpoint: Callable[[str, dict[str, Any]], None],
        is_cancelled: Callable[[], bool],
    ) -> None:
        self.run_id = run_id
        self.emit = emit
        self.checkpoint = checkpoint
        self.is_cancelled = is_cancelled
        self.started = False
        self.completed_phases: list[str] = []

    def start(self, *, intent: str, stages: list[str]) -> None:
        self.check_cancelled()
        self.started = True
        self.emit(
            "workflow.started",
            {"run_id": self.run_id, "intent": intent, "stages": stages},
        )

    def phase(
        self,
        name: str,
        call: Callable[[], T],
        *,
        optional: bool = False,
        metadata: dict[str, Any] | None = None,
    ) -> T | None:
        self.check_cancelled()
        payload = {"phase": name, **(metadata or {})}
        self.emit("workflow.phase_started", payload)
        started = monotonic()
        try:
            result = call()
            self.check_cancelled()
        except WorkflowCancelled:
            self.emit(
                "workflow.phase_ended",
                {**payload, "status": "canceled", "duration_ms": _elapsed(started)},
            )
            raise
        except WorkflowFatalError as exc:
            self.emit(
                "workflow.phase_ended",
                {
                    **payload,
                    "status": "failed",
                    "duration_ms": _elapsed(started),
                    "error": str(exc)[:500],
                },
            )
            raise
        except Exception as exc:
            status = "skipped" if optional else "failed"
            self.emit(
                "workflow.phase_ended",
                {
                    **payload,
                    "status": status,
                    "duration_ms": _elapsed(started),
                    "error": str(exc)[:500],
                },
            )
            if optional:
                return None
            raise
        self.completed_phases.append(name)
        checkpoint_payload = {
            "completed_phases": list(self.completed_phases),
            "last_phase": name,
        }
        self.checkpoint(name, checkpoint_payload)
        self.emit(
            "workflow.phase_ended",
            {**payload, "status": "completed", "duration_ms": _elapsed(started)},
        )
        return result

    def finish(self, *, verdict: str) -> None:
        self.emit(
            "workflow.completed",
            {
                "run_id": self.run_id,
                "status": "completed",
                "verdict": verdict,
                "completed_phases": list(self.completed_phases),
            },
        )

    def fail(self, exc: Exception) -> None:
        self.emit(
            "workflow.failed",
            {
                "run_id": self.run_id,
                "error": str(exc)[:500],
                "completed_phases": list(self.completed_phases),
            },
        )

    def check_cancelled(self) -> None:
        if self.is_cancelled():
            raise WorkflowCancelled("Agent workflow canceled by user")


def _elapsed(started: float) -> int:
    return max(0, int((monotonic() - started) * 1000))
