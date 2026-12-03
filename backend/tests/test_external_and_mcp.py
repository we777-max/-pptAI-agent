from __future__ import annotations

import json
import zipfile
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api import mcp_server
from app.config import Settings, get_settings
from app.db import Base, get_session
from app.main import app
from app.services import external_ppt


@pytest.fixture
def api_client(tmp_path, monkeypatch):
    db_file = tmp_path / "test_external.db"
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(
        bind=engine, autocommit=False, autoflush=False, expire_on_commit=False
    )

    settings = Settings(
        _env_file=None,
        agent_provider="mock",
        renderer_url="local://renderer",
        output_dir=str(tmp_path),
        auto_create_tables=False,
        pptagent_mode="off",
        image_library_enabled=False,
    )

    def _override_session():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    monkeypatch.setattr(external_ppt, "SessionLocal", session_factory)
    monkeypatch.setattr(mcp_server, "SessionLocal", session_factory)
    app.dependency_overrides[get_session] = _override_session
    app.dependency_overrides[get_settings] = lambda: settings

    try:
        client = TestClient(app)
        yield client, settings
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


def _assert_valid_pptx(content: bytes) -> None:
    assert content[:2] == b"PK"
    with zipfile.ZipFile(BytesIO(content)) as zf:
        names = set(zf.namelist())
        assert "[Content_Types].xml" in names
        assert any(name.startswith("ppt/slides/slide") for name in names)


def test_open_api_generate_json_and_download(api_client):
    client, _ = api_client

    tpl_res = client.get("/api/v1/open/templates")
    assert tpl_res.status_code == 200
    assert tpl_res.json()["count"] >= 1

    res = client.post(
        "/api/v1/open/ppt/generate",
        json={
            "title": "Q4 经营分析数据报告",
            "report": "## 核心指标\n本季度营收 1.28 亿元，同比增长 26.4%；毛利率提升至 42.1%。\n## 行动计划\n聚焦华东与华南渠道拓展，压缩交付周期 20%。",
            "data": {"revenue_m": 128.0, "yoy_growth": "26.4%", "gross_margin": "42.1%"},
            "slide_count": 6,
            "audience": "管理层",
            "include_base64": True,
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "completed"
    assert body["pptx_ready"] is True
    assert body["slide_count"] >= 3
    assert body["download_url"].endswith(f"/api/v1/open/ppt/jobs/{body['run_id']}/download")
    assert body["pptx_base64"]

    dl = client.get(f"/api/v1/open/ppt/jobs/{body['run_id']}/download")
    assert dl.status_code == 200
    _assert_valid_pptx(dl.content)

    status_res = client.get(f"/api/v1/open/ppt/jobs/{body['run_id']}")
    assert status_res.status_code == 200
    assert status_res.json()["deck_id"] == body["deck_id"]


def test_open_api_generate_return_file_directly(api_client):
    client, _ = api_client
    res = client.post(
        "/api/v1/open/ppt/generate",
        json={
            "title": "研发效能月报",
            "report": "本月部署频率提升 35%，线上故障率下降至 0.12%，CI 平均耗时 4.2 分钟。",
            "return_file": True,
        },
    )
    assert res.status_code == 200
    assert "presentationml.presentation" in res.headers["content-type"]
    assert res.headers.get("X-PPT-Run-Id")
    _assert_valid_pptx(res.content)


def test_open_api_generate_from_uploaded_file(api_client):
    client, _ = api_client
    md_bytes = (
        "# 2026 供应链数字化周报\n\n"
        "- 库存周转天数从 38 天降至 29 天\n"
        "- 准时交付率提升至 97.8%\n"
        "- 重点推进华南仓自动化分拣上线\n"
    ).encode("utf-8")
    res = client.post(
        "/api/v1/open/ppt/generate-from-file",
        files={"file": ("supply_report.md", md_bytes, "text/markdown")},
        data={"title": "供应链数字化周报", "return_file": "true"},
    )
    assert res.status_code == 200
    _assert_valid_pptx(res.content)


def test_open_api_async_mode(api_client):
    client, _ = api_client
    res = client.post(
        "/api/v1/open/ppt/generate",
        json={
            "title": "异步数据分析报告",
            "report": "日活 85 万，次日留存 46%，付费转化率 4.8%。",
            "async_mode": True,
        },
    )
    assert res.status_code == 202
    run_id = res.json()["run_id"]

    # TestClient executes FastAPI BackgroundTasks before returning.
    poll = client.get(f"/api/v1/open/ppt/jobs/{run_id}")
    assert poll.status_code == 200
    assert poll.json()["status"] == "completed"
    assert poll.json()["pptx_ready"] is True


def test_external_api_key_enforcement(api_client):
    client, settings = api_client
    settings.external_api_key = "secret-token-123"

    assert client.get("/api/v1/open/templates").status_code == 401
    assert client.get("/mcp").status_code == 401
    assert (
        client.get("/api/v1/open/templates", headers={"X-API-Key": "wrong"}).status_code
        == 401
    )
    assert (
        client.get(
            "/api/v1/open/templates", headers={"X-API-Key": "secret-token-123"}
        ).status_code
        == 200
    )
    assert (
        client.get(
            "/mcp", headers={"Authorization": "Bearer secret-token-123"}
        ).status_code
        == 200
    )


def test_mcp_http_protocol_end_to_end(api_client):
    client, _ = api_client

    info = client.get("/mcp")
    assert info.status_code == 200
    assert "generate_ppt_from_report" in info.json()["tools"]

    # 1. initialize
    init_res = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "clientInfo": {"name": "test-client", "version": "0.1.0"},
            },
        },
    )
    assert init_res.status_code == 200
    assert init_res.headers.get("Mcp-Session-Id")
    init_body = init_res.json()
    assert init_body["result"]["serverInfo"]["name"] == "deckly-ppt-agent"

    # 2. notifications/initialized -> 202 empty
    notif_res = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
    )
    assert notif_res.status_code == 202

    # 3. tools/list
    list_res = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    )
    assert list_res.status_code == 200
    tool_names = {t["name"] for t in list_res.json()["result"]["tools"]}
    assert {
        "generate_ppt_from_report",
        "get_ppt_job_status",
        "list_ppt_templates",
        "list_recent_ppts",
    }.issubset(tool_names)

    # 4. tools/call generate_ppt_from_report
    call_res = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "generate_ppt_from_report",
                "arguments": {
                    "title": "MCP 外部业务数据周报",
                    "report": "订单量 12.4 万单，客单价 186 元，复购率 38.5%，华南区增长最快。",
                    "data": {"orders": 124000, "aov": 186, "repurchase_rate": "38.5%"},
                    "slide_count": 5,
                },
            },
        },
    )
    assert call_res.status_code == 200
    tool_result = call_res.json()["result"]
    assert not tool_result.get("isError")
    parsed = json.loads(tool_result["content"][0]["text"])
    assert parsed["status"] == "completed"
    assert parsed["pptx_ready"] is True
    assert parsed["download_url"]

    # 5. tools/call get_ppt_job_status
    status_call = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "get_ppt_job_status",
                "arguments": {"run_id": parsed["run_id"]},
            },
        },
    )
    assert status_call.status_code == 200
    status_parsed = json.loads(status_call.json()["result"]["content"][0]["text"])
    assert status_parsed["run_id"] == parsed["run_id"]
    assert status_parsed["pptx_ready"] is True
