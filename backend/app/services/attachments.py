"""Attachment storage helpers and best-effort text extraction."""

from __future__ import annotations

import logging
import re
from pathlib import Path

from docx import Document
from pypdf import PdfReader
from pptx import Presentation

logger = logging.getLogger(__name__)

ALLOWED_EXTENSIONS = {
    ".txt",
    ".md",
    ".markdown",
    ".csv",
    ".json",
    ".pdf",
    ".docx",
    ".pptx",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
}

_TEXT_EXTENSIONS = {".txt", ".md", ".markdown", ".csv", ".json"}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}


def is_image_path(path: Path) -> bool:
    return path.suffix.lower() in IMAGE_EXTENSIONS


def sanitize_filename(name: str) -> str:
    # 先按两种分隔符取最后一段，再替换 Windows 保留字符；
    # 不能直接用 Path(name).name，否则 "a:b?.txt" 会被 Windows 当成盘符路径。
    base = str(name or "attachment").replace("\\", "/").rsplit("/", 1)[-1]
    base = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", base).strip(" .")
    return base[:200] or "attachment"


def extract_text(path: Path, *, max_chars: int = 20000) -> str:
    """Return extracted plain text. Parsing failures degrade to an empty string."""

    suffix = path.suffix.lower()
    try:
        if suffix in _TEXT_EXTENSIONS:
            text = _decode(path.read_bytes())
        elif suffix == ".pdf":
            text = _extract_pdf(path)
        elif suffix == ".docx":
            text = _extract_docx(path)
        elif suffix == ".pptx":
            text = _extract_pptx(path)
        else:
            text = ""
    except Exception:
        logger.exception("Failed to extract text from %s", path)
        return ""
    return text.strip()[:max_chars]


def preview_text(text: str, *, limit: int = 200) -> str:
    normalized = " ".join(text.split())
    return normalized[:limit]


def _decode(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _extract_pdf(path: Path) -> str:
    reader = PdfReader(str(path))
    pages: list[str] = []
    for page in reader.pages:
        pages.append(page.extract_text() or "")
    return "\n".join(pages)


def _extract_docx(path: Path) -> str:
    document = Document(str(path))
    parts = [paragraph.text.strip() for paragraph in document.paragraphs if paragraph.text.strip()]
    for table in document.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells]
            if any(cells):
                parts.append(" | ".join(cells))
    return "\n".join(parts)


def _extract_pptx(path: Path) -> str:
    presentation = Presentation(str(path))
    parts: list[str] = []
    for index, slide in enumerate(presentation.slides, start=1):
        lines: list[str] = []
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False):
                text = shape.text_frame.text.strip()
                if text:
                    lines.append(text)
            if getattr(shape, "has_table", False):
                for row in shape.table.rows:
                    cells = [cell.text.strip() for cell in row.cells]
                    if any(cells):
                        lines.append(" | ".join(cells))
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                lines.append(f"[备注] {notes}")
        if lines:
            parts.append(f"第 {index} 页：\n" + "\n".join(lines))
    return "\n\n".join(parts)
