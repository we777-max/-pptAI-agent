from fastapi import BackgroundTasks
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.routes import (
    create_agent_session,
    create_deck,
    create_project,
    generate_deck,
    list_deck_agent_sessions,
    slide_ir_schema,
)
from app.config import Settings
from app.db import Base
from app.schemas import AgentSessionCreate, DeckCreate, ProjectCreate


def test_create_project_deck_generate_and_schema():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)
    session = session_factory()
    try:
        project = create_project(ProjectCreate(name="Demo"), session)
        deck = create_deck(
            DeckCreate(
                project_id=project.id,
                title="Demo Deck",
                ir={"deck_id": "demo", "title": "Demo", "slides": [{"id": "s1", "elements": []}]},
            ),
            session,
        )
        job = generate_deck(deck.id, BackgroundTasks(), session, Settings(renderer_url="stub://renderer"))
        assert job.deck_id == deck.id
        schema = slide_ir_schema()
        assert "properties" in schema

        first = create_agent_session(
            AgentSessionCreate(project_id=project.id, deck_id=deck.id), session
        )
        second = create_agent_session(
            AgentSessionCreate(project_id=project.id, deck_id=deck.id), session
        )
        sessions = list_deck_agent_sessions(deck.id, session)
        assert {item.id for item in sessions} == {first.id, second.id}
        assert all(item.deck_id == deck.id for item in sessions)
    finally:
        session.close()



def test_delete_deck_cascades_related_data():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)
    session = session_factory()
    try:
        from sqlalchemy import select

        from app.api.routes import delete_deck
        from app.clock import utcnow
        from app.models import (
            AgentEvent,
            AgentMessage,
            AgentRun,
            AgentSession,
            Deck,
            DeckVersion,
            Project,
        )

        project = create_project(ProjectCreate(name="待删除"), session)
        deck = create_deck(
            DeckCreate(
                project_id=project.id,
                title="待删除 Deck",
                ir={"deck_id": "d", "title": "待删除", "slides": [{"id": "s1", "elements": []}]},
            ),
            session,
        )
        agent_session = create_agent_session(
            AgentSessionCreate(project_id=project.id, deck_id=deck.id), session
        )
        message = AgentMessage(
            session_id=agent_session.id, role="user", content="你好", attachments=[], created_at=utcnow()
        )
        run = AgentRun(
            session_id=agent_session.id, deck_id=deck.id, status="completed",
            mode="apply", heartbeat_at=utcnow(), created_at=utcnow(),
        )
        session.add_all([message, run])
        session.flush()
        event = AgentEvent(
            run_id=run.id, sequence=1, event_type="run.queued", payload={}, created_at=utcnow()
        )
        version = DeckVersion(
            deck_id=deck.id, version=1, ir_json=deck.ir.model_dump(mode="json"), created_by_run_id=run.id
        )
        session.add_all([event, version])
        session.commit()

        delete_deck(deck.id, session)

        assert session.get(Deck, deck.id) is None
        assert session.get(AgentSession, agent_session.id) is None
        assert session.get(AgentRun, run.id) is None
        assert session.get(AgentMessage, message.id) is None
        assert session.get(AgentEvent, event.id) is None
        assert session.get(DeckVersion, version.id) is None
        assert session.scalars(select(Project).where(Project.id == project.id)).first() is not None
    finally:
        session.close()
