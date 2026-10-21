from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from uuid import uuid4

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..agent.service import (
    PLAN_RUN_STATUS,
    STREAM_PAUSE_STATUSES,
    TERMINAL_RUN_STATUSES,
    append_event,
    apply_agent_plan,
    run_agent,
)
from ..clock import utcnow
from ..config import Settings, get_settings
from ..db import SessionLocal, get_session
from ..models import (
    AgentEvent,
    AgentMessage,
    AgentRun,
    AgentSession,
    Attachment,
    Deck,
    GenerationJob,
    Project,
)
from ..schemas import (
    AgentMessageCreate,
    AgentMessageRead,
    AgentRunRead,
    AgentSessionCreate,
    AgentSessionRead,
    AttachmentRead,
    DeckCreate,
    DeckRead,
    DeckUpdate,
    JobRead,
    ProjectCreate,
    ProjectRead,
)
from ..services.attachments import (
    ALLOWED_EXTENSIONS,
    extract_text,
    preview_text,
    sanitize_filename,
)
from ..slide_ir import DeckIR
from ..workflow.runner import run_generation_job

router = APIRouter()

PPTX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.presentationml.presentation"


def _deck_is_blank(ir_json: dict | None) -> bool:
    """A deck is blank when it has no visible element on any slide."""

    slides = (ir_json or {}).get("slides") or []
    return not any(slide.get("elements") for slide in slides if isinstance(slide, dict))


def _deck_read(deck: Deck) -> DeckRead:
    return DeckRead(
        id=deck.id,
        project_id=deck.project_id,
        title=deck.title,
        status=deck.status,
        ir=DeckIR.model_validate(deck.ir_json),
        pptx_path=deck.pptx_path,
        created_at=deck.created_at,
    )


@router.post("/projects", response_model=ProjectRead, status_code=status.HTTP_201_CREATED)
def create_project(payload: ProjectCreate, session: Session = Depends(get_session)) -> Project:
    project = Project(name=payload.name)
    session.add(project)
    session.commit()
    session.refresh(project)
    return project


@router.get("/projects", response_model=list[ProjectRead])
def list_projects(session: Session = Depends(get_session)) -> list[Project]:
    return list(session.scalars(select(Project).order_by(Project.created_at.desc())).all())


@router.get("/projects/{project_id}/history", response_model=list[DeckRead])
def project_history(project_id: str, session: Session = Depends(get_session)) -> list[DeckRead]:
    if not session.get(Project, project_id):
        raise HTTPException(status_code=404, detail="project not found")
    decks = session.scalars(select(Deck).where(Deck.project_id == project_id).order_by(Deck.updated_at.desc())).all()
    return [_deck_read(deck) for deck in decks]


@router.post("/decks", response_model=DeckRead, status_code=status.HTTP_201_CREATED)
def create_deck(payload: DeckCreate, session: Session = Depends(get_session)) -> DeckRead:
    if not session.get(Project, payload.project_id):
        raise HTTPException(status_code=404, detail="project not found")
    deck = Deck(project_id=payload.project_id, title=payload.title, ir_json=payload.ir.model_dump(mode="json", by_alias=True))
    session.add(deck)
    session.flush()
    deck.ir_json = {**deck.ir_json, "deck_id": deck.id}
    session.commit()
    session.refresh(deck)
    return _deck_read(deck)


@router.get("/decks/{deck_id}", response_model=DeckRead)
def get_deck(deck_id: str, session: Session = Depends(get_session)) -> DeckRead:
    deck = session.get(Deck, deck_id)
    if not deck:
        raise HTTPException(status_code=404, detail="deck not found")
    return _deck_read(deck)


@router.patch("/decks/{deck_id}", response_model=DeckRead)
def update_deck(deck_id: str, payload: DeckUpdate, session: Session = Depends(get_session)) -> DeckRead:
    deck = session.get(Deck, deck_id)
    if not deck:
        raise HTTPException(status_code=404, detail="deck not found")
    if payload.title is not None:
        deck.title = payload.title
    if payload.ir is not None:
        ir = payload.ir.model_copy(update={"deck_id": deck.id})
        deck.ir_json = ir.model_dump(mode="json", by_alias=True)
        deck.title = ir.title
    session.commit()
    session.refresh(deck)
    return _deck_read(deck)


@router.get("/decks/{deck_id}/download")
def download_deck(
    deck_id: str,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> FileResponse:
    deck = session.get(Deck, deck_id)
    if not deck:
        raise HTTPException(status_code=404, detail="deck not found")
    if not deck.pptx_path:
        raise HTTPException(status_code=404, detail="presentation has not been rendered yet")

    path = Path(deck.pptx_path).resolve()
    output_root = Path(settings.output_dir).resolve()
    try:
        path.relative_to(output_root)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="deck path is outside the configured output directory") from exc
    if not path.is_file():
        raise HTTPException(status_code=404, detail="presentation file is missing")
    if path.name.endswith(".stub.pptx"):
        raise HTTPException(status_code=409, detail="stub renderer is active; set RENDERER_URL=local://renderer")

    filename = sanitize_filename(deck.title or "presentation")
    if not filename.lower().endswith(".pptx"):
        filename = f"{filename}.pptx"
    return FileResponse(path, media_type=PPTX_MEDIA_TYPE, filename=filename)


@router.post("/decks/{deck_id}/generate", response_model=JobRead, status_code=status.HTTP_202_ACCEPTED)
def generate_deck(
    deck_id: str,
    background_tasks: BackgroundTasks,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> GenerationJob:
    deck = session.get(Deck, deck_id)
    if not deck:
        raise HTTPException(status_code=404, detail="deck not found")
    job = GenerationJob(deck_id=deck.id, status="queued", current_step="queued")
    session.add(job)
    session.commit()
    session.refresh(job)
    background_tasks.add_task(_run_background, job.id, settings)
    return job


def _run_background(job_id: str, settings: Settings) -> None:
    with SessionLocal() as task_session:
        run_generation_job(job_id, task_session, settings)


@router.get("/jobs/{job_id}", response_model=JobRead)
def get_job(job_id: str, session: Session = Depends(get_session)) -> GenerationJob:
    job = session.get(GenerationJob, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="job not found")
    return job


@router.post("/attachments", response_model=AttachmentRead, status_code=status.HTTP_201_CREATED)
async def upload_attachment(
    file: UploadFile = File(...),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> AttachmentRead:
    safe_name = sanitize_filename(file.filename or "attachment")
    suffix = Path(safe_name).suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"unsupported attachment type: {suffix or 'unknown'}",
        )

    data = await file.read(settings.attachment_max_bytes + 1)
    if len(data) > settings.attachment_max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"attachment exceeds {settings.attachment_max_bytes} bytes",
        )
    if not data:
        raise HTTPException(status_code=422, detail="attachment is empty")

    storage_dir = Path(settings.output_dir) / "attachments"
    storage_dir.mkdir(parents=True, exist_ok=True)
    storage_path = storage_dir / f"{uuid4().hex}{suffix}"
    await asyncio.to_thread(storage_path.write_bytes, data)

    text = await asyncio.to_thread(extract_text, storage_path, max_chars=settings.attachment_max_text_chars)
    attachment = Attachment(
        filename=safe_name,
        content_type=file.content_type or "application/octet-stream",
        size=len(data),
        storage_path=str(storage_path),
        parsed_text=text or None,
        created_at=utcnow(),
    )
    session.add(attachment)
    session.commit()
    session.refresh(attachment)
    return AttachmentRead(
        id=attachment.id,
        name=attachment.filename,
        size=attachment.size,
        content_type=attachment.content_type,
        preview=preview_text(text) if text else None,
    )


@router.post("/agent/sessions", response_model=AgentSessionRead, status_code=status.HTTP_201_CREATED)
def create_agent_session(payload: AgentSessionCreate, session: Session = Depends(get_session)) -> AgentSession:
    project = session.get(Project, payload.project_id)
    deck = session.get(Deck, payload.deck_id)
    if not project:
        raise HTTPException(status_code=404, detail="project not found")
    if not deck or deck.project_id != project.id:
        raise HTTPException(status_code=404, detail="deck not found in project")
    agent_session = AgentSession(project_id=project.id, deck_id=deck.id)
    session.add(agent_session)
    session.commit()
    session.refresh(agent_session)
    return agent_session


@router.get("/agent/sessions/{session_id}/messages", response_model=list[AgentMessageRead])
def list_agent_messages(session_id: str, session: Session = Depends(get_session)) -> list[AgentMessage]:
    if not session.get(AgentSession, session_id):
        raise HTTPException(status_code=404, detail="agent session not found")
    return list(
        session.scalars(
            select(AgentMessage)
            .where(AgentMessage.session_id == session_id)
            .order_by(AgentMessage.created_at, AgentMessage.id)
        ).all()
    )


@router.post("/agent/sessions/{session_id}/messages", response_model=AgentRunRead, status_code=status.HTTP_202_ACCEPTED)
def send_agent_message(
    session_id: str,
    payload: AgentMessageCreate,
    background_tasks: BackgroundTasks,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> AgentRun:
    agent_session = session.get(AgentSession, session_id)
    if not agent_session:
        raise HTTPException(status_code=404, detail="agent session not found")
    if not payload.content.strip() and not payload.attachments:
        raise HTTPException(status_code=422, detail="content or attachment is required")

    deck = session.get(Deck, agent_session.deck_id)
    if not deck:
        raise HTTPException(status_code=404, detail="deck not found")

    if payload.target_slide_id:
        slide_ids = {str(slide.get("id")) for slide in (deck.ir_json or {}).get("slides", []) if isinstance(slide, dict)}
        if payload.target_slide_id not in slide_ids:
            raise HTTPException(status_code=422, detail="target_slide_id does not exist in the current deck")

    attachment_ids = [item.id for item in payload.attachments if item.id]
    if attachment_ids:
        found = set(session.scalars(select(Attachment.id).where(Attachment.id.in_(attachment_ids))).all())
        missing = [attachment_id for attachment_id in attachment_ids if attachment_id not in found]
        if missing:
            raise HTTPException(status_code=422, detail=f"unknown attachment ids: {', '.join(missing)}")

    # 新指令会作废尚未确认的旧方案，避免同一会话里堆着两个待确认 run。
    _supersede_pending_plans(session, agent_session.id)
    # 空白 deck 的第一次创作先出方案；已有内容的修改直接生效。
    run_mode = "plan" if payload.target_slide_id is None and _deck_is_blank(deck.ir_json) else "apply"

    message = AgentMessage(
        session_id=agent_session.id,
        role="user",
        content=payload.content.strip(),
        attachments=[item.model_dump(mode="json") for item in payload.attachments],
        target_slide_id=payload.target_slide_id,
        created_at=utcnow(),
    )
    run = AgentRun(
        session_id=agent_session.id,
        deck_id=agent_session.deck_id,
        status="queued",
        mode=run_mode,
        current_step="queued",
        heartbeat_at=utcnow(),
        created_at=utcnow(),
    )
    agent_session.status = "running"
    session.add_all([message, run])
    session.commit()
    session.refresh(run)
    append_event(session, run.id, "run.queued", {"run_id": run.id, "deck_id": run.deck_id, "mode": run_mode})
    background_tasks.add_task(_run_agent_background, run.id, settings)
    return run


def _supersede_pending_plans(session: Session, session_id: str) -> None:
    pending = session.scalars(
        select(AgentRun).where(AgentRun.session_id == session_id, AgentRun.status == PLAN_RUN_STATUS)
    ).all()
    for pending_run in pending:
        pending_run.status = "canceled"
        pending_run.current_step = "canceled"
        pending_run.heartbeat_at = utcnow()
        session.commit()
        append_event(session, pending_run.id, "run.canceled", {"run_id": pending_run.id, "reason": "superseded"})


def _run_agent_background(run_id: str, settings: Settings) -> None:
    with SessionLocal() as task_session:
        run_agent(run_id, task_session, settings)


@router.get("/agent/runs/{run_id}", response_model=AgentRunRead)
def get_agent_run(run_id: str, session: Session = Depends(get_session)) -> AgentRun:
    run = session.get(AgentRun, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="agent run not found")
    return run


@router.post("/agent/runs/{run_id}/cancel", response_model=AgentRunRead, status_code=status.HTTP_202_ACCEPTED)
def cancel_agent_run(run_id: str, session: Session = Depends(get_session)) -> AgentRun:
    run = session.get(AgentRun, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="agent run not found")
    if run.status in TERMINAL_RUN_STATUSES:
        return run
    run.cancel_requested = True
    run.heartbeat_at = utcnow()
    if run.status == PLAN_RUN_STATUS:
        # 等待确认的 run 没有后台任务在跑，取消请求需要在这里直接落地。
        run.status = "canceled"
        run.current_step = "canceled"
        agent_session = session.get(AgentSession, run.session_id)
        if agent_session:
            agent_session.status = "idle"
        session.commit()
        append_event(session, run.id, "run.canceled", {"run_id": run.id})
        session.refresh(run)
        return run
    session.commit()
    session.refresh(run)
    return run


@router.post("/agent/runs/{run_id}/confirm", response_model=AgentRunRead, status_code=status.HTTP_202_ACCEPTED)
def confirm_agent_run(
    run_id: str,
    background_tasks: BackgroundTasks,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> AgentRun:
    run = session.get(AgentRun, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="agent run not found")
    if run.mode != "plan" or not run.plan_json:
        raise HTTPException(status_code=409, detail="run has no plan to confirm")
    if run.status in {"queued", "running", "completed"}:
        return run
    if run.status != PLAN_RUN_STATUS:
        raise HTTPException(status_code=409, detail=f"run is {run.status}, cannot confirm")
    if run.cancel_requested:
        raise HTTPException(status_code=409, detail="run was canceled")

    run.status = "queued"
    run.current_step = "queued"
    run.heartbeat_at = utcnow()
    agent_session = session.get(AgentSession, run.session_id)
    if agent_session:
        agent_session.status = "running"
    session.commit()
    session.refresh(run)
    append_event(session, run.id, "plan.confirmed", {"run_id": run.id, "deck_id": run.deck_id})
    background_tasks.add_task(_apply_plan_background, run.id, settings)
    return run


def _apply_plan_background(run_id: str, settings: Settings) -> None:
    with SessionLocal() as task_session:
        apply_agent_plan(run_id, task_session, settings)


def _poll_events(run_id: str, cursor: int) -> tuple[list[tuple[int, str, dict]], str | None]:
    with SessionLocal() as session:
        events = session.scalars(
            select(AgentEvent)
            .where(AgentEvent.run_id == run_id, AgentEvent.sequence > cursor)
            .order_by(AgentEvent.sequence)
        ).all()
        run = session.get(AgentRun, run_id)
        payload = [(event.sequence, event.event_type, event.payload or {}) for event in events]
        return payload, (run.status if run else None)


def _resolve_after(after: int, last_event_id: str | None) -> int:
    if after > 0 or not last_event_id:
        return max(0, after)
    try:
        return max(0, int(last_event_id))
    except ValueError:
        return max(0, after)


async def _event_stream(run_id: str, after: int, settings: Settings, request: Request):
    cursor = max(0, after)
    deadline = time.monotonic() + settings.agent_run_timeout_seconds
    last_write = time.monotonic()
    yield "retry: 3000\n\n"
    while time.monotonic() < deadline:
        if await request.is_disconnected():
            break
        events, run_status = await asyncio.to_thread(_poll_events, run_id, cursor)
        for sequence, event_type, payload in events:
            cursor = sequence
            data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
            yield f"id: {sequence}\nevent: {event_type}\ndata: {data}\n\n"
            last_write = time.monotonic()
        if run_status in STREAM_PAUSE_STATUSES and not events:
            break
        if time.monotonic() - last_write >= settings.agent_sse_heartbeat_seconds:
            yield ": ping\n\n"
            last_write = time.monotonic()
        await asyncio.sleep(settings.agent_poll_interval_seconds)


@router.get("/agent/runs/{run_id}/events")
async def stream_agent_events(
    run_id: str,
    request: Request,
    after: int = Query(default=0, ge=0),
    settings: Settings = Depends(get_settings),
) -> StreamingResponse:
    with SessionLocal() as session:
        if not session.get(AgentRun, run_id):
            raise HTTPException(status_code=404, detail="agent run not found")
    cursor = _resolve_after(after, request.headers.get("last-event-id"))
    return StreamingResponse(
        _event_stream(run_id, cursor, settings, request),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/json-schema/slide-ir")
def slide_ir_schema() -> dict:
    return DeckIR.model_json_schema()
