from __future__ import annotations

import json
from pathlib import Path

from pptx import Presentation


ROOT = Path(__file__).resolve().parents[1] / "data" / "pptagent" / "comparison"
FILES = {
    "A_codex": ROOT / "A_codex_ai_chip_launch.pptx",
    "B_agent_ppt_master": ROOT / "B_agent_ppt_master_ai_chip_launch.pptx",
}


def analyze(path: Path) -> dict:
    presentation = Presentation(path)
    slides = []
    for index, slide in enumerate(presentation.slides, start=1):
        texts = [shape.text.strip() for shape in slide.shapes if getattr(shape, "has_text_frame", False) and shape.text.strip()]
        pictures = sum(1 for shape in slide.shapes if shape.shape_type == 13)
        slides.append(
            {
                "page": index,
                "shapes": len(slide.shapes),
                "text_shapes": len(texts),
                "text_chars": sum(len(value) for value in texts),
                "pictures": pictures,
                "likely_blank": len(slide.shapes) < 2 or sum(len(value) for value in texts) < 12,
            }
        )
    return {
        "file": str(path),
        "bytes": path.stat().st_size,
        "slide_count": len(slides),
        "total_shapes": sum(slide["shapes"] for slide in slides),
        "total_text_chars": sum(slide["text_chars"] for slide in slides),
        "likely_blank_pages": [slide["page"] for slide in slides if slide["likely_blank"]],
        "slides": slides,
    }


if __name__ == "__main__":
    print(json.dumps({name: analyze(path) for name, path in FILES.items()}, ensure_ascii=False, indent=2))
