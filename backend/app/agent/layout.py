from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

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
