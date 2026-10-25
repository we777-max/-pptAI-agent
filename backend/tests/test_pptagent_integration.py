from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import httpx
import pytest

from app.agent.creative_html import UnsafeCreativeHtml, normalize_creative_html
from app.agent.provider import AgentRequest, MockAgentProvider
from app.config import Settings
from app.content_ir import ContentBlock, CreativeSlideSource, SlideContent, VisualSpec
from app.integrations.pptagent import PptAgentClient, PptAgentError
from app.slide_ir import DeckIR, SlideIR, TextElement


def _deck() -> DeckIR:
    return DeckIR(
        deck_id="deck-1",
        title="测试",
        slides=[
            SlideIR(
                id="slide-1",
                elements=[
                    TextElement(
                        id="old-1",
                        frame={"x": 1, "y": 1, "w": 4, "h": 1},
                        text="旧第一页",
                    )
                ],
            ),
            SlideIR(
                id="slide-2",
                elements=[
                    TextElement(
                        id="old-2",
                        frame={"x": 1, "y": 1, "w": 4, "h": 1},
                        text="旧第二页",
                    )
                ],
            ),
        ],
    )


def _layout_response(
    slide_id: str = "slide-1",
    *,
    high_fidelity: bool = False,
) -> dict:
    response = {
        "ok": True,
        "slides": [
            {
                "id": slide_id,
                "width": 1280,
                "height": 720,
                "background": "#F7F8FC",
                "elements": [
                    {
                        "type": "shape",
                        "id": "card",
                        "frame": {"x": 64, "y": 72, "w": 500, "h": 240},
                        "shape": "roundRect",
                        "fill": {"color": "#FFFFFF", "transparency": 0},
                        "stroke": {"enabled": True, "color": "#E5E7EB", "width": 1},
                    },
                    {
                        "type": "text",
                        "id": "title",
                        "frame": {"x": 80, "y": 92, "w": 460, "h": 90},
                        "text": "浏览器计算后的标题",
                        "style": {
                            "font_family": "Arial",
                            "font_size": 32,
                            "color": "#111827",
                            "bold": True,
                            "align": "left",
                            "valign": "top",
                        },
                    },
                ],
            }
        ],
    }
    if high_fidelity:
        response.update(
            {
                "artifact_url": "/v1/jobs/run-hf/artifact",
                "artifact_mode": "high_fidelity_hybrid",
                "render_urls": ["/v1/jobs/run-hf/render/slide01.jpg"],
            }
        )
    return response


def _source(slide_id: str = "slide-1") -> CreativeSlideSource:
    return CreativeSlideSource(
        slide_id=slide_id,
        html=(
            '<html><body><h1 data-ppt-element="text" '
            'data-ppt-id="title">标题</h1></body></html>'
        ),
    )


def test_creative_html_rejects_active_content_and_remote_resources():
    with pytest.raises(UnsafeCreativeHtml):
        normalize_creative_html(
            '<script>alert(1)</script><p data-ppt-element="text">x</p>'
        )
    with pytest.raises(UnsafeCreativeHtml):
        normalize_creative_html(
            '<img data-ppt-element="image" src="https://example.com/a.png">'
        )


def test_creative_html_rejects_visually_blank_slide():
    with pytest.raises(UnsafeCreativeHtml, match="visually sparse"):
        normalize_creative_html(
            '<html><body><div data-ppt-element="shape" data-ppt-id="bg"></div></body></html>'
        )


def test_creative_html_accepts_content_rich_editable_slide():
    html = (
        '<html><body><h1 data-ppt-element="text" data-ppt-id="title">端侧智能</h1>'
        '<p data-ppt-element="text" data-ppt-id="body">把推理放回数据产生的地方</p>'
        '<div data-ppt-element="shape" data-ppt-id="accent"></div></body></html>'
    )
    assert normalize_creative_html(html) == html


def test_mock_provider_authors_editable_creative_html():
    source = MockAgentProvider().design_slide_html(
        AgentRequest(prompt="做一页产品发布"),
        _deck(),
        SlideContent(
            slide_id="slide-1",
            title="产品发布",
            subtitle="从需求到价值",
            blocks=[ContentBlock(kind="bullets", items=["痛点", "方案", "收益"])],
        ),
        VisualSpec(slide_id="slide-1", template="cover"),
        index=0,
        total=1,
    )
    assert source.slide_id == "slide-1"
    assert 'data-ppt-element="text"' in source.html
    assert 'data-ppt-element="shape"' in source.html


def test_pptagent_client_converts_browser_layout_to_deck_ir():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/compose"
        body = json.loads(request.content)
        assert body["slides"][0]["slide_id"] == "slide-1"
        return httpx.Response(200, json=_layout_response())

    settings = Settings(
        _env_file=None,
        pptagent_mode="auto",
        pptagent_service_url="http://pptagent.test",
    )
    result = PptAgentClient(
        settings, transport=httpx.MockTransport(handler)
    ).compose_deck(
        job_id="run-1",
        title="创意测试",
        sources=[_source()],
        current=_deck(),
    )

    assert result.title == "创意测试"
    assert len(result.slides) == 1
    assert result.slides[0].background.color == "#F7F8FC"
    assert result.slides[0].elements[1].type == "text"
    assert result.slides[0].elements[1].frame.x == pytest.approx(0.8333, abs=0.001)
    assert result.metadata["layout_engine"] == "pptagent"


def test_pptagent_client_merges_target_slide_and_reports_service_errors():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_layout_response("slide-2"))

    settings = Settings(
        _env_file=None,
        pptagent_mode="auto",
        pptagent_service_url="http://pptagent.test",
    )
    result = PptAgentClient(
        settings, transport=httpx.MockTransport(handler)
    ).compose_deck(
        job_id="run-2",
        title="测试",
        sources=[_source("slide-2")],
        current=_deck(),
        target_slide_id="slide-2",
    )
    assert len(result.slides) == 2
    assert result.slides[0].elements[0].text == "旧第一页"
    assert result.slides[1].elements[1].text == "浏览器计算后的标题"

    broken = PptAgentClient(
        settings,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(503, text="not ready")
        ),
    )
    with pytest.raises(PptAgentError):
        broken.health()


def test_pptagent_client_uses_rendered_preview_for_high_fidelity_deck():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/compose":
            body = json.loads(request.content)
            assert body["build_pptx"] is True
            return httpx.Response(200, json=_layout_response(high_fidelity=True))
        if request.url.path == "/v1/jobs/run-hf/render/slide01.jpg":
            return httpx.Response(200, content=b"rendered-jpeg")
        raise AssertionError(f"unexpected request: {request.url.path}")

    settings = Settings(
        _env_file=None,
        pptagent_mode="auto",
        pptagent_service_url="http://pptagent.test",
    )
    result = PptAgentClient(
        settings,
        transport=httpx.MockTransport(handler),
    ).compose_deck(
        job_id="run-hf",
        title="高保真测试",
        sources=[_source()],
        current=_deck(),
        build_artifact=True,
    )

    assert result.metadata["delivery_mode"] == "high_fidelity"
    assert result.metadata["pptagent_artifact_mode"] == "high_fidelity_hybrid"
    assert result.slides[0].background.image.startswith("data:image/jpeg;base64,")
    assert result.slides[0].elements == []
    assert result.slides[0].metadata["preview_only"] is True


def test_pptagent_client_downloads_and_validates_artifact(tmp_path: Path):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("ppt/slides/slide1.xml", "<p:sld />")

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/jobs/run-hf/artifact"
        return httpx.Response(200, content=buffer.getvalue())

    settings = Settings(
        _env_file=None,
        pptagent_mode="auto",
        pptagent_service_url="http://pptagent.test",
    )
    output = tmp_path / "artifact.pptx"
    count = PptAgentClient(
        settings,
        transport=httpx.MockTransport(handler),
    ).download_artifact("/v1/jobs/run-hf/artifact", output)

    assert count == 1
    assert output.read_bytes() == buffer.getvalue()
