from __future__ import annotations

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
}


def apply_visual_specs(deck: DeckIR, specs: list[VisualSpec]) -> DeckIR:
    """Materialize semantic visual decisions in the deterministic renderer.

    The creative sidecar remains the richer path, but fallback output must still
    honor palette, composition and rhythm instead of collapsing to a white template.
    """

    by_id = {item.slide_id: item for item in specs}
    slides: list[SlideIR] = []
    theme_names: set[str] = set()
    for slide in deck.slides:
        spec = by_id.get(slide.id)
        if spec is None:
            slides.append(slide)
            continue
        theme_names.add(spec.theme)
        palette = {
            **THEME_PALETTES.get(spec.theme, THEME_PALETTES["clean_business"]),
            **spec.palette,
        }
        raw = slide.model_dump(mode="json")
        raw["background"] = {"color": palette["background"]}
        elements = raw["elements"]
        for element in elements:
            element_id = str(element.get("id", ""))
            if element.get("type") == "text":
                style = element.setdefault("style", {})
                if element_id.endswith("-title"):
                    style["color"] = palette["ink"]
                    style["font_family"] = spec.typography.get(
                        "display", style.get("font_family", "Microsoft YaHei")
                    )
                elif element_id.endswith("-page"):
                    style["color"] = palette["muted"]
                else:
                    style["color"] = palette["body"]
                    style["font_family"] = spec.typography.get(
                        "body", style.get("font_family", "Microsoft YaHei")
                    )
            elif element.get("type") == "shape" and element_id.endswith("-accent"):
                element["fill"] = {"color": palette["accent"]}

        if spec.composition in {
            "split_focus",
            "hero_visual",
            "data_story",
            "asymmetric_grid",
            "cinematic",
            "comparison_matrix",
            "radial_map",
        }:
            for element in elements:
                if element.get("type") != "text":
                    continue
                element_id = str(element.get("id", ""))
                if element_id.endswith("-page"):
                    continue
                frame = element.get("frame", {})
                if float(frame.get("x", 0)) < 8.0:
                    frame["w"] = min(float(frame.get("w", 1)), 6.85)

        raw["elements"] = _composition_decorations(slide.id, spec, palette) + elements
        raw.setdefault("metadata", {}).update(
            {
                "theme": spec.theme,
                "composition": spec.composition,
                "visual_motif": spec.visual_motif,
                "style_family": spec.style_family,
                "art_direction": spec.art_direction,
                "layout_engine": "deterministic_visual_v3",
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
                "fallback_layout_engine": "deterministic_visual_v3",
            },
        }
    )


def _composition_decorations(
    slide_id: str, spec: VisualSpec, palette: dict[str, str]
) -> list[dict[str, object]]:
    """Create restrained, editable vector elements for each composition family."""

    accent = palette["accent"]
    secondary = palette["secondary"]
    surface = palette["surface"]
    common: list[dict[str, object]] = [
        {
            "type": "shape",
            "id": f"{slide_id}-visual-rail",
            "frame": {"x": 0.34, "y": 0.52, "w": 0.08, "h": 6.45},
            "shape": "roundRect",
            "fill": {"color": accent, "transparency": 12},
            "stroke": None,
            "z_index": 0,
        }
    ]
    if spec.composition == "minimal_statement":
        return common + [
            {
                "type": "shape",
                "id": f"{slide_id}-visual-orbit-large",
                "frame": {"x": 9.55, "y": 0.58, "w": 2.85, "h": 2.85},
                "shape": "ellipse",
                "fill": {"color": accent, "transparency": 70},
                "stroke": {"color": accent, "width": 1.5},
                "z_index": 0,
            },
            {
                "type": "shape",
                "id": f"{slide_id}-visual-seal",
                "frame": {"x": 10.72, "y": 4.9, "w": 1.15, "h": 1.15},
                "shape": "ellipse",
                "fill": {"color": secondary, "transparency": 18},
                "stroke": None,
                "z_index": 0,
            },
        ]
    if spec.composition in {"split_focus", "editorial"}:
        return common + [
            {
                "type": "shape",
                "id": f"{slide_id}-visual-panel",
                "frame": {"x": 8.45, "y": 1.35, "w": 4.15, "h": 4.95},
                "shape": "roundRect",
                "fill": {"color": surface, "transparency": 4},
                "stroke": {"color": accent, "width": 1.0},
                "z_index": 0,
            },
            {
                "type": "shape",
                "id": f"{slide_id}-visual-panel-mark",
                "frame": {"x": 8.84, "y": 1.82, "w": 1.22, "h": 0.12},
                "shape": "roundRect",
                "fill": {"color": secondary},
                "stroke": None,
                "z_index": 0,
            },
        ]
    if spec.composition == "hero_visual":
        return common + [
            {
                "type": "shape",
                "id": f"{slide_id}-visual-hero",
                "frame": {"x": 8.32, "y": 1.28, "w": 4.35, "h": 4.35},
                "shape": "ellipse",
                "fill": {"color": accent, "transparency": 18},
                "stroke": None,
                "z_index": 0,
            },
            {
                "type": "shape",
                "id": f"{slide_id}-visual-hero-secondary",
                "frame": {"x": 9.66, "y": 2.7, "w": 2.85, "h": 2.85},
                "shape": "ellipse",
                "fill": {"color": secondary, "transparency": 36},
                "stroke": {"color": secondary, "width": 1.0},
                "z_index": 0,
            },
        ]
    if spec.composition == "data_story":
        bars: list[dict[str, object]] = []
        for index, height in enumerate((1.65, 2.75, 3.85)):
            bars.append(
                {
                    "type": "shape",
                    "id": f"{slide_id}-visual-bar-{index + 1}",
                    "frame": {
                        "x": 8.55 + index * 1.22,
                        "y": 6.0 - height,
                        "w": 0.82,
                        "h": height,
                    },
                    "shape": "roundRect",
                    "fill": {
                        "color": accent if index != 1 else secondary,
                        "transparency": 10 + index * 10,
                    },
                    "stroke": None,
                    "z_index": 0,
                }
            )
        return common + bars
    if spec.composition == "process_flow":
        nodes: list[dict[str, object]] = [
            {
                "type": "shape",
                "id": f"{slide_id}-visual-process-line",
                "frame": {"x": 7.75, "y": 4.22, "w": 4.55, "h": 0.03},
                "shape": "line",
                "fill": None,
                "stroke": {"color": accent, "width": 2.0},
                "z_index": 0,
            }
        ]
        for index in range(4):
            nodes.append(
                {
                    "type": "shape",
                    "id": f"{slide_id}-visual-process-node-{index + 1}",
                    "frame": {"x": 7.72 + index * 1.48, "y": 3.89, "w": 0.68, "h": 0.68},
                    "shape": "ellipse",
                    "fill": {"color": secondary if index % 2 else accent},
                    "stroke": {"color": palette["background"], "width": 2.0},
                    "z_index": 0,
                }
            )
        return common + nodes
    if spec.composition == "asymmetric_grid":
        return common + [
            {
                "type": "shape",
                "id": f"{slide_id}-visual-grid-main",
                "frame": {"x": 8.05, "y": 0.9, "w": 4.55, "h": 3.55},
                "shape": "roundRect",
                "fill": {"color": surface, "transparency": 2},
                "stroke": {"color": accent, "width": 1.0},
                "z_index": 0,
            },
            {
                "type": "shape",
                "id": f"{slide_id}-visual-grid-small-a",
                "frame": {"x": 7.55, "y": 4.72, "w": 2.15, "h": 1.42},
                "shape": "roundRect",
                "fill": {"color": accent, "transparency": 18},
                "stroke": None,
                "z_index": 0,
            },
            {
                "type": "shape",
                "id": f"{slide_id}-visual-grid-small-b",
                "frame": {"x": 9.98, "y": 4.48, "w": 2.62, "h": 1.9},
                "shape": "roundRect",
                "fill": {"color": secondary, "transparency": 24},
                "stroke": None,
                "z_index": 0,
            },
        ]
    if spec.composition == "cinematic":
        return common + [
            {
                "type": "shape",
                "id": f"{slide_id}-visual-cinema-top",
                "frame": {"x": 0.0, "y": 0.0, "w": 13.333, "h": 0.18},
                "shape": "rect",
                "fill": {"color": accent},
                "stroke": None,
                "z_index": 0,
            },
            {
                "type": "shape",
                "id": f"{slide_id}-visual-cinema-field",
                "frame": {"x": 8.75, "y": 0.18, "w": 4.58, "h": 7.32},
                "shape": "rect",
                "fill": {"color": surface, "transparency": 2},
                "stroke": None,
                "z_index": 0,
            },
            {
                "type": "shape",
                "id": f"{slide_id}-visual-cinema-mark",
                "frame": {"x": 8.28, "y": 5.7, "w": 1.28, "h": 1.28},
                "shape": "ellipse",
                "fill": {"color": secondary, "transparency": 12},
                "stroke": None,
                "z_index": 0,
            },
        ]
    if spec.composition == "comparison_matrix":
        return common + [
            {
                "type": "shape",
                "id": f"{slide_id}-visual-compare-left",
                "frame": {"x": 7.45, "y": 1.4, "w": 2.42, "h": 4.65},
                "shape": "roundRect",
                "fill": {"color": surface, "transparency": 0},
                "stroke": {"color": accent, "width": 1.0},
                "z_index": 0,
            },
            {
                "type": "shape",
                "id": f"{slide_id}-visual-compare-right",
                "frame": {"x": 10.08, "y": 1.05, "w": 2.42, "h": 5.0},
                "shape": "roundRect",
                "fill": {"color": secondary, "transparency": 22},
                "stroke": None,
                "z_index": 0,
            },
        ]
    if spec.composition == "radial_map":
        rings: list[dict[str, object]] = []
        for index, size in enumerate((3.9, 2.65, 1.3)):
            rings.append(
                {
                    "type": "shape",
                    "id": f"{slide_id}-visual-ring-{index + 1}",
                    "frame": {
                        "x": 10.0 - size / 2,
                        "y": 3.65 - size / 2,
                        "w": size,
                        "h": size,
                    },
                    "shape": "ellipse",
                    "fill": {
                        "color": accent if index != 1 else secondary,
                        "transparency": 78 - index * 22,
                    },
                    "stroke": {"color": accent, "width": 1.0},
                    "z_index": 0,
                }
            )
        return common + rings
    if spec.composition == "quote_focus":
        return common + [
            {
                "type": "shape",
                "id": f"{slide_id}-visual-quote-line",
                "frame": {"x": 7.45, "y": 1.42, "w": 0.15, "h": 4.75},
                "shape": "roundRect",
                "fill": {"color": accent},
                "stroke": None,
                "z_index": 0,
            },
            {
                "type": "shape",
                "id": f"{slide_id}-visual-quote-orbit",
                "frame": {"x": 9.0, "y": 1.05, "w": 3.25, "h": 3.25},
                "shape": "ellipse",
                "fill": {"color": secondary, "transparency": 68},
                "stroke": {"color": secondary, "width": 1.0},
                "z_index": 0,
            },
        ]
    return common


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
