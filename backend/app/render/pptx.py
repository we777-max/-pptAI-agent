"""Render a validated DeckIR to a real .pptx file with python-pptx."""

from __future__ import annotations

import base64
import io
import logging
from pathlib import Path

import httpx
from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt

from ..slide_ir import (
    DeckIR,
    ImageElement,
    ShapeElement,
    SlideIR,
    TextElement,
    TextStyle,
)


logger = logging.getLogger(__name__)

IMAGE_TIMEOUT_SECONDS = 20.0
PPTX_NATIVE_IMAGE_FORMATS = {"BMP", "GIF", "JPEG", "PNG", "TIFF", "WMF"}

_SHAPE_TYPES = {
    "rect": MSO_SHAPE.RECTANGLE,
    "roundRect": MSO_SHAPE.ROUNDED_RECTANGLE,
    "ellipse": MSO_SHAPE.OVAL,
    "line": MSO_SHAPE.RECTANGLE,
}

_ALIGNMENTS = {
    "left": PP_ALIGN.LEFT,
    "center": PP_ALIGN.CENTER,
    "right": PP_ALIGN.RIGHT,
}

_ANCHORS = {
    "top": MSO_ANCHOR.TOP,
    "mid": MSO_ANCHOR.MIDDLE,
    "bottom": MSO_ANCHOR.BOTTOM,
}


def render_deck_to_pptx(deck: DeckIR, output_path: Path) -> int:
    """Write ``deck`` to ``output_path`` and return the number of slides."""

    presentation = Presentation()
    first = deck.slides[0]
    presentation.slide_width = Inches(first.width)
    presentation.slide_height = Inches(first.height)

    for slide_ir in deck.slides:
        slide = presentation.slides.add_slide(presentation.slide_layouts[6])
        _apply_background(slide, slide_ir)
        for element in sorted(slide_ir.elements, key=lambda item: item.z_index):
            if isinstance(element, TextElement):
                _add_text(slide, element)
            elif isinstance(element, ShapeElement):
                _add_shape(slide, element)
            elif isinstance(element, ImageElement):
                _add_image(slide, element)
        if slide_ir.notes:
            slide.notes_slide.notes_text_frame.text = slide_ir.notes

    output_path.parent.mkdir(parents=True, exist_ok=True)
    presentation.save(output_path)
    # 电影感预设：转场 + 自动换片 + 展台循环，写进导出的 PPTX。
    from ..config import get_settings
    from .cinematic import apply_cinematic_settings

    apply_cinematic_settings(output_path, get_settings())
    return len(deck.slides)


def _apply_background(slide, slide_ir: SlideIR) -> None:
    background = slide_ir.background
    fill = slide.background.fill
    fill.solid()
    fill.fore_color.rgb = _rgb(background.color)
    if background.image:
        _add_picture(
            slide,
            str(background.image),
            x=0,
            y=0,
            w=slide_ir.width,
            h=slide_ir.height,
            fit=background.fit,
        )


def _add_text(slide, element: TextElement) -> None:
    frame = element.frame
    box = slide.shapes.add_textbox(Inches(frame.x), Inches(frame.y), Inches(frame.w), Inches(frame.h))
    text_frame = box.text_frame
    text_frame.clear()
    text_frame.word_wrap = True
    text_frame.auto_size = MSO_AUTO_SIZE.NONE
    text_frame.margin_left = 0
    text_frame.margin_right = 0
    text_frame.margin_top = 0
    text_frame.margin_bottom = 0
    text_frame.vertical_anchor = _ANCHORS[element.style.valign]

    paragraph = text_frame.paragraphs[0]
    paragraph.alignment = _ALIGNMENTS[element.style.align]
    for index, line in enumerate(str(element.text).split("\n")):
        if index > 0:
            paragraph.add_line_break()
        run = paragraph.add_run()
        run.text = line
        _style_run(run, element.style)
    _disable_shadow(box)


def _add_shape(slide, element: ShapeElement) -> None:
    frame = element.frame
    shape = slide.shapes.add_shape(
        _SHAPE_TYPES[element.shape],
        Inches(frame.x),
        Inches(frame.y),
        Inches(frame.w),
        Inches(frame.h),
    )
    _disable_shadow(shape)

    if element.shape == "line":
        line_color = element.stroke.color if element.stroke else (element.fill.color if element.fill else "#94A3B8")
        shape.fill.solid()
        shape.fill.fore_color.rgb = _rgb(line_color)
        shape.line.fill.background()
    else:
        if element.fill is None:
            shape.fill.background()
        else:
            shape.fill.solid()
            shape.fill.fore_color.rgb = _rgb(element.fill.color)
            _set_shape_transparency(shape, element.fill.transparency)
        if element.stroke is None:
            shape.line.fill.background()
        else:
            shape.line.color.rgb = _rgb(element.stroke.color)
            shape.line.width = Pt(max(0.25, element.stroke.width))

    if element.rotation:
        shape.rotation = element.rotation
    _set_flip(shape, element.flip_x, element.flip_y)


def _add_image(slide, element: ImageElement) -> None:
    frame = element.frame
    picture = _add_picture(
        slide,
        str(element.src),
        x=frame.x,
        y=frame.y,
        w=frame.w,
        h=frame.h,
        fit=element.fit,
    )
    if picture is None:
        return
    if element.rotation:
        picture.rotation = element.rotation
    _set_flip(picture, element.flip_x, element.flip_y)


def _add_picture(slide, src: str, *, x: float, y: float, w: float, h: float, fit: str):
    try:
        image, image_width, image_height = _load_image(src)
    except Exception as exc:  # keep the rest of the deck renderable
        logger.warning("Skipping image %s: %s", src[:120], exc)
        return None

    if fit == "stretch":
        picture = slide.shapes.add_picture(image, Inches(x), Inches(y), Inches(w), Inches(h))
    elif fit == "contain":
        scale = min(w / image_width, h / image_height)
        draw_w = image_width * scale
        draw_h = image_height * scale
        picture = slide.shapes.add_picture(
            image,
            Inches(x + (w - draw_w) / 2),
            Inches(y + (h - draw_h) / 2),
            Inches(draw_w),
            Inches(draw_h),
        )
    else:  # cover: fill the frame and crop the overflowing sides
        picture = slide.shapes.add_picture(image, Inches(x), Inches(y), Inches(w), Inches(h))
        frame_ratio = w / h
        image_ratio = image_width / image_height
        if image_ratio > frame_ratio:
            crop = (1 - frame_ratio / image_ratio) / 2
            picture.crop_left = crop
            picture.crop_right = crop
        else:
            crop = (1 - image_ratio / frame_ratio) / 2
            picture.crop_top = crop
            picture.crop_bottom = crop
    _disable_shadow(picture)
    return picture


def _load_image(src: str) -> tuple[io.BytesIO, int, int]:
    if src.startswith("data:"):
        header, _, data = src.partition(",")
        if ";base64" not in header:
            raise ValueError("data URI must be base64 encoded")
        raw = base64.b64decode(data)
    elif src.startswith(("http://", "https://")):
        response = httpx.get(src, timeout=IMAGE_TIMEOUT_SECONDS, follow_redirects=True)
        response.raise_for_status()
        raw = response.content
    else:
        raw = Path(src).read_bytes()

    with Image.open(io.BytesIO(raw)) as image:
        width, height = image.size
        # python-pptx 不能嵌入 WebP（浏览器画布却能正常显示）。
        # 统一在渲染边界转成 PNG，保留 alpha，避免上传的 WebP 在最后一步悄悄丢失。
        if (image.format or "").upper() not in PPTX_NATIVE_IMAGE_FORMATS:
            converted = io.BytesIO()
            image.convert("RGBA" if "A" in image.getbands() else "RGB").save(converted, format="PNG")
            raw = converted.getvalue()
    if width <= 0 or height <= 0:
        raise ValueError("image has invalid dimensions")
    return io.BytesIO(raw), width, height


def _style_run(run, style: TextStyle) -> None:
    font = run.font
    font.name = style.font_family
    font.size = Pt(style.font_size)
    font.bold = style.bold
    font.italic = style.italic
    font.color.rgb = _rgb(style.color)
    # 同时设置东亚字体，避免中文回退到主题默认字体。
    r_pr = run._r.get_or_add_rPr()
    east_asian = r_pr.find(qn("a:ea"))
    if east_asian is None:
        east_asian = r_pr.makeelement(qn("a:ea"), {})
        r_pr.append(east_asian)
    east_asian.set("typeface", style.font_family)


def _set_shape_transparency(shape, transparency: int) -> None:
    if transparency <= 0:
        return
    solid_fill = shape._element.spPr.find(qn("a:solidFill"))
    if solid_fill is None:
        return
    color = solid_fill.find(qn("a:srgbClr"))
    if color is None:
        return
    alpha = color.find(qn("a:alpha"))
    if alpha is None:
        alpha = color.makeelement(qn("a:alpha"), {})
        color.append(alpha)
    alpha.set("val", str(max(0, min(100, 100 - transparency)) * 1000))


def _set_flip(shape, flip_x: bool, flip_y: bool) -> None:
    if not flip_x and not flip_y:
        return
    sp_pr = shape._element.spPr
    transform = sp_pr.find(qn("a:xfrm"))
    if transform is None:
        return
    if flip_x:
        transform.set("flipH", "1")
    if flip_y:
        transform.set("flipV", "1")


def _disable_shadow(shape) -> None:
    try:
        shape.shadow.inherit = False
    except Exception:
        pass


def _rgb(color: str) -> RGBColor:
    value = color.lstrip("#").upper()
    if len(value) == 3:
        value = "".join(character * 2 for character in value)
    if len(value) != 6:
        raise ValueError(f"invalid color: {color!r}")
    return RGBColor.from_string(value)
