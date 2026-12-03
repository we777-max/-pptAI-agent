"""Render a validated DeckIR to a real .pptx file with python-pptx."""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import io
import logging
import os
from pathlib import Path
import subprocess
import tempfile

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


def _find_headless_browser() -> Path | None:
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return None
    candidates = (
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
        Path("/usr/bin/google-chrome"),
        Path("/usr/bin/chromium"),
        Path("/usr/bin/chromium-browser"),
    )
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


def _watermark_html_snippet(watermark: dict, bg_color: str) -> str:
    src = str(watermark.get("src") or "").strip()
    if not src:
        return ""
    if src.endswith("/api/v1/assets/school-logo") or src == "/api/v1/assets/school-logo":
        from ..config import get_settings

        logo_path = Path(get_settings().output_dir) / "assets" / "school_logo.png"
        if not logo_path.is_file():
            return ""
        src = f"data:image/png;base64,{base64.b64encode(logo_path.read_bytes()).decode('ascii')}"
    position = str(watermark.get("position") or "top-right")
    opacity = max(0.05, min(1.0, float(watermark.get("opacity", 0.14 if position == "center" else 0.9))))
    auto_invert = bool(watermark.get("auto_invert", True))
    invert_css = "filter:brightness(0) invert(1);" if (auto_invert and _is_dark_hex(bg_color)) else ""
    if position == "center":
        pos_css = "top:50%;left:50%;width:56%;transform:translate(-50%,-50%) rotate(-12deg);z-index:1;"
    elif position == "bottom-left":
        pos_css = "bottom:3.6%;left:4.2%;width:16.5%;z-index:20;"
    else:
        pos_css = "top:3.8%;right:4.2%;width:18%;z-index:20;"
    return (
        f'<div style="position:absolute;pointer-events:none;opacity:{opacity:.2f};{pos_css}">'
        f'<img src="{src}" alt="" style="display:block;width:100%;height:auto;{invert_css}" /></div>'
    )


def _render_rich_html_slides(
    browser: Path, slides: list[SlideIR], watermark: dict | None
) -> dict[int, bytes]:
    """Render slides that have metadata['rich_html'] to 2x Retina (2560x1440) PNGs."""
    targets: list[tuple[int, str]] = []
    has_wm = isinstance(watermark, dict) and watermark.get("enabled") and watermark.get("src")
    for idx, slide_ir in enumerate(slides):
        html = (slide_ir.metadata or {}).get("rich_html")
        if not isinstance(html, str) or not html.strip():
            continue
        if has_wm and watermark is not None:
            snippet = _watermark_html_snippet(watermark, slide_ir.background.color)
            if snippet:
                if "</div></body>" in html:
                    html = html.replace("</div></body>", f"{snippet}</div></body>", 1)
                elif "</body>" in html:
                    html = html.replace("</body>", f"{snippet}</body>", 1)
        targets.append((idx, html))

    if not targets:
        return {}

    rendered: dict[int, bytes] = {}
    with tempfile.TemporaryDirectory(prefix="deckly-rich-pptx-") as tmp:
        tmp_dir = Path(tmp)

        def capture(item: tuple[int, str]) -> tuple[int, bytes | None]:
            idx, html = item
            html_file = tmp_dir / f"slide-{idx}.html"
            png_file = tmp_dir / f"slide-{idx}.png"
            profile_dir = tmp_dir / f"prof-{idx}"
            html_file.write_text(html, encoding="utf-8")
            cmd = [
                str(browser),
                "--headless=new",
                "--disable-gpu",
                "--no-sandbox",
                "--hide-scrollbars",
                "--window-size=1280,720",
                "--force-device-scale-factor=2",
                f"--user-data-dir={profile_dir}",
                f"--screenshot={png_file}",
                html_file.as_uri(),
            ]
            try:
                subprocess.run(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=20,
                    check=True,
                )
                if png_file.is_file() and png_file.stat().st_size > 1000:
                    return idx, png_file.read_bytes()
            except Exception as exc:
                logger.warning("Headless rich HTML capture failed for slide %s: %s", idx, exc)
            return idx, None

        with ThreadPoolExecutor(max_workers=min(4, len(targets))) as pool:
            for idx, data in pool.map(capture, targets):
                if data:
                    rendered[idx] = data
    return rendered


def render_deck_to_pptx(deck: DeckIR, output_path: Path) -> int:
    """Write ``deck`` to ``output_path`` and return the number of slides."""

    presentation = Presentation()
    first = deck.slides[0]
    presentation.slide_width = Inches(first.width)
    presentation.slide_height = Inches(first.height)

    watermark = deck.metadata.get("watermark") if isinstance(deck.metadata, dict) else None
    has_watermark = isinstance(watermark, dict) and watermark.get("enabled") and watermark.get("src")
    watermark_pos = str(watermark.get("position") or "top-right") if has_watermark else ""

    browser = _find_headless_browser()
    rich_pngs = _render_rich_html_slides(browser, deck.slides, watermark) if browser else {}

    for idx, slide_ir in enumerate(deck.slides):
        slide = presentation.slides.add_slide(presentation.slide_layouts[6])
        if idx in rich_pngs:
            # 1:1 高颜值像素级还原网页视图（含渐变、毛玻璃、SVG 图标/图表、校徽与斜排淡水印）。
            picture = slide.shapes.add_picture(
                io.BytesIO(rich_pngs[idx]),
                Inches(0),
                Inches(0),
                Inches(slide_ir.width),
                Inches(slide_ir.height),
            )
            _disable_shadow(picture)
        else:
            _apply_background(slide, slide_ir)
            if has_watermark and watermark_pos == "center":
                _apply_watermark(slide, slide_ir, watermark)
            for element in sorted(slide_ir.elements, key=lambda item: item.z_index):
                if isinstance(element, TextElement):
                    _add_text(slide, element)
                elif isinstance(element, ShapeElement):
                    _add_shape(slide, element)
                elif isinstance(element, ImageElement):
                    _add_image(slide, element)
            if has_watermark and watermark_pos != "center":
                _apply_watermark(slide, slide_ir, watermark)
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
    paragraph.line_spacing = 1.25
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


_PPTX_FONT_FALLBACKS = {
    "noto serif cjk sc": "Microsoft YaHei",
    "source han serif sc": "Microsoft YaHei",
    "noto sans cjk sc": "Microsoft YaHei",
    "source han sans sc": "Microsoft YaHei",
    "pingfang sc": "Microsoft YaHei",
}


def _safe_pptx_font(name: str) -> str:
    clean = (name or "").strip()
    if not clean:
        return "Microsoft YaHei"
    return _PPTX_FONT_FALLBACKS.get(clean.lower(), clean)


def _style_run(run, style: TextStyle) -> None:
    font = run.font
    safe_font = _safe_pptx_font(style.font_family)
    font.name = safe_font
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
    east_asian.set("typeface", safe_font)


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


def _is_dark_hex(color: str) -> bool:
    value = color.lstrip("#")
    if len(value) == 3:
        value = "".join(c * 2 for c in value)
    if len(value) != 6:
        return False
    r, g, b = int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)
    return (0.299 * r + 0.587 * g + 0.114 * b) < 130


def _apply_watermark(slide, slide_ir: SlideIR, watermark: dict) -> None:
    """Stamp a logo/watermark image onto the slide with opacity and dark-bg auto-invert."""
    src = str(watermark.get("src") or "").strip()
    if not src:
        return
    if src.endswith("/api/v1/assets/school-logo") or src == "/api/v1/assets/school-logo":
        from ..config import get_settings

        logo_path = Path(get_settings().output_dir) / "assets" / "school_logo.png"
        if not logo_path.is_file():
            return
        src = str(logo_path)
    try:
        raw_stream, img_w, img_h = _load_image(src)
    except Exception as exc:
        logger.warning("Skipping watermark %s: %s", src[:80], exc)
        return

    position = str(watermark.get("position") or "top-right")
    opacity = float(watermark.get("opacity", 0.85 if position != "center" else 0.12))
    opacity = max(0.05, min(1.0, opacity))
    auto_invert = bool(watermark.get("auto_invert", True))
    invert = auto_invert and _is_dark_hex(slide_ir.background.color)

    with Image.open(raw_stream) as im:
        rgba = im.convert("RGBA")
        r_ch, g_ch, b_ch, a_ch = rgba.split()
        if invert:
            from PIL import ImageOps

            r_ch = ImageOps.invert(r_ch)
            g_ch = ImageOps.invert(g_ch)
            b_ch = ImageOps.invert(b_ch)
        if opacity < 0.99:
            a_ch = a_ch.point(lambda p: int(p * opacity))
        processed = Image.merge("RGBA", (r_ch, g_ch, b_ch, a_ch))
        out = io.BytesIO()
        processed.save(out, format="PNG")
        out.seek(0)

    ratio = img_w / max(1, img_h)
    if position == "center":
        draw_w = min(slide_ir.width * 0.58, 7.6)
        draw_h = draw_w / ratio
        x = (slide_ir.width - draw_w) / 2
        y = (slide_ir.height - draw_h) / 2
    elif position == "bottom-left":
        draw_w = 2.15
        draw_h = draw_w / ratio
        x = 0.55
        y = slide_ir.height - draw_h - 0.28
    else:  # top-right
        draw_w = 2.35
        draw_h = draw_w / ratio
        x = slide_ir.width - draw_w - 0.55
        y = 0.28
    picture = slide.shapes.add_picture(out, Inches(x), Inches(y), Inches(draw_w), Inches(draw_h))
    _disable_shadow(picture)


def _rgb(color: str) -> RGBColor:
    value = color.lstrip("#").upper()
    if len(value) == 3:
        value = "".join(character * 2 for character in value)
    if len(value) != 6:
        raise ValueError(f"invalid color: {color!r}")
    return RGBColor.from_string(value)
