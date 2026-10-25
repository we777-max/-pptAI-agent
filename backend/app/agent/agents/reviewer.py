from __future__ import annotations

from ...content_ir import ReviewIssue, ReviewReport
from ..tools import ToolExecutor


class ReviewerAgent:
    role = "reviewer"

    def run(self, tools: ToolExecutor) -> ReviewReport:
        tools.execute(self.role, "get_brand_context", {})
        skills = tools.execute(self.role, "list_available_skills", {}).data.get(
            "skills", []
        )
        available = {item["name"] for item in skills}
        for name in ("visual_hierarchy", "brand_consistency"):
            if name in available:
                tools.execute(self.role, "invoke_skill", {"name": name})
        issues: list[ReviewIssue] = []
        for name in (
            "check_requirement_coverage",
            "check_slide_duplication",
            "check_content_presence",
            "check_content_depth",
            "check_content_length",
            "check_visual_diversity",
            "check_visual_asset_usage",
            "check_creative_coverage",
        ):
            issues.extend(tools.execute(self.role, name, {}).issues)
        revise_ids = sorted(
            {
                issue.slide_id
                for issue in issues
                if issue.slide_id and issue.severity != "info"
            }
        )
        has_error = any(issue.severity == "error" for issue in issues)
        if issues and not revise_ids:
            revise_ids = sorted(tools.context.artifacts.get("contents", {}).keys())
        verdict = "block" if has_error else "revise" if issues else "pass"
        report = ReviewReport(
            verdict=verdict, issues=issues, revise_slide_ids=revise_ids
        )
        tools.execute(
            self.role,
            "submit_review_report",
            {"report": report.model_dump(mode="json")},
        )
        return report
