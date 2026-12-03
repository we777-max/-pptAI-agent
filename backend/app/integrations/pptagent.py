from __future__ import annotations

import base64
import io
import mimetypes
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from ..config import Settings
from ..content_ir import CreativeSlideSource
from ..slide_ir import (
    Background,
    DeckIR,
    Fill,
    Frame,
    ImageElement,
    ShapeElement,
    SlideIR,
    Stroke,
    TextElement,
    TextStyle,
)


class PptAgentError(RuntimeError):
    """The isolated PPTAgent runtime is unavailable or returned invalid data."""


@dataclass(frozen=True)
class PptAgentAsset:
    id: str
    name: str
    content_type: str
    data_base64: str

    @classmethod
    def from_file(
        cls,
        *,
        asset_id: str,
        filename: str,
        content_type: str,
        path: str,
    ) -> PptAgentAsset:
        source = Path(path)
        raw = source.read_bytes()
        suffix = source.suffix.lower() or mimetypes.guess_extension(content_type) or ".bin"
        safe_id = re.sub(r"[^a-zA-Z0-9_-]", "_", asset_id)[:64]
        return cls(
            id=asset_id,
            name=f"{safe_id}{suffix}",
            content_type=content_type or "application/octet-stream",
            data_base64=base64.b64encode(raw).decode("ascii"),
        )

    def reference(self, description: str = "用户上传素材") -> dict[str, str]:
        return {"id": self.id, "name": self.name, "description": description}


class PptAgentClient:
    """HTTP adapter for the sandboxed PPTAgent HTML renderer."""

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.settings = settings
        self.base_url = settings.pptagent_service_url.rstrip("/")
        self.transport = transport

    def health(self) -> dict[str, Any]:
        try:
            with httpx.Client(
                timeout=min(1.5, self.settings.pptagent_timeout_seconds),
                transport=self.transport,
                # PPTAgent is a loopback/private service. Inheriting desktop
                # HTTP(S)_PROXY settings can route 127.0.0.1 through a VPN or
                # proxy and turn a healthy local service into a 502 response.
                trust_env=False,
            ) as client:
                response = client.get(f"{self.base_url}/health")
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise PptAgentError(f"PPTAgent 服务不可用：{exc}") from exc
        if payload.get("status") != "ok":
            raise PptAgentError(f"PPTAgent 健康检查失败：{payload}")
        return payload

    def compose_deck(
        self,
        *,
        job_id: str,
        title: str,
        sources: list[CreativeSlideSource],
        current: DeckIR,
        assets: tuple[PptAgentAsset, ...] = (),
        target_slide_id: str | None = None,
        notes: dict[str, str] | None = None,
        build_artifact: bool = False,
    ) -> DeckIR:
        # A direct PPTX represents the complete deck.  A one-slide edit still
        # needs to merge into the current editable IR, so keep that path on the
        # element renderer until the sidecar supports artifact-level patching.
        wants_artifact = bool(
            build_artifact or self.settings.pptagent_build_artifact
        ) and target_slide_id is None
        payload = {
            "job_id": job_id,
            "aspect_ratio": "16:9",
            "language": "zh",
            "build_pptx": wants_artifact,
            "slides": [item.model_dump(mode="json") for item in sources],
            "assets": [
                {
                    "id": item.id,
                    "name": item.name,
                    "content_type": item.content_type,
                    "data_base64": item.data_base64,
                }
                for item in assets
            ],
        }
        try:
            with httpx.Client(
                timeout=self.settings.pptagent_timeout_seconds,
                transport=self.transport,
                trust_env=False,
            ) as client:
                response = client.post(f"{self.base_url}/v1/compose", json=payload)
                if response.status_code >= 400:
                    # 透传 Sidecar 的校验详情，方便定位上游接口漂移。
                    raise PptAgentError(
                        f"PPTAgent 排版接口返回 {response.status_code}："
                        f"{response.text.strip()[:400]}"
                    )
                result = response.json()
        except httpx.HTTPError as exc:
            raise PptAgentError(f"PPTAgent 排版请求失败：{exc}") from exc
        if result.get("ok") is not True:
            raise PptAgentError(str(result.get("error") or "PPTAgent 返回失败"))
        raw_slides = result.get("slides")
        if not isinstance(raw_slides, list) or not raw_slides:
            raise PptAgentError("PPTAgent 没有返回页面布局")

        artifact = result.get("artifact_url")
        if wants_artifact and not artifact:
            raise PptAgentError("PPTAgent 未返回高保真 PPTX 产物")
        if wants_artifact:
            render_urls = result.get("render_urls")
            if not isinstance(render_urls, list) or len(render_urls) != len(raw_slides):
                raise PptAgentError("PPTAgent 未返回完整的高保真页面预览")
            rendered = [
                _preview_slide(
                    client=self,
                    slide_id=str(item.get("id") or f"slide-{index + 1}"),
                    render_url=str(render_urls[index]),
                    notes=(notes or {}).get(str(item.get("id"))),
                )
                for index, item in enumerate(raw_slides)
            ]
        else:
            rendered = [
                _slide_from_payload(
                    item,
                    notes=(notes or {}).get(str(item.get("id"))),
                )
                for item in raw_slides
            ]
        if target_slide_id:
            replacement = next(
                (slide for slide in rendered if slide.id == target_slide_id), None
            )
            if replacement is None and len(rendered) == 1:
                replacement = rendered[0].model_copy(update={"id": target_slide_id})
            if replacement is None:
                raise PptAgentError("PPTAgent 返回结果中缺少目标页")
            slides = list(current.slides)
            target_index = next(
                (index for index, slide in enumerate(slides) if slide.id == target_slide_id),
                None,
            )
            if target_index is None:
                raise PptAgentError("目标页在当前演示文稿中不存在")
            slides[target_index] = replacement
        else:
            slides = rendered

        metadata = {
            **current.metadata,
            "layout_engine": "pptagent",
            "pptagent_job_id": job_id,
            "edit_scope": "slide" if target_slide_id else "deck",
        }
        for key in (
            "pptagent_artifact_url",
            "pptagent_artifact_mode",
            "delivery_mode",
        ):
            metadata.pop(key, None)
        if artifact:
            metadata["pptagent_artifact_url"] = str(artifact)
            metadata["pptagent_artifact_mode"] = str(
                result.get("artifact_mode") or "high_fidelity"
            )
            metadata["delivery_mode"] = "high_fidelity"
        if target_slide_id:
            metadata["target_slide_id"] = target_slide_id
        else:
            metadata.pop("target_slide_id", None)
        return DeckIR(
            deck_id=current.deck_id,
            title=title or current.title,
            version=current.version + 1,
            slides=slides,
            theme={**current.theme, "layout_engine": "pptagent"},
            metadata=metadata,
        )

    def download_artifact(self, artifact_url: str, output_path: Path) -> int:
        """Download a sidecar-produced PPTX into the backend output directory."""

        if not re.fullmatch(r"/v1/jobs/[a-zA-Z0-9_-]{1,80}/artifact", artifact_url):
            raise PptAgentError("PPTAgent 返回了不安全的产物地址")
        try:
            with httpx.Client(
                timeout=self.settings.pptagent_timeout_seconds,
                transport=self.transport,
                trust_env=False,
            ) as client:
                response = client.get(f"{self.base_url}{artifact_url}")
                response.raise_for_status()
                raw = response.content
        except httpx.HTTPError as exc:
            raise PptAgentError(f"PPTAgent 高保真产物下载失败：{exc}") from exc
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                bad = archive.testzip()
                if bad:
                    raise ValueError(f"corrupt member: {bad}")
                slide_count = sum(
                    1
                    for name in archive.namelist()
                    if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)
                )
        except (zipfile.BadZipFile, ValueError) as exc:
            raise PptAgentError(f"PPTAgent 返回的 PPTX 无效：{exc}") from exc
        if slide_count <= 0:
            raise PptAgentError("PPTAgent 返回的 PPTX 不包含页面")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = output_path.with_suffix(".tmp.pptx")
        temporary.write_bytes(raw)
        temporary.replace(output_path)
        return slide_count

    def download_render(self, render_url: str) -> str:
        if not re.fullmatch(
            r"/v1/jobs/[a-zA-Z0-9_-]{1,80}/render/slide\d{2}\.jpg",
            render_url,
        ):
            raise PptAgentError("PPTAgent 返回了不安全的预览地址")
        try:
            with httpx.Client(
                timeout=self.settings.pptagent_timeout_seconds,
                transport=self.transport,
                trust_env=False,
            ) as client:
                response = client.get(f"{self.base_url}{render_url}")
                response.raise_for_status()
                raw = response.content
        except httpx.HTTPError as exc:
            raise PptAgentError(f"PPTAgent 页面预览下载失败：{exc}") from exc
        if not raw:
            raise PptAgentError("PPTAgent 返回了空页面预览")
        return f"data:image/jpeg;base64,{base64.b64encode(raw).decode('ascii')}"


def _slide_from_payload(payload: dict[str, Any], *, notes: str | None) -> SlideIR:
    slide_id = str(payload.get("id") or "slide")[:64]
    width_px = _positive(payload.get("width"), 1280.0)
    height_px = _positive(payload.get("height"), 720.0)
    width = 13.333
    height = 7.5
    scale_x = width / width_px
    scale_y = height / height_px
    background = Background(color=_color(payload.get("background"), "#FFFFFF"))
    elements = []
    seen: set[str] = set()
    for index, raw in enumerate(payload.get("elements") or []):
        if not isinstance(raw, dict):
            continue
        element_id = _unique_id(str(raw.get("id") or f"element-{index + 1}"), seen)
        frame = _frame(raw.get("frame"), scale_x, scale_y, width, height)
        if frame is None:
            continue
        kind = raw.get("type")
        z_index = _integer(raw.get("z_index"), index)
        if kind == "text":
            style = raw.get("style") or {}
            text = str(raw.get("text") or "").strip()
            if not text:
                continue
            elements.append(
                TextElement(
                    id=element_id,
                    frame=frame,
                    text=text[:12_000],
                    style=TextStyle(
                        font_family=str(style.get("font_family") or "Aptos")[:120],
                        font_size=max(1.0, min(180.0, _number(style.get("font_size"), 18.0))),
                        color=_color(style.get("color"), "#111827"),
                        bold=bool(style.get("bold")),
                        italic=bool(style.get("italic")),
                        align=_choice(style.get("align"), {"left", "center", "right"}, "left"),
                        valign=_choice(style.get("valign"), {"top", "mid", "bottom"}, "top"),
                    ),
                    z_index=z_index,
                )
            )
        elif kind == "image":
            src = str(raw.get("src") or "")
            if not src.startswith(("data:image/", "http://", "https://")):
                continue
            elements.append(
                ImageElement(
                    id=element_id,
                    frame=frame,
                    src=src,
                    fit=_choice(raw.get("fit"), {"contain", "cover", "stretch"}, "cover"),
                    z_index=z_index,
                )
            )
        elif kind == "shape":
            fill = raw.get("fill") or {}
            stroke = raw.get("stroke") or {}
            elements.append(
                ShapeElement(
                    id=element_id,
                    frame=frame,
                    shape=_choice(
                        raw.get("shape"),
                        {"rect", "roundRect", "ellipse", "line"},
                        "rect",
                    ),
                    fill=Fill(
                        color=_color(fill.get("color"), "#FFFFFF"),
                        transparency=max(0, min(100, _integer(fill.get("transparency"), 0))),
                    ),
                    stroke=Stroke(
                        color=_color(stroke.get("color"), "#000000"),
                        width=max(0.0, _number(stroke.get("width"), 0.0)),
                    )
                    if stroke.get("enabled", True)
                    else None,
                    z_index=z_index,
                )
            )
    if not elements:
        raise PptAgentError(f"PPTAgent 页面 {slide_id!r} 没有可编辑元素")
    return SlideIR(
        id=slide_id,
        width=width,
        height=height,
        background=background,
        elements=elements,
        notes=notes,
        metadata={"layout_engine": "pptagent"},
    )


def _preview_slide(
    *,
    client: PptAgentClient,
    slide_id: str,
    render_url: str,
    notes: str | None,
) -> SlideIR:
    return SlideIR(
        id=slide_id[:64],
        width=13.333,
        height=7.5,
        background=Background(
            color="#000000",
            image=client.download_render(render_url),
            fit="stretch",
        ),
        elements=[],
        notes=notes,
        metadata={
            "layout_engine": "pptagent",
            "preview_only": True,
            "delivery_mode": "high_fidelity",
        },
    )


def _frame(
    value: Any,
    scale_x: float,
    scale_y: float,
    canvas_width: float,
    canvas_height: float,
) -> Frame | None:
    if not isinstance(value, dict):
        return None
    x = max(0.0, _number(value.get("x"), 0.0) * scale_x)
    y = max(0.0, _number(value.get("y"), 0.0) * scale_y)
    w = max(0.01, _number(value.get("w"), 0.0) * scale_x)
    h = max(0.01, _number(value.get("h"), 0.0) * scale_y)
    if x >= canvas_width or y >= canvas_height:
        return None
    w = min(w, canvas_width - x)
    h = min(h, canvas_height - y)
    return Frame(x=round(x, 4), y=round(y, 4), w=round(w, 4), h=round(h, 4))


def _color(value: Any, default: str) -> str:
    text = str(value or "").strip().upper()
    if re.fullmatch(r"#[0-9A-F]{6}", text):
        return text
    if re.fullmatch(r"#[0-9A-F]{3}", text):
        return text
    return default


def _choice(value: Any, allowed: set[str], default: str) -> str:
    text = str(value or "")
    return text if text in allowed else default


def _number(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _positive(value: Any, default: float) -> float:
    number = _number(value, default)
    return number if number > 0 else default


def _integer(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _unique_id(value: str, seen: set[str]) -> str:
    base = re.sub(r"[^a-zA-Z0-9_.:-]", "-", value).strip("-")[:120] or "element"
    candidate = base
    suffix = 2
    while candidate in seen:
        candidate = f"{base}-{suffix}"
        suffix += 1
    seen.add(candidate)
    return candidate
