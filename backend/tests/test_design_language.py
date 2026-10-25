from __future__ import annotations

from itertools import pairwise

import pytest

from app.agent.agents.visual_director import VisualDirectorAgent
from app.agent.design_language import select_style_profile
from app.agent.layout import DeckOutline, OutlineSlide, apply_visual_specs, build_deck
from app.agent.provider import AgentRequest, FallbackAgentProvider, MockAgentProvider
from app.agent.tools import ToolContext, ToolExecutor, build_tool_registry
from app.content_ir import ContentBlock, SemanticDeckOutline, SlideContent, SlidePlan
from app.render.pptx import render_deck_to_pptx
from app.services.skills import select_skills_for_request
from app.slide_ir import DeckIR, SlideIR


def _outline() -> SemanticDeckOutline:
    kinds = [
        "cover",
        "bullets",
        "stat",
        "timeline",
        "two_column",
        "image_text",
        "summary",
    ]
    return SemanticDeckOutline(
        title="风格验证",
        slides=[
            SlidePlan(
                id=f"slide-{index + 1}",
                kind=kind,
                title=("主题封面" if index == 0 else f"第 {index + 1} 页的核心结论"),
                intent=f"完成第 {index + 1} 页的信息任务",
                key_points=["具体结论", "支撑依据", "下一步行动"],
            )
            for index, kind in enumerate(kinds)
        ],
    )


def _contents(outline: SemanticDeckOutline) -> list[SlideContent]:
    return [
        SlideContent(
            slide_id=plan.id,
            title=plan.title,
            subtitle=plan.intent,
            blocks=[
                ContentBlock(kind="paragraph", text="一句话结论解释本页为什么重要"),
                ContentBlock(
                    kind="bullets",
                    items=[
                        "明确当前对象与关键变化",
                        "说明变化背后的主要原因",
                        "给出可执行的下一步动作",
                    ],
                ),
            ],
            speaker_notes="本页先讲清结论，再解释依据和影响，最后自然过渡到下一页的分析。",
        )
        for plan in outline.slides
    ]


def _visuals(prompt: str):
    outline = _outline()
    context = ToolContext(
        run_id="style-test",
        request=prompt,
        deck_summary="空白演示文稿",
    )
    tools = ToolExecutor(build_tool_registry(), context)
    return VisualDirectorAgent().run(tools, outline, _contents(outline))


@pytest.mark.parametrize(
    ("prompt", "expected"),
    [
        ("做一份未来 AI 芯片发布会，深海蓝赛博科技感", "neo_tech"),
        ("为高端香水品牌做一份奢华杂志风发布提案", "editorial_luxury"),
        ("做一份森林生态与低碳城市的可持续报告", "organic_nature"),
        ("做一份儿童科学营招生活泼可爱的介绍", "playful_pop"),
        ("制作肿瘤标志物研究的学术答辩", "academic_editorial"),
    ],
)
def test_prompt_routes_to_distinct_visual_language(prompt, expected):
    assert select_style_profile(prompt).id == expected
    specs = _visuals(prompt)
    assert {spec.style_family for spec in specs} == {expected}
    assert all(spec.art_direction and spec.shape_language for spec in specs)
    assert len({spec.composition for spec in specs}) >= 5
    assert all(left.composition != right.composition for left, right in pairwise(specs))


def test_explicit_skill_selection_is_not_diluted_by_auto_skills():
    skills = [
        {
            "name": "ppt-master",
            "user_invocable": True,
            "model_invocable": True,
            "keywords": [],
            "description": "PPT Master",
        },
        {
            "name": "visual_hierarchy",
            "user_invocable": True,
            "model_invocable": True,
            "keywords": ["ppt"],
            "description": "视觉层级",
        },
    ]
    selected = select_skills_for_request(
        skills, "做一份 PPT", preferred_names=("ppt-master",)
    )
    assert [item["name"] for item in selected] == ["ppt-master"]


def test_ppt_master_does_not_fall_back_to_demo_content():
    class BrokenProvider(MockAgentProvider):
        def plan(self, request, current):
            raise RuntimeError("primary unavailable")

    provider = FallbackAgentProvider(BrokenProvider(), MockAgentProvider())
    request = AgentRequest(
        prompt="生成高质量演示",
        skill_names=("ppt-master",),
    )
    with pytest.raises(RuntimeError, match="primary unavailable"):
        provider.plan(
            request,
            DeckIR(deck_id="deck", title="测试", slides=[SlideIR(id="slide-1")]),
        )


def test_three_prompt_styles_render_to_visibly_different_pptx(tmp_path):
    prompts = {
        "tech": "未来 AI 芯片产品发布会，深海蓝赛博科技感",
        "luxury": "高端香水品牌新品提案，奢华杂志大片风",
        "nature": "森林生态与低碳城市，可持续自然纪录片风",
    }
    signatures = set()
    for name, prompt in prompts.items():
        specs = _visuals(prompt)
        outline = DeckOutline(
            title=name,
            slides=[
                OutlineSlide(
                    layout="cover" if index == 0 else "content",
                    title=content.title,
                    subtitle=content.subtitle,
                    bullets=[item for block in content.blocks for item in block.items],
                    notes=content.speaker_notes,
                )
                for index, content in enumerate(_contents(_outline()))
            ],
        )
        current = DeckIR(
            deck_id=f"deck-{name}",
            title=name,
            slides=[SlideIR(id=f"slide-{index + 1}") for index in range(7)],
        )
        deck = apply_visual_specs(
            build_deck(outline, current, generated_by="style-smoke"), specs
        )
        output = tmp_path / f"{name}.pptx"
        assert render_deck_to_pptx(deck, output) == 7
        assert output.stat().st_size > 20_000
        signatures.add(
            (
                deck.theme["name"],
                deck.slides[0].background.color,
                tuple(spec.composition for spec in specs[:3]),
            )
        )
    assert len(signatures) == len(prompts)
