from __future__ import annotations

import zipfile

from app.config import Settings
from app.render.cinematic import apply_cinematic_settings
from app.slide_ir import DeckIR


def _render_sample(tmp_path):
    from pptx import Presentation

    path = tmp_path / "sample.pptx"
    presentation = Presentation()
    for _ in range(2):
        presentation.slides.add_slide(presentation.slide_layouts[6])
    presentation.save(path)
    return path


def test_transitions_and_loop_injected(tmp_path):
    path = _render_sample(tmp_path)
    settings = Settings(
        _env_file=None,
        pptx_transition="fade",
        pptx_auto_advance_seconds=5,
        pptx_loop_show=True,
    )
    apply_cinematic_settings(path, settings)
    with zipfile.ZipFile(path) as archive:
        slide_xml = archive.read("ppt/slides/slide1.xml").decode()
        pres_props = archive.read("ppt/presProps.xml").decode()
    assert '<p:transition spd="med" advClick="1" advTm="5000"><p:fade/></p:transition>' in slide_xml
    assert '<p:showPr loop="1"><p:kiosk/></p:showPr>' in pres_props


def test_push_transition_without_loop(tmp_path):
    path = _render_sample(tmp_path)
    settings = Settings(
        _env_file=None,
        pptx_transition="push",
        pptx_auto_advance_seconds=0,
        pptx_loop_show=False,
    )
    apply_cinematic_settings(path, settings)
    with zipfile.ZipFile(path) as archive:
        slide_xml = archive.read("ppt/slides/slide2.xml").decode()
        pres_props = archive.read("ppt/presProps.xml").decode()
    assert '<p:transition spd="med" advClick="1"><p:push dir="u"/></p:transition>' in slide_xml
    assert "advTm" not in slide_xml
    assert "<p:showPr" not in pres_props


def test_off_settings_leave_file_untouched(tmp_path):
    path = _render_sample(tmp_path)
    before = path.read_bytes()
    settings = Settings(
        _env_file=None,
        pptx_transition="off",
        pptx_auto_advance_seconds=0,
        pptx_loop_show=False,
    )
    apply_cinematic_settings(path, settings)
    assert path.read_bytes() == before


def test_render_deck_to_pptx_applies_cinematic(tmp_path, monkeypatch):
    from app.render.pptx import render_deck_to_pptx

    deck = DeckIR.model_validate(
        {
            "deck_id": "cinematic",
            "title": "转场测试",
            "slides": [{"id": "slide-1", "elements": []}],
        }
    )
    output = tmp_path / "out.pptx"
    render_deck_to_pptx(deck, output)
    with zipfile.ZipFile(output) as archive:
        slide_xml = archive.read("ppt/slides/slide1.xml").decode()
    assert "<p:transition" in slide_xml
