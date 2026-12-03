from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..agent.design_language import template_catalog
from ..agent.service import run_agent
from ..clock import utcnow
from ..config import Settings
from ..db import SessionLocal
from ..models import AgentMessage, AgentRun, AgentSession, Attachment, Deck, Project
from ..slide_ir import DeckIR, SlideIR

logger = logging.getLogger(__name__)

EXTERNAL_PROJECT_NAME = "外部系统集成 (API / MCP)"
_MAX_INLINE_REPORT_CHARS = 1800


@dataclass(frozen=True)
class ExternalPptRequest:
    report: str = ""
    title: str | None = None
    data: Any = None
    slide_count: int | None = None
    style_template: str | None = None
    audience: str | None = None
    language: str | None = None
    extra_instructions: str | None = None
    project_id: str | None = None
    source: str = "open_api"
    attachment_name: str | None = None


def valid_template_ids() -> set[str]:
    return {item["id"] for item in template_catalog()}


def list_style_templates() -> list[dict[str, Any]]:
    return template_catalog()


def _serialize_report_payload(req: ExternalPptRequest) -> str:
    sections: list[str] = []
    if req.title:
        sections.append(f"# {req.title.strip()}")
    if req.report and req.report.strip():
        sections.append(req.report.strip())
    if req.data is not None:
        formatted = json.dumps(req.data, ensure_ascii=False, indent=2)
        sections.append(f"## 结构化数据\n```json\n{formatted}\n```")
    return "\n\n".join(sections).strip()


def _build_prompt(req: ExternalPptRequest, full_report_text: str, *, attached: bool) -> str:
    lines: list[str] = []
    title = (req.title or "").strip()
    if title:
        lines.append(f"请根据以下数据报告生成一份专业演示文稿（PPT），主题：《{title}》。")
    else:
        lines.append("请根据以下数据报告生成一份专业演示文稿（PPT）。")

    if req.slide_count is not None:
        lines.append(f"- 目标页数：{req.slide_count} 页")
    if req.audience:
        lines.append(f"- 目标受众：{req.audience.strip()}")
    if req.language:
        lines.append(f"- 输出语言：{req.language.strip()}")
    if req.style_template:
        lines.append(f"- 视觉风格模板：{req.style_template.strip()}")
    if req.extra_instructions:
        lines.append(f"- 额外要求：{req.extra_instructions.strip()}")

    lines.append(
        "- 内容要求：忠实提炼报告中的核心结论、关键指标、趋势对比与可执行建议，严禁编造报告中不存在的数字。"
    )

    if attached:
        preview = full_report_text[:1000].strip()
        lines.append(
            "\n完整数据报告已作为附件随本次请求提供，请充分解析附件中的全部章节与数据。报告开头摘要：\n"
            f"{preview}"
        )
    else:
        lines.append(f"\n以下是完整数据报告内容：\n{full_report_text}")

    return "\n".join(lines).strip()


def _resolve_project(session: Session, project_id: str | None) -> Project:
    if project_id:
        project = session.get(Project, project_id)
        if not project:
            raise ValueError(f"project not found: {project_id}")
        return project

    existing = session.scalar(
        select(Project)
        .where(Project.name == EXTERNAL_PROJECT_NAME)
        .order_by(Project.created_at.asc())
    )
    if existing:
        return existing

    project = Project(name=EXTERNAL_PROJECT_NAME)
    session.add(project)
    session.flush()
    return project


def _create_report_attachment(
    session: Session,
    settings: Settings,
    *,
    filename: str,
    text: str,
) -> dict[str, Any]:
    raw_bytes = text.encode("utf-8")
    attach_dir = Path(settings.output_dir) / "attachments"
    attach_dir.mkdir(parents=True, exist_ok=True)
    storage_path = attach_dir / f"{uuid4()}.md"
    storage_path.write_bytes(raw_bytes)

    attachment = Attachment(
        filename=filename,
        content_type="text/markdown",
        size=len(raw_bytes),
        storage_path=str(storage_path),
        parsed_text=text[: settings.attachment_max_text_chars],
    )
    session.add(attachment)
    session.flush()
    return {
        "id": attachment.id,
        "name": attachment.filename,
        "content_type": attachment.content_type,
        "size": attachment.size,
    }


def create_external_ppt_run(
    session: Session,
    settings: Settings,
    req: ExternalPptRequest,
) -> tuple[AgentRun, Deck]:
    """Create a Deck + AgentSession + AgentRun(mode='apply') from an external report."""
    full_report_text = _serialize_report_payload(req)
    if not full_report_text:
        raise ValueError("report 或 data 至少需要提供一项非空内容")

    style_template = (req.style_template or "").strip() or None
    if style_template and style_template not in valid_template_ids():
        raise ValueError(
            f"unknown style_template: {style_template}; available: {sorted(valid_template_ids())}"
        )

    if req.slide_count is not None and not (3 <= req.slide_count <= 25):
        raise ValueError("slide_count 必须在 3 到 25 之间")

    project = _resolve_project(session, req.project_id)
    deck_title = (req.title or "").strip() or "数据报告演示文稿"
    blank_ir = DeckIR(
        deck_id="pending",
        title=deck_title,
        slides=[SlideIR(id="slide-1", elements=[])],
    ).model_dump(mode="json", by_alias=True)
    deck = Deck(
        project_id=project.id,
        title=deck_title,
        status="draft",
        ir_json=blank_ir,
    )
    session.add(deck)
    session.flush()
    deck.ir_json = {**deck.ir_json, "deck_id": deck.id}

    agent_session = AgentSession(
        project_id=project.id,
        deck_id=deck.id,
        status="running",
    )
    session.add(agent_session)
    session.flush()

    attachments: list[dict[str, Any]] = []
    use_attachment = len(full_report_text) > _MAX_INLINE_REPORT_CHARS or bool(req.attachment_name)
    if use_attachment:
        attach_name = (req.attachment_name or f"{deck_title[:40]}.md").strip()
        attachments.append(
            _create_report_attachment(
                session,
                settings,
                filename=attach_name,
                text=full_report_text,
            )
        )

    prompt = _build_prompt(req, full_report_text, attached=use_attachment)
    user_message = AgentMessage(
        session_id=agent_session.id,
        role="user",
        content=prompt,
        attachments=attachments,
        target_slide_id=None,
    )
    session.add(user_message)
    session.flush()

    run_context: dict[str, Any] = {
        "resolve_intent": False,
        "source": req.source,
    }
    if style_template:
        run_context["style_template"] = style_template

    run = AgentRun(
        session_id=agent_session.id,
        deck_id=deck.id,
        input_message_id=user_message.id,
        status="queued",
        mode="apply",
        current_step="queued",
        intent="apply",
        result_json=run_context,
        heartbeat_at=utcnow(),
    )
    session.add(run)
    session.commit()
    session.refresh(run)
    session.refresh(deck)
    return run, deck


def _extract_slides_summary(deck: Deck) -> list[dict[str, Any]]:
    slides_raw = (deck.ir_json or {}).get("slides") or []
    summary: list[dict[str, Any]] = []
    for idx, slide in enumerate(slides_raw, start=1):
        if not isinstance(slide, dict):
            continue
        meta = slide.get("metadata") or {}
        title = str(meta.get("title") or "").strip()
        if not title:
            for elem in slide.get("elements") or []:
                if isinstance(elem, dict) and elem.get("type") == "text":
                    text = str(elem.get("text") or "").strip()
                    if text:
                        title = text.splitlines()[0][:80]
                        break
        summary.append(
            {
                "index": idx,
                "slide_id": slide.get("id"),
                "title": title or f"第 {idx} 页",
                "layout": slide.get("layout") or meta.get("layout") or "content",
                "notes": str(slide.get("notes") or "")[:200],
            }
        )
    return summary


def build_job_payload(
    run: AgentRun,
    deck: Deck | None,
    *,
    base_url: str = "",
) -> dict[str, Any]:
    prefix = base_url.rstrip("/")
    status_path = f"/api/v1/open/ppt/jobs/{run.id}"
    download_path = f"/api/v1/open/ppt/jobs/{run.id}/download"
    pptx_ready = bool(deck and deck.pptx_path and Path(deck.pptx_path).is_file())
    slides_summary = _extract_slides_summary(deck) if deck else []

    return {
        "run_id": run.id,
        "deck_id": run.deck_id,
        "status": run.status,
        "current_step": run.current_step,
        "title": deck.title if deck else "",
        "slide_count": len(slides_summary),
        "pptx_ready": pptx_ready,
        "pptx_path": deck.pptx_path if (deck and pptx_ready) else None,
        "status_url": f"{prefix}{status_path}" if prefix else status_path,
        "download_url": (
            (f"{prefix}{download_path}" if prefix else download_path)
            if pptx_ready
            else None
        ),
        "ui_url": f"{prefix}/" if prefix else "/",
        "slides": slides_summary,
        "error": run.error,
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "updated_at": run.updated_at.isoformat() if run.updated_at else None,
    }


def _notify_webhook(webhook_url: str, payload: dict[str, Any]) -> None:
    try:
        with httpx.Client(timeout=15.0) as client:
            client.post(webhook_url, json=payload)
    except Exception as exc:
        logger.warning("Failed to deliver PPT webhook to %s: %s", webhook_url, exc)


def execute_external_ppt_run(
    run_id: str,
    settings: Settings,
    *,
    base_url: str = "",
    webhook_url: str | None = None,
    session: Session | None = None,
) -> dict[str, Any]:
    """Run the multi-agent PPT pipeline and return the final job payload."""
    if session is not None:
        run_agent(run_id, session, settings)
        run = session.get(AgentRun, run_id)
        if not run:
            raise RuntimeError(f"agent run not found: {run_id}")
        deck = session.get(Deck, run.deck_id)
        payload = build_job_payload(run, deck, base_url=base_url)
    else:
        with SessionLocal() as owned_session:
            run_agent(run_id, owned_session, settings)
            run = owned_session.get(AgentRun, run_id)
            if not run:
                raise RuntimeError(f"agent run not found: {run_id}")
            deck = owned_session.get(Deck, run.deck_id)
            payload = build_job_payload(run, deck, base_url=base_url)

    if webhook_url:
        _notify_webhook(webhook_url, payload)
    return payload


def get_external_ppt_status(
    session: Session,
    run_id: str,
    *,
    base_url: str = "",
) -> dict[str, Any] | None:
    run = session.get(AgentRun, run_id)
    if not run:
        return None
    deck = session.get(Deck, run.deck_id)
    return build_job_payload(run, deck, base_url=base_url)


def list_recent_external_ppts(
    session: Session,
    *,
    limit: int = 10,
    base_url: str = "",
) -> list[dict[str, Any]]:
    capped = max(1, min(limit, 50))
    runs = session.scalars(
        select(AgentRun)
        .where(AgentRun.status == "completed")
        .order_by(AgentRun.created_at.desc())
        .limit(capped)
    ).all()
    items: list[dict[str, Any]] = []
    for run in runs:
        deck = session.get(Deck, run.deck_id)
        if not deck:
            continue
        payload = build_job_payload(run, deck, base_url=base_url)
        items.append(
            {
                "run_id": payload["run_id"],
                "deck_id": payload["deck_id"],
                "title": payload["title"],
                "slide_count": payload["slide_count"],
                "pptx_ready": payload["pptx_ready"],
                "download_url": payload["download_url"],
                "created_at": payload["created_at"],
            }
        )
    return items
