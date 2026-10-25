from app.agent.layout import (
    ACCENT,
    DARK_BG,
    DeckOutline,
    apply_visual_specs,
    build_deck,
)
from app.agent.provider import (
    AgentProviderError,
    AgentRequest,
    FallbackAgentProvider,
    MockAgentProvider,
    _parse_json,
    get_agent_provider,
)
from app.config import Settings
from app.content_ir import VisualSpec
from app.slide_ir import DeckIR


def empty_deck() -> DeckIR:
    return DeckIR.model_validate(
        {
            "deck_id": "deck-1",
            "title": "旧标题",
            "version": 1,
            "slides": [{"id": "slide-1", "background": {"color": "#FFFFFF"}, "elements": []}],
        }
    )


def multi_slide_deck() -> DeckIR:
    return DeckIR.model_validate(
        {
            "deck_id": "deck-1",
            "title": "旧标题",
            "version": 1,
            "slides": [
                {
                    "id": "s1",
                    "elements": [
                        {"type": "text", "id": "t1", "frame": {"x": 1, "y": 1, "w": 4, "h": 1}, "text": "第一页"}
                    ],
                },
                {
                    "id": "s2",
                    "elements": [
                        {"type": "text", "id": "t2", "frame": {"x": 1, "y": 1, "w": 4, "h": 1}, "text": "旧第二页"}
                    ],
                },
                {
                    "id": "s3",
                    "elements": [
                        {"type": "text", "id": "t3", "frame": {"x": 1, "y": 1, "w": 4, "h": 1}, "text": "第三页"}
                    ],
                },
            ],
        }
    )


def sample_outline() -> DeckOutline:
    return DeckOutline.model_validate(
        {
            "title": "AI 产品发布会",
            "slides": [
                {"layout": "cover", "title": "让创意更快落地", "subtitle": "AI 产品发布会"},
                {"layout": "content", "title": "用户痛点", "bullets": ["创意到成稿耗时", "排版反复修改", "团队协作割裂"]},
                {"layout": "section", "title": "产品能力", "subtitle": "从想法到演示文稿"},
                {"layout": "content", "title": "下一步", "subtitle": "三步开始使用", "bullets": ["导入主题", "生成初稿", "在线微调"]},
            ],
        }
    )


def test_build_deck_produces_valid_ir_with_templates():
    deck = build_deck(sample_outline(), empty_deck(), generated_by="deepseek")
    assert deck.title == "AI 产品发布会"
    assert deck.version == 2
    assert deck.metadata["generated_by"] == "deepseek"
    assert deck.metadata["edit_scope"] == "deck"
    assert len(deck.slides) == 4
    assert deck.slides[0].background.color == DARK_BG
    assert deck.slides[1].background.color == "#FFFFFF"
    assert deck.slides[2].background.color == "#F4F2FF"
    # 第一页强制封面，其余页沿用当前画布中已有的 slide id 以保持选中状态。
    assert deck.slides[0].id == "slide-1"
    assert deck.slides[1].id == "slide-2"
    # 每个元素都必须落在画布内，DeckIR 的 model_validator 已在这里实际执行。
    DeckIR.model_validate(deck.model_dump(mode="json"))
    assert any(element.type == "shape" and element.fill and element.fill.color == ACCENT for element in deck.slides[0].elements)


def test_visual_specs_materialize_theme_and_composition_in_fallback():
    base = build_deck(sample_outline(), empty_deck(), generated_by="deepseek")
    specs = [
        VisualSpec(
            slide_id=slide.id,
            template="cover" if index == 0 else "two_column",
            theme="oriental_classic",
            composition="minimal_statement" if index == 0 else "split_focus",
            visual_motif="宋式留白、朱砂印记与错位层级",
        )
        for index, slide in enumerate(base.slides)
    ]

    styled = apply_visual_specs(base, specs)

    assert styled.theme["name"] == "oriental_classic"
    assert styled.slides[1].background.color == "#F5EBD7"
    assert styled.slides[1].metadata["composition"] == "split_focus"
    assert any("visual-panel" in element.id for element in styled.slides[1].elements)
    assert any(
        element.type == "text"
        and element.id.endswith("-title")
        and element.style.color == "#2C241C"
        for element in styled.slides[1].elements
    )
    DeckIR.model_validate(styled.model_dump(mode="json"))


def test_build_deck_replaces_only_the_target_slide():
    current = multi_slide_deck()
    outline = DeckOutline.model_validate(
        {
            "title": "模型误写的整份标题",
            "slides": [{"layout": "content", "title": "新的第二页", "bullets": ["新要点"]}],
        }
    )

    generated = build_deck(outline, current, generated_by="deepseek", target_slide_id="s2")

    assert [slide.id for slide in generated.slides] == ["s1", "s2", "s3"]
    assert generated.title == current.title
    assert generated.version == current.version + 1
    assert generated.slides[0].model_dump(mode="json") == current.slides[0].model_dump(mode="json")
    assert generated.slides[2].model_dump(mode="json") == current.slides[2].model_dump(mode="json")
    assert generated.slides[1].model_dump(mode="json") != current.slides[1].model_dump(mode="json")
    assert any(
        element.type == "text" and "新的第二页" in element.text
        for element in generated.slides[1].elements
    )
    assert generated.metadata["edit_scope"] == "slide"
    assert generated.metadata["target_slide_id"] == "s2"


def test_build_deck_accepts_full_outline_for_target_slide():
    current = multi_slide_deck()
    outline = DeckOutline.model_validate(
        {
            "title": "整份",
            "slides": [
                {"layout": "cover", "title": "封面"},
                {"layout": "content", "title": "模型输出的第二页"},
                {"layout": "content", "title": "模型输出的第三页"},
            ],
        }
    )

    generated = build_deck(outline, current, generated_by="deepseek", target_slide_id="s2")

    assert any(
        element.type == "text" and "模型输出的第二页" in element.text
        for element in generated.slides[1].elements
    )
    assert not any(
        element.type == "text" and "模型输出的第三页" in element.text
        for element in generated.slides[2].elements
    )


def test_build_deck_rejects_unknown_target_slide():
    outline = DeckOutline.model_validate({"title": "标题", "slides": [{"layout": "content", "title": "页"}]})

    try:
        build_deck(outline, multi_slide_deck(), generated_by="deepseek", target_slide_id="missing")
    except ValueError as exc:
        assert "missing" in str(exc)
    else:
        raise AssertionError("unknown target slide should fail")


def test_content_slide_caps_bullets_and_keeps_them_inside_canvas():
    outline = DeckOutline.model_validate(
        {
            "title": "多要点",
            "slides": [
                {"layout": "cover", "title": "封面"},
                {"layout": "content", "title": "很多要点", "bullets": [f"要点 {index}" for index in range(10)]},
            ],
        }
    )
    deck = build_deck(outline, empty_deck(), generated_by="deepseek")
    bullet_elements = [element for element in deck.slides[1].elements if element.id.endswith(tuple(f"-bullet-{index}" for index in range(1, 10)))]
    assert len(bullet_elements) == 6
    for element in bullet_elements:
        assert element.frame.y + element.frame.h <= deck.slides[1].height


def test_outline_tolerates_common_model_shapes():
    outline = DeckOutline.model_validate(
        {
            "title": None,
            "slides": [
                {"layout": "title", "title": None, "bullets": "只有一条"},
                {"layout": "unknown", "title": "普通页", "bullets": [{"text": "对象要点"}, None, "普通要点"]},
            ],
        }
    )
    assert outline.slides[0].layout == "cover"
    assert outline.slides[0].bullets == ["只有一条"]
    assert outline.slides[1].layout == "content"
    assert outline.slides[1].bullets == ["对象要点", "普通要点"]


def test_parse_json_accepts_markdown_fences_and_surrounding_text():
    assert _parse_json('```json\n{"ok": true}\n```') == {"ok": True}
    assert _parse_json('结果如下：{"ok": true}') == {"ok": True}


def test_mock_provider_marks_generated_by():
    deck = MockAgentProvider().generate(AgentRequest(prompt="测试"), empty_deck())
    assert deck.metadata["generated_by"] == "mock"


def test_provider_selection():
    # _env_file=None 让测试不受本地 backend/.env 影响。
    assert isinstance(
        get_agent_provider(Settings(_env_file=None, agent_provider="mock", deepseek_api_key=None, minimax_api_key=None)),
        MockAgentProvider,
    )
    assert isinstance(
        get_agent_provider(Settings(_env_file=None, agent_provider="auto", deepseek_api_key=None, minimax_api_key=None)),
        MockAgentProvider,
    )
    assert isinstance(
        get_agent_provider(
            Settings(_env_file=None, agent_provider="auto", deepseek_api_key="test-key", minimax_api_key=None)
        ),
        FallbackAgentProvider,
    )
    try:
        get_agent_provider(
            Settings(_env_file=None, agent_provider="deepseek", deepseek_api_key=None, minimax_api_key=None)
        )
    except AgentProviderError as exc:
        assert "DEEPSEEK_API_KEY" in str(exc)
    else:
        raise AssertionError("deepseek mode without a key should fail")
