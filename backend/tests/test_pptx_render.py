from __future__ import annotations

import base64
import io
from pathlib import Path

from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.util import Inches

from app.render.pptx import render_deck_to_pptx
from app.services.renderer_client import RendererClient
from app.slide_ir import DeckIR
from app.config import Settings


def image_data_uri(width: int = 160, height: int = 90, color: str = "#EF4444") -> str:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def sample_deck() -> DeckIR:
    return DeckIR.model_validate(
        {
            "deck_id": "deck-render",
            "title": "渲染测试",
            "slides": [
                {
                    "id": "s1",
                    "width": 13.333,
                    "height": 7.5,
                    "background": {"color": "#101828"},
                    "elements": [
                        {
                            "type": "text",
                            "id": "t1",
                            "frame": {"x": 1, "y": 1, "w": 8, "h": 1.2},
                            "text": "标题\n第二行",
                            "style": {"font_size": 32, "bold": True, "color": "#FFFFFF"},
                        },
                        {
                            "type": "shape",
                            "id": "shape1",
                            "shape": "roundRect",
                            "frame": {"x": 1, "y": 3, "w": 2.5, "h": 1},
                            "fill": {"color": "#6D5DFC", "transparency": 20},
                            "stroke": {"color": "#FFFFFF", "width": 1},
                            "rotation": 15,
                        },
                        {
                            "type": "image",
                            "id": "img1",
                            "frame": {"x": 8, "y": 2, "w": 4, "h": 3},
                            "src": image_data_uri(),
                            "fit": "cover",
                        },
                    ],
                    "notes": "演讲备注",
                },
                {
                    "id": "s2",
                    "width": 13.333,
                    "height": 7.5,
                    "background": {"color": "#FFFFFF", "image": image_data_uri(320, 180, "#3B82F6"), "fit": "cover"},
                    "elements": [
                        {
                            "type": "text",
                            "id": "t2",
                            "frame": {"x": 1, "y": 1, "w": 5, "h": 1},
                            "text": "第二页",
                        }
                    ],
                },
            ],
        }
    )


def test_render_deck_to_pptx_creates_real_presentation(tmp_path: Path):
    output = tmp_path / "deck.pptx"

    count = render_deck_to_pptx(sample_deck(), output)

    assert count == 2
    assert output.is_file()
    assert output.stat().st_size > 5000

    presentation = Presentation(str(output))
    assert len(presentation.slides) == 2
    assert presentation.slide_width == Inches(13.333)
    assert presentation.slide_height == Inches(7.5)

    first = presentation.slides[0]
    assert first.background.fill.fore_color.rgb == RGBColor.from_string("101828")
    texts = [shape.text_frame.text for shape in first.shapes if getattr(shape, "has_text_frame", False)]
    assert any("标题" in text for text in texts)
    assert any(getattr(shape, "shape_type", None) == MSO_SHAPE_TYPE.PICTURE for shape in first.shapes)
    assert first.notes_slide.notes_text_frame.text == "演讲备注"

    second = presentation.slides[1]
    assert second.background.fill.fore_color.rgb == RGBColor.from_string("FFFFFF")
    assert any(getattr(shape, "shape_type", None) == MSO_SHAPE_TYPE.PICTURE for shape in second.shapes)


def test_missing_image_is_skipped_without_failing_the_deck(tmp_path: Path):
    deck = DeckIR.model_validate(
        {
            "deck_id": "deck-missing-image",
            "title": "缺图",
            "slides": [
                {
                    "id": "s1",
                    "elements": [
                        {
                            "type": "text",
                            "id": "t1",
                            "frame": {"x": 1, "y": 1, "w": 5, "h": 1},
                            "text": "仍然可渲染",
                        },
                        {
                            "type": "image",
                            "id": "missing",
                            "frame": {"x": 1, "y": 3, "w": 3, "h": 2},
                            "src": str(tmp_path / "does-not-exist.png"),
                        },
                    ],
                }
            ],
        }
    )

    output = tmp_path / "missing.pptx"
    assert render_deck_to_pptx(deck, output) == 1

    presentation = Presentation(str(output))
    texts = [
        shape.text_frame.text
        for shape in presentation.slides[0].shapes
        if getattr(shape, "has_text_frame", False)
    ]
    assert "仍然可渲染" in texts


def test_local_renderer_client_writes_pptx(tmp_path: Path):
    settings = Settings(
        _env_file=None,
        renderer_url="local://renderer",
        output_dir=str(tmp_path),
    )

    result = RendererClient(settings).render(sample_deck(), "job-1")

    assert result.slide_count == 2
    assert Path(result.output_path) == tmp_path / "job-1.pptx"
    assert Path(result.output_path).suffix == ".pptx"
    assert len(Presentation(result.output_path).slides) == 2
