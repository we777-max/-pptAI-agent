from __future__ import annotations

import re

from ...content_ir import DeckBrief, SemanticDeckOutline, SlidePlan
from ...slide_ir import DeckIR
from ..layout import DeckOutline, OutlineSlide
from ..provider import AgentProvider, AgentRequest, PlanResult
from ..tools import ToolExecutor


def semantic_outline(outline: DeckOutline, current: DeckIR) -> SemanticDeckOutline:
    slides: list[SlidePlan] = []
    for index, item in enumerate(outline.slides):
        slide_id = (
            current.slides[index].id
            if index < len(current.slides)
            else f"slide-{index + 1}"
        )
        kind = _infer_slide_kind(item, index=index, total=len(outline.slides))
        slides.append(
            SlidePlan(
                id=slide_id,
                kind=kind,
                title=item.title or f"第 {index + 1} 页",
                intent=item.subtitle or "传达本页核心信息",
                key_points=item.bullets[:8],
            )
        )
    return SemanticDeckOutline(
        title=outline.title or slides[0].title,
        narrative="从背景和目标展开，逐步说明核心内容，并以行动建议或总结收束。",
        theme_hint="clean_business",
        slides=slides,
    )


def _theme_hint(request: AgentRequest) -> str:
    # @模板 选中的模板 id 优先；没有显式模板时由 Visual Director 按关键词自动匹配。
    return request.style_template or "clean_business"


def _infer_slide_kind(item: OutlineSlide, *, index: int, total: int) -> str:
    if index == 0 or item.layout == "cover":
        return "cover"
    if item.layout == "section":
        return "section"
    text = " ".join((item.title, item.subtitle, *item.bullets)).lower()
    if any(
        word in text
        for word in ("时间线", "路线图", "阶段", "里程碑", "演进", "roadmap")
    ):
        return "timeline"
    if any(
        word in text for word in ("对比", "差异", "之前", "之后", "竞品", "矩阵", "vs")
    ):
        return "two_column"
    if any(
        word in text
        for word in ("数据", "指标", "增长", "占比", "趋势", "规模", "结果")
    ) or re.search(r"\d+(?:\.\d+)?%", text):
        return "stat"
    if any(word in text for word in ("案例", "场景", "用户故事", "产品亮点", "人物")):
        return "image_text"
    if any(word in text for word in ("核心观点", "金句", "宣言", "愿景")):
        return "quote"
    if index == total - 1 or any(
        word in text for word in ("总结", "行动", "下一步", "结论")
    ):
        return "summary"
    return "two_column" if index % 4 == 2 else "bullets"


class PlannerAgent:
    role = "planner"

    def run(
        self,
        tools: ToolExecutor,
        provider: AgentProvider,
        request: AgentRequest,
        current: DeckIR,
    ) -> tuple[DeckBrief, SemanticDeckOutline, PlanResult]:
        tools.execute(self.role, "get_run_context", {})
        tools.execute(self.role, "get_conversation_history", {})
        tools.execute(self.role, "get_retrieved_knowledge", {})
        tools.execute(self.role, "get_relevant_memories", {})
        tools.execute(self.role, "get_brand_context", {})
        tools.execute(self.role, "list_mcp_tools", {})
        skill_list = tools.execute(self.role, "list_available_skills", {}).data.get(
            "skills", []
        )
        requested = request.prompt.lower()
        preferred = ["outline_storytelling"]
        if any(word in requested for word in ("数据", "指标", "增长", "%", "趋势")):
            preferred.append("data_narrative")
        if any(word in requested for word in ("汇报", "管理层", "领导", "决策")):
            preferred.append("executive_summary")
        available = {item["name"] for item in skill_list}
        for name in [item for item in preferred if item in available][:2]:
            tools.execute(self.role, "invoke_skill", {"name": name})
        if request.attachment_texts:
            tools.execute(
                self.role, "read_attachment_excerpt", {"index": 0, "max_chars": 4000}
            )
        result = provider.plan(request, current)
        outline = semantic_outline(result.outline, current)
        theme_hint = _theme_hint(request)
        if theme_hint != outline.theme_hint:
            outline = outline.model_copy(update={"theme_hint": theme_hint})
        if request.target_slide_id and len(outline.slides) == 1:
            outline = outline.model_copy(
                update={
                    "slides": [
                        outline.slides[0].model_copy(
                            update={"id": request.target_slide_id}
                        )
                    ],
                    "title": current.title,
                }
            )
        brief = DeckBrief(
            topic=outline.title,
            audience="用户指定受众" if "受众" in request.prompt else "通用受众",
            purpose=request.prompt[:240] or "生成演示文稿",
            page_count=len(outline.slides),
            constraints=["方案确认后再渲染"]
            if len(current.slides) == 1 and not current.slides[0].elements
            else [],
            source_attachment_ids=list(request.attachment_names),
        )
        tools.execute(
            self.role, "submit_deck_brief", {"brief": brief.model_dump(mode="json")}
        )
        tools.execute(
            self.role,
            "submit_deck_outline",
            {"outline": outline.model_dump(mode="json")},
        )
        return brief, outline, result
