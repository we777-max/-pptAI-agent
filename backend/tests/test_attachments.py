from __future__ import annotations

import asyncio
import io
from pathlib import Path

import pytest
from docx import Document
from fastapi import HTTPException, UploadFile
from pptx import Presentation
from pptx.util import Inches

from app.api.routes import upload_attachment
from app.models import Attachment
from app.services.attachments import extract_text, preview_text, sanitize_filename


def test_sanitize_filename_blocks_path_traversal_and_reserved_characters():
    assert sanitize_filename("../../evil.txt") == "evil.txt"
    assert sanitize_filename('a:b?.txt') == "a_b_.txt"
    assert sanitize_filename("...") == "attachment"


def test_extract_text_from_plain_text_and_json(tmp_path: Path):
    text_path = tmp_path / "brief.txt"
    text_path.write_text("季度目标：增长 20%", encoding="utf-8")
    json_path = tmp_path / "metrics.json"
    json_path.write_text('{"revenue": 120}', encoding="utf-8")

    assert extract_text(text_path) == "季度目标：增长 20%"
    assert extract_text(json_path) == '{"revenue": 120}'


def test_extract_text_truncates_to_max_chars(tmp_path: Path):
    path = tmp_path / "long.md"
    path.write_text("abcdef", encoding="utf-8")

    assert extract_text(path, max_chars=3) == "abc"


def test_extract_text_from_docx(tmp_path: Path):
    path = tmp_path / "brief.docx"
    document = Document()
    document.add_paragraph("季度目标：增长 20%")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "指标"
    table.cell(0, 1).text = "目标"
    document.save(path)

    text = extract_text(path)

    assert "季度目标：增长 20%" in text
    assert "指标 | 目标" in text


def test_extract_text_from_pptx_includes_notes(tmp_path: Path):
    path = tmp_path / "source.pptx"
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    box = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(4), Inches(1))
    box.text_frame.text = "第一页内容"
    slide.notes_slide.notes_text_frame.text = "演讲备注"
    presentation.save(path)

    text = extract_text(path)

    assert "第 1 页" in text
    assert "第一页内容" in text
    assert "[备注] 演讲备注" in text


def test_upload_attachment_parses_and_persists(db_session, test_settings):
    upload = UploadFile(file=io.BytesIO("季度目标：增长 20%".encode()), filename="brief.txt")

    result = asyncio.run(upload_attachment(file=upload, session=db_session, settings=test_settings))

    assert result.name == "brief.txt"
    assert result.preview == "季度目标：增长 20%"
    row = db_session.get(Attachment, result.id)
    assert row is not None
    assert row.parsed_text == "季度目标：增长 20%"
    assert Path(row.storage_path).is_file()
    assert Path(row.storage_path).parent == Path(test_settings.output_dir) / "attachments"


def test_upload_attachment_rejects_unsupported_extension(db_session, test_settings):
    upload = UploadFile(file=io.BytesIO(b"binary"), filename="malware.exe")

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(upload_attachment(file=upload, session=db_session, settings=test_settings))

    assert exc_info.value.status_code == 415


def test_upload_attachment_rejects_empty_file(db_session, test_settings):
    upload = UploadFile(file=io.BytesIO(b""), filename="empty.txt")

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(upload_attachment(file=upload, session=db_session, settings=test_settings))

    assert exc_info.value.status_code == 422


def test_upload_attachment_rejects_oversized_file(db_session, test_settings):
    settings = test_settings.model_copy(update={"attachment_max_bytes": 4})
    upload = UploadFile(file=io.BytesIO(b"12345"), filename="big.txt")

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(upload_attachment(file=upload, session=db_session, settings=settings))

    assert exc_info.value.status_code == 413


def test_preview_text_collapses_whitespace():
    assert preview_text("第一行\n第二行\n\n第三行", limit=20) == "第一行 第二行 第三行"
