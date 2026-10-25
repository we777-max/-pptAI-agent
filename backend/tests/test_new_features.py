from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy import select

from app.agent.provider import _region_hint_text
from app.agent.service import _attach_stock_images
from app.api.routes import (
    create_agent_session,
    create_deck,
    create_project,
    restore_deck_version,
    send_agent_message,
)
from app.clock import utcnow
from app.content_ir import SemanticDeckOutline, SlidePlan, VisualSpec
from app.models import Deck, DeckVersion, Project
from app.schemas import (
    AgentMessageCreate,
    AgentSessionCreate,
    DeckCreate,
    ProjectCreate,
    RegionHint,
)
from app.slide_ir import DeckIR
from fastapi import BackgroundTasks, HTTPException
import pytest


def _make_deck(db_session, *, version: int = 2) -> Deck:
    project = Project(name="新功能测试项目")
    db_session.add(project)
    db_session.flush()
    deck = Deck(
        project_id=project.id,
        title="新功能测试",
        version=version,
        ir_json={
            "deck_id": "feature-deck",
            "title": "新功能测试",
            "version": version,
            "slides": [
                {"id": "slide-1", "elements": []},
            ],
        },
    )
    db_session.add(deck)
    db_session.flush()
    return deck


def test_restore_version_snapshots_current_then_rolls_back(db_session):
    deck = _make_deck(db_session, version=2)
    current_ir = deck.ir_json
    old_ir = {
        "deck_id": "feature-deck",
        "title": "新功能测试",
        "version": 1,
        "slides": [{"id": "slide-1", "elements": [{"type": "text", "id": "old", "frame": {"x": 1, "y": 1, "w": 2, "h": 1}, "text": "旧内容"}]}],
    }
    db_session.add(
        DeckVersion(deck_id=deck.id, version=1, ir_json=old_ir, label="AI 生成")
    )
    db_session.commit()

    restored = restore_deck_version(deck.id, 1, db_session)

    assert restored.ir_json == old_ir
    # 当前内容先存为快照 v3，回滚本身可撤销。
    snapshot = db_session.scalar(
        select(DeckVersion).where(
            DeckVersion.deck_id == deck.id, DeckVersion.version == 3
        )
    )
    assert snapshot is not None
    assert snapshot.ir_json == current_ir
    assert snapshot.label.startswith("恢复到 v1 前的自动快照")
    assert restored.version == 4
    assert restored.pptx_path is None


def test_restore_unknown_version_returns_404(db_session):
    deck = _make_deck(db_session)
    with pytest.raises(HTTPException) as excinfo:
        restore_deck_version(deck.id, 99, db_session)
    assert excinfo.value.status_code == 404


def _prepare_message_session(db_session):
    project = create_project(ProjectCreate(name="region 测试"), db_session)
    deck = create_deck(
        DeckCreate(
            project_id=project.id,
            title="region 测试",
            ir={
                "deck_id": "region-deck",
                "title": "region 测试",
                "slides": [{"id": "slide-1", "elements": []}],
            },
        ),
        db_session,
    )
    return create_agent_session(
        AgentSessionCreate(project_id=project.id, deck_id=deck.id), db_session
    )


def test_message_region_hint_flows_into_run(db_session, test_settings):
    agent_session = _prepare_message_session(db_session)
    payload = AgentMessageCreate(
        content="把这块改成三点",
        target_slide_id="slide-1",
        region=RegionHint(x=8.45, y=1.05, w=4.2, h=5.3),
    )
    run = send_agent_message(
        agent_session.id, payload, BackgroundTasks(), db_session, test_settings
    )
    assert run.result_json["region_hint"] == [8.45, 1.05, 4.2, 5.3]


def test_region_hint_text_describes_position():
    text = _region_hint_text((8.45, 1.05, 4.2, 5.3))
    assert "右侧" in text and "垂直中部" in text
    assert "32%" in text and "71%" in text
    assert _region_hint_text(None) == ""


def test_attach_stock_images_adds_right_panel_photo(db_session, test_settings, monkeypatch):
    monkeypatch.setattr(
        "app.agent.service.search_images",
        lambda query, settings, limit=3: [
            {"url": "https://example.com/photo.jpg", "source": "openverse", "credit": "A Photographer"}
        ],
    )
    monkeypatch.setattr(
        "app.agent.service.download_image",
        lambda url, settings: Path(settings.output_dir) / "images" / "stock-test.jpg",
    )
    deck = _make_deck(db_session)
    deck_ir = DeckIR.model_validate(deck.ir_json)
    outline = SemanticDeckOutline(
        title="产品展示",
        narrative="n",
        theme_hint="clean_business",
        slides=[SlidePlan(id="slide-1", kind="image_text", title="产品展示", intent="展示产品细节")],
    )
    specs = [VisualSpec(slide_id="slide-1", template="image_text")]

    result = _attach_stock_images(
        db_session, "run-image", test_settings, deck_ir, outline, specs
    )

    images = [el for el in result.slides[0].elements if el.type == "image"]
    assert len(images) == 1
    assert images[0].fit == "cover"
    assert images[0].frame.x >= 8
    assert "A Photographer" in (result.slides[0].notes or "")


def test_attach_stock_images_skips_when_disabled(db_session, test_settings, monkeypatch):
    monkeypatch.setattr(
        "app.agent.service.search_images",
        lambda query, settings, limit=3: (_ for _ in ()).throw(AssertionError("should not search")),
    )
    deck = _make_deck(db_session)
    deck_ir = DeckIR.model_validate(deck.ir_json)
    outline = SemanticDeckOutline(
        title="t",
        narrative="n",
        slides=[SlidePlan(id="slide-1", kind="image_text", title="t")],
    )
    specs = [VisualSpec(slide_id="slide-1", template="image_text")]

    result = _attach_stock_images(
        db_session,
        "run-x",
        test_settings.model_copy(update={"image_library_enabled": False}),
        deck_ir,
        outline,
        specs,
    )
    assert result.slides[0].elements == []


def test_write_slide_prompt_injects_region_instruction():
    """端到端链路最后验证：Writer 实际发出的请求体必须包含区域指令。"""
    import httpx

    from app.agent.layout import OutlineSlide
    from app.agent.provider import AgentRequest, OpenAICompatibleProvider

    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}]}
        )

    provider = OpenAICompatibleProvider(
        name="t", label="测试", api_key="k", base_url="https://api.test",
        model="m", timeout_seconds=5, max_slides=5, max_tokens=100,
        transport=httpx.MockTransport(handler),
    )
    deck = DeckIR.model_validate(
        {"deck_id": "d", "title": "t", "slides": [{"id": "s", "elements": []}]}
    )
    slide = OutlineSlide(title="标题", layout="cover")

    with pytest.raises(Exception):
        provider.write_slide(
            AgentRequest(prompt="改标题", region_hint=(1.0, 1.0, 6.0, 1.5)),
            deck, slide, index=0, total=1,
        )
    content = captured["body"]["messages"][1]["content"]
    assert "用户在画布上圈选了" in content
    assert "左侧顶部" in content and "45%" in content

    with pytest.raises(Exception):
        provider.write_slide(
            AgentRequest(prompt="改标题"), deck, slide, index=0, total=1,
        )
    assert "用户在画布上圈选了" not in captured["body"]["messages"][1]["content"]
