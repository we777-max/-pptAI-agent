from __future__ import annotations

import re

from ...content_ir import (
    ImageAssetAnalysis,
    SemanticDeckOutline,
    SlideContent,
    VisualSpec,
)
from ..design_language import StyleProfile, profile_by_theme, select_style_profile
from ..tools import ToolExecutor

_HEX_COLOR = re.compile(r"#[0-9A-Fa-f]{6}\b|#[0-9A-Fa-f]{3}\b")


def _brand_overrides(assets: list[dict]) -> dict[str, str]:
    """把品牌资产解析成对默认风格的硬覆盖。

    颜色类资产取主/辅色覆盖 accent/secondary；字体类覆盖 display/body。
    其余类型（规范/语气/Logo）保持提示词级软约束，不做结构化覆盖。
    """
    overrides: dict[str, str] = {}
    colors: list[str] = []
    font = ""
    for asset in assets:
        asset_type = str(asset.get("type") or "")
        value = asset.get("value") if isinstance(asset.get("value"), dict) else {}
        text = str(value.get("text") or "")
        if asset_type == "color":
            hex_primary = str(value.get("hex") or "").strip()
            if _HEX_COLOR.fullmatch(hex_primary):
                colors.append(hex_primary.upper())
            hex_secondary = str(value.get("hex2") or "").strip()
            if _HEX_COLOR.fullmatch(hex_secondary):
                colors.append(hex_secondary.upper())
            for match in _HEX_COLOR.findall(text):
                if match.upper() not in colors:
                    colors.append(match.upper())
        elif asset_type == "font":
            font = str(value.get("font") or "").strip()
            if not font and text.strip():
                font = text.strip().splitlines()[0].strip()
    if colors:
        overrides["accent"] = colors[0]
        if len(colors) > 1:
            overrides["secondary"] = colors[1]
    if font:
        overrides["display"] = font
        overrides["body"] = font
    return overrides


class VisualDirectorAgent:
    role = "visual_director"

    def run(
        self,
        tools: ToolExecutor,
        outline: SemanticDeckOutline,
        contents: list[SlideContent],
        image_analyses: list[ImageAssetAnalysis] | None = None,
    ) -> list[VisualSpec]:
        templates = set(
            tools.execute(self.role, "list_layout_templates", {}).data["templates"]
        )
        themes = set(tools.execute(self.role, "list_themes", {}).data["themes"])
        brand = tools.execute(self.role, "get_brand_context", {}).data.get("assets", [])
        skills = tools.execute(self.role, "list_available_skills", {}).data.get(
            "skills", []
        )
        available_names = {str(item.get("name")) for item in skills}
        ppt_master_active = "ppt-master" in available_names
        preferred_skills = (
            {"ppt-master"}
            if ppt_master_active
            else {"visual_hierarchy", "brand_consistency"}
        )
        for skill in [item for item in skills if item.get("name") in preferred_skills]:
            tools.execute(self.role, "invoke_skill", {"name": skill["name"]})
        # 用户显式选择的 @模板 直接锁定，避免被正文关键词冲掉。
        explicit_template = (
            tools.context.style_template
            or getattr(tools.context.request, "style_template", None)
        )
        if explicit_template and explicit_template in themes:
            profile = profile_by_theme(explicit_template)
        else:
            effective_hint = explicit_template or outline.theme_hint
            profile = select_style_profile(
                tools.context.request, effective_hint, has_brand=bool(brand)
            )
        if profile.theme not in themes:
            profile = select_style_profile(tools.context.request, has_brand=bool(brand))
        # 品牌色/字体是硬约束：无论选中哪套模板，都直接覆盖默认配色与字体。
        brand_overrides = _brand_overrides(brand)
        specs: list[VisualSpec] = []
        by_id = {content.slide_id: content for content in contents}
        usable_images = [
            item
            for item in image_analyses or []
            if item.intent in {"required_asset", "content_source"}
            and not item.needs_confirmation
        ]
        previous_template = ""
        previous_composition = ""
        for index, plan in enumerate(outline.slides):
            content = by_id[plan.id]
            bullets = [item for block in content.blocks for item in block.items]
            fit = tools.execute(
                self.role,
                "estimate_text_fit",
                {"title": content.title, "bullets": bullets},
            ).data
            block_kinds = {block.kind for block in content.blocks}
            template = _select_template(
                plan.kind,
                block_kinds,
                index,
                previous_template,
                templates,
                has_images=bool(usable_images),
                title=content.title,
                subtitle=content.subtitle,
                bullets=bullets,
            )
            if fit["overloaded"] and template == "bullets":
                template = "two_column"
            if usable_images and index > 0 and template == "bullets" and index % 2:
                template = "image_text"
            composition = _composition_for(
                template,
                index,
                bool(usable_images),
                profile,
                previous_composition,
            )
            spec = VisualSpec(
                slide_id=plan.id,
                template=template,
                theme=profile.theme,
                composition=composition,
                density="dense"
                if fit["overloaded"]
                else "airy"
                if len(bullets) <= 2
                else "balanced",
                style_family=profile.id,
                art_direction=profile.art_direction,
                palette={
                    **profile.palette,
                    **{key: value for key, value in brand_overrides.items() if key in ("accent", "secondary")},
                },
                typography={
                    "display": brand_overrides.get("display", profile.display_font),
                    "body": brand_overrides.get("body", profile.body_font),
                },
                shape_language=profile.shape_language,
                background_treatment=profile.background_treatment,
                image_treatment=profile.image_treatment,
                visual_motif=_visual_motif(profile, outline.title, plan.intent, index),
                emphasis=bullets[:2],
                brand_overrides=dict(brand_overrides),
            )
            if usable_images and (index == 0 or template == "image_text"):
                image = usable_images[min(index, len(usable_images) - 1)]
                spec = spec.model_copy(
                    update={
                        "asset_requests": [
                            {
                                "attachment_id": image.attachment_id,
                                "intent": image.intent,
                                "summary": image.summary,
                            }
                        ]
                    }
                )
            tools.execute(
                self.role, "submit_visual_spec", {"spec": spec.model_dump(mode="json")}
            )
            specs.append(spec)
            previous_template = template
            previous_composition = composition
        return specs


_METRIC_SIGNAL = re.compile(
    r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\s*(?:%|倍|x|X|万|亿|小时|万元|亿元|家)"
)


def _select_template(
    kind: str,
    block_kinds: set[str],
    index: int,
    previous: str,
    templates: set[str],
    *,
    has_images: bool,
    title: str = "",
    subtitle: str = "",
    bullets: list[str] | None = None,
) -> str:
    if kind in {"cover", "section"} and kind in templates:
        return kind
    heading_text = f"{title} {subtitle}".lower()
    bullet_list = bullets or []
    metric_hits = sum(1 for item in bullet_list if _METRIC_SIGNAL.search(item))

    if "stat" in block_kinds or "chart" in block_kinds or metric_hits >= 2:
        candidate = "stat"
    elif any(w in heading_text for w in ("对比", "vs", "差异", "传统", "矩阵")) or any(
        "vs" in b.lower() or "传统" in b for b in bullet_list[:2]
    ):
        candidate = "two_column"
    elif any(w in heading_text for w in ("路线图", "时间线", "阶段", "里程碑", "演进", "roadmap", "步骤")) or (
        sum(1 for b in bullet_list if re.search(r"(?:q[1-4]|第[一二三四1-4]步|阶段)", b.lower())) >= 2
    ):
        candidate = "timeline"
    elif "image" in block_kinds:
        candidate = "image_text"
    elif kind in templates:
        candidate = kind
    else:
        rhythm = ["bullets", "two_column", "image_text" if has_images else "timeline"]
        candidate = rhythm[index % len(rhythm)]

    explicit_semantic = candidate in {"stat", "two_column", "timeline"} and (
        metric_hits >= 2
        or any(w in heading_text for w in ("对比", "vs", "路线图", "时间线", "阶段", "里程碑"))
    )
    if candidate == previous and not explicit_semantic:
        alternatives = [
            item
            for item in ("two_column", "image_text", "timeline", "bullets")
            if item in templates
            and item != previous
            and (has_images or item != "image_text")
        ]
        if alternatives:
            candidate = alternatives[index % len(alternatives)]
    return candidate if candidate in templates else "bullets"


def _composition_for(
    template: str,
    index: int,
    has_images: bool,
    profile: StyleProfile,
    previous: str,
) -> str:
    if template == "cover":
        preferred = (
            "cinematic"
            if profile.id in {"neo_tech", "editorial_luxury"}
            else "hero_visual"
            if has_images
            else "minimal_statement"
        )
    else:
        preferred = {
            "section": "quote_focus",
            "two_column": "comparison_matrix",
            "stat": "data_story",
            "timeline": "process_flow",
            "image_text": "hero_visual" if has_images else "asymmetric_grid",
        }.get(
            template,
            next(
                (
                    c
                    for c in profile.compositions
                    if c not in {"data_story", "process_flow", "comparison_matrix", previous}
                ),
                profile.compositions[index % len(profile.compositions)],
            ),
        )
    if preferred == previous:
        preferred = next(
            (item for item in profile.compositions if item != previous),
            "editorial",
        )
    return preferred


def _visual_motif(profile: StyleProfile, title: str, intent: str, index: int) -> str:
    subject = (intent or title).strip()[:72]
    rhythm = (
        "大留白与单一视觉锚点",
        "错位层级与方向性阅读路径",
        "横向叙事线与强调数字",
        "大尺度图形和小型注释形成张力",
        "关系几何承载信息而非卡片堆叠",
    )[index % 5]
    return f"{profile.shape_language}；围绕“{subject}”使用{rhythm}"
