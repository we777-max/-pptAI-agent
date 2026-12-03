from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ValidationError

from ..workflow import WorkflowCancelled, WorkflowFatalError


class ToolError(RuntimeError):
    """Base error returned by agent tools. Tool failures are never silently ignored."""


class ToolPermissionError(ToolError):
    pass


class ToolValidationError(ToolError):
    pass


@dataclass
class ToolContext:
    run_id: str
    request: str
    deck_summary: str
    history: tuple[str, ...] = ()
    attachments: tuple[str, ...] = ()
    # Safe metadata only. File-system paths never leave the Vision Intake boundary.
    image_attachments: tuple[dict[str, str], ...] = ()
    target_slide_id: str | None = None
    style_template: str | None = None
    retrieved_knowledge: tuple[dict[str, Any], ...] = ()
    retrieved_memories: tuple[dict[str, Any], ...] = ()
    brand_assets: tuple[dict[str, Any], ...] = ()
    skills: tuple[dict[str, Any], ...] = ()
    mcp_tools: tuple[dict[str, Any], ...] = ()
    mcp_caller: Callable[[str, dict[str, Any], str], dict[str, Any]] | None = None
    emit: Callable[[str, dict[str, Any]], None] | None = None
    is_cancelled: Callable[[], bool] | None = None
    artifacts: dict[str, Any] = field(default_factory=dict)
    audit_log: list[dict[str, Any]] = field(default_factory=list)


ToolHandler = Callable[[ToolContext, BaseModel], BaseModel]


@dataclass(frozen=True)
class AgentTool:
    name: str
    description: str
    input_model: type[BaseModel]
    output_model: type[BaseModel]
    handler: ToolHandler


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, AgentTool] = {}
        self._role_tools: dict[str, set[str]] = {}

    def register(self, tool: AgentTool, *, roles: set[str]) -> None:
        if tool.name in self._tools:
            raise ValueError(f"duplicate tool: {tool.name}")
        self._tools[tool.name] = tool
        for role in roles:
            self._role_tools.setdefault(role, set()).add(tool.name)

    def get(self, role: str, name: str) -> AgentTool:
        if name not in self._role_tools.get(role, set()):
            raise ToolPermissionError(f"agent role {role!r} cannot call tool {name!r}")
        try:
            return self._tools[name]
        except KeyError as exc:
            raise ToolError(f"unknown tool: {name}") from exc

    def names_for(self, role: str) -> tuple[str, ...]:
        return tuple(sorted(self._role_tools.get(role, set())))


class ToolExecutor:
    def __init__(self, registry: ToolRegistry, context: ToolContext):
        self.registry = registry
        self.context = context

    def execute(
        self, role: str, name: str, payload: dict[str, Any] | BaseModel
    ) -> BaseModel:
        if self.context.is_cancelled and self.context.is_cancelled():
            raise WorkflowCancelled("Agent workflow canceled before tool execution")
        tool = self.registry.get(role, name)
        self.context.artifacts["_active_role"] = role
        raw = (
            payload.model_dump(mode="json")
            if isinstance(payload, BaseModel)
            else payload
        )
        try:
            parsed = tool.input_model.model_validate(raw)
        except ValidationError as exc:
            raise ToolValidationError(f"invalid input for {name}: {exc}") from exc
        call_id = f"{role}:{name}:{len(self.context.audit_log) + 1}"
        if self.context.emit:
            self.context.emit(
                "tool.started",
                {"call_id": call_id, "role": role, "tool": name},
            )
        try:
            result = tool.handler(self.context, parsed)
            if self.context.is_cancelled and self.context.is_cancelled():
                raise WorkflowCancelled("Agent workflow canceled during tool execution")
            validated = tool.output_model.model_validate(result.model_dump(mode="json"))
        except ValidationError as exc:
            self._emit_failure(call_id, role, name, exc)
            raise ToolValidationError(f"invalid output for {name}: {exc}") from exc
        except WorkflowFatalError as exc:
            self._emit_failure(call_id, role, name, exc)
            raise
        except ToolError as exc:
            self._emit_failure(call_id, role, name, exc)
            raise
        except Exception as exc:
            self._emit_failure(call_id, role, name, exc)
            raise ToolError(f"tool {name} failed: {exc}") from exc
        self.context.audit_log.append(
            {
                "role": role,
                "tool": name,
                "input": raw,
                "output": validated.model_dump(mode="json"),
            }
        )
        if self.context.emit:
            self.context.emit(
                "tool.completed",
                {"call_id": call_id, "role": role, "tool": name},
            )
        return validated

    def _emit_failure(
        self, call_id: str, role: str, name: str, exc: Exception
    ) -> None:
        if self.context.emit:
            self.context.emit(
                "tool.failed",
                {
                    "call_id": call_id,
                    "role": role,
                    "tool": name,
                    "error": str(exc)[:500],
                },
            )
