from __future__ import annotations

import pytest
from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import select

from app.agent.design_language import STYLE_PROFILES, TEMPLATE_LABELS, template_catalog
from app.agent.service import apply_agent_plan, run_agent
from app.api.routes import (
    create_agent_session,
    create_deck,
    create_project,
    send_agent_message,
)
from app.clock import utcnow
from app.models import AgentMessage
from app.schemas import (
    AgentMessageCreate,
    AgentSessionCreate,
    DeckCreate,
    ProjectCreate,
)
from app.slide_ir import DeckIR
from tests.test_agent_service import _seed


def test_template_catalog_exposes_ten_profiles():
    catalog = template_catalog()
    assert len(catalog) == len(STYLE_PROFILES) == 10
    assert "defense_corp" in {item["id"] for item in catalog}
    assert {item["id"] for item in catalog} == {profile.id for profile in STYLE_PROFILES}
    for item in catalog:
        # 每个模板必须有中文名、描述和完整配色，供下拉与 @ 弹窗直接展示。
        assert item["name"] == TEMPLATE_LABELS[item["id"]][0]
        assert item["description"]
        assert set(item["palette"]) == {
            "background",
            "ink",
            "body",
            "muted",
            "accent",
            "secondary",
            "surface",
        }


def _prepare_message_session(db_session):
    project = create_project(ProjectCreate(name="模板测试"), db_session)
    deck = create_deck(
        DeckCreate(
            project_id=project.id,
            title="模板测试 Deck",
            ir={
                "deck_id": "template-deck",
                "title": "模板测试",
                "slides": [{"id": "s1", "elements": []}],
            },
        ),
        db_session,
    )
    agent_session = create_agent_session(
        AgentSessionCreate(project_id=project.id, deck_id=deck.id), db_session
    )
    return agent_session


def test_send_agent_message_rejects_unknown_template(db_session, test_settings):
    agent_session = _prepare_message_session(db_session)
    payload = AgentMessageCreate(content="做一份 PPT", style_template="not_a_template")
    with pytest.raises(HTTPException) as excinfo:
        send_agent_message(
            agent_session.id, payload, BackgroundTasks(), db_session, test_settings
        )
    assert excinfo.value.status_code == 422


def test_send_agent_message_stores_style_template(db_session, test_settings):
    agent_session = _prepare_message_session(db_session)
    payload = AgentMessageCreate(content="做一份 PPT", style_template="neo_tech")
    run = send_agent_message(
        agent_session.id, payload, BackgroundTasks(), db_session, test_settings
    )
    assert run.result_json == {"style_template": "neo_tech"}


def test_style_template_locks_visual_theme(db_session, test_settings):
    _, deck, _, run, _ = _seed(
        db_session, target_slide_id=None, mode="plan", blank=True
    )
    message = db_session.scalar(
        select(AgentMessage).where(
            AgentMessage.session_id == run.session_id, AgentMessage.role == "user"
        )
    )
    run.input_message_id = message.id
    run.result_json = {"style_template": "oriental_classic"}
    db_session.commit()

    run_agent(run.id, db_session, test_settings)
    db_session.refresh(run)
    assert run.status == "awaiting_confirmation"

    run.status = "queued"
    run.current_step = "queued"
    run.heartbeat_at = utcnow()
    db_session.commit()
    apply_agent_plan(run.id, db_session, test_settings)
    db_session.refresh(deck)

    generated = DeckIR.model_validate(deck.ir_json)
    assert generated.theme.get("name") == "oriental_classic"
    assert all(
        slide.metadata.get("style_family") == "oriental_classic"
        for slide in generated.slides
    )


def test_defense_corp_template_renders_rich_html_and_pptx(db_session, test_settings):
    _, deck, _, run, _ = _seed(
        db_session, target_slide_id=None, mode="plan", blank=True
    )
    message = db_session.scalar(
        select(AgentMessage).where(
            AgentMessage.session_id == run.session_id, AgentMessage.role == "user"
        )
    )
    run.input_message_id = message.id
    run.result_json = {"style_template": "defense_corp"}
    db_session.commit()

    run_agent(run.id, db_session, test_settings)
    run.status = "queued"
    run.current_step = "queued"
    run.heartbeat_at = utcnow()
    db_session.commit()
    apply_agent_plan(run.id, db_session, test_settings)
    db_session.refresh(deck)

    generated = DeckIR.model_validate(deck.ir_json)
    assert generated.theme.get("name") == "defense_corp"
    assert len(generated.slides) >= 3
    cover_html = str(generated.slides[0].metadata.get("rich_html") or "")
    assert "def-cover" in cover_html
    assert "#0B1736" in cover_html
    body_html = str(generated.slides[1].metadata.get("rich_html") or "")
    assert "#F6F8FC" in body_html
    assert "#2856D6" in body_html
    assert deck.pptx_path is not None
