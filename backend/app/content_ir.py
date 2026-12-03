from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ImageAssetAnalysis(StrictModel):
    """A safe, structured interpretation of one uploaded image."""

    attachment_id: str = Field(min_length=1, max_length=36)
    asset_type: Literal[
        "logo",
        "product_photo",
        "chart",
        "screenshot",
        "style_reference",
        "document_scan",
        "diagram",
        "illustration",
        "unknown",
    ] = "unknown"
    intent: Literal[
        "content_source",
        "required_asset",
        "style_reference",
        "user_requirement",
        "unknown",
    ] = "unknown"
    summary: str = Field(default="", max_length=600)
    facts: list[str] = Field(default_factory=list, max_length=12)
    suggested_usage: list[str] = Field(default_factory=list, max_length=8)
    confidence: float = Field(default=0.0, ge=0, le=1)
    needs_confirmation: bool = True
    analysis_error: str | None = Field(default=None, max_length=300)

    def prompt_summary(self) -> str:
        facts = "；".join(self.facts[:5]) or "无可引用事实"
        usage = "；".join(self.suggested_usage[:3]) or "未建议自动使用"
        confirmation = "需要用户确认" if self.needs_confirmation else "可按建议使用"
        return (
            f"图片[{self.attachment_id}] 类型={self.asset_type}，意图={self.intent}，"
            f"摘要={self.summary or '未识别'}，事实={facts}，建议={usage}，{confirmation}。"
        )


class DeckBrief(StrictModel):
    topic: str = Field(min_length=1, max_length=240)
    audience: str = Field(default="通用受众", max_length=160)
    purpose: str = Field(default="清晰传达核心信息", max_length=240)
    tone: str = Field(default="专业、简洁", max_length=80)
    page_count: int = Field(default=5, ge=1, le=24)
    constraints: list[str] = Field(default_factory=list, max_length=20)
    source_attachment_ids: list[str] = Field(default_factory=list, max_length=20)


class SlidePlan(StrictModel):
    id: str = Field(min_length=1, max_length=64)
    kind: Literal[
        "cover",
        "section",
        "bullets",
        "two_column",
        "image_text",
        "quote",
        "stat",
        "timeline",
        "summary",
    ] = "bullets"
    title: str = Field(min_length=1, max_length=160)
    intent: str = Field(default="", max_length=300)
    key_points: list[str] = Field(default_factory=list, max_length=8)


class SemanticDeckOutline(StrictModel):
    title: str = Field(min_length=1, max_length=240)
    narrative: str = Field(default="", max_length=600)
    theme_hint: str = Field(default="clean_business", max_length=80)
    slides: list[SlidePlan] = Field(min_length=1, max_length=24)


class ContentBlock(StrictModel):
    kind: Literal["heading", "paragraph", "bullets", "quote", "stat", "image", "chart"]
    text: str = Field(default="", max_length=1200)
    items: list[str] = Field(default_factory=list, max_length=8)
    value: str = Field(default="", max_length=120)
    source_refs: list[str] = Field(default_factory=list, max_length=20)


class SlideContent(StrictModel):
    slide_id: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=160)
    subtitle: str = Field(default="", max_length=300)
    blocks: list[ContentBlock] = Field(default_factory=list, max_length=12)
    speaker_notes: str = Field(default="", max_length=4000)


class VisualSpec(StrictModel):
    slide_id: str = Field(min_length=1, max_length=64)
    template: Literal[
        "cover", "section", "bullets", "two_column", "stat", "timeline", "image_text"
    ]
    theme: Literal[
        "clean_business",
        "dark_business",
        "soft_gradient",
        "oriental_classic",
        "neo_tech",
        "editorial_luxury",
        "playful_pop",
        "organic_nature",
        "academic_editorial",
        "defense_corp",
    ] = "clean_business"
    composition: Literal[
        "editorial",
        "split_focus",
        "hero_visual",
        "data_story",
        "process_flow",
        "minimal_statement",
        "asymmetric_grid",
        "cinematic",
        "comparison_matrix",
        "radial_map",
        "quote_focus",
    ] = "editorial"
    density: Literal["airy", "balanced", "dense"] = "balanced"
    style_family: str = Field(default="modern_editorial", max_length=80)
    art_direction: str = Field(default="", max_length=400)
    palette: dict[str, str] = Field(default_factory=dict)
    typography: dict[str, str] = Field(default_factory=dict)
    shape_language: str = Field(default="", max_length=240)
    background_treatment: str = Field(default="", max_length=240)
    image_treatment: str = Field(default="", max_length=240)
    visual_motif: str = Field(default="", max_length=160)
    emphasis: list[str] = Field(default_factory=list, max_length=8)
    asset_requests: list[dict] = Field(default_factory=list, max_length=8)
    # 品牌资产对默认风格的硬覆盖记录（accent/secondary/display/body），空表示未启用品牌。
    brand_overrides: dict[str, str] = Field(default_factory=dict)


class CreativeSlideSource(StrictModel):
    """A constrained HTML slide authored for the isolated PPTAgent runtime."""

    slide_id: str = Field(min_length=1, max_length=64)
    html: str = Field(min_length=1, max_length=120_000)
    asset_ids: list[str] = Field(default_factory=list, max_length=20)


class ReviewIssue(StrictModel):
    severity: Literal["info", "warning", "error"]
    dimension: Literal["content", "visual", "brand", "source", "workflow"] = "content"
    slide_id: str | None = Field(default=None, max_length=64)
    code: str = Field(min_length=1, max_length=64)
    message: str = Field(min_length=1, max_length=400)
    suggestion: str = Field(default="", max_length=400)


class ReviewReport(StrictModel):
    verdict: Literal["pass", "revise", "block"] = "pass"
    issues: list[ReviewIssue] = Field(default_factory=list, max_length=100)
    revise_slide_ids: list[str] = Field(default_factory=list, max_length=24)


class RunScope(StrictModel):
    kind: Literal["deck", "slide"]
    slide_ids: list[str] = Field(default_factory=list, max_length=24)


class RunPlan(StrictModel):
    intent: Literal[
        "chat", "create_deck", "edit_deck", "edit_slide", "restyle", "export"
    ]
    scope: RunScope
    stages: list[
        Literal["brief", "outline", "write", "visual", "creative", "review", "render"]
    ]
    requires_confirmation: bool = False
    token_budget: int = Field(default=30000, ge=1000, le=200000)
