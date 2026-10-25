from __future__ import annotations

from app.agent.agents.visual_director import VisualDirectorAgent, _brand_overrides
from app.agent.tools import ToolContext, ToolExecutor, build_tool_registry
from app.content_ir import ContentBlock, SemanticDeckOutline, SlideContent, SlidePlan


def test_brand_overrides_parses_color_and_font_assets():
    overrides = _brand_overrides(
        [
            {"type": "color", "value": {"text": "主色", "hex": "#ff0000", "hex2": "#00ff00"}},
            {"type": "color", "value": {"text": "文本里也写了 #2563eb"}},
            {"type": "font", "value": {"text": "标题字体", "font": "Noto Serif CJK SC"}},
            {"type": "guideline", "value": {"text": "语气克制"}},
        ]
    )
    # 颜色取主/辅覆盖 accent/secondary，字体覆盖 display/body，其余类型不产生覆盖。
    assert overrides == {
        "accent": "#FF0000",
        "secondary": "#00FF00",
        "display": "Noto Serif CJK SC",
        "body": "Noto Serif CJK SC",
    }


def test_brand_overrides_empty_without_color_or_font():
    assert _brand_overrides([{"type": "guideline", "value": {"text": "#ABC 不是颜色资产"}}]) == {}
    assert _brand_overrides([]) == {}


def _visual_tools(brand_assets: tuple[dict, ...]) -> ToolExecutor:
    registry = build_tool_registry()
    context = ToolContext(
        run_id="run-brand",
        request="做一份品牌发布会 PPT",
        deck_summary="（空白演示文稿）",
        brand_assets=brand_assets,
    )
    return ToolExecutor(registry, context)


def test_visual_director_applies_brand_overrides_to_every_spec():
    tools = _visual_tools(
        (
            {"id": "b1", "name": "公司 VI", "type": "color", "value": {"text": "", "hex": "#FF0000"}},
            {"id": "b2", "name": "品牌字体", "type": "font", "value": {"text": "", "font": "KaiTi"}},
        )
    )
    outline = SemanticDeckOutline(
        title="品牌发布会",
        narrative="测试叙事",
        theme_hint="clean_business",
        slides=[
            SlidePlan(id="slide-1", kind="cover", title="封面", intent="开场"),
            SlidePlan(id="slide-2", kind="bullets", title="要点", intent="展开"),
        ],
    )
    contents = [
        SlideContent(slide_id="slide-1", title="封面", blocks=[ContentBlock(kind="heading", text="封面")]),
        SlideContent(
            slide_id="slide-2",
            title="要点",
            blocks=[ContentBlock(kind="bullets", items=["第一点", "第二点"])],
        ),
    ]
    specs = VisualDirectorAgent().run(tools, outline, contents)
    assert len(specs) == 2
    for spec in specs:
        # 无论选中哪套模板，品牌色/字体都必须覆盖默认风格。
        assert spec.palette["accent"] == "#FF0000"
        assert spec.typography["display"] == "KaiTi"
        assert spec.typography["body"] == "KaiTi"
        assert spec.brand_overrides == {
            "accent": "#FF0000",
            "display": "KaiTi",
            "body": "KaiTi",
        }


def test_visual_director_without_brand_keeps_profile_palette():
    tools = _visual_tools(())
    outline = SemanticDeckOutline(
        title="普通汇报",
        narrative="测试叙事",
        theme_hint="clean_business",
        slides=[SlidePlan(id="slide-1", kind="cover", title="封面", intent="开场")],
    )
    contents = [
        SlideContent(slide_id="slide-1", title="封面", blocks=[ContentBlock(kind="heading", text="封面")])
    ]
    specs = VisualDirectorAgent().run(tools, outline, contents)
    assert specs[0].brand_overrides == {}
    assert specs[0].palette["accent"] == "#2563EB"
