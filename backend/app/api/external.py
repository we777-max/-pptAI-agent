from __future__ import annotations

import hmac
import re
from base64 import b64encode
from pathlib import Path
from typing import Any
from urllib.parse import quote
from uuid import uuid4

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..config import Settings, get_settings
from ..db import get_session
from ..models import AgentRun, Deck
from ..services.attachments import extract_text, sanitize_filename
from ..services.external_ppt import (
    ExternalPptRequest,
    build_job_payload,
    create_external_ppt_run,
    execute_external_ppt_run,
    get_external_ppt_status,
    list_recent_external_ppts,
    list_style_templates,
)

external_router = APIRouter(prefix="/open", tags=["Open Integration API"])

PPTX_MEDIA_TYPE = (
    "application/vnd.openxmlformats-officedocument.presentationml.presentation"
)
_TEXT_REPORT_EXTS = {".md", ".markdown", ".txt", ".json", ".csv", ".tsv", ".yaml", ".yml", ".xml", ".html"}


class OpenGeneratePptPayload(BaseModel):
    title: str | None = Field(default=None, description="PPT 标题（可选，不填则由模型从报告提炼）")
    report: str = Field(default="", description="数据报告正文（支持 Markdown、纯文本、分析总结等）")
    data: Any = Field(default=None, description="可选结构化 JSON 数据（字典或列表，如报表指标、明细）")
    slide_count: int | None = Field(default=None, ge=3, le=25, description="期望页数（3~25）")
    style_template: str | None = Field(default=None, description="视觉风格模板 ID，可通过 /open/templates 查询")
    audience: str | None = Field(default=None, description="目标受众，例如：管理层 / 研发团队 / 客户")
    language: str | None = Field(default="zh-CN", description="输出语言，默认 zh-CN")
    extra_instructions: str | None = Field(default=None, description="额外排版或内容要求")
    project_id: str | None = Field(default=None, description="可选归属项目 ID，不填自动归入外部集成项目")
    async_mode: bool = Field(default=False, description="true=异步返回任务 ID；false=同步等待生成完成后返回")
    return_file: bool = Field(default=False, description="同步模式下为 true 时直接返回 .pptx 二进制文件流")
    include_base64: bool = Field(default=False, description="同步 JSON 模式下是否内嵌 pptx_base64 字段")
    webhook_url: str | None = Field(default=None, description="可选回调地址，任务完成或失败后 POST 结果 JSON")


def verify_external_api_key(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> None:
    expected = (settings.external_api_key or "").strip()
    if not expected:
        return
    api_key = (request.headers.get("X-API-Key") or "").strip()
    if not api_key:
        auth = (request.headers.get("Authorization") or "").strip()
        if auth.lower().startswith("bearer "):
            api_key = auth[7:].strip()
    if not api_key or not hmac.compare_digest(api_key, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API key (use X-API-Key or Authorization: Bearer <key>)",
        )


def resolve_base_url(request: Request, settings: Settings) -> str:
    configured = (settings.public_base_url or "").strip().rstrip("/")
    if configured:
        return configured
    return str(request.base_url).rstrip("/")


def _safe_pptx_filename(title: str | None, fallback: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\r\n]+', "_", (title or "").strip()).strip(" ._")
    name = cleaned[:80] or fallback
    return name if name.lower().endswith(".pptx") else f"{name}.pptx"


def _pptx_file_response(pptx_path: Path, title: str | None, run_id: str) -> FileResponse:
    filename = _safe_pptx_filename(title, f"deck-{run_id[:8]}")
    headers = {
        "Content-Disposition": f"attachment; filename=\"deck.pptx\"; filename*=UTF-8''{quote(filename)}",
        "X-PPT-Run-Id": run_id,
    }
    return FileResponse(
        path=pptx_path,
        media_type=PPTX_MEDIA_TYPE,
        filename=filename,
        headers=headers,
    )


def _extract_uploaded_report_text(file_bytes: bytes, filename: str, settings: Settings) -> str:
    ext = Path(filename).suffix.lower()
    if ext in _TEXT_REPORT_EXTS:
        for encoding in ("utf-8", "utf-8-sig", "gb18030"):
            try:
                return file_bytes.decode(encoding)
            except UnicodeDecodeError:
                continue
        return file_bytes.decode("utf-8", errors="ignore")

    tmp_dir = Path(settings.output_dir) / "attachments"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp_path = tmp_dir / f"open-upload-{uuid4()}{ext or '.txt'}"
    try:
        tmp_path.write_bytes(file_bytes)
        text = extract_text(tmp_path, max_chars=settings.attachment_max_text_chars)
    finally:
        tmp_path.unlink(missing_ok=True)
    return text


@external_router.get(
    "/templates",
    dependencies=[Depends(verify_external_api_key)],
)
def open_list_templates() -> dict[str, Any]:
    templates = list_style_templates()
    return {"templates": templates, "count": len(templates)}


@external_router.get(
    "/ppt/recent",
    dependencies=[Depends(verify_external_api_key)],
)
def open_recent_ppts(
    request: Request,
    limit: int = Query(default=10, ge=1, le=50),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    base_url = resolve_base_url(request, settings)
    items = list_recent_external_ppts(session, limit=limit, base_url=base_url)
    return {"items": items, "count": len(items)}


@external_router.post(
    "/ppt/generate",
    dependencies=[Depends(verify_external_api_key)],
)
def open_generate_ppt(
    payload: OpenGeneratePptPayload,
    request: Request,
    background_tasks: BackgroundTasks,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    base_url = resolve_base_url(request, settings)
    req = ExternalPptRequest(
        report=payload.report,
        title=payload.title,
        data=payload.data,
        slide_count=payload.slide_count,
        style_template=payload.style_template,
        audience=payload.audience,
        language=payload.language,
        extra_instructions=payload.extra_instructions,
        project_id=payload.project_id,
        source="open_api",
    )
    try:
        run, deck = create_external_ppt_run(session, settings, req)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if payload.async_mode:
        background_tasks.add_task(
            execute_external_ppt_run,
            run.id,
            settings,
            base_url=base_url,
            webhook_url=payload.webhook_url,
        )
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content=build_job_payload(run, deck, base_url=base_url),
        )

    result = execute_external_ppt_run(
        run.id,
        settings,
        base_url=base_url,
        webhook_url=payload.webhook_url,
        session=session,
    )
    if result["status"] != "completed":
        raise HTTPException(
            status_code=500,
            detail=result.get("error") or "PPT generation failed",
        )

    accept_header = (request.headers.get("Accept") or "").lower()
    wants_file = payload.return_file or PPTX_MEDIA_TYPE in accept_header
    pptx_path = Path(result["pptx_path"]) if result.get("pptx_path") else None
    if wants_file:
        if not pptx_path or not pptx_path.is_file():
            raise HTTPException(status_code=500, detail="Rendered PPTX file not found")
        return _pptx_file_response(pptx_path, result.get("title"), run.id)

    if payload.include_base64 and pptx_path and pptx_path.is_file():
        result["pptx_base64"] = b64encode(pptx_path.read_bytes()).decode("ascii")
    return JSONResponse(status_code=status.HTTP_200_OK, content=result)


@external_router.post(
    "/ppt/generate-from-file",
    dependencies=[Depends(verify_external_api_key)],
)
def open_generate_ppt_from_file(
    request: Request,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    slide_count: int | None = Form(default=None),
    style_template: str | None = Form(default=None),
    audience: str | None = Form(default=None),
    language: str | None = Form(default="zh-CN"),
    extra_instructions: str | None = Form(default=None),
    async_mode: bool = Form(default=False),
    return_file: bool = Form(default=False),
    webhook_url: str | None = Form(default=None),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    base_url = resolve_base_url(request, settings)
    safe_name = sanitize_filename(file.filename or "report.md")
    raw = file.file.read(settings.attachment_max_bytes + 1)
    if len(raw) > settings.attachment_max_bytes:
        raise HTTPException(status_code=413, detail="上传文件超过大小限制")
    if not raw:
        raise HTTPException(status_code=400, detail="上传文件不能为空")

    extracted = _extract_uploaded_report_text(raw, safe_name, settings).strip()
    if not extracted:
        raise HTTPException(status_code=400, detail="未能从文件中提取到有效文本内容")

    req = ExternalPptRequest(
        report=extracted,
        title=title or Path(safe_name).stem,
        slide_count=slide_count,
        style_template=style_template,
        audience=audience,
        language=language,
        extra_instructions=extra_instructions,
        source="open_api_file",
        attachment_name=safe_name,
    )
    try:
        run, deck = create_external_ppt_run(session, settings, req)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if async_mode:
        background_tasks.add_task(
            execute_external_ppt_run,
            run.id,
            settings,
            base_url=base_url,
            webhook_url=webhook_url,
        )
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content=build_job_payload(run, deck, base_url=base_url),
        )

    result = execute_external_ppt_run(
        run.id,
        settings,
        base_url=base_url,
        webhook_url=webhook_url,
        session=session,
    )
    if result["status"] != "completed":
        raise HTTPException(
            status_code=500,
            detail=result.get("error") or "PPT generation failed",
        )

    pptx_path = Path(result["pptx_path"]) if result.get("pptx_path") else None
    if return_file:
        if not pptx_path or not pptx_path.is_file():
            raise HTTPException(status_code=500, detail="Rendered PPTX file not found")
        return _pptx_file_response(pptx_path, result.get("title"), run.id)
    return JSONResponse(status_code=status.HTTP_200_OK, content=result)


@external_router.get(
    "/ppt/jobs/{run_id}",
    dependencies=[Depends(verify_external_api_key)],
)
def open_get_job_status(
    run_id: str,
    request: Request,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    base_url = resolve_base_url(request, settings)
    payload = get_external_ppt_status(session, run_id, base_url=base_url)
    if not payload:
        raise HTTPException(status_code=404, detail="job not found")
    return payload


@external_router.get(
    "/ppt/jobs/{run_id}/download",
    dependencies=[Depends(verify_external_api_key)],
)
def open_download_job_pptx(
    run_id: str,
    session: Session = Depends(get_session),
) -> FileResponse:
    run = session.get(AgentRun, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="job not found")
    deck = session.get(Deck, run.deck_id)
    if not deck or not deck.pptx_path:
        raise HTTPException(status_code=409, detail="PPT 尚未渲染完成")
    pptx_path = Path(deck.pptx_path)
    if not pptx_path.is_file():
        raise HTTPException(status_code=404, detail="PPTX 文件不存在")
    return _pptx_file_response(pptx_path, deck.title, run.id)
