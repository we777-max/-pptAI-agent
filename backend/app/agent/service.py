from __future__ import annotations

import time
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..clock import as_utc, utcnow
from ..config import Settings
from ..models import AgentEvent, AgentMessage, AgentRun, AgentSession, Attachment, Deck
from ..services.renderer_client import RendererClient
from ..slide_ir import DeckIR
from .layout import DeckOutline, build_deck
from .provider import AgentRequest, get_agent_provider

TERMINAL_RUN_STATUSES = {"completed", "failed", "canceled"}
# 方案阶段不是终态：等待用户确认，SSE 可以在这里停住。
PLAN_RUN_STATUS = "awaiting_confirmation"
STREAM_PAUSE_STATUSES = TERMINAL_RUN_STATUSES | {PLAN_RUN_STATUS}


def append_event(session: Session, run_id: str, event_type: str, payload: dict) -> AgentEvent:
    """Append an event, retrying when two writers race for the same sequence."""

    last_error: Exception | None = None
    for attempt in range(5):
        last_sequence = session.scalar(select(func.max(AgentEvent.sequence)).where(AgentEvent.run_id == run_id)) or 0
        event = AgentEvent(
            run_id=run_id,
            sequence=last_sequence + 1,
            event_type=event_type,
            payload=payload,
            created_at=utcnow(),
        )
        session.add(event)
        try:
            session.commit()
        except IntegrityError as exc:
            session.rollback()
            last_error = exc
            time.sleep(0.02 * (attempt + 1))
            continue
        session.refresh(event)
        return event
    raise RuntimeError(f"failed to append event after retries: {last_error}")


def _progress(session: Session, run: AgentRun, step: str, status: str, message: str) -> None:
    run.current_step = step
    run.status = status
    run.heartbeat_at = utcnow()
    session.commit()
    append_event(session, run.id, "run.progress", {"step": step, "status": status, "message": message})


def _set_session_status(session: Session, run: AgentRun, status: str) -> None:
    agent_session = session.get(AgentSession, run.session_id)
    if agent_session:
        agent_session.status = status
        session.commit()


def _cancel_requested(session: Session, run: AgentRun) -> bool:
    session.refresh(run)
    if not run.cancel_requested:
        return False
    run.status = "canceled"
    run.current_step = "canceled"
    run.heartbeat_at = utcnow()
    session.commit()
    _set_session_status(session, run, "idle")
    append_event(session, run.id, "run.canceled", {"run_id": run.id})
    return True


def _latest_user_message(session: Session, session_id: str) -> AgentMessage | None:
    return session.scalar(
        select(AgentMessage)
        .where(AgentMessage.session_id == session_id, AgentMessage.role == "user")
        .order_by(AgentMessage.created_at.desc(), AgentMessage.id.desc())
    )


def _history(session: Session, user_message: AgentMessage, limit: int) -> tuple[str, ...]:
    messages = session.scalars(
        select(AgentMessage)
        .where(AgentMessage.session_id == user_message.session_id, AgentMessage.id != user_message.id)
        .order_by(AgentMessage.created_at.desc(), AgentMessage.id.desc())
        .limit(max(0, limit))
    ).all()
    lines: list[str] = []
    for message in reversed(messages):
        content = message.content.strip()
        if not content:
            continue
        speaker = "助手" if message.role == "assistant" else "用户"
        lines.append(f"{speaker}：{content}")
    return tuple(lines)


def _attachment_context(
    session: Session,
    user_message: AgentMessage,
    max_chars: int,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    items = [item for item in (user_message.attachments or []) if isinstance(item, dict)]
    names = tuple(str(item.get("name") or "").strip() for item in items if str(item.get("name") or "").strip())
    ids = [str(item["id"]) for item in items if item.get("id")]
    if not ids:
        return names, ()

    rows = session.scalars(select(Attachment).where(Attachment.id.in_(ids))).all()
    by_id = {row.id: row for row in rows}
    texts: list[str] = []
    for attachment_id in ids:
        row = by_id.get(attachment_id)
        if row and row.parsed_text:
            texts.append(f"【{row.filename}】\n{row.parsed_text[:max_chars]}")
    return names, tuple(texts)


def _assistant_summary(generated: DeckIR, edit_scope: str, target_slide_id: str | None) -> str:
    if edit_scope == "slide" and target_slide_id:
        index = next((i + 1 for i, slide in enumerate(generated.slides) if slide.id == target_slide_id), None)
        if index:
            return f"已更新第 {index} 页，可继续在当前页调整。"
        return "已更新指定页面。"
    return f"已生成 {len(generated.slides)} 页演示文稿，可继续在画布中调整。"


def _plan_summary(outline: DeckOutline) -> str:
    title = outline.title or (outline.slides[0].title if outline.slides else "演示文稿")
    lines = [f"方案：{title}", f"共 {len(outline.slides)} 页"]
    for index, item in enumerate(outline.slides, start=1):
        layout = {"cover": "封面", "section": "章节", "content": "内容"}.get(item.layout, "内容")
        line = f"{index}. [{layout}] {item.title or f'第 {index} 页'}"
        if item.subtitle:
            line += f" — {item.subtitle}"
        if item.bullets:
            line += "：" + " / ".join(item.bullets[:3])
        lines.append(line)
    lines.append("请确认方案后生成 PPT；如果需要调整，直接继续描述修改要求。")
    return "\n".join(lines)


def _provider_label(name: str) -> str:
    return {"minimax": "MiniMax", "deepseek": "DeepSeek"}.get(name, "本地演示模式")


def _apply_generated_deck(
    session: Session,
    run: AgentRun,
    agent_session: AgentSession,
    deck: Deck,
    generated: DeckIR,
    settings: Settings,
    *,
    provider_label: str,
    edit_scope: str,
    target_slide_id: str | None,
) -> None:
    """Write the generated IR to the deck, render it, and finish the run."""

    scope_label = "当前页" if edit_scope == "slide" else "整份演示文稿"
    _progress(
        session,
        run,
        "generate_deck_ir",
        "running",
        f"已使用{provider_label}更新{scope_label}（{len(generated.slides)} 页）",
    )

    deck.ir_json = generated.model_dump(mode="json", by_alias=True)
    deck.title = generated.title
    deck.status = "generating"
    run.heartbeat_at = utcnow()
    session.commit()
    append_event(
        session,
        run.id,
        "deck.ir_updated",
        {
            "deck_id": deck.id,
            "ir": deck.ir_json,
            "edit_scope": edit_scope,
            "target_slide_id": generated.metadata.get("target_slide_id"),
        },
    )

    if _cancel_requested(session, run):
        return

    _progress(session, run, "validate_ir", "validating", "正在校验画布结构")
    DeckIR.model_validate(deck.ir_json)
    _progress(session, run, "render_pptx", "rendering", "正在渲染 PPT")
    render_result = RendererClient(settings).render(generated, run.id)
    deck.pptx_path = render_result.output_path
    deck.status = "generated"
    run.status = "completed"
    run.current_step = "completed"
    run.heartbeat_at = utcnow()
    session.add(
        AgentMessage(
            session_id=run.session_id,
            role="assistant",
            content=_assistant_summary(generated, edit_scope, target_slide_id),
            attachments=[],
            created_at=utcnow(),
        )
    )
    agent_session.status = "idle"
    session.commit()
    append_event(
        session,
        run.id,
        "render.completed",
        {"deck_id": deck.id, "output_path": render_result.output_path, "slide_count": render_result.slide_count},
    )
    append_event(
        session,
        run.id,
        "run.completed",
        {"deck_id": deck.id, "ir": deck.ir_json, "edit_scope": edit_scope},
    )


def _fail_run(session: Session, run_id: str, exc: Exception) -> None:
    session.rollback()
    run = session.get(AgentRun, run_id)
    if not run:
        return
    run.status = "failed"
    run.current_step = "failed"
    run.error = str(exc)[:1000]
    run.heartbeat_at = utcnow()
    deck = session.get(Deck, run.deck_id)
    if deck and deck.status == "generating":
        deck.status = "failed"
    session.commit()
    _set_session_status(session, run, "failed")
    append_event(session, run.id, "run.failed", {"error": run.error})


def run_agent(run_id: str, session: Session, settings: Settings) -> None:
    run = session.get(AgentRun, run_id)
    if not run or run.status in TERMINAL_RUN_STATUSES or run.status == PLAN_RUN_STATUS:
        return
    if _cancel_requested(session, run):
        return

    deck = session.get(Deck, run.deck_id)
    user_message = _latest_user_message(session, run.session_id)
    agent_session = session.get(AgentSession, run.session_id)
    if not deck or not user_message or not agent_session:
        _fail_run(session, run_id, RuntimeError("deck, session or user message not found"))
        return

    try:
        _progress(session, run, "intake", "running", "已接收创作需求")
        _progress(session, run, "retrieve_context", "running", "正在整理项目上下文")
        if _cancel_requested(session, run):
            return

        current = DeckIR.model_validate(deck.ir_json)
        if user_message.target_slide_id and all(
            slide.id != user_message.target_slide_id for slide in current.slides
        ):
            raise ValueError("目标页已不存在，请刷新演示文稿后重试")

        attachment_names, attachment_texts = _attachment_context(
            session,
            user_message,
            settings.attachment_max_text_chars,
        )
        request = AgentRequest(
            prompt=user_message.content,
            attachment_names=attachment_names,
            attachment_texts=attachment_texts,
            history=_history(session, user_message, settings.agent_history_messages),
            target_slide_id=user_message.target_slide_id,
        )
        provider = get_agent_provider(settings)

        if run.mode == "plan":
            _progress(session, run, "plan", "running", "正在生成内容方案")
            result = provider.plan(request, current)
            run.plan_json = {
                "outline": result.outline.model_dump(mode="json"),
                "generated_by": result.generated_by,
            }
            run.status = PLAN_RUN_STATUS
            run.current_step = PLAN_RUN_STATUS
            run.heartbeat_at = utcnow()
            session.add(
                AgentMessage(
                    session_id=run.session_id,
                    role="assistant",
                    content=_plan_summary(result.outline),
                    attachments=[],
                    created_at=utcnow(),
                )
            )
            agent_session.status = PLAN_RUN_STATUS
            session.commit()
            append_event(
                session,
                run.id,
                "plan.proposed",
                {
                    "run_id": run.id,
                    "deck_id": deck.id,
                    "plan": run.plan_json["outline"],
                    "generated_by": result.generated_by,
                },
            )
            return

        _progress(session, run, "generate_deck_ir", "running", "正在生成 Deck IR")
        generated = provider.generate(request, current)
        provider_name = str(generated.metadata.get("generated_by", "mock"))
        edit_scope = str(generated.metadata.get("edit_scope", "deck"))
        _apply_generated_deck(
            session,
            run,
            agent_session,
            deck,
            generated,
            settings,
            provider_label=_provider_label(provider_name),
            edit_scope=edit_scope,
            target_slide_id=user_message.target_slide_id,
        )
    except Exception as exc:  # persist failure for polling and SSE clients
        _fail_run(session, run_id, exc)


def apply_agent_plan(run_id: str, session: Session, settings: Settings) -> None:
    """Build the deck from the confirmed plan, then render it."""

    run = session.get(AgentRun, run_id)
    if not run or run.status not in {"queued", "running"} or not run.plan_json:
        return
    if _cancel_requested(session, run):
        return

    deck = session.get(Deck, run.deck_id)
    agent_session = session.get(AgentSession, run.session_id)
    if not deck or not agent_session:
        _fail_run(session, run_id, RuntimeError("deck or session not found"))
        return

    try:
        payload = run.plan_json or {}
        outline = DeckOutline.model_validate(payload.get("outline") or payload)
        generated_by = str(payload.get("generated_by") or "mock")
        current = DeckIR.model_validate(deck.ir_json)

        _progress(session, run, "apply_plan", "running", "方案已确认，正在排布页面")
        generated = build_deck(outline, current, generated_by=generated_by)
        _apply_generated_deck(
            session,
            run,
            agent_session,
            deck,
            generated,
            settings,
            provider_label=_provider_label(generated_by),
            edit_scope="deck",
            target_slide_id=None,
        )
    except Exception as exc:
        _fail_run(session, run_id, exc)


def recover_stale_runs(settings: Settings) -> int:
    """Mark queued/running runs as failed when the process restarted or a task hung."""

    from ..db import SessionLocal

    cutoff = utcnow() - timedelta(seconds=max(60, settings.agent_run_timeout_seconds))
    recovered = 0
    with SessionLocal() as session:
        runs = session.scalars(
            select(AgentRun).where(AgentRun.status.in_(("queued", "running")))
        ).all()
        for run in runs:
            if run.heartbeat_at is not None and as_utc(run.heartbeat_at) >= cutoff:
                continue
            run.status = "failed"
            run.current_step = "failed"
            run.error = "任务超时或服务重启，请重试"
            run.heartbeat_at = utcnow()
            session.commit()
            _set_session_status(session, run, "failed")
            append_event(session, run.id, "run.failed", {"error": run.error})
            recovered += 1
    return recovered
