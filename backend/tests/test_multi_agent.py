from __future__ import annotations

import pytest
from sqlalchemy import select

from app.agent.provider import MockAgentProvider
from app.agent.service import apply_agent_plan, run_agent
from app.agent.tools import (
    ToolContext,
    ToolExecutor,
    ToolPermissionError,
    build_tool_registry,
)
from app.agent.workflow import WorkflowLimitExceeded, WorkflowRuntime
from app.api.routes import list_agent_tasks, list_deck_versions
from app.clock import utcnow
from app.models import AgentEvent, AgentMessage, AgentTask, DeckVersion
from app.slide_ir import DeckIR
from tests.test_agent_service import _seed


def test_tool_registry_enforces_role_whitelists():
    registry = build_tool_registry()
    context = ToolContext(run_id="run-1", request="做一份产品发布 PPT", deck_summary="（空白演示文稿）")
    tools = ToolExecutor(registry, context)

    result = tools.execute("supervisor", "inspect_request", {})
    assert result.data["intent"] == "create_deck"
    context.request = "制作一份古典国风的产品发布会 PPT，要有设计感"
    result = tools.execute("supervisor", "inspect_request", {})
    assert result.data["intent"] == "create_deck"
    assert result.data["creative_required"] is True
    assert "submit_slide_content" in registry.names_for("slide_writer")
    assert "submit_slide_content" not in registry.names_for("reviewer")
    assert all(len(registry.names_for(role)) < 20 for role in (
        "supervisor",
        "planner",
        "slide_writer",
        "visual_director",
        "reviewer",
    ))

    try:
        tools.execute("reviewer", "submit_slide_content", {})
    except ToolPermissionError as exc:
        assert "cannot call" in str(exc)
    else:
        raise AssertionError("reviewer must not be allowed to write slide content")


def test_confirmed_plan_runs_all_agent_roles_and_creates_version(db_session, test_settings):
    _, deck, _, run, _ = _seed(
        db_session,
        target_slide_id=None,
        mode="plan",
        blank=True,
    )
    message = db_session.scalar(
        select(AgentMessage).where(AgentMessage.session_id == run.session_id, AgentMessage.role == "user")
    )
    run.input_message_id = message.id
    db_session.commit()

    run_agent(run.id, db_session, test_settings)
    db_session.refresh(run)
    assert run.status == "awaiting_confirmation"
    plan_roles = [
        task.agent_type
        for task in db_session.scalars(
            select(AgentTask).where(AgentTask.run_id == run.id).order_by(AgentTask.sequence)
        ).all()
    ]
    assert plan_roles == ["supervisor", "planner"]

    run.status = "queued"
    run.current_step = "queued"
    run.heartbeat_at = utcnow()
    db_session.commit()
    apply_agent_plan(run.id, db_session, test_settings)

    db_session.refresh(run)
    db_session.refresh(deck)
    tasks = db_session.scalars(
        select(AgentTask).where(AgentTask.run_id == run.id).order_by(AgentTask.sequence)
    ).all()
    roles = [task.agent_type for task in tasks]
    assert run.status == "completed"
    assert roles.count("slide_writer") == 5
    assert "visual_director" in roles
    assert "reviewer" in roles
    assert all(task.status == "completed" for task in tasks)
    assert run.tokens_used > 0
    assert run.tokens_used <= run.token_budget

    version = db_session.scalar(select(DeckVersion).where(DeckVersion.created_by_run_id == run.id))
    assert version is not None
    assert version.version == deck.version
    assert version.content_json and len(version.content_json["slides"]) == 5
    assert version.visual_json and len(version.visual_json["slides"]) == 5
    assert DeckIR.model_validate(version.ir_json).metadata["agent_architecture"] == "multi"
    assert len(list_agent_tasks(run.id, db_session)) == len(tasks)
    assert list_deck_versions(deck.id, db_session)[0].id == version.id

    event_types = [
        event.event_type
        for event in db_session.scalars(
            select(AgentEvent).where(AgentEvent.run_id == run.id).order_by(AgentEvent.sequence)
        ).all()
    ]
    assert "supervisor.routed" in event_types
    assert event_types.count("slide.content_ready") == 5
    assert "review.completed" in event_types
    assert "version.created" in event_types
    assert "workflow.started" in event_types
    assert "workflow.completed" in event_types
    assert event_types.count("workflow.phase_started") == event_types.count(
        "workflow.phase_ended"
    )
    assert "tool.started" in event_types
    assert event_types.count("tool.started") == event_types.count("tool.completed")

    visual_specs = run.result_json["visual"]
    assert len({item["composition"] for item in visual_specs}) >= 3
    assert len({item["template"] for item in visual_specs}) >= 3


def test_run_uses_bound_message_instead_of_latest_message(db_session, test_settings):
    _, deck, _, run, _ = _seed(db_session, target_slide_id="slide-2")
    original = db_session.scalar(
        select(AgentMessage).where(AgentMessage.session_id == run.session_id, AgentMessage.role == "user")
    )
    run.input_message_id = original.id
    db_session.add(
        AgentMessage(
            session_id=run.session_id,
            role="user",
            content="这条更晚的消息不属于当前 run",
            attachments=[],
            target_slide_id="slide-2",
            created_at=utcnow(),
        )
    )
    db_session.commit()

    run_agent(run.id, db_session, test_settings)

    db_session.refresh(run)
    db_session.refresh(deck)
    updated = DeckIR.model_validate(deck.ir_json)
    text = " ".join(element.text for element in updated.slides[1].elements if element.type == "text")
    assert run.status == "completed"
    assert "只改第二页" in text
    assert "更晚的消息" not in text


def test_slide_writer_retries_once_and_records_both_attempts(db_session, test_settings, monkeypatch):
    class FlakyProvider(MockAgentProvider):
        def __init__(self):
            self.calls = 0

        def write_slide(self, *args, **kwargs):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("temporary writer failure")
            return super().write_slide(*args, **kwargs)

    provider = FlakyProvider()
    monkeypatch.setattr("app.agent.service.get_agent_provider", lambda settings, session=None: provider)
    _, _, _, run, _ = _seed(db_session, target_slide_id="slide-2")

    run_agent(run.id, db_session, test_settings)

    db_session.refresh(run)
    writer_tasks = db_session.scalars(
        select(AgentTask)
        .where(AgentTask.run_id == run.id, AgentTask.agent_type == "slide_writer")
        .order_by(AgentTask.sequence)
    ).all()
    assert run.status == "completed"
    assert [(task.attempt, task.status) for task in writer_tasks] == [(1, "failed"), (2, "completed")]


def test_restyle_uses_existing_content_without_writer_tasks(db_session, test_settings):
    _, deck, _, run, _ = _seed(db_session, target_slide_id=None)
    deck.ir_json["slides"][0]["elements"].append(
        {
            "type": "text",
            "id": "body-1",
            "frame": {"x": 1, "y": 2, "w": 5, "h": 1},
            "text": "现有正文一",
        }
    )
    deck.ir_json["slides"][1]["elements"].append(
        {
            "type": "text",
            "id": "body-2",
            "frame": {"x": 1, "y": 2, "w": 5, "h": 1},
            "text": "现有正文二",
        }
    )
    message = db_session.scalar(
        select(AgentMessage).where(
            AgentMessage.session_id == run.session_id,
            AgentMessage.role == "user",
        )
    )
    message.content = "只换成深色科技风格，不改正文内容"
    run.input_message_id = message.id
    db_session.commit()

    run_agent(run.id, db_session, test_settings)

    db_session.refresh(run)
    roles = [
        task.agent_type
        for task in db_session.scalars(
            select(AgentTask)
            .where(AgentTask.run_id == run.id)
            .order_by(AgentTask.sequence)
        ).all()
    ]
    assert run.status == "completed"
    assert "slide_writer" not in roles
    assert "planner" not in roles
    assert "visual_director" in roles
    assert {item["theme"] for item in run.result_json["visual"]} == {
        "neo_tech"
    }
    db_session.refresh(deck)
    rendered = DeckIR.model_validate(deck.ir_json)
    assert rendered.metadata["fallback_layout_engine"] == "deterministic_visual_v3"
    assert rendered.slides[1].background.color == "#06131F"
    assert any("visual-" in element.id for element in rendered.slides[1].elements)


def test_restyle_repairs_title_only_pages_before_visual_design(db_session, test_settings):
    _, _, _, run, _ = _seed(db_session, target_slide_id=None)
    message = db_session.scalar(
        select(AgentMessage).where(
            AgentMessage.session_id == run.session_id,
            AgentMessage.role == "user",
        )
    )
    message.content = "换成古典国风风格"
    run.input_message_id = message.id
    db_session.commit()

    run_agent(run.id, db_session, test_settings)

    db_session.refresh(run)
    roles = [
        task.agent_type
        for task in db_session.scalars(
            select(AgentTask)
            .where(AgentTask.run_id == run.id)
            .order_by(AgentTask.sequence)
        ).all()
    ]
    assert run.status == "completed"
    assert "slide_writer" in roles
    assert {item["theme"] for item in run.result_json["visual"]} == {
        "oriental_classic"
    }
    assert all(
        item["blocks"]
        for item in run.result_json["content"]
        if item["slide_id"] != "slide-1"
    )


def test_workflow_task_limit_fails_fast(db_session, test_settings):
    _, _, _, run, _ = _seed(db_session, target_slide_id="slide-2")
    limited = test_settings.model_copy(update={"agent_workflow_max_tasks": 1})

    run_agent(run.id, db_session, limited)

    db_session.refresh(run)
    tasks = db_session.scalars(
        select(AgentTask).where(AgentTask.run_id == run.id)
    ).all()
    assert run.status == "failed"
    assert "task limit" in (run.error or "")
    assert len(tasks) == 1


def test_optional_phase_never_swallows_fatal_limits():
    events = []
    runtime = WorkflowRuntime(
        run_id="run-1",
        emit=lambda event, payload: events.append((event, payload)),
        checkpoint=lambda phase, payload: None,
        is_cancelled=lambda: False,
    )
    runtime.start(intent="create_deck", stages=["creative"])

    with pytest.raises(WorkflowLimitExceeded):
        runtime.phase(
            "creative",
            lambda: (_ for _ in ()).throw(WorkflowLimitExceeded("task limit")),
            optional=True,
        )

    assert events[-1][0] == "workflow.phase_ended"
    assert events[-1][1]["status"] == "failed"

