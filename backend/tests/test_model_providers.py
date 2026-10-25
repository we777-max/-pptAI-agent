from __future__ import annotations

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.agent.provider import OpenAICompatibleProvider, get_agent_provider
from app.config import Settings
from app.models import ModelProviderConfig
from app.services import model_config
from app.services.model_config import build_provider_from_config


def _settings() -> Settings:
    return Settings(_env_file=None, agent_provider="auto", minimax_api_key="", deepseek_api_key="")


def _add_provider(db_session: Session, *, name: str = "custom-llm", key: str = "sk-test-1234", active: bool = True) -> ModelProviderConfig:
    row = ModelProviderConfig(
        name=name,
        display_name="自定义模型",
        base_url="https://api.example.com/v1",
        api_key=key,
        model="test-model",
        enabled=True,
        is_active=active,
    )
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)
    return row


def test_active_db_config_overrides_env_chain(db_session):
    _add_provider(db_session)
    provider = get_agent_provider(_settings(), db_session)
    # 界面配置的供应商必须优先于 .env 链条（哪怕 .env 里也有 key）。
    assert isinstance(provider, OpenAICompatibleProvider)
    assert provider.name == "custom-llm"


def test_without_active_config_falls_back_to_demo(db_session):
    _add_provider(db_session, active=False)
    provider = get_agent_provider(_settings(), db_session)
    # 没有 is_active 的界面配置时，沿用 .env 链（这里全空 → 本地演示）。
    assert provider.name == "mock"


def test_disabled_active_config_is_ignored(db_session):
    _add_provider(db_session)
    row = db_session.query(ModelProviderConfig).first()
    row.enabled = False
    db_session.commit()
    assert build_provider_from_config(db_session, _settings()) is None


def test_provider_connection_with_mock_transport():
    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        body = request.read()
        assert b"test-model" in body
        return httpx.Response(200, json={"choices": [{"message": {"content": "连接成功"}}]})

    result = model_config.test_provider_connection(
        "https://api.example.com/v1", "sk-x", "test-model", transport=httpx.MockTransport(handler)
    )
    assert result["ok"] is True
    assert "连接成功" in (result.get("reply") or "")


def test_provider_connection_reports_http_error():
    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="invalid api key")

    result = model_config.test_provider_connection(
        "https://api.example.com/v1", "bad", "m", transport=httpx.MockTransport(handler)
    )
    assert result["ok"] is False
    assert "401" in (result.get("error") or "")


def test_provider_endpoint_rejects_missing_key(db_session):
    from app.api.routes import test_model_provider

    row = _add_provider(db_session, key="")
    with pytest.raises(HTTPException) as excinfo:
        test_model_provider(row.id, db_session)
    assert excinfo.value.status_code == 422
