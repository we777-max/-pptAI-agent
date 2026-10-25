from __future__ import annotations

import base64
import os
import re
import shutil
from pathlib import Path
from typing import Any, Literal
from urllib.parse import unquote, urlparse

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pptagent_runtime import core
from pydantic import BaseModel, ConfigDict, Field

DATA_ROOT = Path("/data").resolve()
MAX_ASSET_BYTES = 10 * 1024 * 1024
MAX_TOTAL_ASSET_BYTES = 30 * 1024 * 1024
JOB_ID = re.compile(r"^[a-zA-Z0-9_-]{1,80}$")

app = FastAPI(title="Deckly PPTAgent Sidecar", version="1.0.0")


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SlideSource(StrictModel):
    slide_id: str = Field(min_length=1, max_length=64)
    html: str = Field(min_length=1, max_length=120_000)
    asset_ids: list[str] = Field(default_factory=list, max_length=20)


class AssetSource(StrictModel):
    id: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=180)
    content_type: str = Field(max_length=120)
    data_base64: str


class ComposeRequest(StrictModel):
    job_id: str = Field(min_length=1, max_length=80)
    aspect_ratio: Literal["16:9", "4:3", "A1"] = "16:9"
    language: str = Field(default="zh", max_length=20)
    build_pptx: bool = False
    slides: list[SlideSource] = Field(min_length=1, max_length=24)
    assets: list[AssetSource] = Field(default_factory=list, max_length=20)


@app.get("/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "node": shutil.which("node") is not None,
        "chromium": shutil.which("chromium") is not None,
        "libreoffice": shutil.which("libreoffice") is not None,
        "pptagent_schema": core.STATE_SCHEMA,
    }


@app.post("/v1/compose")
async def compose(payload: ComposeRequest) -> dict[str, Any]:
    if not JOB_ID.fullmatch(payload.job_id):
        raise HTTPException(status_code=422, detail="invalid job_id")
    workspace = (DATA_ROOT / payload.job_id).resolve()
    if not workspace.is_relative_to(DATA_ROOT):
        raise HTTPException(status_code=422, detail="invalid workspace")
    workspace.mkdir(parents=True, exist_ok=True)
    slides_dir = workspace / "slides"
    assets_dir = workspace / "assets"
    slides_dir.mkdir(exist_ok=True)
    assets_dir.mkdir(exist_ok=True)

    _write_assets(assets_dir, payload.assets)
    (workspace / "task.json").write_text(
        _json_text(
            {
                "slides": len(payload.slides),
                "aspect_ratio": payload.aspect_ratio,
                "language": payload.language,
            }
        ),
        encoding="utf-8",
    )
    slide_ids: list[str] = []
    for index, source in enumerate(payload.slides, start=1):
        _validate_html(source.html)
        slide_ids.append(source.slide_id)
        (slides_dir / f"slide{index:02d}.html").write_text(
            source.html, encoding="utf-8"
        )

    try:
        layouts, rendered, plates = await _extract_layouts(
            workspace, slide_ids, payload.aspect_ratio
        )
        artifact_url = None
        artifact_mode = None
        if payload.build_pptx:
            _build_high_fidelity_pptx(
                workspace,
                layouts,
                plates,
                payload.aspect_ratio,
            )
            artifact_url = f"/v1/jobs/{payload.job_id}/artifact"
            artifact_mode = "high_fidelity_hybrid"
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"PPTAgent render failed: {exc}") from exc

    return {
        "ok": True,
        "job_id": payload.job_id,
        "slides": layouts,
        "renders": rendered,
        "render_urls": [
            f"/v1/jobs/{payload.job_id}/render/{Path(item).name}"
            for item in rendered
        ],
        "artifact_url": artifact_url,
        "artifact_mode": artifact_mode,
    }


@app.get("/v1/jobs/{job_id}/artifact")
def artifact(job_id: str) -> FileResponse:
    if not JOB_ID.fullmatch(job_id):
        raise HTTPException(status_code=404, detail="job not found")
    path = (DATA_ROOT / job_id / "answer.pptx").resolve()
    if not path.is_relative_to(DATA_ROOT) or not path.is_file():
        raise HTTPException(status_code=404, detail="artifact not found")
    return FileResponse(
        path,
        media_type=(
            "application/vnd.openxmlformats-officedocument.presentationml.presentation"
        ),
        filename=f"{job_id}.pptx",
    )


@app.get("/v1/jobs/{job_id}/render/{filename}")
def render_preview(job_id: str, filename: str) -> FileResponse:
    if not JOB_ID.fullmatch(job_id) or not re.fullmatch(r"slide\d{2}\.jpg", filename):
        raise HTTPException(status_code=404, detail="render not found")
    path = (DATA_ROOT / job_id / "qa" / "slides" / filename).resolve()
    job_root = (DATA_ROOT / job_id).resolve()
    if not path.is_relative_to(job_root) or not path.is_file():
        raise HTTPException(status_code=404, detail="render not found")
    return FileResponse(path, media_type="image/jpeg", filename=filename)


def _json_text(value: dict[str, Any]) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


def _write_assets(directory: Path, assets: list[AssetSource]) -> None:
    total = 0
    for asset in assets:
        name = Path(asset.name.replace("\\", "/")).name
        if name != asset.name or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,180}", name):
            raise HTTPException(status_code=422, detail="invalid asset name")
        try:
            raw = base64.b64decode(asset.data_base64, validate=True)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="invalid asset encoding") from exc
        if not raw or len(raw) > MAX_ASSET_BYTES:
            raise HTTPException(status_code=413, detail="asset size is invalid")
        total += len(raw)
        if total > MAX_TOTAL_ASSET_BYTES:
            raise HTTPException(status_code=413, detail="total asset size is too large")
        (directory / name).write_bytes(raw)


def _validate_html(html: str) -> None:
    checks = (
        r"<\s*(script|iframe|object|embed|link|form|input|button)\b",
        r"\son[a-z]+\s*=",
        r"(?:src|href)\s*=\s*['\"]\s*(?:https?:|//)",
        r"(?:@import|expression\s*\(|javascript\s*:)",
    )
    if any(re.search(pattern, html, re.IGNORECASE) for pattern in checks):
        raise HTTPException(status_code=422, detail="unsafe slide HTML")


async def _extract_layouts(
    workspace: Path, slide_ids: list[str], aspect_ratio: str
) -> tuple[list[dict[str, Any]], list[str], list[Path]]:
    from playwright.async_api import async_playwright

    width, height, _ = core.ASPECTS[aspect_ratio]
    layouts: list[dict[str, Any]] = []
    renders: list[str] = []
    render_dir = workspace / "qa" / "slides"
    render_dir.mkdir(parents=True, exist_ok=True)
    plate_dir = workspace / "qa" / "plates"
    plate_dir.mkdir(parents=True, exist_ok=True)
    executable = os.getenv("PPTAGENT_CHROMIUM_EXECUTABLE", "/usr/bin/chromium")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(
            headless=True,
            executable_path=executable,
            # 低内存服务器调优：禁用扩展/后台网络，V8 堆上限防止渲染大页时失控。
            # 注意：不要加 --single-process，Playwright 与单进程模式不兼容（启动即崩溃）。
            args=[
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-gpu",
                "--disable-extensions",
                "--disable-background-networking",
                "--mute-audio",
                "--js-flags=--max-old-space-size=256",
            ],
        )
        page = await browser.new_page(viewport={"width": width, "height": height})
        try:
            for source, slide_id in zip(core.slide_files(workspace), slide_ids):
                inputs = core.input_snapshot(workspace, [source])
                await core.open_slide(page, source, workspace, inputs)
                layout = await page.evaluate(_LAYOUT_SCRIPT)
                layout["id"] = slide_id
                _inline_images(layout, workspace)
                layouts.append(layout)
                destination = render_dir / f"{source.stem}.jpg"
                await page.screenshot(
                    path=str(destination), type="jpeg", quality=90, full_page=False
                )
                renders.append(str(destination.relative_to(workspace)))
                # High-fidelity export keeps every complex CSS decoration in a
                # full-slide visual plate, but removes tagged text so the text
                # can be recreated as editable PowerPoint text boxes.
                await page.evaluate(
                    """() => {
                      for (const node of document.querySelectorAll('[data-ppt-element="text"]')) {
                        node.dataset.pptPreviousVisibility = node.style.visibility || '';
                        node.style.visibility = 'hidden';
                      }
                    }"""
                )
                plate = plate_dir / f"{source.stem}.png"
                await page.screenshot(path=str(plate), type="png", full_page=False)
                await page.evaluate(
                    """() => {
                      for (const node of document.querySelectorAll('[data-ppt-element="text"]')) {
                        node.style.visibility = node.dataset.pptPreviousVisibility || '';
                        delete node.dataset.pptPreviousVisibility;
                      }
                    }"""
                )
        finally:
            await browser.close()
    plates = [plate_dir / f"{source.stem}.png" for source in core.slide_files(workspace)]
    return layouts, renders, plates


def _build_high_fidelity_pptx(
    workspace: Path,
    layouts: list[dict[str, Any]],
    plates: list[Path],
    aspect_ratio: str,
) -> Path:
    """Build a PPTX without routing visual geometry through Deckly's small IR.

    Complex browser-rendered visuals are preserved as a full-slide plate while
    text is added back as editable native PowerPoint text boxes. This removes
    the four-shape bottleneck without making the browser canvas the source of
    truth for the delivered presentation.
    """

    from pptx import Presentation
    from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
    from pptx.oxml.ns import qn
    from pptx.util import Inches, Pt

    presentation = Presentation()
    ratio = core.ASPECTS[aspect_ratio][2]
    slide_width = 13.333
    slide_height = slide_width / ratio
    presentation.slide_width = Inches(slide_width)
    presentation.slide_height = Inches(slide_height)
    alignments = {
        "left": PP_ALIGN.LEFT,
        "center": PP_ALIGN.CENTER,
        "right": PP_ALIGN.RIGHT,
    }
    anchors = {
        "top": MSO_ANCHOR.TOP,
        "mid": MSO_ANCHOR.MIDDLE,
        "bottom": MSO_ANCHOR.BOTTOM,
    }

    for layout, plate in zip(layouts, plates):
        slide = presentation.slides.add_slide(presentation.slide_layouts[6])
        slide.shapes.add_picture(
            str(plate),
            0,
            0,
            presentation.slide_width,
            presentation.slide_height,
        )
        width_px = max(1.0, float(layout.get("width") or 1280))
        height_px = max(1.0, float(layout.get("height") or 720))
        for element in layout.get("elements") or []:
            if not isinstance(element, dict) or element.get("type") != "text":
                continue
            text = str(element.get("text") or "").strip()
            frame = element.get("frame") or {}
            if not text or not isinstance(frame, dict):
                continue
            x = float(frame.get("x") or 0) / width_px * slide_width
            y = float(frame.get("y") or 0) / height_px * slide_height
            w = max(0.01, float(frame.get("w") or 1) / width_px * slide_width)
            h = max(0.01, float(frame.get("h") or 1) / height_px * slide_height)
            box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
            text_frame = box.text_frame
            text_frame.clear()
            text_frame.word_wrap = True
            text_frame.auto_size = MSO_AUTO_SIZE.NONE
            text_frame.margin_left = 0
            text_frame.margin_right = 0
            text_frame.margin_top = 0
            text_frame.margin_bottom = 0
            style = element.get("style") or {}
            text_frame.vertical_anchor = anchors.get(str(style.get("valign")), MSO_ANCHOR.TOP)
            paragraph = text_frame.paragraphs[0]
            paragraph.alignment = alignments.get(str(style.get("align")), PP_ALIGN.LEFT)
            for line_index, line in enumerate(text.split("\n")):
                if line_index:
                    paragraph.add_line_break()
                run = paragraph.add_run()
                run.text = line
                font = run.font
                family = str(style.get("font_family") or "Microsoft YaHei")[:120]
                font.name = family
                font.size = Pt(max(1.0, min(180.0, float(style.get("font_size") or 18))))
                font.bold = bool(style.get("bold"))
                font.italic = bool(style.get("italic"))
                color = str(style.get("color") or "#111827").lstrip("#")
                if re.fullmatch(r"[0-9a-fA-F]{6}", color):
                    from pptx.dml.color import RGBColor

                    font.color.rgb = RGBColor.from_string(color.upper())
                r_pr = run._r.get_or_add_rPr()
                east_asian = r_pr.find(qn("a:ea"))
                if east_asian is None:
                    east_asian = r_pr.makeelement(qn("a:ea"), {})
                    r_pr.append(east_asian)
                east_asian.set("typeface", family)

    answer = workspace / "answer.pptx"
    presentation.save(answer)
    if not answer.is_file() or answer.stat().st_size <= 0:
        raise ValueError("high-fidelity PPTX was not created")
    return answer


def _inline_images(layout: dict[str, Any], workspace: Path) -> None:
    for element in layout.get("elements", []):
        if element.get("type") != "image":
            continue
        src = str(element.get("src") or "")
        parsed = urlparse(src)
        if parsed.scheme != "file":
            continue
        path = Path(unquote(parsed.path)).resolve()
        if not path.is_relative_to(workspace) or not path.is_file():
            element["src"] = ""
            continue
        mime = _mime(path.suffix.lower())
        element["src"] = (
            f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode('ascii')}"
        )


def _mime(suffix: str) -> str:
    return {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".gif": "image/gif",
        ".svg": "image/svg+xml",
    }.get(suffix, "application/octet-stream")


_LAYOUT_SCRIPT = r"""
() => {
  const hex = (value, fallback = '#000000') => {
    if (!value || value === 'transparent') return fallback;
    if (value.startsWith('#')) return value;
    const match = value.match(/rgba?\((\d+),\s*(\d+),\s*(\d+)/i);
    if (!match) return fallback;
    return '#' + [match[1], match[2], match[3]]
      .map(part => Number(part).toString(16).padStart(2, '0')).join('');
  };
  const number = value => Number.parseFloat(value) || 0;
  const bodyStyle = getComputedStyle(document.body);
  const nodes = [...document.querySelectorAll('[data-ppt-element]')];
  const elements = nodes.map((node, index) => {
    const style = getComputedStyle(node);
    const rect = node.getBoundingClientRect();
    if (style.display === 'none' || style.visibility === 'hidden' || rect.width < 1 || rect.height < 1) return null;
    const type = node.dataset.pptElement;
    const base = {
      type,
      id: node.dataset.pptId || node.id || `element-${index + 1}`,
      frame: {x: rect.x, y: rect.y, w: rect.width, h: rect.height},
      z_index: Number.parseInt(style.zIndex, 10) || index,
    };
    if (type === 'text') {
      const align = ['center', 'right'].includes(style.textAlign) ? style.textAlign : 'left';
      return {...base, text: node.innerText || node.textContent || '', style: {
        font_family: style.fontFamily.split(',')[0].replace(/["']/g, '').trim() || 'Aptos',
        font_size: number(style.fontSize) * 0.75,
        color: hex(style.color, '#111827'),
        bold: Number.parseInt(style.fontWeight, 10) >= 600 || ['bold', 'bolder'].includes(style.fontWeight),
        italic: style.fontStyle === 'italic', align, valign: 'top'
      }};
    }
    if (type === 'image') {
      return {...base, src: node.currentSrc || node.src || '', fit: node.dataset.fit ||
        ({contain: 'contain', fill: 'stretch'}[style.objectFit] || 'cover')};
    }
    const radius = number(style.borderTopLeftRadius);
    const requested = node.dataset.pptShape;
    return {...base, shape: requested || (radius >= Math.min(rect.width, rect.height) / 2 ? 'ellipse' : radius > 1 ? 'roundRect' : 'rect'),
      fill: {color: hex(style.backgroundColor, '#FFFFFF'), transparency: 0},
      stroke: {enabled: number(style.borderTopWidth) > 0, color: hex(style.borderTopColor, '#000000'), width: number(style.borderTopWidth) * 0.75}};
  }).filter(Boolean);
  return {width: window.innerWidth, height: window.innerHeight,
    background: hex(bodyStyle.backgroundColor, '#FFFFFF'), elements};
}
"""
