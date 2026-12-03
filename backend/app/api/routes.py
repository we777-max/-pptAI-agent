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
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..agent.design_language import template_catalog
from ..agent.intent import fast_intent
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
from ..integrations.pptagent import PptAgentClient, PptAgentError
from ..models import (
    AgentEvent,
    AgentMemory,
    AgentMessage,
    AgentRun,
    AgentSession,
    AgentSkill,
    AgentTask,
    Attachment,
    BrandAsset,
    Deck,
    DeckVersion,
    GenerationJob,
    KnowledgeDocument,
    McpServer,
    McpTool,
    ModelProviderConfig,
    Project,
)
from ..schemas import (
    AgentMessageCreate,
    AgentMessageRead,
    AgentRunRead,
    AgentSessionCreate,
    AgentSessionRead,
    AgentTaskRead,
    AttachmentRead,
    BrandAssetCreate,
    BrandAssetRead,
    BrandAssetUpdate,
    DeckCreate,
    DeckRead,
    DeckUpdate,
    DeckVersionRead,
    JobRead,
    KnowledgeCreate,
    KnowledgeFromAttachment,
    KnowledgeRead,
    McpServerCreate,
    McpServerRead,
    McpServerUpdate,
    McpToolCall,
    McpToolRead,
    McpToolUpdate,
    MemoryCreate,
    MemoryRead,
    ModelProviderCreate,
    ModelProviderUpdate,
    ProjectCreate,
    ProjectRead,
    SearchHit,
    SearchRequest,
    SkillCreate,
    SkillRead,
    SkillRecommendRequest,
    SkillUpdate,
)
from ..services.attachments import (
    ALLOWED_EXTENSIONS,
    extract_text,
    is_image_path,
    preview_text,
    sanitize_filename,
)
from ..services.knowledge import create_document, search_knowledge
from ..services.mcp import McpError, call_tool, discover_tools
from ..services.memory import search_memories, write_memory
from ..services.model_config import PROVIDER_PRESETS, test_provider_connection
from ..services.skills import (
    AGENT_ROLES,
    install_catalog_skill,
    recommend_catalog_skills,
    seed_builtin_skills,
    skill_catalog,
)
from ..slide_ir import DeckIR
from ..workflow.runner import run_generation_job

router = APIRouter()

PPTX_MEDIA_TYPE = (
    "application/vnd.openxmlformats-officedocument.presentationml.presentation"
)


@router.get("/integrations/pptagent/status")
def pptagent_status(settings: Settings = Depends(get_settings)) -> dict:
    if settings.pptagent_mode == "off":
        return {
            "status": "disabled",
            "mode": settings.pptagent_mode,
            "url": settings.pptagent_service_url,
        }
    try:
        health = PptAgentClient(settings).health()
    except PptAgentError as exc:
        return {
            "status": "unavailable",
            "mode": settings.pptagent_mode,
            "url": settings.pptagent_service_url,
            "error": str(exc),
        }
    return {
        "status": "ready",
        "mode": settings.pptagent_mode,
        "url": settings.pptagent_service_url,
        "runtime": health,
    }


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


@router.post(
    "/projects", response_model=ProjectRead, status_code=status.HTTP_201_CREATED
)
def create_project(
    payload: ProjectCreate, session: Session = Depends(get_session)
) -> Project:
    project = Project(name=payload.name)
    session.add(project)
    session.commit()
    session.refresh(project)
    return project


@router.get("/projects", response_model=list[ProjectRead])
def list_projects(session: Session = Depends(get_session)) -> list[Project]:
    return list(
        session.scalars(select(Project).order_by(Project.created_at.desc())).all()
    )


@router.get("/projects/{project_id}/history", response_model=list[DeckRead])
def project_history(
    project_id: str, session: Session = Depends(get_session)
) -> list[DeckRead]:
    if not session.get(Project, project_id):
        raise HTTPException(status_code=404, detail="project not found")
    decks = session.scalars(
        select(Deck)
        .where(Deck.project_id == project_id)
        .order_by(Deck.updated_at.desc())
    ).all()
    return [_deck_read(deck) for deck in decks]


@router.post("/decks", response_model=DeckRead, status_code=status.HTTP_201_CREATED)
def create_deck(
    payload: DeckCreate, session: Session = Depends(get_session)
) -> DeckRead:
    if not session.get(Project, payload.project_id):
        raise HTTPException(status_code=404, detail="project not found")
    deck = Deck(
        project_id=payload.project_id,
        title=payload.title,
        ir_json=payload.ir.model_dump(mode="json", by_alias=True),
    )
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
def update_deck(
    deck_id: str, payload: DeckUpdate, session: Session = Depends(get_session)
) -> DeckRead:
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


@router.delete("/decks/{deck_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_deck(
    deck_id: str, session: Session = Depends(get_session)
) -> None:
    """删除演示文稿及其全部关联数据（会话、运行、事件、任务、消息、版本）。"""
    deck = session.get(Deck, deck_id)
    if not deck:
        raise HTTPException(status_code=404, detail="deck not found")
    session_ids = select(AgentSession.id).where(AgentSession.deck_id == deck_id)
    run_ids = select(AgentRun.id).where(AgentRun.session_id.in_(session_ids))
    session.execute(delete(AgentEvent).where(AgentEvent.run_id.in_(run_ids)))
    session.execute(delete(AgentTask).where(AgentTask.run_id.in_(run_ids)))
    session.execute(delete(AgentMessage).where(AgentMessage.session_id.in_(session_ids)))
    session.execute(delete(AgentRun).where(AgentRun.session_id.in_(session_ids)))
    session.execute(delete(AgentSession).where(AgentSession.deck_id == deck_id))
    session.execute(delete(DeckVersion).where(DeckVersion.deck_id == deck_id))
    if deck.pptx_path:
        # 渲染产物一并清理；失败不阻塞删除（磁盘孤儿文件可后续手动清）。
        try:
            Path(deck.pptx_path).unlink(missing_ok=True)
        except OSError:
            pass
    session.delete(deck)
    session.commit()


@router.post(
    "/decks/{deck_id}/versions/{version_number}/restore",
    response_model=DeckRead,
)
def restore_deck_version(
    deck_id: str, version_number: int, session: Session = Depends(get_session)
) -> Deck:
    """回滚到指定版本：当前内容先自动快照，回滚本身随时可再撤销。"""
    deck = session.get(Deck, deck_id)
    if not deck:
        raise HTTPException(status_code=404, detail="deck not found")
    target = session.scalar(
        select(DeckVersion).where(
            DeckVersion.deck_id == deck_id,
            DeckVersion.version == version_number,
        )
    )
    if not target:
        raise HTTPException(status_code=404, detail="version not found")
    try:
        DeckIR.model_validate(target.ir_json)
    except Exception as exc:
        raise HTTPException(
            status_code=422, detail=f"目标版本数据不合法，无法恢复：{exc}"
        ) from exc

    # 当前内容先存为新快照；恢复后若不满意可再恢复回这个快照。
    snapshot = DeckVersion(
        deck_id=deck_id,
        version=deck.version + 1,
        ir_json=deck.ir_json,
        label=f"恢复到 v{version_number} 前的自动快照",
        created_at=utcnow(),
    )
    deck.ir_json = target.ir_json
    deck.version = snapshot.version + 1
    deck.pptx_path = None  # 旧渲染对应旧内容，恢复后需重新导出
    session.add(snapshot)
    session.commit()
    session.refresh(deck)
    return deck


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
        raise HTTPException(
            status_code=404, detail="presentation has not been rendered yet"
        )

    path = Path(deck.pptx_path).resolve()
    output_root = Path(settings.output_dir).resolve()
    try:
        path.relative_to(output_root)
    except ValueError as exc:
        raise HTTPException(
            status_code=403,
            detail="deck path is outside the configured output directory",
        ) from exc
    if not path.is_file():
        raise HTTPException(status_code=404, detail="presentation file is missing")
    if path.name.endswith(".stub.pptx"):
        raise HTTPException(
            status_code=409,
            detail="stub renderer is active; set RENDERER_URL=local://renderer",
        )

    filename = sanitize_filename(deck.title or "presentation")
    if not filename.lower().endswith(".pptx"):
        filename = f"{filename}.pptx"
    return FileResponse(path, media_type=PPTX_MEDIA_TYPE, filename=filename)


@router.post(
    "/decks/{deck_id}/generate",
    response_model=JobRead,
    status_code=status.HTTP_202_ACCEPTED,
)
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


@router.post(
    "/attachments", response_model=AttachmentRead, status_code=status.HTTP_201_CREATED
)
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

    is_image = is_image_path(storage_path)
    text = await asyncio.to_thread(
        extract_text, storage_path, max_chars=settings.attachment_max_text_chars
    )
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
        preview=(
            "图片已上传；提交需求后会由图片理解 Agent 判断其用途。"
            if is_image
            else preview_text(text)
            if text
            else None
        ),
    )


@router.post(
    "/agent/sessions",
    response_model=AgentSessionRead,
    status_code=status.HTTP_201_CREATED,
)
def create_agent_session(
    payload: AgentSessionCreate, session: Session = Depends(get_session)
) -> AgentSession:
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


@router.get(
    "/decks/{deck_id}/agent/sessions", response_model=list[AgentSessionRead]
)
def list_deck_agent_sessions(
    deck_id: str, session: Session = Depends(get_session)
) -> list[AgentSession]:
    """Return persisted conversations for a deck, newest first."""

    if not session.get(Deck, deck_id):
        raise HTTPException(status_code=404, detail="deck not found")
    return list(
        session.scalars(
            select(AgentSession)
            .where(AgentSession.deck_id == deck_id)
            .order_by(AgentSession.updated_at.desc(), AgentSession.created_at.desc())
        ).all()
    )


@router.get(
    "/agent/sessions/{session_id}/messages", response_model=list[AgentMessageRead]
)
def list_agent_messages(
    session_id: str, session: Session = Depends(get_session)
) -> list[AgentMessage]:
    if not session.get(AgentSession, session_id):
        raise HTTPException(status_code=404, detail="agent session not found")
    return list(
        session.scalars(
            select(AgentMessage)
            .where(AgentMessage.session_id == session_id)
            .order_by(AgentMessage.created_at, AgentMessage.id)
        ).all()
    )


@router.post(
    "/agent/sessions/{session_id}/messages",
    response_model=AgentRunRead,
    status_code=status.HTTP_202_ACCEPTED,
)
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

    requested_skills = list(dict.fromkeys(payload.skill_names))
    if requested_skills:
        seed_builtin_skills(session)
        skill_rows = session.scalars(
            select(AgentSkill).where(AgentSkill.name.in_(requested_skills))
        ).all()
        skills_by_name = {item.name: item for item in skill_rows}
        unavailable = []
        for name in requested_skills:
            skill = skills_by_name.get(name)
            metadata = (skill.input_schema_json or {}).get("x-skill", {}) if skill else {}
            if not skill or not skill.enabled or metadata.get("user_invocable", True) is False:
                unavailable.append(name)
        if unavailable:
            raise HTTPException(
                status_code=422,
                detail=f"skills unavailable for user invocation: {', '.join(unavailable)}",
            )

    style_template = (payload.style_template or "").strip() or None
    if style_template and style_template not in {
        item["id"] for item in template_catalog()
    }:
        raise HTTPException(
            status_code=422,
            detail=f"unknown style template: {style_template}",
        )

    deck = session.get(Deck, agent_session.deck_id)
    if not deck:
        raise HTTPException(status_code=404, detail="deck not found")

    if payload.target_slide_id:
        slide_ids = {
            str(slide.get("id"))
            for slide in (deck.ir_json or {}).get("slides", [])
            if isinstance(slide, dict)
        }
        if payload.target_slide_id not in slide_ids:
            raise HTTPException(
                status_code=422,
                detail="target_slide_id does not exist in the current deck",
            )

    attachment_ids = [item.id for item in payload.attachments if item.id]
    if attachment_ids:
        found = set(
            session.scalars(
                select(Attachment.id).where(Attachment.id.in_(attachment_ids))
            ).all()
        )
        missing = [
            attachment_id
            for attachment_id in attachment_ids
            if attachment_id not in found
        ]
        if missing:
            raise HTTPException(
                status_code=422, detail=f"unknown attachment ids: {', '.join(missing)}"
            )

    # 模糊表达由后台结合会话记忆交给模型判断。
    blank = _deck_is_blank(deck.ir_json)
    initial_intent = fast_intent(payload.content, blank=blank)
    run_mode = initial_intent or "chat"
    if initial_intent in {"plan", "apply"}:
        _supersede_pending_plans(session, agent_session.id)

    message = AgentMessage(
        session_id=agent_session.id,
        role="user",
        content=payload.content.strip(),
        attachments=[item.model_dump(mode="json") for item in payload.attachments],
        target_slide_id=payload.target_slide_id,
        created_at=utcnow(),
    )
    session.add(message)
    session.flush()
    run_context: dict = {"resolve_intent": True} if initial_intent is None else {}
    if requested_skills:
        run_context["requested_skills"] = requested_skills
    if style_template:
        run_context["style_template"] = style_template
    if payload.region:
        region = payload.region
        run_context["region_hint"] = [region.x, region.y, region.w, region.h]
    run = AgentRun(
        session_id=agent_session.id,
        deck_id=agent_session.deck_id,
        input_message_id=message.id,
        status="queued",
        mode=run_mode,
        current_step="queued",
        heartbeat_at=utcnow(),
        token_budget=settings.agent_run_token_budget,
        result_json=run_context or None,
        created_at=utcnow(),
    )
    agent_session.status = "running"
    session.add(run)
    session.commit()
    session.refresh(run)
    append_event(
        session,
        run.id,
        "run.queued",
        {
            "run_id": run.id,
            "deck_id": run.deck_id,
            "mode": run_mode,
            "requested_skills": requested_skills,
            "style_template": style_template,
        },
    )
    background_tasks.add_task(_run_agent_background, run.id, settings)
    return run


def _supersede_pending_plans(session: Session, session_id: str) -> None:
    pending = session.scalars(
        select(AgentRun).where(
            AgentRun.session_id == session_id, AgentRun.status == PLAN_RUN_STATUS
        )
    ).all()
    for pending_run in pending:
        pending_run.status = "canceled"
        pending_run.current_step = "canceled"
        pending_run.heartbeat_at = utcnow()
        session.commit()
        append_event(
            session,
            pending_run.id,
            "run.canceled",
            {"run_id": pending_run.id, "reason": "superseded"},
        )


def _run_agent_background(run_id: str, settings: Settings) -> None:
    with SessionLocal() as task_session:
        run_agent(run_id, task_session, settings)


@router.get("/agent/runs/{run_id}", response_model=AgentRunRead)
def get_agent_run(run_id: str, session: Session = Depends(get_session)) -> AgentRun:
    run = session.get(AgentRun, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="agent run not found")
    return run


@router.get("/agent/runs/{run_id}/tasks", response_model=list[AgentTaskRead])
def list_agent_tasks(
    run_id: str, session: Session = Depends(get_session)
) -> list[AgentTask]:
    if not session.get(AgentRun, run_id):
        raise HTTPException(status_code=404, detail="agent run not found")
    return list(
        session.scalars(
            select(AgentTask)
            .where(AgentTask.run_id == run_id)
            .order_by(AgentTask.sequence)
        ).all()
    )


@router.get("/decks/{deck_id}/versions", response_model=list[DeckVersionRead])
def list_deck_versions(
    deck_id: str, session: Session = Depends(get_session)
) -> list[DeckVersion]:
    if not session.get(Deck, deck_id):
        raise HTTPException(status_code=404, detail="deck not found")
    return list(
        session.scalars(
            select(DeckVersion)
            .where(DeckVersion.deck_id == deck_id)
            .order_by(DeckVersion.version.desc())
        ).all()
    )


@router.post(
    "/agent/runs/{run_id}/cancel",
    response_model=AgentRunRead,
    status_code=status.HTTP_202_ACCEPTED,
)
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


@router.post(
    "/agent/runs/{run_id}/confirm",
    response_model=AgentRunRead,
    status_code=status.HTTP_202_ACCEPTED,
)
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
    if run.status not in {PLAN_RUN_STATUS, "failed"}:
        raise HTTPException(
            status_code=409, detail=f"run is {run.status}, cannot confirm"
        )
    if run.cancel_requested:
        raise HTTPException(status_code=409, detail="run was canceled")

    run.status = "queued"
    run.current_step = "queued"
    run.error = None
    run.heartbeat_at = utcnow()
    agent_session = session.get(AgentSession, run.session_id)
    if agent_session:
        agent_session.status = "running"
    session.commit()
    session.refresh(run)
    append_event(
        session, run.id, "plan.confirmed", {"run_id": run.id, "deck_id": run.deck_id}
    )
    background_tasks.add_task(_apply_plan_background, run.id, settings)
    return run


def _apply_plan_background(run_id: str, settings: Settings) -> None:
    with SessionLocal() as task_session:
        apply_agent_plan(run_id, task_session, settings)


def _poll_events(
    run_id: str, cursor: int
) -> tuple[list[tuple[int, str, dict]], str | None]:
    with SessionLocal() as session:
        events = session.scalars(
            select(AgentEvent)
            .where(AgentEvent.run_id == run_id, AgentEvent.sequence > cursor)
            .order_by(AgentEvent.sequence)
        ).all()
        run = session.get(AgentRun, run_id)
        payload = [
            (event.sequence, event.event_type, event.payload or {}) for event in events
        ]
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


@router.post(
    "/knowledge", response_model=KnowledgeRead, status_code=status.HTTP_201_CREATED
)
def add_knowledge(
    payload: KnowledgeCreate,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> KnowledgeDocument:
    if payload.project_id and not session.get(Project, payload.project_id):
        raise HTTPException(status_code=404, detail="project not found")
    return create_document(
        session,
        project_id=payload.project_id,
        title=payload.title,
        content=payload.content,
        source_type=payload.source_type,
        source_name=payload.source_name,
        metadata=payload.metadata,
        chunk_chars=settings.rag_chunk_chars,
        chunk_overlap=settings.rag_chunk_overlap,
    )


@router.post(
    "/knowledge/from-attachment",
    response_model=KnowledgeRead,
    status_code=status.HTTP_201_CREATED,
)
def add_knowledge_from_attachment(
    payload: KnowledgeFromAttachment,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> KnowledgeDocument:
    attachment = session.get(Attachment, payload.attachment_id)
    if not attachment:
        raise HTTPException(status_code=404, detail="attachment not found")
    if not (attachment.parsed_text or "").strip():
        raise HTTPException(
            status_code=422, detail="attachment has no extractable text"
        )
    return create_document(
        session,
        project_id=payload.project_id,
        title=payload.title or attachment.filename,
        content=attachment.parsed_text or "",
        source_type="attachment",
        source_name=attachment.filename,
        metadata={"attachment_id": attachment.id},
        chunk_chars=settings.rag_chunk_chars,
        chunk_overlap=settings.rag_chunk_overlap,
    )


@router.get("/knowledge", response_model=list[KnowledgeRead])
def list_knowledge(
    project_id: str | None = None, session: Session = Depends(get_session)
) -> list[KnowledgeDocument]:
    statement = select(KnowledgeDocument).order_by(KnowledgeDocument.updated_at.desc())
    if project_id:
        statement = statement.where(
            (KnowledgeDocument.project_id == project_id)
            | (KnowledgeDocument.project_id.is_(None))
        )
    return list(session.scalars(statement).all())


@router.post("/knowledge/search", response_model=list[SearchHit])
def search_knowledge_api(
    payload: SearchRequest, session: Session = Depends(get_session)
) -> list[dict]:
    return search_knowledge(
        session, payload.query, project_id=payload.project_id, limit=payload.limit
    )


@router.delete("/knowledge/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_knowledge(document_id: str, session: Session = Depends(get_session)) -> None:
    document = session.get(KnowledgeDocument, document_id)
    if not document:
        raise HTTPException(status_code=404, detail="knowledge document not found")
    session.delete(document)
    session.commit()


@router.post(
    "/memories", response_model=MemoryRead, status_code=status.HTTP_201_CREATED
)
def add_memory(
    payload: MemoryCreate, session: Session = Depends(get_session)
) -> AgentMemory:
    return write_memory(
        session,
        project_id=payload.project_id,
        session_id=payload.session_id,
        key=payload.key,
        memory_type=payload.memory_type,
        content=payload.content,
        tags=payload.tags,
        importance=payload.importance,
    )


@router.get("/memories", response_model=list[MemoryRead])
def list_memories(
    project_id: str | None = None, session: Session = Depends(get_session)
) -> list[AgentMemory]:
    statement = select(AgentMemory).order_by(AgentMemory.updated_at.desc())
    if project_id:
        statement = statement.where(
            (AgentMemory.project_id == project_id) | (AgentMemory.project_id.is_(None))
        )
    return list(session.scalars(statement).all())


@router.post("/memories/search", response_model=list[SearchHit])
def search_memory_api(
    payload: SearchRequest, session: Session = Depends(get_session)
) -> list[dict]:
    return search_memories(
        session, payload.query, project_id=payload.project_id, limit=payload.limit
    )


@router.delete("/memories/{memory_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_memory(memory_id: str, session: Session = Depends(get_session)) -> None:
    memory = session.get(AgentMemory, memory_id)
    if not memory:
        raise HTTPException(status_code=404, detail="memory not found")
    session.delete(memory)
    session.commit()


@router.post(
    "/brand-assets", response_model=BrandAssetRead, status_code=status.HTTP_201_CREATED
)
def add_brand_asset(
    payload: BrandAssetCreate, session: Session = Depends(get_session)
) -> BrandAsset:
    if payload.attachment_id and not session.get(Attachment, payload.attachment_id):
        raise HTTPException(status_code=404, detail="attachment not found")
    asset = BrandAsset(
        project_id=payload.project_id,
        name=payload.name,
        asset_type=payload.asset_type,
        value_json=payload.value,
        attachment_id=payload.attachment_id,
        enabled=payload.enabled,
    )
    session.add(asset)
    session.commit()
    session.refresh(asset)
    return asset


@router.get("/brand-assets", response_model=list[BrandAssetRead])
def list_brand_assets(
    project_id: str | None = None, session: Session = Depends(get_session)
) -> list[BrandAsset]:
    statement = select(BrandAsset).order_by(BrandAsset.updated_at.desc())
    if project_id:
        statement = statement.where(
            (BrandAsset.project_id == project_id) | (BrandAsset.project_id.is_(None))
        )
    return list(session.scalars(statement).all())


@router.patch("/brand-assets/{asset_id}", response_model=BrandAssetRead)
def update_brand_asset(
    asset_id: str, payload: BrandAssetUpdate, session: Session = Depends(get_session)
) -> BrandAsset:
    asset = session.get(BrandAsset, asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="brand asset not found")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(asset, "value_json" if field == "value" else field, value)
    session.commit()
    session.refresh(asset)
    return asset


@router.delete("/brand-assets/{asset_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_brand_asset(asset_id: str, session: Session = Depends(get_session)) -> None:
    asset = session.get(BrandAsset, asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="brand asset not found")
    session.delete(asset)
    session.commit()


def _safe_mcp_server(server: McpServer) -> McpServerRead:
    # MCP 凭据只保存在后端，响应仅返回不敏感的协议选择。
    raw_config = server.config_json or {}
    config = {"protocol": raw_config["protocol"]} if raw_config.get("protocol") else {}
    return McpServerRead(
        id=server.id,
        name=server.name,
        transport=server.transport,
        endpoint=server.endpoint,
        config_json=config,
        enabled=server.enabled,
        status=server.status,
        last_error=server.last_error,
        last_checked_at=server.last_checked_at,
    )


@router.post(
    "/mcp/servers", response_model=McpServerRead, status_code=status.HTTP_201_CREATED
)
def add_mcp_server(
    payload: McpServerCreate, session: Session = Depends(get_session)
) -> McpServerRead:
    if session.scalar(select(McpServer).where(McpServer.name == payload.name)):
        raise HTTPException(status_code=409, detail="MCP server name already exists")
    server = McpServer(
        name=payload.name,
        endpoint=payload.endpoint,
        transport=payload.transport,
        config_json=payload.config,
        enabled=payload.enabled,
    )
    session.add(server)
    session.commit()
    session.refresh(server)
    return _safe_mcp_server(server)


@router.get("/mcp/servers", response_model=list[McpServerRead])
def list_mcp_servers(session: Session = Depends(get_session)) -> list[McpServerRead]:
    return [
        _safe_mcp_server(item)
        for item in session.scalars(select(McpServer).order_by(McpServer.name)).all()
    ]


@router.patch("/mcp/servers/{server_id}", response_model=McpServerRead)
def update_mcp_server(
    server_id: str, payload: McpServerUpdate, session: Session = Depends(get_session)
) -> McpServerRead:
    server = session.get(McpServer, server_id)
    if not server:
        raise HTTPException(status_code=404, detail="MCP server not found")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(server, "config_json" if field == "config" else field, value)
    session.commit()
    session.refresh(server)
    return _safe_mcp_server(server)


@router.post("/mcp/servers/{server_id}/discover", response_model=list[McpToolRead])
def discover_mcp_server(
    server_id: str,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> list[McpTool]:
    server = session.get(McpServer, server_id)
    if not server:
        raise HTTPException(status_code=404, detail="MCP server not found")
    try:
        return discover_tools(session, server, settings)
    except McpError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/mcp/tools", response_model=list[McpToolRead])
def list_mcp_tools(session: Session = Depends(get_session)) -> list[McpTool]:
    return list(session.scalars(select(McpTool).order_by(McpTool.name)).all())


@router.patch("/mcp/tools/{tool_id}", response_model=McpToolRead)
def update_mcp_tool(
    tool_id: str, payload: McpToolUpdate, session: Session = Depends(get_session)
) -> McpTool:
    tool = session.get(McpTool, tool_id)
    if not tool:
        raise HTTPException(status_code=404, detail="MCP tool not found")
    if payload.enabled is not None:
        tool.enabled = payload.enabled
    if payload.allowed_roles is not None:
        tool.allowed_roles_json = payload.allowed_roles
    session.commit()
    session.refresh(tool)
    return tool


@router.post("/mcp/tools/{tool_id}/call")
def call_mcp_tool(
    tool_id: str,
    payload: McpToolCall,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict:
    tool = session.get(McpTool, tool_id)
    if not tool:
        raise HTTPException(status_code=404, detail="MCP tool not found")
    try:
        return call_tool(session, tool, payload.arguments, payload.role, settings)
    except McpError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/skills", response_model=SkillRead, status_code=status.HTTP_201_CREATED)
def add_skill(
    payload: SkillCreate, session: Session = Depends(get_session)
) -> AgentSkill:
    if session.scalar(select(AgentSkill).where(AgentSkill.name == payload.name)):
        raise HTTPException(status_code=409, detail="skill name already exists")
    invalid_roles = sorted(set(payload.allowed_roles) - set(AGENT_ROLES))
    if invalid_roles:
        raise HTTPException(
            status_code=422, detail=f"unsupported skill roles: {', '.join(invalid_roles)}"
        )
    metadata = {
        "category": payload.category,
        "when_to_use": payload.when_to_use,
        "keywords": payload.keywords,
        "model_invocable": payload.model_invocable,
        "user_invocable": payload.user_invocable,
    }
    input_schema = dict(payload.input_schema)
    input_schema["x-skill"] = metadata
    skill = AgentSkill(
        name=payload.name,
        description=payload.description,
        instructions=payload.instructions,
        input_schema_json=input_schema,
        allowed_roles_json=payload.allowed_roles,
        enabled=payload.enabled,
        source="custom",
    )
    session.add(skill)
    session.commit()
    session.refresh(skill)
    return skill


@router.get("/templates")
def list_templates() -> list[dict]:
    """内置风格模板目录，供左侧模板库与 @引用 弹窗展示。"""
    return template_catalog()


@router.get("/skills", response_model=list[SkillRead])
def list_skills(session: Session = Depends(get_session)) -> list[AgentSkill]:
    seed_builtin_skills(session)
    return list(
        session.scalars(
            select(AgentSkill).order_by(AgentSkill.source, AgentSkill.name)
        ).all()
    )


@router.get("/skills/catalog")
def list_skill_catalog(session: Session = Depends(get_session)) -> list[dict]:
    return skill_catalog(session)


@router.post("/skills/catalog/{skill_name}/install", response_model=SkillRead)
def install_skill_from_catalog(
    skill_name: str, session: Session = Depends(get_session)
) -> AgentSkill:
    skill = install_catalog_skill(session, skill_name)
    if skill is None:
        raise HTTPException(status_code=404, detail="catalog skill not found")
    return skill


@router.post("/skills/recommend")
def recommend_skills(
    payload: SkillRecommendRequest, session: Session = Depends(get_session)
) -> list[dict]:
    return recommend_catalog_skills(session, payload.query, limit=payload.limit)


@router.patch("/skills/{skill_id}", response_model=SkillRead)
def update_skill(
    skill_id: str, payload: SkillUpdate, session: Session = Depends(get_session)
) -> AgentSkill:
    skill = session.get(AgentSkill, skill_id)
    if not skill:
        raise HTTPException(status_code=404, detail="skill not found")
    values = payload.model_dump(exclude_unset=True)
    if "allowed_roles" in values:
        invalid_roles = sorted(set(values["allowed_roles"]) - set(AGENT_ROLES))
        if invalid_roles:
            raise HTTPException(
                status_code=422,
                detail=f"unsupported skill roles: {', '.join(invalid_roles)}",
            )
        skill.allowed_roles_json = values.pop("allowed_roles")
    metadata_fields = {
        "category",
        "when_to_use",
        "keywords",
        "model_invocable",
        "user_invocable",
    }
    metadata_updates = {
        field: values.pop(field)
        for field in list(values)
        if field in metadata_fields
    }
    if metadata_updates:
        input_schema = dict(skill.input_schema_json or {})
        metadata = dict(input_schema.get("x-skill") or {})
        metadata.update(metadata_updates)
        input_schema["x-skill"] = metadata
        skill.input_schema_json = input_schema
    for field, value in values.items():
        setattr(skill, field, value)
    session.commit()
    session.refresh(skill)
    return skill


@router.delete("/skills/{skill_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_skill(skill_id: str, session: Session = Depends(get_session)) -> None:
    skill = session.get(AgentSkill, skill_id)
    if not skill:
        raise HTTPException(status_code=404, detail="skill not found")
    if skill.source == "builtin":
        raise HTTPException(
            status_code=409, detail="builtin skill can be disabled but not deleted"
        )
    session.delete(skill)
    session.commit()


def _provider_read(config: ModelProviderConfig) -> dict:
    key = (config.api_key or "").strip()
    return {
        "id": config.id,
        "name": config.name,
        "display_name": config.display_name,
        "base_url": config.base_url,
        "model": config.model,
        "enabled": config.enabled,
        "is_active": config.is_active,
        "has_key": bool(key),
        "key_hint": f"****{key[-4:]}" if len(key) >= 8 else ("****" if key else None),
        "updated_at": config.updated_at.isoformat() if config.updated_at else None,
    }


@router.get("/model-providers")
def list_model_providers(session: Session = Depends(get_session)) -> list[dict]:
    """界面模型供应商配置；首次访问自动预置常见供应商条目。"""
    if session.scalar(select(ModelProviderConfig).limit(1)) is None:
        session.add_all(
            ModelProviderConfig(
                name=name,
                display_name=preset["display_name"],
                base_url=preset["base_url"],
                model=preset["model"],
            )
            for name, preset in PROVIDER_PRESETS.items()
        )
        session.add(
            ModelProviderConfig(
                name="custom",
                display_name="自定义 OpenAI 兼容",
                base_url="",
                model="",
            )
        )
        session.commit()
    rows = session.scalars(select(ModelProviderConfig).order_by(ModelProviderConfig.name)).all()
    return [_provider_read(row) for row in rows]


@router.post("/model-providers", status_code=status.HTTP_201_CREATED)
def create_model_provider(
    payload: ModelProviderCreate, session: Session = Depends(get_session)
) -> dict:
    if session.scalar(select(ModelProviderConfig).where(ModelProviderConfig.name == payload.name)):
        raise HTTPException(status_code=409, detail=f"标识 {payload.name} 已存在")
    config = ModelProviderConfig(
        name=payload.name,
        display_name=payload.display_name,
        base_url=payload.base_url.strip(),
        api_key=payload.api_key.strip(),
        model=payload.model.strip(),
    )
    session.add(config)
    session.commit()
    session.refresh(config)
    return _provider_read(config)


@router.patch("/model-providers/{provider_id}")
def update_model_provider(
    provider_id: str,
    payload: ModelProviderUpdate,
    session: Session = Depends(get_session),
) -> dict:
    config = session.get(ModelProviderConfig, provider_id)
    if not config:
        raise HTTPException(status_code=404, detail="provider not found")
    values = payload.model_dump(exclude_unset=True)
    if values.get("is_active") is True:
        # 设为当前使用是互斥的：先清掉其他行的 active 标记。
        for other in session.scalars(select(ModelProviderConfig).where(ModelProviderConfig.is_active.is_(True))):
            other.is_active = False
    for field in ("display_name", "base_url", "model", "enabled", "is_active"):
        if field in values:
            setattr(config, field, values[field])
    if "api_key" in values and values["api_key"] is not None:
        config.api_key = values["api_key"].strip()
    session.commit()
    session.refresh(config)
    return _provider_read(config)


@router.delete("/model-providers/{provider_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_model_provider(provider_id: str, session: Session = Depends(get_session)) -> None:
    config = session.get(ModelProviderConfig, provider_id)
    if not config:
        raise HTTPException(status_code=404, detail="provider not found")
    session.delete(config)
    session.commit()


@router.post("/model-providers/{provider_id}/test")
def test_model_provider(
    provider_id: str, session: Session = Depends(get_session)
) -> dict:
    """用存储的配置发一次最小请求，验证 Key 与模型可用。"""
    config = session.get(ModelProviderConfig, provider_id)
    if not config:
        raise HTTPException(status_code=404, detail="provider not found")
    if not (config.api_key or "").strip():
        raise HTTPException(status_code=422, detail="请先填写 API Key")
    if not (config.model or "").strip():
        raise HTTPException(status_code=422, detail="请先填写模型名称")
    return test_provider_connection(config.base_url, config.api_key.strip(), config.model.strip())


@router.get("/assets/school-logo")
def get_school_logo(settings: Settings = Depends(get_settings)) -> FileResponse:
    logo_path = Path(settings.output_dir) / "assets" / "school_logo.png"
    if not logo_path.is_file():
        raise HTTPException(status_code=404, detail="school logo not found")
    return FileResponse(path=logo_path, media_type="image/png", filename="school_logo.png")
