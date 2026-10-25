"""Cinematic export preset: inject slide transitions and kiosk auto-loop into a
rendered PPTX.

python-pptx has no API for transitions/auto-advance, so we rewrite the OOXML
parts directly: each slide gets a ``<p:transition>`` and presProps.xml gets a
looping kiosk show configuration. Idempotent — parts that already contain the
elements are left untouched.
"""

from __future__ import annotations

import zipfile
from pathlib import Path

from ..config import Settings

_TRANSITIONS = {
    "fade": "<p:fade/>",
    "push": '<p:push dir="u"/>',
    "wipe": '<p:wipe dir="d"/>',
}


def _transition_xml(settings: Settings) -> str:
    style = (settings.pptx_transition or "off").lower()
    advance_ms = max(0, settings.pptx_auto_advance_seconds) * 1000
    if style in _TRANSITIONS:
        attributes = ' advClick="1"'
        if advance_ms:
            attributes += f' advTm="{advance_ms}"'
        return f'<p:transition spd="med"{attributes}>{_TRANSITIONS[style]}</p:transition>'
    if advance_ms:
        return f'<p:transition spd="med" advClick="1" advTm="{advance_ms}"/>'
    return ""


def _show_pr_xml() -> str:
    # 展台模式 = 循环播放 + 按排练计时自动换片；正常打开也不影响手动翻页。
    return '<p:showPr loop="1"><p:kiosk/></p:showPr>'


def apply_cinematic_settings(path: Path, settings: Settings) -> None:
    """Rewrite the PPTX in place with transitions and loop settings."""
    transition_xml = _transition_xml(settings)
    if not transition_xml and not settings.pptx_loop_show:
        return
    tmp_path = path.with_name(path.name + ".cinematic-tmp")
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(
        tmp_path, "w", zipfile.ZIP_DEFLATED
    ) as target:
        for item in source.infolist():
            data = source.read(item.filename)
            if transition_xml and item.filename.startswith("ppt/slides/slide") and item.filename.endswith(".xml"):
                text = data.decode("utf-8")
                if "<p:transition" not in text:
                    # transition 按 schema 必须位于 </p:sld> 前（clrMapOvr 之后）。
                    text = text.replace("</p:sld>", f"{transition_xml}</p:sld>")
                    data = text.encode("utf-8")
            elif settings.pptx_loop_show and item.filename == "ppt/presProps.xml":
                text = data.decode("utf-8")
                if "<p:showPr" not in text and "<p:presentationPr" in text:
                    if "<p:extLst" in text:
                        text = text.replace("<p:extLst", f"{_show_pr_xml()}<p:extLst", 1)
                    else:
                        text = text.replace(
                            "</p:presentationPr>", f"{_show_pr_xml()}</p:presentationPr>"
                        )
                    data = text.encode("utf-8")
            target.writestr(item, data)
    tmp_path.replace(path)
