from __future__ import annotations

from collections import Counter
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ...content_ir import (
    DeckBrief,
    ImageAssetAnalysis,
    ReviewIssue,
    ReviewReport,
    RunPlan,
    SemanticDeckOutline,
    SlideContent,
    VisualSpec,
)
from .base import ToolContext


class EmptyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PayloadOutput(BaseModel):
    data: dict[str, Any]


class TextOutput(BaseModel):
    text: str


class IndexInput(BaseModel):
    index: int = Field(ge=0, le=23)


class SlideIdInput(BaseModel):
    slide_id: str = Field(min_length=1, max_length=64)


class AttachmentInput(BaseModel):
    index: int = Field(ge=0, le=19)
    max_chars: int = Field(default=4000, ge=100, le=12000)


class ImageAttachmentInput(BaseModel):
    index: int = Field(ge=0, le=9)


class ImageAnalysisInput(BaseModel):
    analysis: ImageAssetAnalysis


class SkillNameInput(BaseModel):
    name: str = Field(min_length=1, max_length=160)


class McpCallInput(BaseModel):
    tool_id: str = Field(min_length=1, max_length=36)
    arguments: dict[str, Any] = Field(default_factory=dict)


class RunPlanInput(BaseModel):
    plan: RunPlan


class BriefInput(BaseModel):
    brief: DeckBrief


class OutlineInput(BaseModel):
    outline: SemanticDeckOutline


class SlideContentInput(BaseModel):
    content: SlideContent


class VisualSpecInput(BaseModel):
    spec: VisualSpec


class ReviewInput(BaseModel):
    report: ReviewReport


class TextFitInput(BaseModel):
    title: str = Field(default="", max_length=160)
    bullets: list[str] = Field(default_factory=list, max_length=12)


class ToolAck(BaseModel):
    stored: bool = True
    key: str


class CheckOutput(BaseModel):
    issues: list[ReviewIssue] = Field(default_factory=list)


def get_run_context(context: ToolContext, _: EmptyInput) -> PayloadOutput:
    return PayloadOutput(
        data={
            "run_id": context.run_id,
            "request": context.request,
            "target_slide_id": context.target_slide_id,
            "attachment_count": len(context.attachments),
            "image_attachment_count": len(context.image_attachments),
        }
    )


def get_deck_summary(context: ToolContext, _: EmptyInput) -> TextOutput:
    return TextOutput(text=context.deck_summary)


def get_conversation_history(context: ToolContext, _: EmptyInput) -> PayloadOutput:
    return PayloadOutput(data={"messages": list(context.history)})


def get_retrieved_knowledge(context: ToolContext, _: EmptyInput) -> PayloadOutput:
    return PayloadOutput(data={"hits": list(context.retrieved_knowledge)})


def get_relevant_memories(context: ToolContext, _: EmptyInput) -> PayloadOutput:
    return PayloadOutput(data={"memories": list(context.retrieved_memories)})


def get_brand_context(context: ToolContext, _: EmptyInput) -> PayloadOutput:
    return PayloadOutput(data={"assets": list(context.brand_assets)})


def list_available_skills(context: ToolContext, _: EmptyInput) -> PayloadOutput:
    role = str(context.artifacts.get("_active_role") or "")
    return PayloadOutput(
        data={
            "skills": [
                {
                    key: item[key]
                    for key in ("name", "description", "allowed_roles", "source")
                    if key in item
                }
                for item in context.skills
                if role in set(item.get("allowed_roles") or [])
            ]
        }
    )


def invoke_skill(context: ToolContext, payload: SkillNameInput) -> TextOutput:
    role = str(context.artifacts.get("_active_role") or "")
    skill = next(
        (
            item
            for item in context.skills
            if item.get("name") == payload.name
            and role in set(item.get("allowed_roles") or [])
        ),
        None,
    )
    if not skill:
        return TextOutput(text="")
    context.artifacts.setdefault("invoked_skills", []).append(payload.name)
    return TextOutput(text=str(skill.get("instructions") or "")[:8000])


def list_mcp_tools(context: ToolContext, _: EmptyInput) -> PayloadOutput:
    role = str(context.artifacts.get("_active_role") or "")
    return PayloadOutput(
        data={
            "tools": [
                item
                for item in context.mcp_tools
                if role in set(item.get("allowed_roles") or [])
            ]
        }
    )


def call_mcp_tool(context: ToolContext, payload: McpCallInput) -> PayloadOutput:
    role = str(context.artifacts.get("_active_role") or "")
    known = next(
        (
            item
            for item in context.mcp_tools
            if item.get("id") == payload.tool_id
            and role in set(item.get("allowed_roles") or [])
        ),
        None,
    )
    if not known or context.mcp_caller is None:
        return PayloadOutput(data={"error": "MCP 工具不可用或当前角色无权调用"})
    return PayloadOutput(
        data=context.mcp_caller(payload.tool_id, payload.arguments, role)
    )


def read_attachment_excerpt(
    context: ToolContext, payload: AttachmentInput
) -> TextOutput:
    if payload.index >= len(context.attachments):
        return TextOutput(text="")
    return TextOutput(text=context.attachments[payload.index][: payload.max_chars])


def get_image_attachment(
    context: ToolContext, payload: ImageAttachmentInput
) -> PayloadOutput:
    """Expose just safe image metadata to the dedicated Vision Intake Agent."""

    if payload.index >= len(context.image_attachments):
        return PayloadOutput(data={})
    return PayloadOutput(data=context.image_attachments[payload.index])


def submit_image_analysis(context: ToolContext, payload: ImageAnalysisInput) -> ToolAck:
    analyses = context.artifacts.setdefault("image_analyses", {})
    analyses[payload.analysis.attachment_id] = payload.analysis
    return ToolAck(key=f"image_analyses.{payload.analysis.attachment_id}")


def inspect_request(context: ToolContext, _: EmptyInput) -> PayloadOutput:
    request = context.request.lower()
    explicit_create = any(
        word in request
        for word in (
            "做一份",
            "制作一份",
            "创建一份",
            "生成一份",
            "新建一份",
            "从零",
            "完整ppt",
            "完整 ppt",
            "整套ppt",
            "整套 ppt",
        )
    )
    style_change = any(
        word in request
        for word in (
            "换风格",
            "风格",
            "主题",
            "配色",
            "深色",
            "浅色",
            "古典",
            "国风",
            "中式",
            "视觉",
            "版式",
            "排版",
            "restyle",
        )
    )
    creative_required = any(
        word in request
        for word in (
            "有设计感",
            "创意",
            "高级感",
            "视觉冲击",
            "发布会",
            "海报感",
            "杂志感",
            "古典",
            "国风",
            "中式",
            "水墨",
            "元素丰富",
            "不要模板",
            "不死板",
        )
    )
    if context.artifacts.get("resolved_mode") == "plan":
        intent = "create_deck"
        scope = {"kind": "deck", "slide_ids": []}
    elif context.target_slide_id:
        intent = "edit_slide"
        scope = {"kind": "slide", "slide_ids": [context.target_slide_id]}
    elif context.artifacts.get("resolved_mode") != "apply" and _is_chat_request(request, context.deck_summary):
        intent = "chat"
        scope = {"kind": "deck", "slide_ids": []}
    elif explicit_create:
        # “做一份……古典风格 PPT”是完整创作请求，不是只换皮肤。
        intent = "create_deck"
        scope = {"kind": "deck", "slide_ids": []}
    elif style_change:
        intent = "restyle"
        scope = {"kind": "deck", "slide_ids": []}
    elif context.deck_summary.strip() in {"", "（空白演示文稿）"}:
        intent = "create_deck"
        scope = {"kind": "deck", "slide_ids": []}
    else:
        intent = "edit_deck"
        scope = {"kind": "deck", "slide_ids": []}
    return PayloadOutput(
        data={
            "intent": intent,
            "scope": scope,
            "creative_required": creative_required,
        }
    )


def _is_chat_request(request: str, deck_summary: str) -> bool:
    """Route discussion to chat without allowing it to mutate the deck."""

    if deck_summary.strip() in {"", "（空白演示文稿）"}:
        return False
    action_words = (
        "改",
        "修改",
        "替换",
        "删除",
        "添加",
        "生成",
        "制作",
        "做一份",
        "创建",
        "背景",
        "配色",
        "字体",
        "插入",
        "导出",
        "重写",
        "调整",
        "变成",
        "应用",
        "渲染",
    )
    if any(word in request for word in action_words):
        return False
    chat_words = (
        "?",
        "？",
        "为什么",
        "怎么",
        "能否",
        "可不可以",
        "建议",
        "聊",
        "方案",
        "解释",
        "评价",
        "你觉得",
        "哪个好",
    )
    return any(word in request for word in chat_words)


def submit_run_plan(context: ToolContext, payload: RunPlanInput) -> ToolAck:
    context.artifacts["run_plan"] = payload.plan
    return ToolAck(key="run_plan")


def submit_deck_brief(context: ToolContext, payload: BriefInput) -> ToolAck:
    context.artifacts["brief"] = payload.brief
    return ToolAck(key="brief")


def submit_deck_outline(context: ToolContext, payload: OutlineInput) -> ToolAck:
    context.artifacts["outline"] = payload.outline
    return ToolAck(key="outline")


def get_slide_plan(context: ToolContext, payload: IndexInput) -> PayloadOutput:
    outline = SemanticDeckOutline.model_validate(context.artifacts["outline"])
    if payload.index >= len(outline.slides):
        return PayloadOutput(data={})
    return PayloadOutput(data=outline.slides[payload.index].model_dump(mode="json"))


def get_neighbor_slide_context(
    context: ToolContext, payload: IndexInput
) -> PayloadOutput:
    outline = SemanticDeckOutline.model_validate(context.artifacts["outline"])
    neighbors = []
    for index in (payload.index - 1, payload.index + 1):
        if 0 <= index < len(outline.slides):
            neighbors.append(outline.slides[index].model_dump(mode="json"))
    return PayloadOutput(data={"neighbors": neighbors})


def submit_slide_content(context: ToolContext, payload: SlideContentInput) -> ToolAck:
    contents = context.artifacts.setdefault("contents", {})
    contents[payload.content.slide_id] = payload.content
    return ToolAck(key=f"contents.{payload.content.slide_id}")


def list_layout_templates(_: ToolContext, __: EmptyInput) -> PayloadOutput:
    return PayloadOutput(
        data={
            "templates": [
                "cover",
                "section",
                "bullets",
                "two_column",
                "stat",
                "timeline",
                "image_text",
            ]
        }
    )


def list_themes(_: ToolContext, __: EmptyInput) -> PayloadOutput:
    return PayloadOutput(
        data={
            "themes": [
                "clean_business",
                "dark_business",
                "soft_gradient",
                "oriental_classic",
                "neo_tech",
                "editorial_luxury",
                "playful_pop",
                "organic_nature",
                "academic_editorial",
            ]
        }
    )


def estimate_text_fit(_: ToolContext, payload: TextFitInput) -> PayloadOutput:
    total = len(payload.title) + sum(len(item) for item in payload.bullets)
    overloaded = (
        len(payload.bullets) > 6
        or total > 260
        or any(len(item) > 52 for item in payload.bullets)
    )
    return PayloadOutput(data={"characters": total, "overloaded": overloaded})


def submit_visual_spec(context: ToolContext, payload: VisualSpecInput) -> ToolAck:
    specs = context.artifacts.setdefault("visual_specs", {})
    specs[payload.spec.slide_id] = payload.spec
    return ToolAck(key=f"visual_specs.{payload.spec.slide_id}")


def check_requirement_coverage(context: ToolContext, _: EmptyInput) -> CheckOutput:
    run_plan = context.artifacts.get("run_plan")
    if isinstance(run_plan, RunPlan) and run_plan.intent == "restyle":
        return CheckOutput()
    outline = SemanticDeckOutline.model_validate(context.artifacts["outline"])
    issues: list[ReviewIssue] = []
    request_terms = [
        term
        for term in context.request.replace("，", " ").replace("。", " ").split()
        if len(term) >= 2
    ]
    haystack = " ".join(
        slide.title + " " + " ".join(slide.key_points) for slide in outline.slides
    )
    if request_terms and not any(term in haystack for term in request_terms[:8]):
        issues.append(
            ReviewIssue(
                severity="warning",
                code="requirement_coverage",
                message="页面内容与用户原始关键词的覆盖较弱",
                suggestion="在标题或关键要点中补充用户需求关键词",
            )
        )
    return CheckOutput(issues=issues)


def check_slide_duplication(context: ToolContext, _: EmptyInput) -> CheckOutput:
    contents = [
        SlideContent.model_validate(item)
        for item in context.artifacts.get("contents", {}).values()
    ]
    counts = Counter(content.title.strip().lower() for content in contents)
    issues = [
        ReviewIssue(
            severity="warning",
            slide_id=content.slide_id,
            code="duplicate_title",
            message=f"标题“{content.title}”重复",
            suggestion="改为能体现本页独特目的的标题",
        )
        for content in contents
        if counts[content.title.strip().lower()] > 1
    ]
    return CheckOutput(issues=issues)


def check_content_length(context: ToolContext, _: EmptyInput) -> CheckOutput:
    issues: list[ReviewIssue] = []
    for raw in context.artifacts.get("contents", {}).values():
        content = SlideContent.model_validate(raw)
        bullet_count = sum(len(block.items) for block in content.blocks)
        char_count = sum(
            len(block.text) + sum(len(item) for item in block.items)
            for block in content.blocks
        )
        if bullet_count > 6 or char_count > 320:
            issues.append(
                ReviewIssue(
                    severity="warning",
                    slide_id=content.slide_id,
                    code="content_overload",
                    message="页面文字可能过载",
                    suggestion="保留 3-5 个要点并缩短句子",
                )
            )
    return CheckOutput(issues=issues)


def check_content_presence(context: ToolContext, _: EmptyInput) -> CheckOutput:
    """Do not let title-only placeholder pages pass as a finished deck."""

    outline = SemanticDeckOutline.model_validate(context.artifacts["outline"])
    by_id = {
        item.slide_id: item
        for item in (
            SlideContent.model_validate(raw)
            for raw in context.artifacts.get("contents", {}).values()
        )
    }
    issues: list[ReviewIssue] = []
    for index, plan in enumerate(outline.slides):
        content = by_id.get(plan.id)
        if content is None:
            meaningful = False
        else:
            meaningful = bool(
                content.subtitle.strip()
                or any(
                    block.text.strip()
                    or block.value.strip()
                    or any(item.strip() for item in block.items)
                    for block in content.blocks
                )
            )
        # A pure cover may intentionally only contain a strong title. Every other
        # page must carry actual information.
        if meaningful or (index == 0 and plan.kind == "cover"):
            continue
        issues.append(
            ReviewIssue(
                severity="error",
                dimension="content",
                slide_id=plan.id,
                code="content_missing",
                message="页面只有标题或占位内容，不能作为成品交付",
                suggestion="运行 Slide Writer 补充与本页意图对应的正文、数据或结构化要点",
            )
        )
    return CheckOutput(issues=issues)


def check_content_depth(context: ToolContext, _: EmptyInput) -> CheckOutput:
    """Reject the common title-plus-slogans output without encouraging text walls."""

    outline = SemanticDeckOutline.model_validate(context.artifacts["outline"])
    by_id = {
        item.slide_id: item
        for item in (
            SlideContent.model_validate(raw)
            for raw in context.artifacts.get("contents", {}).values()
        )
    }
    issues: list[ReviewIssue] = []
    vague_phrases = ("提升效率", "赋能业务", "持续优化", "全面提升", "打造闭环")
    for plan in outline.slides:
        if plan.kind in {"cover", "section", "quote"}:
            continue
        content = by_id.get(plan.id)
        if content is None:
            continue
        units = sum(
            len(block.items)
            + int(bool(block.text.strip()))
            + int(bool(block.value.strip()))
            for block in content.blocks
        )
        visible_text = " ".join(
            [content.title, content.subtitle]
            + [block.text for block in content.blocks]
            + [item for block in content.blocks for item in block.items]
        )
        if units < 3:
            issues.append(
                ReviewIssue(
                    severity="warning",
                    dimension="content",
                    slide_id=plan.id,
                    code="content_too_thin",
                    message="页面信息单元不足，只有标题或少量口号",
                    suggestion="补充结论、依据和行动中的至少三个具体信息单元",
                )
            )
        if (
            any(phrase in visible_text for phrase in vague_phrases)
            and len(visible_text) < 90
        ):
            issues.append(
                ReviewIssue(
                    severity="warning",
                    dimension="content",
                    slide_id=plan.id,
                    code="content_too_generic",
                    message="页面主要由泛化表达组成，缺少对象、原因或动作",
                    suggestion="把口号改写为具体对象、变化机制和下一步行动",
                )
            )
        if len(content.speaker_notes.strip()) < 40:
            issues.append(
                ReviewIssue(
                    severity="warning",
                    dimension="content",
                    slide_id=plan.id,
                    code="speaker_notes_thin",
                    message="演讲备注不足，无法补充画面之外的讲解",
                    suggestion="增加页面解释、证据口径和到下一页的过渡",
                )
            )
    return CheckOutput(issues=issues)


def check_visual_diversity(context: ToolContext, _: EmptyInput) -> CheckOutput:
    specs = [
        VisualSpec.model_validate(item)
        for item in context.artifacts.get("visual_specs", {}).values()
    ]
    if not specs:
        return CheckOutput(
            issues=[
                ReviewIssue(
                    severity="error",
                    dimension="workflow",
                    code="visual_specs_missing",
                    message="工作流没有生成视觉说明",
                    suggestion="重新运行 Visual Director 阶段",
                )
            ]
        )
    if len(specs) < 4:
        return CheckOutput()
    issues: list[ReviewIssue] = []
    template_counts = Counter(item.template for item in specs)
    composition_counts = Counter(item.composition for item in specs)
    dominant_template, dominant_count = template_counts.most_common(1)[0]
    dominant_composition, composition_count = composition_counts.most_common(1)[0]
    if dominant_count / len(specs) > 0.65:
        for item in [spec for spec in specs if spec.template == dominant_template][2:]:
            issues.append(
                ReviewIssue(
                    severity="warning",
                    dimension="visual",
                    slide_id=item.slide_id,
                    code="template_repetition",
                    message=f"{dominant_template} 版式重复过多，整套页面节奏单一",
                    suggestion="根据本页信息任务改用图文、数据、分栏或流程构图",
                )
            )
    if composition_count / len(specs) > 0.7:
        for item in [
            spec for spec in specs if spec.composition == dominant_composition
        ][2:]:
            issues.append(
                ReviewIssue(
                    severity="warning",
                    dimension="visual",
                    slide_id=item.slide_id,
                    code="composition_repetition",
                    message="页面构图语言过于重复",
                    suggestion="改变信息重心、留白方式或视觉叙事结构",
                )
            )
    return CheckOutput(issues=issues)


def check_visual_asset_usage(context: ToolContext, _: EmptyInput) -> CheckOutput:
    required_assets = {
        item.attachment_id
        for item in context.artifacts.get("image_analyses", {}).values()
        if isinstance(item, ImageAssetAnalysis)
        and item.intent in {"required_asset", "content_source"}
        and not item.needs_confirmation
    }
    if not required_assets:
        return CheckOutput()
    used_assets = {
        str(request.get("attachment_id"))
        for raw in context.artifacts.get("visual_specs", {}).values()
        for request in VisualSpec.model_validate(raw).asset_requests
        if request.get("attachment_id")
    }
    missing = sorted(required_assets - used_assets)
    if not missing:
        return CheckOutput()
    return CheckOutput(
        issues=[
            ReviewIssue(
                severity="warning",
                dimension="visual",
                code="required_asset_unused",
                message=f"有 {len(missing)} 个已确认素材未进入视觉方案",
                suggestion="在最相关页面使用素材，或明确说明不使用原因",
            )
        ]
    )


def check_creative_coverage(context: ToolContext, _: EmptyInput) -> CheckOutput:
    if not context.artifacts.get("creative_expected"):
        return CheckOutput()
    expected = set(context.artifacts.get("visual_specs", {}))
    sources = context.artifacts.get("creative_sources", {})
    actual = set(sources) if isinstance(sources, dict) else set()
    missing = sorted(expected - actual)
    return CheckOutput(
        issues=[
            ReviewIssue(
                severity="error",
                dimension="workflow",
                slide_id=slide_id,
                code="creative_source_missing",
                message="该页没有完成创意布局生成",
                suggestion="重新运行 Creative Designer，失败时明确回退到内置布局",
            )
            for slide_id in missing
        ]
    )


def submit_review_report(context: ToolContext, payload: ReviewInput) -> ToolAck:
    context.artifacts["review"] = payload.report
    return ToolAck(key="review")
