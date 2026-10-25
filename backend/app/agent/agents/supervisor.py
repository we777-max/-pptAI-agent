from __future__ import annotations

from ...config import Settings
from ...content_ir import RunPlan, RunScope
from ..tools import ToolExecutor


class SupervisorAgent:
    role = "supervisor"

    def run(self, tools: ToolExecutor, settings: Settings, *, requires_confirmation: bool) -> RunPlan:
        tools.execute(self.role, "get_run_context", {})
        inspection = tools.execute(self.role, "inspect_request", {}).data
        intent = inspection["intent"]
        tools.context.artifacts["creative_required"] = bool(
            inspection.get("creative_required")
        )
        scope = RunScope.model_validate(inspection["scope"])
        if intent == "chat":
            stages = []
        elif intent == "restyle":
            stages = ["visual", "review", "render"]
        elif intent == "edit_slide":
            # A targeted edit still needs a compact semantic plan so the writer
            # receives the user's new intent instead of merely restating old text.
            stages = ["outline", "write", "visual", "review", "render"]
        else:
            stages = ["brief", "outline", "write", "visual", "review", "render"]
        if settings.pptagent_mode != "off" and "visual" in stages:
            stages.insert(stages.index("review"), "creative")
        plan = RunPlan(
            intent=intent,
            scope=scope,
            stages=stages,
            requires_confirmation=requires_confirmation,
            token_budget=settings.agent_run_token_budget,
        )
        tools.execute(self.role, "submit_run_plan", {"plan": plan.model_dump(mode="json")})
        return plan

