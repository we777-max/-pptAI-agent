from __future__ import annotations

import time
from base64 import b64encode
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..clock import as_utc, utcnow
from ..config import Settings
from ..content_ir import ImageAssetAnalysis, SemanticDeckOutline, VisualSpec
from ..integrations.pptagent import PptAgentAsset, PptAgentClient, PptAgentError
from ..models import (
    AgentEvent,
    AgentMessage,
    AgentRun,
    AgentSession,
    Attachment,
    Deck,
    DeckVersion,
)
from ..services.attachments import is_image_path
from ..services.conversation import conversation_history, prior_messages
from ..services.image_library import ImageLibraryError, download_image, search_images
from ..services.memory import maybe_remember_user_preference
from ..services.renderer_client import RendererClient
from ..slide_ir import DeckIR, SlideIR
from .agents import ImageAttachmentInput
from .intent import resolve_intent
from .layout import DeckOutline, apply_visual_specs, build_deck
from .orchestrator import MultiAgentArtifacts, MultiAgentOrchestrator
from .provider import AgentRequest, get_agent_provider
from .workflow import WorkflowCancelled

TERMINAL_RUN_STATUSES = {"completed", "failed", "canceled"}
# 方案阶段不是终态：等待用户确认，SSE 可以在这里停住。
PLAN_RUN_STATUS = "awaiting_confirmation"
STREAM_PAUSE_STATUSES = TERMINAL_RUN_STATUSES | {PLAN_RUN_STATUS}


def is_chat_request(
    content: str, *, target_slide_id: str | None, deck_is_blank: bool
) -> bool:
    """Compatibility helper; ambiguous discussion defaults to chat."""
    from .intent import fast_intent

    return fast_intent(content, blank=deck_is_blank) not in {"plan", "apply"}


def append_event(
    session: Session, run_id: str, event_type: str, payload: dict
) -> AgentEvent:
    """Append an event, retrying when two writers race for the same sequence."""

    last_error: Exception | None = None
    for attempt in range(5):
        last_sequence = (
            session.scalar(
                select(func.max(AgentEvent.sequence)).where(AgentEvent.run_id == run_id)
            )
            or 0
        )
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


def _progress(
    session: Session, run: AgentRun, step: str, status: str, message: str
) -> None:
    run.current_step = step
    run.status = status
    run.heartbeat_at = utcnow()
    session.commit()
    append_event(
        session,
        run.id,
        "run.progress",
        {"step": step, "status": status, "message": message},
    )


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


def _message_for_run(session: Session, run: AgentRun) -> AgentMessage | None:
    """Prefer the exact triggering message; fallback keeps pre-migration runs usable."""

    if run.input_message_id:
        message = session.get(AgentMessage, run.input_message_id)
        if message and message.session_id == run.session_id and message.role == "user":
            return message
    return _latest_user_message(session, run.session_id)


def _history(
    session: Session, user_message: AgentMessage, limit: int
) -> tuple[str, ...]:
    from ..services.conversation import prior_messages

    messages = prior_messages(session, user_message)
    return tuple(
        f"{'助手' if message.role == 'assistant' else '用户'}：{message.content}"
        for message in messages[-max(0, limit):] if message.content.strip()
    ) if limit > 0 else ()


def _attachment_context(
    session: Session,
    user_message: AgentMessage,
    max_chars: int,
) -> tuple[tuple[str, ...], tuple[str, ...], tuple[ImageAttachmentInput, ...]]:
    items = [
        item for item in (user_message.attachments or []) if isinstance(item, dict)
    ]
    names = tuple(
        str(item.get("name") or "").strip()
        for item in items
        if str(item.get("name") or "").strip()
    )
    ids = [str(item["id"]) for item in items if item.get("id")]
    if not ids:
        return names, (), ()

    rows = session.scalars(select(Attachment).where(Attachment.id.in_(ids))).all()
    by_id = {row.id: row for row in rows}
    texts: list[str] = []
    images: list[ImageAttachmentInput] = []
    for attachment_id in ids:
        row = by_id.get(attachment_id)
        if row and is_image_path(Path(row.storage_path)):
            cached: ImageAssetAnalysis | None = None
            if row.image_analysis_json:
                try:
                    cached = ImageAssetAnalysis.model_validate(row.image_analysis_json)
                except Exception:
                    cached = None
            images.append(
                ImageAttachmentInput(
                    id=row.id,
                    filename=row.filename,
                    content_type=row.content_type,
                    storage_path=row.storage_path,
                    cached_analysis=cached,
                )
            )
        if row and row.parsed_text:
            texts.append(f"【{row.filename}】\n{row.parsed_text[:max_chars]}")
    return names, tuple(texts), tuple(images)


def _assistant_summary(
    generated: DeckIR, edit_scope: str, target_slide_id: str | None
) -> str:
    if edit_scope == "slide" and target_slide_id:
        index = next(
            (
                i + 1
                for i, slide in enumerate(generated.slides)
                if slide.id == target_slide_id
            ),
            None,
        )
        if index:
            return f"已更新第 {index} 页，可继续在当前页调整。"
        return "已更新指定页面。"
    return f"已生成 {len(generated.slides)} 页演示文稿，可继续在画布中调整。"


def _apply_requested_image_background(
    session: Session,
    generated: DeckIR,
    artifacts: MultiAgentArtifacts | None,
    request_text: str,
    *,
    target_slide_id: str | None,
) -> DeckIR:
    """Apply an uploaded image only for an explicit background request.

    Vision determines whether an upload is a usable visual asset; the user wording
    determines placement. This avoids silently turning a chart, receipt, or logo into
    a full-page background.
    """

    if not artifacts or not artifacts.image_analyses:
        return generated
    normalized = request_text.lower()
    wants_background = any(
        token in normalized for token in ("背景", "background", "底图", "铺满")
    )
    if not wants_background:
        return generated
    analysis = next(
        (
            item
            for item in artifacts.image_analyses
            if item.intent
            in {
                "required_asset",
                "style_reference",
                "user_requirement",
                "content_source",
            }
            or item.asset_type
            in {"product_photo", "illustration", "style_reference", "screenshot"}
        ),
        artifacts.image_analyses[0],
    )
    attachment = session.get(Attachment, analysis.attachment_id)
    if not attachment or not is_image_path(Path(attachment.storage_path)):
        return generated
    try:
        image_source = f"data:{attachment.content_type};base64,{b64encode(Path(attachment.storage_path).read_bytes()).decode('ascii')}"
    except OSError:
        return generated

    # target_slide_id 为空代表编辑器选择了“整份”范围；不能只靠用户在自然语言里
    # 恰好写出“整份”二字，否则“把整个 PPT 的背景换成这张图”会被误当成只改封面。
    apply_all = target_slide_id is None or any(
        token in normalized
        for token in ("全部", "整份", "整个", "全套", "每页", "所有页面", "全页")
    )
    target_ids = (
        {slide.id for slide in generated.slides}
        if apply_all
        else {target_slide_id or generated.slides[0].id}
    )
    slides = [
        slide.model_copy(
            update={
                "background": slide.background.model_copy(
                    update={"image": image_source, "fit": "cover"}
                ),
                "metadata": {
                    **slide.metadata,
                    "background_asset_id": attachment.id,
                    "background_asset_summary": analysis.summary,
                },
            }
        )
        if slide.id in target_ids
        else slide
        for slide in generated.slides
    ]
    return generated.model_copy(
        update={
            "slides": slides,
            "metadata": {
                **generated.metadata,
                "background_asset_id": attachment.id,
                "background_scope": "deck" if apply_all else "cover_or_current_slide",
            },
        }
    )


def _plan_summary(outline: DeckOutline) -> str:
    title = outline.title or (outline.slides[0].title if outline.slides else "演示文稿")
    lines = [f"方案：{title}", f"共 {len(outline.slides)} 页"]
    for index, item in enumerate(outline.slides, start=1):
        layout = {"cover": "封面", "section": "章节", "content": "内容"}.get(
            item.layout, "内容"
        )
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


def _build_multi_agent_deck(
    session: Session,
    run: AgentRun,
    settings: Settings,
    artifacts: MultiAgentArtifacts,
    current: DeckIR,
    *,
    target_slide_id: str | None,
    image_attachments: tuple[ImageAttachmentInput, ...],
) -> DeckIR:
    """Prefer PPTAgent creative layout and keep the deterministic engine as fallback."""

    fallback = apply_visual_specs(
        build_deck(
            artifacts.legacy_outline(),
            current,
            generated_by=artifacts.generated_by,
            target_slide_id=target_slide_id,
        ),
        artifacts.visual_specs,
    )
    strict_creative = settings.pptagent_mode == "required"
    if settings.pptagent_mode == "off" or not artifacts.creative_sources:
        if strict_creative:
            raise PptAgentError(
                "PPTAgent 创意服务未生成创意页面；未写入内置模板结果"
            )
        return fallback

    assets: list[PptAgentAsset] = []
    for item in image_attachments:
        try:
            assets.append(
                PptAgentAsset.from_file(
                    asset_id=item.id,
                    filename=item.filename,
                    content_type=item.content_type,
                    path=item.storage_path,
                )
            )
        except OSError as exc:
            append_event(
                session,
                run.id,
                "creative.asset_skipped",
                {"attachment_id": item.id, "error": str(exc)[:300]},
            )
    notes = {item.slide_id: item.speaker_notes for item in artifacts.contents}
    append_event(
        session,
        run.id,
        "creative.compose_started",
        {"engine": "pptagent", "slides": len(artifacts.creative_sources)},
    )
    try:
        generated = PptAgentClient(settings).compose_deck(
            job_id=run.id,
            title=artifacts.outline.title,
            sources=artifacts.creative_sources,
            current=current,
            assets=tuple(assets),
            target_slide_id=target_slide_id,
            notes=notes,
            build_artifact=strict_creative and target_slide_id is None,
        )
    except PptAgentError as exc:
        if settings.pptagent_mode == "required" or strict_creative:
            raise
        append_event(
            session,
            run.id,
            "creative.fallback",
            {"stage": "compose", "error": str(exc)[:500]},
        )
        return fallback
    append_event(
        session,
        run.id,
        "creative.compose_completed",
        {"engine": "pptagent", "slides": len(generated.slides)},
    )
    return generated.model_copy(
        update={
            "metadata": {
                **generated.metadata,
                "generated_by": artifacts.generated_by,
            }
        }
    )


def _apply_brand_logo_watermark(
    session: Session, project_id: str | None, generated: DeckIR
) -> DeckIR:
    """If an enabled BrandAsset of type 'logo' with an image src exists, attach it as watermark."""
    if generated.metadata.get("watermark"):
        return generated
    from ..models import BrandAsset

    logo = session.scalar(
        select(BrandAsset)
        .where(
            BrandAsset.asset_type == "logo",
            BrandAsset.enabled.is_(True),
            (BrandAsset.project_id == project_id) | (BrandAsset.project_id.is_(None)),
        )
        .order_by(BrandAsset.created_at.desc())
    )
    if not logo or not isinstance(logo.value_json, dict) or not logo.value_json.get("src"):
        return generated
    position = str(logo.value_json.get("position") or "top-right")
    watermark = {
        "enabled": True,
        "src": str(logo.value_json["src"]),
        "position": position,
        "opacity": float(logo.value_json.get("opacity", 0.14 if position == "center" else 0.9)),
        "auto_invert": bool(logo.value_json.get("auto_invert", True)),
    }
    return generated.model_copy(
        update={"metadata": {**generated.metadata, "watermark": watermark}}
    )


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
    artifacts: MultiAgentArtifacts | None = None,
) -> None:
    """Write the generated IR to the deck, render it, and finish the run."""
    generated = _apply_brand_logo_watermark(session, agent_session.project_id, generated)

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
    deck.version = max(deck.version + 1, generated.version)
    existing_version = session.scalar(
        select(DeckVersion).where(DeckVersion.created_by_run_id == run.id)
    )
    if existing_version is None:
        version = DeckVersion(
            deck_id=deck.id,
            version=deck.version,
            brief_json=artifacts.brief.model_dump(mode="json")
            if artifacts and artifacts.brief
            else run.brief_json,
            outline_json=artifacts.outline.model_dump(mode="json")
            if artifacts
            else run.outline_json,
            content_json={
                "slides": [item.model_dump(mode="json") for item in artifacts.contents]
            }
            if artifacts
            else None,
            visual_json={
                "slides": [
                    item.model_dump(mode="json") for item in artifacts.visual_specs
                ]
            }
            if artifacts
            else None,
            ir_json=deck.ir_json,
            created_by_run_id=run.id,
            label="AI 单页修改" if edit_scope == "slide" else "AI 多 Agent 生成",
            created_at=utcnow(),
        )
        session.add(version)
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
    append_event(
        session,
        run.id,
        "version.created",
        {"deck_id": deck.id, "version": deck.version, "edit_scope": edit_scope},
    )

    if _cancel_requested(session, run):
        return

    _progress(session, run, "validate_ir", "validating", "正在校验画布结构")
    DeckIR.model_validate(deck.ir_json)
    artifact_url = str(generated.metadata.get("pptagent_artifact_url") or "")
    if artifact_url:
        _progress(
            session,
            run,
            "render_pptx",
            "rendering",
            "正在保存 PPTAgent 高保真 PPTX",
        )
        output_path = Path(settings.output_dir) / f"{run.id}.pptx"
        slide_count = PptAgentClient(settings).download_artifact(
            artifact_url, output_path
        )
        deck.pptx_path = str(output_path)
        output_value = str(output_path)
    else:
        _progress(session, run, "render_pptx", "rendering", "正在渲染 PPT")
        render_result = RendererClient(settings).render(generated, run.id)
        deck.pptx_path = render_result.output_path
        slide_count = render_result.slide_count
        output_value = render_result.output_path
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
        {
            "deck_id": deck.id,
            "output_path": output_value,
            "slide_count": slide_count,
            "delivery_mode": generated.metadata.get("delivery_mode", "canvas"),
        },
    )
    append_event(
        session,
        run.id,
        "run.completed",
        {"deck_id": deck.id, "ir": deck.ir_json, "edit_scope": edit_scope},
    )


def _frames_overlap(a: dict, b: dict) -> bool:
    return not (
        a["x"] + a["w"] <= b["x"]
        or b["x"] + b["w"] <= a["x"]
        or a["y"] + a["h"] <= b["y"]
        or b["y"] + b["h"] <= a["y"]
    )


def _attach_stock_images(
    session: Session,
    run_id: str,
    settings: Settings,
    deck: DeckIR,
    outline: SemanticDeckOutline,
    visual_specs: list[VisualSpec],
) -> DeckIR:
    """为 image_text 页自动检索并插入素材图片；任何失败都静默跳过，不阻塞生成。"""
    if not settings.image_library_enabled:
        return deck
    plans = {plan.id: plan for plan in outline.slides}
    specs = {spec.slide_id: spec for spec in visual_specs}
    targets = [
        slide_id
        for slide_id, spec in specs.items()
        if spec.template == "image_text" and slide_id in plans
    ][: settings.image_library_max_images]
    if not targets:
        return deck

    inserted = 0
    skipped = 0
    updated: list[dict] = []
    for slide in deck.slides:
        raw = slide.model_dump(mode="json")
        if slide.id in targets:
            plan = plans[slide.id]
            frame = {"x": 8.45, "y": 1.05, "w": 4.2, "h": 5.3}
            blocked = any(
                _frames_overlap(element.frame, frame) for element in slide.elements
            )
            image_path = None
            credit = ""
            if not blocked:
                try:
                    results = search_images(
                        f"{plan.title} {plan.intent}", settings=settings, limit=3
                    )
                    for item in results:
                        try:
                            image_path = download_image(item["url"], settings=settings)
                            credit = item.get("credit") or ""
                            break
                        except ImageLibraryError:
                            continue
                except ImageLibraryError:
                    image_path = None
            if image_path:
                image_src = str(image_path)
                try:
                    if image_path.is_file():
                        suffix = image_path.suffix.lower()
                        mime = {
                            ".png": "image/png",
                            ".webp": "image/webp",
                        }.get(suffix, "image/jpeg")
                        image_src = f"data:{mime};base64,{b64encode(image_path.read_bytes()).decode('ascii')}"
                except OSError:
                    pass
                raw["elements"].append(
                    {
                        "type": "image",
                        "id": f"stock-{slide.id}",
                        "frame": frame,
                        "src": image_src,
                        "fit": "cover",
                        "z_index": 3,
                    }
                )
                if credit:
                    # 版权友好：素材来源写入页面备注。
                    raw["notes"] = (
                        f"{raw.get('notes') or ''}\n配图来源：{credit}".strip()
                    )
                inserted += 1
            else:
                skipped += 1
        updated.append(raw)
    if not inserted:
        if skipped:
            append_event(
                session, run_id, "images.sourced", {"count": 0, "skipped": skipped}
            )
        return deck
    append_event(
        session,
        run_id,
        "images.sourced",
        {"count": inserted, "skipped": skipped},
    )
    return deck.model_copy(
        update={"slides": [SlideIR.model_validate(item) for item in updated]}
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
    user_message = _message_for_run(session, run)
    agent_session = session.get(AgentSession, run.session_id)
    if not deck or not user_message or not agent_session:
        _fail_run(
            session, run_id, RuntimeError("deck, session or user message not found")
        )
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

        provider = get_agent_provider(settings, session)
        context = dict(run.result_json or {})
        history = tuple(context.get("conversation_history") or conversation_history(
            session, user_message, project_id=agent_session.project_id,
            limit=settings.agent_history_messages, provider=provider,
        ))
        if context.get("resolve_intent"):
            blank = not any(slide.elements for slide in current.slides)
            run.mode = resolve_intent(user_message.content, history, blank=blank, provider=provider)
            if run.mode != "chat":
                from ..api.routes import _supersede_pending_plans
                _supersede_pending_plans(session, run.session_id)
        if run.mode == "plan":
            user_message.target_slide_id = None
        run.intent = run.mode
        run.result_json = {**context, "resolve_intent": False, "conversation_history": list(history)}
        session.commit()
        append_event(session, run.id, "intent.resolved", {"mode": run.mode})

        attachment_message = user_message
        if run.mode != "chat":
            # Earlier uploads belong to the brief even if the latest turn only
            # says "generate the plan". De-duplicate by id, newest uploads last.
            attachments = {}
            for item in [*prior_messages(session, user_message), user_message]:
                for attachment in item.attachments or []:
                    if isinstance(attachment, dict):
                        attachments[attachment.get("id") or attachment.get("name")] = attachment
            attachment_message = AgentMessage(attachments=list(attachments.values())[-12:])
        run.result_json = {**(run.result_json or {}), "context_attachments": attachment_message.attachments or []}
        session.commit()
        attachment_names, attachment_texts, image_attachments = _attachment_context(
            session,
            attachment_message,
            settings.attachment_max_text_chars,
        )
        request = AgentRequest(
            prompt=user_message.content,
            attachment_names=attachment_names,
            attachment_texts=attachment_texts,
            history=history,
            target_slide_id=user_message.target_slide_id,
        )

        # Current-session preferences are useful even when "generate" has no
        # keyword overlap with them. Never retrieve another session's facts.
        from ..models import AgentMemory
        preferences = session.scalars(select(AgentMemory).where(
            AgentMemory.session_id == run.session_id,
            AgentMemory.memory_type == "preference",
        ).order_by(AgentMemory.updated_at.desc()).limit(settings.memory_top_k)).all()
        request = replace(request, memory_context=tuple(item.content for item in preferences))

        if run.mode == "chat":
            _progress(session, run, "chat", "running", "正在理解你的问题")
            if image_attachments:
                # 只有带图片时才需要 Vision Intake 的结构化结论；
                # 纯文本聊天走快速通道，跳过 RAG/记忆/技能的整套装配。
                image_orchestrator = MultiAgentOrchestrator(
                    session,
                    run,
                    settings,
                    request,
                    current,
                    provider,
                    emit=lambda event_type, payload: append_event(
                        session, run.id, event_type, payload
                    ),
                    image_attachments=image_attachments,
                )
                image_orchestrator.analyze_images()
                request = image_orchestrator.request
            else:
                maybe_remember_user_preference(
                    session,
                    text=user_message.content,
                    project_id=agent_session.project_id,
                    session_id=run.session_id,
                )
            # 流式输出：chat.delta 事件按 0.4 秒批量下发，前端逐字渲染。
            reply_parts: list[str] = []
            buffer = ""
            last_emit = time.monotonic()
            stream_chat = getattr(provider, "stream_chat", None)
            chunks = (
                stream_chat(request, current)
                if callable(stream_chat)
                else iter((provider.chat(request, current),))
            )
            for chunk in chunks:
                if not chunk:
                    continue
                buffer += chunk
                now = time.monotonic()
                if now - last_emit >= 0.4:
                    append_event(session, run.id, "chat.delta", {"text": buffer})
                    reply_parts.append(buffer)
                    buffer = ""
                    last_emit = now
            if buffer:
                append_event(session, run.id, "chat.delta", {"text": buffer})
                reply_parts.append(buffer)
            reply = "".join(reply_parts)
            if not reply.strip():
                raise ValueError("模型没有返回任何内容，请稍后重试")
            run.intent = "chat"
            run.status = "completed"
            run.current_step = "completed"
            run.heartbeat_at = utcnow()
            agent_session.status = "idle"
            session.add(
                AgentMessage(
                    session_id=run.session_id,
                    role="assistant",
                    content=reply,
                    attachments=[],
                    created_at=utcnow(),
                )
            )
            session.commit()
            append_event(session, run.id, "chat.completed", {"reply": reply})
            append_event(session, run.id, "run.completed", {"chat": True})
            return

        if settings.agent_architecture == "multi":
            orchestrator = MultiAgentOrchestrator(
                session,
                run,
                settings,
                request,
                current,
                provider,
                emit=lambda event_type, payload: append_event(
                    session, run.id, event_type, payload
                ),
                image_attachments=image_attachments,
            )

            if run.mode == "plan":
                _progress(
                    session,
                    run,
                    "plan",
                    "running",
                    "Supervisor 与 Planner 正在生成内容方案",
                )
                result, brief, semantic = orchestrator.propose_plan()
                run.plan_json = {
                    "outline": result.outline.model_dump(mode="json"),
                    "semantic_outline": semantic.model_dump(mode="json"),
                    "brief": brief.model_dump(mode="json"),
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
                        "brief": run.plan_json["brief"],
                        "generated_by": result.generated_by,
                    },
                )
                return

            _progress(
                session,
                run,
                "multi_agent",
                "running",
                "多个专家 Agent 正在协作生成内容",
            )
            artifacts = orchestrator.execute_confirmed()
            generated = _build_multi_agent_deck(
                session,
                run,
                settings,
                artifacts,
                current,
                target_slide_id=user_message.target_slide_id,
                image_attachments=image_attachments,
            )
            generated = generated.model_copy(
                update={
                    "metadata": {
                        **generated.metadata,
                        "agent_architecture": "multi",
                        "review_verdict": artifacts.review.verdict,
                        "visual_specs": [
                            item.model_dump(mode="json")
                            for item in artifacts.visual_specs
                        ],
                    }
                }
            )
            generated = _attach_stock_images(
                session,
                run.id,
                settings,
                generated,
                artifacts.outline,
                artifacts.visual_specs,
            )
            generated = _apply_requested_image_background(
                session,
                generated,
                artifacts,
                user_message.content,
                target_slide_id=user_message.target_slide_id,
            )
            edit_scope = "slide" if user_message.target_slide_id else "deck"
            _apply_generated_deck(
                session,
                run,
                agent_session,
                deck,
                generated,
                settings,
                provider_label=_provider_label(artifacts.generated_by),
                edit_scope=edit_scope,
                target_slide_id=user_message.target_slide_id,
                artifacts=artifacts,
            )
            return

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
    except WorkflowCancelled:
        _cancel_requested(session, run)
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
    user_message = _message_for_run(session, run)
    if not deck or not agent_session or not user_message:
        _fail_run(
            session, run_id, RuntimeError("deck, session or user message not found")
        )
        return

    try:
        payload = run.plan_json or {}
        outline = DeckOutline.model_validate(payload.get("outline") or payload)
        generated_by = str(payload.get("generated_by") or "mock")
        current = DeckIR.model_validate(deck.ir_json)

        _progress(
            session, run, "apply_plan", "running", "方案已确认，多个专家 Agent 正在协作"
        )
        artifacts = None
        image_attachments: tuple[ImageAttachmentInput, ...] = ()
        if settings.agent_architecture == "multi":
            attachment_names, attachment_texts, image_attachments = _attachment_context(
                session,
                AgentMessage(attachments=(run.result_json or {}).get("context_attachments", user_message.attachments)),
                settings.attachment_max_text_chars,
            )
            request = AgentRequest(
                prompt=user_message.content,
                attachment_names=attachment_names,
                attachment_texts=attachment_texts,
                history=tuple((run.result_json or {}).get("conversation_history") or _history(
                    session, user_message, settings.agent_history_messages
                )),
                target_slide_id=None,
            )
            provider = get_agent_provider(settings, session)
            orchestrator = MultiAgentOrchestrator(
                session,
                run,
                settings,
                request,
                current,
                provider,
                emit=lambda event_type, event_payload: append_event(
                    session, run.id, event_type, event_payload
                ),
                image_attachments=image_attachments,
            )
            artifacts = orchestrator.execute_confirmed(legacy_outline=outline)
            generated_by = artifacts.generated_by
            outline = artifacts.legacy_outline()
        generated = (
            _build_multi_agent_deck(
                session,
                run,
                settings,
                artifacts,
                current,
                target_slide_id=None,
                image_attachments=image_attachments,
            )
            if artifacts
            else build_deck(outline, current, generated_by=generated_by)
        )
        if artifacts:
            generated = generated.model_copy(
                update={
                    "metadata": {
                        **generated.metadata,
                        "agent_architecture": "multi",
                        "review_verdict": artifacts.review.verdict,
                        "visual_specs": [
                            item.model_dump(mode="json")
                            for item in artifacts.visual_specs
                        ],
                    }
                }
            )
            generated = _attach_stock_images(
                session,
                run.id,
                settings,
                generated,
                artifacts.outline,
                artifacts.visual_specs,
            )
            generated = _apply_requested_image_background(
                session,
                generated,
                artifacts,
                user_message.content,
                target_slide_id=None,
            )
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
            artifacts=artifacts,
        )
    except WorkflowCancelled:
        _cancel_requested(session, run)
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
