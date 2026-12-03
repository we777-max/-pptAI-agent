from __future__ import annotations

import math
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..content_ir import VisualSpec
from ..slide_ir import DeckIR, ShapeElement, SlideIR, TextElement

CANVAS_WIDTH = 13.333
CANVAS_HEIGHT = 7.5
ACCENT = "#6D5DFC"
INK = "#111827"
BODY = "#334155"
MUTED = "#64748B"
DARK_BG = "#101828"
DARK_TEXT = "#F8FAFC"
DARK_MUTED = "#CBD5E1"
SECTION_BG = "#F4F2FF"


class OutlineSlide(BaseModel):
    """Model-facing content for one slide. Coordinates are intentionally absent."""

    model_config = ConfigDict(extra="ignore")

    layout: Literal["cover", "content", "section"] = "content"
    title: str = ""
    subtitle: str = ""
    bullets: list[str] = Field(default_factory=list)
    notes: str | None = None

    @field_validator("layout", mode="before")
    @classmethod
    def normalize_layout(cls, value: object) -> str:
        text = str(value or "content").strip().lower()
        if text in {"cover", "title", "opening"}:
            return "cover"
        if text in {"section", "divider", "chapter"}:
            return "section"
        return "content"

    @field_validator("title", "subtitle", mode="before")
    @classmethod
    def normalize_text(cls, value: object) -> str:
        return "" if value is None else str(value).strip()

    @field_validator("bullets", mode="before")
    @classmethod
    def normalize_bullets(cls, value: object) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            return [value]
        if not isinstance(value, list):
            return []
        bullets: list[str] = []
        for item in value:
            if item is None:
                continue
            if isinstance(item, str):
                text = item.strip()
            elif isinstance(item, dict):
                text = str(item.get("text") or item.get("content") or item.get("title") or "").strip()
            else:
                text = str(item).strip()
            if text:
                bullets.append(text)
        return bullets


class DeckOutline(BaseModel):
    """Semantic outline returned by the model; layout is applied deterministically."""

    model_config = ConfigDict(extra="ignore")

    title: str = ""
    slides: list[OutlineSlide] = Field(min_length=1, max_length=24)

    @field_validator("title", mode="before")
    @classmethod
    def normalize_title(cls, value: object) -> str:
        return "" if value is None else str(value).strip()

    @field_validator("slides", mode="before")
    @classmethod
    def normalize_slides(cls, value: object) -> object:
        # Some models wrap the list in an object; accept the common shapes.
        if isinstance(value, dict):
            for key in ("slides", "pages", "items"):
                if isinstance(value.get(key), list):
                    return value[key]
        return value


def build_deck(
    outline: DeckOutline,
    current: DeckIR,
    *,
    generated_by: str,
    target_slide_id: str | None = None,
) -> DeckIR:
    if not outline.slides:
        raise ValueError("outline contains no slides")

    if target_slide_id:
        target_index = next(
            (index for index, slide in enumerate(current.slides) if slide.id == target_slide_id),
            None,
        )
        if target_index is None:
            raise ValueError(f"target slide {target_slide_id!r} not found")
        item = _select_outline_slide(outline, target_index, len(current.slides))
        replacement = _build_slide(
            item,
            target_slide_id,
            target_index,
            len(current.slides),
            force_cover=target_index == 0,
        )
        slides = list(current.slides)
        slides[target_index] = replacement
        return DeckIR(
            deck_id=current.deck_id,
            title=current.title,
            version=current.version + 1,
            slides=slides,
            theme={**current.theme, "accent": ACCENT},
            metadata={
                **current.metadata,
                "generated_by": generated_by,
                "edit_scope": "slide",
                "target_slide_id": target_slide_id,
            },
        )

    deck_title = _clean(outline.title) or _clean(outline.slides[0].title) or current.title
    slides = [
        _build_slide(item, _slide_id(current, index), index, len(outline.slides), force_cover=index == 0)
        for index, item in enumerate(outline.slides)
    ]
    metadata = {**current.metadata, "generated_by": generated_by, "edit_scope": "deck"}
    metadata.pop("target_slide_id", None)
    return DeckIR(
        deck_id=current.deck_id,
        title=deck_title,
        version=current.version + 1,
        slides=slides,
        theme={**current.theme, "accent": ACCENT},
        metadata=metadata,
    )


THEME_PALETTES: dict[str, dict[str, str]] = {
    "clean_business": {
        "background": "#F7F9FC",
        "ink": "#10213A",
        "body": "#43546A",
        "muted": "#718096",
        "accent": "#2563EB",
        "secondary": "#60A5FA",
        "surface": "#E7EEF8",
    },
    "dark_business": {
        "background": "#07111F",
        "ink": "#F8FAFC",
        "body": "#C3D0DF",
        "muted": "#8FA3B8",
        "accent": "#14B8A6",
        "secondary": "#F59E0B",
        "surface": "#10263A",
    },
    "soft_gradient": {
        "background": "#F5F1FF",
        "ink": "#2D2455",
        "body": "#625A7A",
        "muted": "#8A82A1",
        "accent": "#7C3AED",
        "secondary": "#EC4899",
        "surface": "#E9DFFF",
    },
    "oriental_classic": {
        "background": "#F5EBD7",
        "ink": "#2C241C",
        "body": "#5B4939",
        "muted": "#8A745F",
        "accent": "#9B2C2C",
        "secondary": "#2F6B5F",
        "surface": "#E7D5B5",
    },
    "neo_tech": {
        "background": "#06131F",
        "ink": "#F2FBFF",
        "body": "#B6CAD8",
        "muted": "#6F8DA1",
        "accent": "#35D0FF",
        "secondary": "#8B5CF6",
        "surface": "#0D2638",
    },
    "editorial_luxury": {
        "background": "#F4EFE7",
        "ink": "#191512",
        "body": "#514840",
        "muted": "#8B7C70",
        "accent": "#B8893D",
        "secondary": "#7A1F3D",
        "surface": "#E7DED2",
    },
    "playful_pop": {
        "background": "#FFF8EE",
        "ink": "#25213A",
        "body": "#514B65",
        "muted": "#827A96",
        "accent": "#FF5A5F",
        "secondary": "#2EC4B6",
        "surface": "#FFE7C7",
    },
    "organic_nature": {
        "background": "#F1F0E5",
        "ink": "#24352B",
        "body": "#536259",
        "muted": "#7B887F",
        "accent": "#2F7D5B",
        "secondary": "#D8894B",
        "surface": "#DDE6D7",
    },
    "academic_editorial": {
        "background": "#F6F8FB",
        "ink": "#18283D",
        "body": "#40536A",
        "muted": "#75869B",
        "accent": "#1E4D8F",
        "secondary": "#C94C4C",
        "surface": "#E5ECF5",
    },
    "defense_corp": {
        "background": "#F6F8FC",
        "ink": "#0B1736",
        "body": "#374151",
        "muted": "#6B7280",
        "accent": "#2856D6",
        "secondary": "#0EA5E9",
        "surface": "#FFFFFF",
    },
}


_METRIC_RE = re.compile(
    r"(?:约|超|达|近)?\s*([+\-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\s*(?:%|倍|x|X|万|亿|千|元|万元|亿元|天|小时|秒|ms|个|项|年|个月|家))"
)


def _contrast_on(hex_color: str) -> str:
    value = hex_color.lstrip("#")
    if len(value) == 3:
        value = "".join(ch * 2 for ch in value)
    if len(value) != 6:
        return "#FFFFFF"
    r, g, b = int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)
    luminance = (0.299 * r + 0.587 * g + 0.114 * b) / 255.0
    return "#111827" if luminance > 0.62 else "#FFFFFF"


def _visual_len(text: str) -> float:
    """Estimate character width in Latin-char units (CJK ≈ 1.85x Latin)."""
    total = 0.0
    for ch in text:
        total += 1.85 if ord(ch) > 127 else 1.0
    return total


def _fit_font_size(
    text: str, box_w: float, box_h: float, base_size: float, min_size: float = 11.0
) -> int:
    """Shrink font size when needed so text fits inside (box_w, box_h) inches."""
    if not text.strip():
        return int(base_size)
    vlen = _visual_len(text)
    size = float(base_size)
    while size > min_size:
        # 1 inch = 72 pt; average Latin char width ≈ 0.54 * font_size pt.
        chars_per_line = max(4.0, (box_w * 72.0) / (size * 0.56))
        lines = max(1, math.ceil(vlen / chars_per_line))
        line_h_in = (size * 1.42) / 72.0
        if lines * line_h_in <= box_h * 0.96:
            break
        size -= 1.0
    return max(int(min_size), int(round(size)))


def _split_heading_body(text: str) -> tuple[str, str]:
    clean = re.sub(r"^[•·\-\*]\s*", "", text).strip()
    for sep in ("：", ":", "——", "—"):
        if sep in clean:
            head, rest = clean.split(sep, 1)
            head, rest = head.strip(), rest.strip()
            if 1 <= len(head) <= 18 and rest:
                return head, rest
    return "", clean


def _extract_slide_parts(slide: SlideIR) -> tuple[str, str, list[str], str, list[dict]]:
    """Extract semantic title, subtitle, bullets, page label and preserved images."""
    title = ""
    subtitle = ""
    bullets: list[str] = []
    page_text = ""
    images: list[dict] = []
    for element in slide.elements:
        if element.type == "image":
            images.append(element.model_dump(mode="json"))
            continue
        if element.type != "text":
            continue
        eid = element.id
        txt = element.text.strip()
        if not txt:
            continue
        if eid.endswith("-title"):
            title = txt
        elif eid.endswith("-subtitle") or eid.endswith("-lead"):
            subtitle = txt
        elif eid.endswith("-page"):
            page_text = txt
        elif "-bullet-" in eid or eid.endswith("-body"):
            clean = re.sub(r"^[•·]\s*", "", txt).strip()
            if clean and clean != "内容待补充":
                bullets.append(clean)
        else:
            if not title:
                title = txt
            else:
                bullets.append(txt)
    return title, subtitle, bullets, page_text, images


def _text_el(
    eid: str,
    x: float,
    y: float,
    w: float,
    h: float,
    text: str,
    *,
    font_size: int,
    color: str,
    font_family: str,
    bold: bool = False,
    align: str = "left",
    valign: str = "top",
    z_index: int = 3,
) -> dict[str, object]:
    return {
        "type": "text",
        "id": eid,
        "frame": {
            "x": round(max(0.0, x), 3),
            "y": round(max(0.0, y), 3),
            "w": round(min(w, CANVAS_WIDTH - max(0.0, x)), 3),
            "h": round(min(h, CANVAS_HEIGHT - max(0.0, y)), 3),
        },
        "text": text,
        "style": {
            "font_size": font_size,
            "bold": bold,
            "color": color,
            "font_family": font_family,
            "align": align,
            "valign": valign,
        },
        "z_index": z_index,
    }


def _shape_el(
    eid: str,
    x: float,
    y: float,
    w: float,
    h: float,
    *,
    shape: str = "roundRect",
    fill_color: str | None = None,
    transparency: int = 0,
    stroke_color: str | None = None,
    stroke_width: float = 1.0,
    z_index: int = 1,
) -> dict[str, object]:
    return {
        "type": "shape",
        "id": eid,
        "frame": {
            "x": round(max(0.0, x), 3),
            "y": round(max(0.0, y), 3),
            "w": round(min(w, CANVAS_WIDTH - max(0.0, x)), 3),
            "h": round(min(h, CANVAS_HEIGHT - max(0.0, y)), 3),
        },
        "shape": shape,
        "fill": {"color": fill_color, "transparency": transparency}
        if fill_color
        else None,
        "stroke": {"color": stroke_color, "width": stroke_width}
        if stroke_color
        else None,
        "z_index": z_index,
    }


def _header_elements(
    slide_id: str,
    title: str,
    subtitle: str,
    palette: dict[str, str],
    display_font: str,
    body_font: str,
    *,
    max_w: float = 9.5,
) -> tuple[list[dict[str, object]], float]:
    """Render a clean slide header and return (elements, body_top_y)."""
    elements: list[dict[str, object]] = [
        _shape_el(
            f"{slide_id}-top-rail",
            0.0,
            0.0,
            CANVAS_WIDTH,
            0.08,
            shape="rect",
            fill_color=palette["accent"],
            z_index=1,
        ),
        _shape_el(
            f"{slide_id}-accent",
            0.75,
            0.48,
            0.1,
            0.56,
            shape="roundRect",
            fill_color=palette["accent"],
            z_index=2,
        ),
    ]
    title_size = _fit_font_size(title, max_w - 0.3, 0.72, 26, min_size=18)
    elements.append(
        _text_el(
            f"{slide_id}-title",
            0.98,
            0.42,
            max_w - 0.3,
            0.72,
            title or "演示内容",
            font_size=title_size,
            color=palette["ink"],
            font_family=display_font,
            bold=True,
            valign="mid",
            z_index=3,
        )
    )
    body_top = 1.48
    if subtitle:
        sub_size = _fit_font_size(subtitle, max_w - 0.3, 0.46, 14, min_size=11)
        elements.append(
            _text_el(
                f"{slide_id}-lead",
                0.98,
                1.18,
                max_w - 0.3,
                0.44,
                subtitle,
                font_size=sub_size,
                color=palette["muted"],
                font_family=body_font,
                valign="top",
                z_index=3,
            )
        )
        body_top = 1.78
    return elements, body_top


def _render_styled_cover(
    slide_id: str,
    title: str,
    subtitle: str,
    palette: dict[str, str],
    display_font: str,
    body_font: str,
    deck_title: str,
) -> list[dict[str, object]]:
    badge_text = _contrast_on(palette["accent"])
    elements: list[dict[str, object]] = [
        _shape_el(
            f"{slide_id}-left-band",
            0.0,
            0.0,
            0.28,
            CANVAS_HEIGHT,
            shape="rect",
            fill_color=palette["accent"],
            z_index=1,
        ),
        _shape_el(
            f"{slide_id}-visual-panel",
            9.35,
            0.0,
            3.983,
            CANVAS_HEIGHT,
            shape="rect",
            fill_color=palette["surface"],
            z_index=0,
        ),
        _shape_el(
            f"{slide_id}-cover-stripe",
            9.35,
            0.0,
            0.08,
            CANVAS_HEIGHT,
            shape="rect",
            fill_color=palette["accent"],
            transparency=25,
            z_index=1,
        ),
        _shape_el(
            f"{slide_id}-cover-card",
            9.82,
            2.15,
            3.05,
            3.35,
            shape="roundRect",
            fill_color=palette["background"],
            stroke_color=palette["accent"],
            stroke_width=1.0,
            z_index=1,
        ),
        _shape_el(
            f"{slide_id}-cover-card-top",
            9.82,
            2.15,
            3.05,
            0.12,
            shape="rect",
            fill_color=palette["accent"],
            z_index=2,
        ),
        _shape_el(
            f"{slide_id}-cover-line-1",
            10.12,
            2.72,
            1.65,
            0.12,
            shape="roundRect",
            fill_color=palette["accent"],
            transparency=20,
            z_index=2,
        ),
        _shape_el(
            f"{slide_id}-cover-line-2",
            10.12,
            3.08,
            2.42,
            0.08,
            shape="roundRect",
            fill_color=palette["muted"],
            transparency=55,
            z_index=2,
        ),
        _shape_el(
            f"{slide_id}-cover-line-3",
            10.12,
            3.34,
            2.05,
            0.08,
            shape="roundRect",
            fill_color=palette["muted"],
            transparency=65,
            z_index=2,
        ),
        _shape_el(
            f"{slide_id}-cover-bar-1",
            10.12,
            4.55,
            0.52,
            0.62,
            shape="roundRect",
            fill_color=palette["accent"],
            transparency=30,
            z_index=2,
        ),
        _shape_el(
            f"{slide_id}-cover-bar-2",
            10.82,
            4.22,
            0.52,
            0.95,
            shape="roundRect",
            fill_color=palette["secondary"],
            transparency=20,
            z_index=2,
        ),
        _shape_el(
            f"{slide_id}-cover-bar-3",
            11.52,
            3.85,
            0.52,
            1.32,
            shape="roundRect",
            fill_color=palette["accent"],
            transparency=10,
            z_index=2,
        ),
        _shape_el(
            f"{slide_id}-kicker-pill",
            0.98,
            1.45,
            2.15,
            0.38,
            shape="roundRect",
            fill_color=palette["accent"],
            z_index=2,
        ),
        _text_el(
            f"{slide_id}-kicker",
            0.98,
            1.45,
            2.15,
            0.38,
            "PRESENTATION",
            font_size=11,
            color=badge_text,
            font_family=body_font,
            bold=True,
            align="center",
            valign="mid",
            z_index=3,
        ),
    ]
    title_size = _fit_font_size(title or deck_title, 7.8, 1.8, 40, min_size=24)
    elements.append(
        _text_el(
            f"{slide_id}-title",
            0.98,
            2.15,
            7.8,
            1.8,
            title or deck_title or "演示文稿",
            font_size=title_size,
            color=palette["ink"],
            font_family=display_font,
            bold=True,
            valign="mid",
            z_index=3,
        )
    )
    elements.append(
        _shape_el(
            f"{slide_id}-accent",
            0.98,
            4.18,
            1.35,
            0.09,
            shape="roundRect",
            fill_color=palette["secondary"],
            z_index=2,
        )
    )
    if subtitle:
        sub_size = _fit_font_size(subtitle, 7.6, 1.1, 17, min_size=13)
        elements.append(
            _text_el(
                f"{slide_id}-subtitle",
                0.98,
                4.52,
                7.6,
                1.1,
                subtitle,
                font_size=sub_size,
                color=palette["body"],
                font_family=body_font,
                valign="top",
                z_index=3,
            )
        )
    return elements


def _render_styled_section(
    slide_id: str,
    index: int,
    title: str,
    subtitle: str,
    palette: dict[str, str],
    display_font: str,
    body_font: str,
) -> list[dict[str, object]]:
    elements: list[dict[str, object]] = [
        _shape_el(
            f"{slide_id}-section-band",
            0.0,
            0.0,
            0.22,
            CANVAS_HEIGHT,
            shape="rect",
            fill_color=palette["accent"],
            z_index=1,
        ),
        _shape_el(
            f"{slide_id}-visual-panel",
            1.15,
            1.55,
            11.0,
            4.35,
            shape="roundRect",
            fill_color=palette["surface"],
            stroke_color=palette["accent"],
            stroke_width=1.0,
            z_index=1,
        ),
        _text_el(
            f"{slide_id}-section-num",
            1.65,
            1.9,
            2.2,
            0.95,
            f"{index + 1:02d}",
            font_size=48,
            color=palette["accent"],
            font_family=display_font,
            bold=True,
            valign="mid",
            z_index=3,
        ),
        _shape_el(
            f"{slide_id}-accent",
            1.65,
            2.98,
            1.2,
            0.08,
            shape="roundRect",
            fill_color=palette["secondary"],
            z_index=2,
        ),
    ]
    title_size = _fit_font_size(title, 9.8, 1.15, 34, min_size=22)
    elements.append(
        _text_el(
            f"{slide_id}-title",
            1.65,
            3.25,
            9.8,
            1.15,
            title or f"章节 {index + 1}",
            font_size=title_size,
            color=palette["ink"],
            font_family=display_font,
            bold=True,
            valign="mid",
            z_index=3,
        )
    )
    if subtitle:
        sub_size = _fit_font_size(subtitle, 9.6, 0.85, 16, min_size=12)
        elements.append(
            _text_el(
                f"{slide_id}-subtitle",
                1.65,
                4.55,
                9.6,
                0.85,
                subtitle,
                font_size=sub_size,
                color=palette["body"],
                font_family=body_font,
                valign="top",
                z_index=3,
            )
        )
    return elements


def _render_two_column(
    slide_id: str,
    title: str,
    subtitle: str,
    bullets: list[str],
    palette: dict[str, str],
    display_font: str,
    body_font: str,
) -> list[dict[str, object]]:
    elements, top = _header_elements(
        slide_id, title, subtitle, palette, display_font, body_font
    )
    items = bullets[:6] or [subtitle or "核心要点待补充"]
    mid = max(1, math.ceil(len(items) / 2))
    columns = [items[:mid], items[mid:]]
    col_w = 5.75
    col_h = 6.75 - top
    xs = (0.75, 6.83)
    colors = (palette["accent"], palette["secondary"])

    for col_idx, col_items in enumerate(columns):
        x = xs[col_idx]
        bar_color = colors[col_idx]
        elements.append(
            _shape_el(
                f"{slide_id}-visual-panel-{col_idx + 1}",
                x,
                top,
                col_w,
                col_h,
                shape="roundRect",
                fill_color=palette["surface"],
                stroke_color=bar_color,
                stroke_width=1.0,
                z_index=1,
            )
        )
        elements.append(
            _shape_el(
                f"{slide_id}-col-bar-{col_idx + 1}",
                x + 0.28,
                top + 0.24,
                1.1,
                0.08,
                shape="roundRect",
                fill_color=bar_color,
                z_index=2,
            )
        )
        if not col_items:
            continue
        inner_top = top + 0.52
        slot_h = (col_h - 0.72) / max(1, len(col_items))
        for item_idx, text in enumerate(col_items):
            head, body = _split_heading_body(text)
            iy = inner_top + item_idx * slot_h
            if head:
                h_size = _fit_font_size(head, col_w - 0.6, 0.36, 16, min_size=12)
                b_size = _fit_font_size(
                    body, col_w - 0.6, max(0.45, slot_h - 0.42), 14, min_size=11
                )
                elements.append(
                    _text_el(
                        f"{slide_id}-c{col_idx + 1}-h{item_idx + 1}",
                        x + 0.3,
                        iy,
                        col_w - 0.6,
                        0.36,
                        head,
                        font_size=h_size,
                        color=palette["ink"],
                        font_family=display_font,
                        bold=True,
                        z_index=3,
                    )
                )
                elements.append(
                    _text_el(
                        f"{slide_id}-c{col_idx + 1}-b{item_idx + 1}",
                        x + 0.3,
                        iy + 0.38,
                        col_w - 0.6,
                        max(0.42, slot_h - 0.46),
                        body,
                        font_size=b_size,
                        color=palette["body"],
                        font_family=body_font,
                        z_index=3,
                    )
                )
            else:
                b_size = _fit_font_size(
                    f"•  {body}", col_w - 0.6, max(0.55, slot_h - 0.14), 15, min_size=11
                )
                elements.append(
                    _text_el(
                        f"{slide_id}-c{col_idx + 1}-b{item_idx + 1}",
                        x + 0.3,
                        iy + 0.06,
                        col_w - 0.6,
                        max(0.52, slot_h - 0.16),
                        f"•  {body}",
                        font_size=b_size,
                        color=palette["body"],
                        font_family=body_font,
                        valign="top",
                        z_index=3,
                    )
                )
    return elements


def _render_timeline(
    slide_id: str,
    title: str,
    subtitle: str,
    bullets: list[str],
    palette: dict[str, str],
    display_font: str,
    body_font: str,
) -> list[dict[str, object]]:
    elements, top = _header_elements(
        slide_id, title, subtitle, palette, display_font, body_font
    )
    items = bullets[:5] or [subtitle or "步骤待补充"]
    count = len(items)
    total_w = 11.83
    gap = 0.28
    card_w = (total_w - gap * (count - 1)) / count
    node_y = top + 0.18
    node_size = 0.66
    card_y = node_y + node_size + 0.34
    card_h = 6.72 - card_y

    if count > 1:
        line_x = 0.75 + card_w / 2
        line_w = (count - 1) * (card_w + gap)
        elements.append(
            _shape_el(
                f"{slide_id}-timeline-line",
                line_x,
                node_y + node_size / 2 - 0.02,
                line_w,
                0.04,
                shape="line",
                stroke_color=palette["accent"],
                stroke_width=2.0,
                z_index=1,
            )
        )

    for idx, text in enumerate(items):
        x = 0.75 + idx * (card_w + gap)
        node_color = palette["accent"] if idx % 2 == 0 else palette["secondary"]
        badge_fg = _contrast_on(node_color)
        cx = x + (card_w - node_size) / 2
        elements.append(
            _shape_el(
                f"{slide_id}-step-node-{idx + 1}",
                cx,
                node_y,
                node_size,
                node_size,
                shape="ellipse",
                fill_color=node_color,
                stroke_color=palette["background"],
                stroke_width=2.0,
                z_index=2,
            )
        )
        elements.append(
            _text_el(
                f"{slide_id}-step-num-{idx + 1}",
                cx,
                node_y,
                node_size,
                node_size,
                f"{idx + 1:02d}",
                font_size=15,
                color=badge_fg,
                font_family=display_font,
                bold=True,
                align="center",
                valign="mid",
                z_index=3,
            )
        )
        elements.append(
            _shape_el(
                f"{slide_id}-visual-panel-{idx + 1}",
                x,
                card_y,
                card_w,
                card_h,
                shape="roundRect",
                fill_color=palette["surface"],
                stroke_color=node_color,
                stroke_width=1.0,
                z_index=1,
            )
        )
        head, body = _split_heading_body(text)
        if head:
            h_size = _fit_font_size(head, card_w - 0.36, 0.55, 16, min_size=12)
            b_size = _fit_font_size(body, card_w - 0.36, card_h - 0.9, 13, min_size=11)
            elements.append(
                _text_el(
                    f"{slide_id}-step-h-{idx + 1}",
                    x + 0.18,
                    card_y + 0.22,
                    card_w - 0.36,
                    0.55,
                    head,
                    font_size=h_size,
                    color=palette["ink"],
                    font_family=display_font,
                    bold=True,
                    z_index=3,
                )
            )
            elements.append(
                _text_el(
                    f"{slide_id}-step-b-{idx + 1}",
                    x + 0.18,
                    card_y + 0.82,
                    card_w - 0.36,
                    card_h - 1.0,
                    body,
                    font_size=b_size,
                    color=palette["body"],
                    font_family=body_font,
                    z_index=3,
                )
            )
        else:
            b_size = _fit_font_size(body, card_w - 0.36, card_h - 0.44, 14, min_size=11)
            elements.append(
                _text_el(
                    f"{slide_id}-step-b-{idx + 1}",
                    x + 0.18,
                    card_y + 0.24,
                    card_w - 0.36,
                    card_h - 0.44,
                    body,
                    font_size=b_size,
                    color=palette["body"],
                    font_family=body_font,
                    z_index=3,
                )
            )
    return elements


def _render_stat_story(
    slide_id: str,
    title: str,
    subtitle: str,
    bullets: list[str],
    palette: dict[str, str],
    display_font: str,
    body_font: str,
) -> list[dict[str, object]]:
    elements, top = _header_elements(
        slide_id, title, subtitle, palette, display_font, body_font
    )
    items = bullets[:6] or [subtitle or "核心数据待补充"]
    kpi_items = items[:3]
    rest_items = items[3:]

    kpi_count = len(kpi_items)
    gap = 0.32
    kpi_w = (11.83 - gap * (kpi_count - 1)) / kpi_count
    kpi_h = 2.75 if rest_items else (6.65 - top)

    for idx, text in enumerate(kpi_items):
        x = 0.75 + idx * (kpi_w + gap)
        accent_c = palette["accent"] if idx != 1 else palette["secondary"]
        elements.append(
            _shape_el(
                f"{slide_id}-visual-panel-{idx + 1}",
                x,
                top,
                kpi_w,
                kpi_h,
                shape="roundRect",
                fill_color=palette["surface"],
                stroke_color=accent_c,
                stroke_width=1.0,
                z_index=1,
            )
        )
        elements.append(
            _shape_el(
                f"{slide_id}-kpi-top-{idx + 1}",
                x,
                top,
                kpi_w,
                0.1,
                shape="rect",
                fill_color=accent_c,
                z_index=2,
            )
        )
        match = _METRIC_RE.search(text)
        big_val = match.group(1).replace(" ", "") if match else f"0{idx + 1}"
        head, body = _split_heading_body(text)
        label_text = f"{head}\n{body}" if head else body
        val_size = 34 if len(big_val) <= 6 else 26
        elements.append(
            _text_el(
                f"{slide_id}-kpi-val-{idx + 1}",
                x + 0.24,
                top + 0.28,
                kpi_w - 0.48,
                0.85,
                big_val,
                font_size=val_size,
                color=accent_c,
                font_family=display_font,
                bold=True,
                valign="mid",
                z_index=3,
            )
        )
        lbl_size = _fit_font_size(
            label_text, kpi_w - 0.48, kpi_h - 1.35, 14, min_size=11
        )
        elements.append(
            _text_el(
                f"{slide_id}-kpi-lbl-{idx + 1}",
                x + 0.24,
                top + 1.2,
                kpi_w - 0.48,
                kpi_h - 1.38,
                label_text,
                font_size=lbl_size,
                color=palette["body"],
                font_family=body_font,
                z_index=3,
            )
        )

    if rest_items:
        strip_y = top + kpi_h + 0.28
        strip_h = max(1.15, 6.72 - strip_y)
        elements.append(
            _shape_el(
                f"{slide_id}-kpi-summary",
                0.75,
                strip_y,
                11.83,
                strip_h,
                shape="roundRect",
                fill_color=palette["surface"],
                z_index=1,
            )
        )
        elements.append(
            _shape_el(
                f"{slide_id}-kpi-summary-bar",
                0.75,
                strip_y,
                0.12,
                strip_h,
                shape="rect",
                fill_color=palette["secondary"],
                z_index=2,
            )
        )
        summary_text = "\n".join(f"•  {item}" for item in rest_items)
        s_size = _fit_font_size(summary_text, 11.2, strip_h - 0.28, 14, min_size=11)
        elements.append(
            _text_el(
                f"{slide_id}-kpi-summary-text",
                1.08,
                strip_y + 0.14,
                11.2,
                strip_h - 0.28,
                summary_text,
                font_size=s_size,
                color=palette["body"],
                font_family=body_font,
                valign="mid",
                z_index=3,
            )
        )
    return elements


def _render_quote(
    slide_id: str,
    title: str,
    subtitle: str,
    bullets: list[str],
    palette: dict[str, str],
    display_font: str,
    body_font: str,
) -> list[dict[str, object]]:
    elements, top = _header_elements(
        slide_id, title, subtitle, palette, display_font, body_font
    )
    main_quote = bullets[0] if bullets else (subtitle or title)
    supporting = bullets[1:4]
    box_h = 2.65 if supporting else 4.2
    elements.append(
        _shape_el(
            f"{slide_id}-visual-panel",
            0.75,
            top + 0.15,
            11.83,
            box_h,
            shape="roundRect",
            fill_color=palette["surface"],
            stroke_color=palette["accent"],
            stroke_width=1.0,
            z_index=1,
        )
    )
    elements.append(
        _text_el(
            f"{slide_id}-quote-mark",
            1.05,
            top + 0.22,
            0.9,
            0.9,
            "“",
            font_size=56,
            color=palette["accent"],
            font_family=display_font,
            bold=True,
            z_index=2,
        )
    )
    q_size = _fit_font_size(main_quote, 10.2, box_h - 0.65, 24, min_size=15)
    elements.append(
        _text_el(
            f"{slide_id}-quote-body",
            1.75,
            top + 0.45,
            10.2,
            box_h - 0.65,
            main_quote,
            font_size=q_size,
            color=palette["ink"],
            font_family=display_font,
            bold=True,
            valign="mid",
            z_index=3,
        )
    )
    if supporting:
        row_y = top + box_h + 0.42
        row_h = max(1.1, 6.72 - row_y)
        gap = 0.28
        w = (11.83 - gap * (len(supporting) - 1)) / len(supporting)
        for idx, item in enumerate(supporting):
            x = 0.75 + idx * (w + gap)
            elements.append(
                _shape_el(
                    f"{slide_id}-quote-sub-{idx + 1}",
                    x,
                    row_y,
                    w,
                    row_h,
                    shape="roundRect",
                    fill_color=palette["surface"],
                    z_index=1,
                )
            )
            sz = _fit_font_size(item, w - 0.36, row_h - 0.28, 13, min_size=11)
            elements.append(
                _text_el(
                    f"{slide_id}-quote-sub-t-{idx + 1}",
                    x + 0.18,
                    row_y + 0.14,
                    w - 0.36,
                    row_h - 0.28,
                    item,
                    font_size=sz,
                    color=palette["body"],
                    font_family=body_font,
                    valign="mid",
                    z_index=3,
                )
            )
    return elements


def _render_image_text(
    slide_id: str,
    title: str,
    subtitle: str,
    bullets: list[str],
    palette: dict[str, str],
    display_font: str,
    body_font: str,
) -> list[dict[str, object]]:
    """Left structured cards (x<=8.0), keeping right (8.45..12.65) clear for photo."""
    elements, top = _header_elements(
        slide_id, title, subtitle, palette, display_font, body_font, max_w=7.4
    )
    items = bullets[:4] or [subtitle or "核心要点待补充"]
    avail_h = 6.72 - top
    gap = 0.2
    card_h = (avail_h - gap * (len(items) - 1)) / len(items)
    card_w = 7.35
    badge_fg = _contrast_on(palette["accent"])

    for idx, text in enumerate(items):
        y = top + idx * (card_h + gap)
        elements.append(
            _shape_el(
                f"{slide_id}-visual-panel-{idx + 1}",
                0.75,
                y,
                card_w,
                card_h,
                shape="roundRect",
                fill_color=palette["surface"],
                z_index=1,
            )
        )
        elements.append(
            _shape_el(
                f"{slide_id}-img-badge-{idx + 1}",
                0.95,
                y + (card_h - 0.42) / 2,
                0.42,
                0.42,
                shape="ellipse",
                fill_color=palette["accent"],
                z_index=2,
            )
        )
        elements.append(
            _text_el(
                f"{slide_id}-img-num-{idx + 1}",
                0.95,
                y + (card_h - 0.42) / 2,
                0.42,
                0.42,
                f"{idx + 1}",
                font_size=12,
                color=badge_fg,
                font_family=display_font,
                bold=True,
                align="center",
                valign="mid",
                z_index=3,
            )
        )
        head, body = _split_heading_body(text)
        display_text = f"{head}：{body}" if head else body
        sz = _fit_font_size(display_text, card_w - 0.9, card_h - 0.22, 14, min_size=11)
        elements.append(
            _text_el(
                f"{slide_id}-img-body-{idx + 1}",
                1.52,
                y + 0.11,
                card_w - 0.92,
                card_h - 0.22,
                display_text,
                font_size=sz,
                color=palette["body"],
                font_family=body_font,
                valign="mid",
                z_index=3,
            )
        )
    return elements


def _render_card_grid(
    slide_id: str,
    title: str,
    subtitle: str,
    bullets: list[str],
    palette: dict[str, str],
    display_font: str,
    body_font: str,
) -> list[dict[str, object]]:
    """Modern 2x2 / 3-col / 3x2 card grid where content lives inside cards."""
    elements, top = _header_elements(
        slide_id, title, subtitle, palette, display_font, body_font
    )
    items = bullets[:6] or [subtitle or "核心要点待补充"]
    count = len(items)
    if count <= 3:
        cols, rows = count, 1
    elif count == 4:
        cols, rows = 2, 2
    else:
        cols, rows = 3, 2

    gap_x = 0.28
    gap_y = 0.28
    card_w = (11.83 - gap_x * (cols - 1)) / cols
    card_h = (6.72 - top - gap_y * (rows - 1)) / rows
    badge_fg = _contrast_on(palette["accent"])

    for idx, text in enumerate(items):
        if count == 5 and idx >= 3:
            # 5 张卡片时：上面 3 张、下面 2 张均分整行，不留右下角空洞。
            row = 1
            col = idx - 3
            cur_card_w = (11.83 - gap_x) / 2
            x = 0.75 + col * (cur_card_w + gap_x)
        else:
            row = idx // cols
            col = idx % cols
            cur_card_w = card_w
            x = 0.75 + col * (cur_card_w + gap_x)
        y = top + row * (card_h + gap_y)
        accent_c = palette["accent"] if idx % 2 == 0 else palette["secondary"]
        elements.append(
            _shape_el(
                f"{slide_id}-visual-panel-{idx + 1}",
                x,
                y,
                cur_card_w,
                card_h,
                shape="roundRect",
                fill_color=palette["surface"],
                stroke_color=accent_c,
                stroke_width=0.75,
                z_index=1,
            )
        )
        elements.append(
            _shape_el(
                f"{slide_id}-card-badge-{idx + 1}",
                x + 0.24,
                y + 0.22,
                0.52,
                0.34,
                shape="roundRect",
                fill_color=accent_c,
                z_index=2,
            )
        )
        elements.append(
            _text_el(
                f"{slide_id}-card-num-{idx + 1}",
                x + 0.24,
                y + 0.22,
                0.52,
                0.34,
                f"{idx + 1:02d}",
                font_size=12,
                color=_contrast_on(accent_c) if idx % 2 else badge_fg,
                font_family=display_font,
                bold=True,
                align="center",
                valign="mid",
                z_index=3,
            )
        )
        head, body = _split_heading_body(text)
        if head:
            h_size = _fit_font_size(head, cur_card_w - 0.48, 0.44, 16, min_size=12)
            b_size = _fit_font_size(
                body, cur_card_w - 0.48, max(0.55, card_h - 1.24), 14, min_size=11
            )
            elements.append(
                _text_el(
                    f"{slide_id}-card-h-{idx + 1}",
                    x + 0.24,
                    y + 0.68,
                    cur_card_w - 0.48,
                    0.44,
                    head,
                    font_size=h_size,
                    color=palette["ink"],
                    font_family=display_font,
                    bold=True,
                    z_index=3,
                )
            )
            elements.append(
                _text_el(
                    f"{slide_id}-card-b-{idx + 1}",
                    x + 0.24,
                    y + 1.16,
                    cur_card_w - 0.48,
                    max(0.5, card_h - 1.32),
                    body,
                    font_size=b_size,
                    color=palette["body"],
                    font_family=body_font,
                    z_index=3,
                )
            )
        else:
            b_size = _fit_font_size(
                body, cur_card_w - 0.48, max(0.75, card_h - 0.85), 15, min_size=11
            )
            elements.append(
                _text_el(
                    f"{slide_id}-card-b-{idx + 1}",
                    x + 0.24,
                    y + 0.72,
                    cur_card_w - 0.48,
                    max(0.7, card_h - 0.9),
                    body,
                    font_size=b_size,
                    color=palette["body"],
                    font_family=body_font,
                    z_index=3,
                )
            )
    return elements


def apply_visual_specs(deck: DeckIR, specs: list[VisualSpec]) -> DeckIR:
    """Materialize semantic visual decisions into real multi-layout slides."""

    by_id = {item.slide_id: item for item in specs}
    slides: list[SlideIR] = []
    theme_names: set[str] = set()
    total = len(deck.slides)

    for index, slide in enumerate(deck.slides):
        spec = by_id.get(slide.id)
        if spec is None:
            slides.append(slide)
            continue
        theme_names.add(spec.theme)
        palette = {
            **THEME_PALETTES.get(spec.theme, THEME_PALETTES["clean_business"]),
            **spec.palette,
        }
        display_font = spec.typography.get("display", "Microsoft YaHei")
        body_font = spec.typography.get("body", "Microsoft YaHei")
        title, subtitle, bullets, page_text, images = _extract_slide_parts(slide)

        if spec.template == "cover" or index == 0:
            elements = _render_styled_cover(
                slide.id, title, subtitle, palette, display_font, body_font, deck.title
            )
        elif spec.template == "section":
            elements = _render_styled_section(
                slide.id, index, title, subtitle, palette, display_font, body_font
            )
        elif spec.template == "two_column" or spec.composition in {
            "comparison_matrix",
            "split_focus",
        }:
            elements = _render_two_column(
                slide.id, title, subtitle, bullets, palette, display_font, body_font
            )
        elif spec.template == "timeline" or spec.composition == "process_flow":
            elements = _render_timeline(
                slide.id, title, subtitle, bullets, palette, display_font, body_font
            )
        elif spec.template == "stat" or spec.composition == "data_story":
            elements = _render_stat_story(
                slide.id, title, subtitle, bullets, palette, display_font, body_font
            )
        elif spec.template == "quote" or spec.composition == "quote_focus":
            elements = _render_quote(
                slide.id, title, subtitle, bullets, palette, display_font, body_font
            )
        elif spec.template == "image_text":
            elements = _render_image_text(
                slide.id, title, subtitle, bullets, palette, display_font, body_font
            )
        else:
            elements = _render_card_grid(
                slide.id, title, subtitle, bullets, palette, display_font, body_font
            )

        if index > 0:
            elements.append(
                _text_el(
                    f"{slide.id}-page",
                    11.85,
                    7.02,
                    1.0,
                    0.28,
                    page_text or f"{index + 1} / {total}",
                    font_size=10,
                    color=palette["muted"],
                    font_family=body_font,
                    align="right",
                    z_index=4,
                )
            )
        elements.extend(images)

        raw = slide.model_dump(mode="json")
        raw["background"] = {"color": palette["background"]}
        raw["elements"] = elements
        from .rich_html import render_rich_slide_html

        rich_html = render_rich_slide_html(
            index=index,
            total=total,
            template=spec.template,
            composition=spec.composition,
            style_family=spec.style_family or spec.theme,
            title=title,
            subtitle=subtitle,
            bullets=bullets,
            palette=palette,
            display_font=display_font,
            body_font=body_font,
            deck_title=deck.title,
        )
        raw.setdefault("metadata", {}).update(
            {
                "theme": spec.theme,
                "composition": spec.composition,
                "visual_motif": spec.visual_motif,
                "style_family": spec.style_family,
                "art_direction": spec.art_direction,
                "layout_engine": "deterministic_visual_v4",
                "rich_html": rich_html,
            }
        )
        slides.append(SlideIR.model_validate(raw))

    theme_name = next(iter(theme_names)) if len(theme_names) == 1 else "mixed"
    primary = THEME_PALETTES.get(theme_name, THEME_PALETTES["clean_business"])
    return DeckIR.model_validate(
        {
            **deck.model_dump(mode="json"),
            "slides": [slide.model_dump(mode="json") for slide in slides],
            "theme": {
                **deck.theme,
                "name": theme_name,
                "accent": primary["accent"],
                "background": primary["background"],
            },
            "metadata": {
                **deck.metadata,
                "visual_specs_applied": True,
                "fallback_layout_engine": "deterministic_visual_v4",
            },
        }
    )


def _select_outline_slide(outline: DeckOutline, target_index: int, total: int) -> OutlineSlide:
    """Accept either a single-slide edit or a full deck with the edited page in place."""

    if len(outline.slides) == 1:
        return outline.slides[0]
    if len(outline.slides) == total:
        return outline.slides[target_index]
    return outline.slides[0]


def _slide_id(current: DeckIR, index: int) -> str:
    if index < len(current.slides):
        return current.slides[index].id
    return f"slide-{index + 1}"


def _build_slide(item: OutlineSlide, slide_id: str, index: int, total: int, *, force_cover: bool) -> SlideIR:
    layout = "cover" if force_cover else item.layout
    title = _clean(item.title) or f"第 {index + 1} 页"
    subtitle = _clean(item.subtitle)
    bullets = [_clean(text) for text in item.bullets if _clean(text)]

    if layout == "cover":
        return _cover_slide(slide_id, title, subtitle, bullets, item.notes)
    if layout == "section":
        return _section_slide(slide_id, title, subtitle, bullets, item.notes, index, total)
    return _content_slide(slide_id, title, subtitle, bullets, item.notes, index, total)


def _cover_slide(slide_id: str, title: str, subtitle: str, bullets: list[str], notes: str | None) -> SlideIR:
    title_size = 42 if len(title) <= 18 else 34 if len(title) <= 30 else 28
    lead = subtitle or " · ".join(bullets[:2])
    elements = [
        ShapeElement(
            id=f"{slide_id}-accent",
            shape="roundRect",
            frame={"x": 1.0, "y": 2.05, "w": 1.15, "h": 0.09},
            fill={"color": ACCENT},
            stroke=None,
            z_index=1,
        ),
        TextElement(
            id=f"{slide_id}-title",
            frame={"x": 1.0, "y": 2.4, "w": 11.2, "h": 1.45},
            text=title,
            style={"font_size": title_size, "bold": True, "color": DARK_TEXT, "valign": "mid"},
            z_index=3,
        ),
    ]
    if lead:
        elements.append(
            TextElement(
                id=f"{slide_id}-subtitle",
                frame={"x": 1.0, "y": 4.05, "w": 10.8, "h": 0.85},
                text=lead,
                style={"font_size": 18, "color": DARK_MUTED},
                z_index=2,
            )
        )
    return SlideIR(
        id=slide_id,
        width=CANVAS_WIDTH,
        height=CANVAS_HEIGHT,
        background={"color": DARK_BG},
        elements=elements,
        notes=notes,
    )


def _content_slide(
    slide_id: str,
    title: str,
    subtitle: str,
    bullets: list[str],
    notes: str | None,
    index: int,
    total: int,
) -> SlideIR:
    title_size = 28 if len(title) <= 24 else 24
    elements: list[TextElement | ShapeElement] = [
        TextElement(
            id=f"{slide_id}-title",
            frame={"x": 0.95, "y": 0.62, "w": 11.4, "h": 0.9},
            text=title,
            style={"font_size": title_size, "bold": True, "color": INK},
            z_index=3,
        ),
        ShapeElement(
            id=f"{slide_id}-accent",
            shape="roundRect",
            frame={"x": 0.98, "y": 1.62, "w": 0.9, "h": 0.06},
            fill={"color": ACCENT},
            stroke=None,
            z_index=1,
        ),
    ]
    body_start = 2.5 if subtitle else 2.05
    if subtitle:
        elements.append(
            TextElement(
                id=f"{slide_id}-lead",
                frame={"x": 1.0, "y": 1.9, "w": 11.2, "h": 0.5},
                text=subtitle,
                style={"font_size": 15, "color": MUTED},
                z_index=2,
            )
        )
    visible_bullets = bullets[:5 if subtitle else 6]
    if visible_bullets:
        for offset, bullet in enumerate(visible_bullets):
            elements.append(
                TextElement(
                    id=f"{slide_id}-bullet-{offset + 1}",
                    frame={"x": 1.0, "y": body_start + offset * 0.78, "w": 11.2, "h": 0.62},
                    text=f"•  {bullet}",
                    style={"font_size": 18, "color": BODY, "valign": "mid"},
                    z_index=2,
                )
            )
    else:
        elements.append(
            TextElement(
                id=f"{slide_id}-body",
                frame={"x": 1.0, "y": body_start, "w": 11.2, "h": 0.8},
                text=subtitle or "内容待补充",
                style={"font_size": 18, "color": BODY},
                z_index=2,
            )
        )
    elements.append(_page_number(slide_id, index, total))
    return SlideIR(
        id=slide_id,
        width=CANVAS_WIDTH,
        height=CANVAS_HEIGHT,
        background={"color": "#FFFFFF"},
        elements=elements,
        notes=notes,
    )


def _section_slide(
    slide_id: str,
    title: str,
    subtitle: str,
    bullets: list[str],
    notes: str | None,
    index: int,
    total: int,
) -> SlideIR:
    title_size = 36 if len(title) <= 20 else 30
    lead = subtitle or " · ".join(bullets[:2])
    elements: list[TextElement | ShapeElement] = [
        TextElement(
            id=f"{slide_id}-title",
            frame={"x": 1.0, "y": 2.6, "w": 11.3, "h": 1.15},
            text=title,
            style={"font_size": title_size, "bold": True, "color": INK, "align": "center", "valign": "mid"},
            z_index=3,
        ),
        ShapeElement(
            id=f"{slide_id}-accent",
            shape="roundRect",
            frame={"x": 6.1, "y": 3.95, "w": 1.15, "h": 0.08},
            fill={"color": ACCENT},
            stroke=None,
            z_index=1,
        ),
    ]
    if lead:
        elements.append(
            TextElement(
                id=f"{slide_id}-subtitle",
                frame={"x": 1.0, "y": 4.25, "w": 11.3, "h": 0.8},
                text=lead,
                style={"font_size": 18, "color": MUTED, "align": "center"},
                z_index=2,
            )
        )
    elements.append(_page_number(slide_id, index, total))
    return SlideIR(
        id=slide_id,
        width=CANVAS_WIDTH,
        height=CANVAS_HEIGHT,
        background={"color": SECTION_BG},
        elements=elements,
        notes=notes,
    )


def _page_number(slide_id: str, index: int, total: int) -> TextElement:
    return TextElement(
        id=f"{slide_id}-page",
        frame={"x": 11.85, "y": 7.02, "w": 1.0, "h": 0.28},
        text=f"{index + 1} / {total}",
        style={"font_size": 10, "color": "#94A3B8", "align": "right"},
        z_index=4,
    )


def _clean(value: object) -> str:
    return " ".join(str(value).split()) if value is not None else ""
