from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from fastapi import BackgroundTasks
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.agent.provider import MockAgentProvider
from app.agent.service import apply_agent_plan, recover_stale_runs, run_agent
from app.api.routes import (
    PPTX_MEDIA_TYPE,
    _deck_is_blank,
    _resolve_after,
    confirm_agent_run,
    download_deck,
    send_agent_message,
)
from app.clock import utcnow
from app.models import (
    AgentEvent,
    AgentMemory,
    AgentMessage,
    AgentRun,
    AgentSession,
    Attachment,
    Deck,
    Project,
)
from app.schemas import AgentMessageCreate
from app.services.conversation import conversation_history
from app.services.memory import search_memories, write_memory
from app.slide_ir import DeckIR


def test_chat_preserves_pending_plan_and_blank_canvas(db_session, test_settings):
    _, deck, agent_session, pending, _ = _seed(db_session, target_slide_id=None, mode='plan', blank=True)
    run_agent(pending.id, db_session, test_settings)
    before = deck.ir_json
    chat = send_agent_message(agent_session.id, AgentMessageCreate(content='你好'),
                              BackgroundTasks(), db_session, test_settings)
    run_agent(chat.id, db_session, test_settings)
    assert chat.mode == 'chat' and chat.status == 'completed'
    assert pending.status == 'awaiting_confirmation'
    assert deck.ir_json == before and deck.pptx_path is None


def test_plan_integrates_old_requirements_attachments_and_excludes_future(db_session, test_settings, monkeypatch):
    _, _, agent_session, run, attachment = _seed(db_session, target_slide_id=None, mode='plan', blank=True)
    current = db_session.scalar(select(AgentMessage).where(AgentMessage.session_id == agent_session.id))
    current.content = '根据前面的聊天生成PPT方案'
    current.attachments = []
    run.input_message_id = current.id
    for index in range(18):
        db_session.add(AgentMessage(session_id=agent_session.id, role='user',
            content='主题是教育产品，受众是投资人，10页，蓝色商务风' if index == 0 else f'补充需求{index}',
            attachments=[{'id': attachment.id, 'name': attachment.filename}] if index == 0 else [],
            created_at=current.created_at - timedelta(seconds=30-index)))
    db_session.add(AgentMessage(session_id=agent_session.id, role='user', content='未来消息不得读取',
                               created_at=current.created_at + timedelta(seconds=10)))
    db_session.commit()
    requests = []
    class Provider(MockAgentProvider):
        def plan(self, request, current):
            requests.append(request)
            return super().plan(request, current)
    monkeypatch.setattr('app.agent.service.get_agent_provider', lambda *args: Provider())
    settings = test_settings.model_copy(update={'agent_architecture': 'single', 'agent_history_messages': 4})
    run_agent(run.id, db_session, settings)
    assert run.status == 'awaiting_confirmation'
    assert '受众是投资人' in '\n'.join(requests[0].history)
    assert '未来消息' not in '\n'.join(requests[0].history)
    assert '季度目标' in '\n'.join(requests[0].attachment_texts)
    assert db_session.scalar(select(AgentMemory).where(AgentMemory.memory_type == 'conversation_summary'))


def test_summary_is_incremental_and_cached(db_session):
    project, _, agent_session, _, _ = _seed(db_session)
    current = db_session.scalar(select(AgentMessage).where(AgentMessage.session_id == agent_session.id))
    for index in range(5):
        db_session.add(AgentMessage(session_id=agent_session.id, role='user', content=f'要求{index}',
                                   created_at=current.created_at - timedelta(seconds=10-index)))
    db_session.commit()
    calls = []
    class Summarizer:
        def summarize_conversation(self, previous, messages):
            calls.append(messages)
            return previous + '\n' + '\n'.join(messages)
    provider = Summarizer()
    args = {'project_id': project.id, 'limit': 2, 'provider': provider}
    first = conversation_history(db_session, current, **args)
    assert conversation_history(db_session, current, **args) == first
    assert len(calls) == 1
    next_message = AgentMessage(session_id=agent_session.id, role='user', content='下一轮',
                                created_at=current.created_at + timedelta(seconds=1))
    db_session.add(next_message)
    db_session.commit()
    conversation_history(db_session, next_message, **args)
    assert len(calls) == 2 and len(calls[-1]) == 1


def test_session_memory_does_not_leak_between_chats(db_session):
    write_memory(db_session, key='private', content='蓝色偏好', project_id='p', session_id='other')
    write_memory(db_session, key='global-with-session', content='蓝色秘密', session_id='other')
    write_memory(db_session, key='shared', content='蓝色品牌', project_id='p')
    hits = search_memories(db_session, '蓝色', project_id='p', session_id='current')
    assert [hit['title'] for hit in hits] == ['shared']


def _seed(
    session,
    *,
    target_slide_id: str | None = "slide-2",
    status: str = "queued",
    heartbeat_at=None,
    mode: str = "apply",
    blank: bool = False,
):
    project = Project(name="Agent 测试项目")
    session.add(project)
    session.flush()

    ir = {
        "deck_id": "deck-1",
        "title": "旧标题",
        "version": 1,
        "slides": [
            {
                "id": "slide-1",
                "elements": [
                    {
                        "type": "text",
                        "id": "keep",
                        "frame": {"x": 1, "y": 1, "w": 5, "h": 1},
                        "text": "保持不变",
                    }
                ],
            },
            {
                "id": "slide-2",
                "elements": [
                    {
                        "type": "text",
                        "id": "old",
                        "frame": {"x": 1, "y": 1, "w": 5, "h": 1},
                        "text": "旧第二页",
                    }
                ],
            },
        ],
    }
    if blank:
        ir["slides"] = [{"id": "slide-1", "elements": []}]
    deck = Deck(project_id=project.id, title="旧标题", ir_json=ir)
    session.add(deck)
    session.flush()
    ir["deck_id"] = deck.id
    deck.ir_json = ir

    agent_session = AgentSession(project_id=project.id, deck_id=deck.id, status="running")
    session.add(agent_session)
    session.flush()

    attachment = Attachment(
        filename="brief.txt",
        content_type="text/plain",
        size=6,
        storage_path="unused",
        parsed_text="季度目标：增长 20%",
        created_at=utcnow(),
    )
    session.add(attachment)
    session.flush()

    message = AgentMessage(
        session_id=agent_session.id,
        role="user",
        content="只改第二页",
        attachments=[
            {
                "id": attachment.id,
                "name": attachment.filename,
                "size": attachment.size,
                "content_type": attachment.content_type,
            }
        ],
        target_slide_id=target_slide_id,
        created_at=utcnow(),
    )
    run = AgentRun(
        session_id=agent_session.id,
        deck_id=deck.id,
        status=status,
        mode=mode,
        current_step="queued",
        heartbeat_at=heartbeat_at or utcnow(),
        created_at=utcnow(),
    )
    session.add_all([message, run])
    session.commit()
    session.refresh(run)
    return project, deck, agent_session, run, attachment


def test_run_agent_edits_only_target_slide_and_renders_pptx(db_session, test_settings):
    _, deck, agent_session, run, _ = _seed(db_session)
    before = DeckIR.model_validate(deck.ir_json)

    run_agent(run.id, db_session, test_settings)

    db_session.refresh(run)
    db_session.refresh(deck)
    db_session.refresh(agent_session)
    after = DeckIR.model_validate(deck.ir_json)

    assert run.status == "completed"
    assert run.current_step == "completed"
    assert agent_session.status == "idle"
    assert deck.status == "generated"
    assert deck.pptx_path and Path(deck.pptx_path).is_file()

    assert len(after.slides) == 2
    assert after.metadata["edit_scope"] == "slide"
    assert after.metadata["target_slide_id"] == "slide-2"
    assert after.slides[0].model_dump(mode="json") == before.slides[0].model_dump(mode="json")
    assert any(
        element.type == "text" and "只改第二页" in element.text
        for element in after.slides[1].elements
    )

    assistant = db_session.scalar(select(AgentMessage).where(AgentMessage.role == "assistant"))
    assert assistant is not None
    assert "第 2 页" in assistant.content

    events = db_session.scalars(
        select(AgentEvent).where(AgentEvent.run_id == run.id).order_by(AgentEvent.sequence)
    ).all()
    assert events[0].sequence == 1
    assert [event.sequence for event in events] == list(range(1, len(events) + 1))
    assert any(event.event_type == "render.completed" for event in events)
    assert any(event.event_type == "run.completed" for event in events)

    response = download_deck(deck.id, db_session, test_settings)
    assert Path(response.path).is_file()
    assert response.media_type == PPTX_MEDIA_TYPE


def test_run_agent_full_deck_scope_rebuilds_all_slides(db_session, test_settings):
    _, deck, agent_session, run, _ = _seed(db_session, target_slide_id=None)

    run_agent(run.id, db_session, test_settings)

    db_session.refresh(run)
    db_session.refresh(deck)
    db_session.refresh(agent_session)
    after = DeckIR.model_validate(deck.ir_json)

    assert run.status == "completed"
    assert after.metadata["edit_scope"] == "deck"
    assert after.title == "只改第二页"
    assistant = db_session.scalar(select(AgentMessage).where(AgentMessage.role == "assistant"))
    assert assistant is not None
    assert "已生成 2 页" in assistant.content


def test_plan_run_waits_for_confirmation_then_renders(db_session, test_settings):
    _, deck, agent_session, run, _ = _seed(
        db_session,
        target_slide_id=None,
        mode="plan",
        blank=True,
    )
    before = DeckIR.model_validate(deck.ir_json)

    run_agent(run.id, db_session, test_settings)

    db_session.refresh(run)
    db_session.refresh(deck)
    db_session.refresh(agent_session)
    assert run.status == "awaiting_confirmation"
    assert run.plan_json is not None
    assert run.plan_json["generated_by"] == "mock"
    assert len(run.plan_json["outline"]["slides"]) == 5
    assert agent_session.status == "awaiting_confirmation"
    assert deck.pptx_path is None
    assert DeckIR.model_validate(deck.ir_json).slides[0].model_dump(mode="json") == before.slides[0].model_dump(mode="json")

    plan_events = db_session.scalars(
        select(AgentEvent).where(AgentEvent.run_id == run.id, AgentEvent.event_type == "plan.proposed")
    ).all()
    assert len(plan_events) == 1
    assert len(plan_events[0].payload["plan"]["slides"]) == 5
    assistant = db_session.scalar(select(AgentMessage).where(AgentMessage.role == "assistant"))
    assert assistant is not None
    assert "请确认方案" in assistant.content

    # 模拟用户点击“确认并生成”：run 重新排队后由后台应用方案。
    run.status = "queued"
    run.current_step = "queued"
    run.heartbeat_at = utcnow()
    db_session.commit()

    apply_agent_plan(run.id, db_session, test_settings)

    db_session.refresh(run)
    db_session.refresh(deck)
    db_session.refresh(agent_session)
    after = DeckIR.model_validate(deck.ir_json)
    assert run.status == "completed"
    assert agent_session.status == "idle"
    assert len(after.slides) == 5
    assert after.metadata["edit_scope"] == "deck"
    assert deck.pptx_path and Path(deck.pptx_path).is_file()

    completed_events = db_session.scalars(
        select(AgentEvent).where(AgentEvent.run_id == run.id, AgentEvent.event_type == "run.completed")
    ).all()
    assert len(completed_events) == 1


def test_api_message_on_blank_deck_proposes_plan_then_confirm_renders(db_session, test_settings, monkeypatch):
    project = Project(name="方案测试项目")
    db_session.add(project)
    db_session.flush()
    blank = Deck(
        project_id=project.id,
        title="未命名演示文稿",
        ir_json={"deck_id": "deck-blank", "title": "未命名演示文稿", "version": 1, "slides": [{"id": "slide-1", "elements": []}]},
    )
    db_session.add(blank)
    db_session.flush()
    blank.ir_json = {**blank.ir_json, "deck_id": blank.id}
    agent_session = AgentSession(project_id=project.id, deck_id=blank.id, status="idle")
    db_session.add(agent_session)
    db_session.commit()
    db_session.refresh(agent_session)

    session_factory = sessionmaker(
        bind=db_session.get_bind(),
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    monkeypatch.setattr("app.db.SessionLocal", session_factory)
    # routes 在导入时绑定了 SessionLocal，后台任务必须指向同一个测试库。
    monkeypatch.setattr("app.api.routes.SessionLocal", session_factory)

    def run_tasks(tasks: BackgroundTasks) -> None:
        for task in tasks.tasks:
            task.func(*task.args, **task.kwargs)

    plan_tasks = BackgroundTasks()
    queued = send_agent_message(
        agent_session.id,
        AgentMessageCreate(content="做一份季度复盘"),
        plan_tasks,
        db_session,
        test_settings,
    )
    assert queued.mode == "plan"
    run_tasks(plan_tasks)

    db_session.expire_all()
    planned = db_session.get(AgentRun, queued.id)
    assert planned is not None and planned.status == "awaiting_confirmation"
    assert planned.plan_json and planned.plan_json["outline"]["slides"]
    assert db_session.get(Deck, blank.id).pptx_path is None

    confirm_tasks = BackgroundTasks()
    confirmed = confirm_agent_run(planned.id, confirm_tasks, db_session, test_settings)
    assert confirmed.status == "queued"
    run_tasks(confirm_tasks)

    db_session.expire_all()
    done = db_session.get(AgentRun, queued.id)
    rendered = db_session.get(Deck, blank.id)
    assert done is not None and done.status == "completed"
    assert rendered is not None and rendered.pptx_path and Path(rendered.pptx_path).is_file()
    assert len(DeckIR.model_validate(rendered.ir_json).slides) == 5

    event_types = [
        event.event_type
        for event in db_session.scalars(
            select(AgentEvent).where(AgentEvent.run_id == queued.id).order_by(AgentEvent.sequence)
        ).all()
    ]
    assert "plan.proposed" in event_types
    assert "plan.confirmed" in event_types
    assert event_types[-1] == "run.completed"


def test_awaiting_confirmation_survives_stale_run_recovery(db_session, test_settings, monkeypatch):
    _, _, agent_session, run, _ = _seed(
        db_session,
        target_slide_id=None,
        status="awaiting_confirmation",
        mode="plan",
        blank=True,
        heartbeat_at=utcnow() - timedelta(seconds=600),
    )
    session_factory = sessionmaker(
        bind=db_session.get_bind(),
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    monkeypatch.setattr("app.db.SessionLocal", session_factory)

    assert recover_stale_runs(test_settings) == 0

    db_session.expire_all()
    run = db_session.get(AgentRun, run.id)
    agent_session = db_session.get(AgentSession, agent_session.id)
    assert run is not None and run.status == "awaiting_confirmation"
    # 回收逻辑不应改动等待用户确认的会话状态。
    assert agent_session is not None and agent_session.status == "running"


def test_deck_blank_detection():
    assert _deck_is_blank({"slides": [{"elements": []}]})
    assert _deck_is_blank({"slides": []})
    assert not _deck_is_blank({"slides": [{"elements": [{"type": "text", "text": "标题"}]}]})


def test_run_agent_marks_missing_target_slide_as_failed(db_session, test_settings):
    _, _, agent_session, run, _ = _seed(db_session, target_slide_id="slide-missing")

    run_agent(run.id, db_session, test_settings)

    db_session.refresh(run)
    db_session.refresh(agent_session)
    assert run.status == "failed"
    assert "目标页已不存在" in (run.error or "")
    assert agent_session.status == "failed"
    failed_events = db_session.scalars(
        select(AgentEvent).where(AgentEvent.run_id == run.id, AgentEvent.event_type == "run.failed")
    ).all()
    assert len(failed_events) == 1


def test_run_agent_honors_cancel_request(db_session, test_settings):
    _, _, agent_session, run, _ = _seed(db_session)
    run.cancel_requested = True
    db_session.commit()

    run_agent(run.id, db_session, test_settings)

    db_session.refresh(run)
    db_session.refresh(agent_session)
    assert run.status == "canceled"
    assert agent_session.status == "idle"
    canceled_events = db_session.scalars(
        select(AgentEvent).where(AgentEvent.run_id == run.id, AgentEvent.event_type == "run.canceled")
    ).all()
    assert len(canceled_events) == 1


def test_recover_stale_runs_marks_hung_jobs_failed(db_session, test_settings, monkeypatch):
    _, _, agent_session, run, _ = _seed(
        db_session,
        status="running",
        heartbeat_at=utcnow() - timedelta(seconds=600),
    )
    session_factory = sessionmaker(
        bind=db_session.get_bind(),
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    monkeypatch.setattr("app.db.SessionLocal", session_factory)

    recovered = recover_stale_runs(test_settings)

    db_session.expire_all()
    run = db_session.get(AgentRun, run.id)
    agent_session = db_session.get(AgentSession, agent_session.id)
    assert recovered == 1
    assert run is not None and run.status == "failed"
    assert "任务超时" in (run.error or "")
    assert agent_session is not None and agent_session.status == "failed"


def test_resolve_after_prefers_query_then_last_event_id():
    assert _resolve_after(0, "7") == 7
    assert _resolve_after(3, "7") == 3
    assert _resolve_after(0, "bad") == 0
    assert _resolve_after(0, None) == 0
