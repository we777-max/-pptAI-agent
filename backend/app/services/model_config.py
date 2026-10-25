"""User-configurable model providers stored in the database.

界面配置优先于 .env：只要存在启用且 is_active 的供应商配置，Agent 就直接使用它；
否则回退到 Settings（.env / 系统环境变量）的既有链条。
"""

from __future__ import annotations

import time

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..agent.provider import OpenAICompatibleProvider
from ..config import Settings
from ..models import ModelProviderConfig

# 前端预设的常见 OpenAI 兼容供应商；custom 由用户自由填写。
PROVIDER_PRESETS: dict[str, dict[str, str]] = {
    "deepseek": {
        "display_name": "DeepSeek",
        "base_url": "https://api.deepseek.com",
        "model": "deepseek-chat",
    },
    "minimax": {
        "display_name": "MiniMax",
        "base_url": "https://api.minimax.cn/v1",
        "model": "MiniMax-M3.1-Flash",
    },
    "zhipu": {
        "display_name": "智谱 GLM",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "model": "glm-4-flash",
    },
    "moonshot": {
        "display_name": "Kimi",
        "base_url": "https://api.moonshot.cn/v1",
        "model": "moonshot-v1-8k",
    },
    "qwen": {
        "display_name": "通义千问",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "model": "qwen-plus",
    },
}

PROVIDER_TIMEOUT_SECONDS = 15.0


def get_active_config(session: Session) -> ModelProviderConfig | None:
    return session.scalar(
        select(ModelProviderConfig).where(
            ModelProviderConfig.enabled.is_(True),
            ModelProviderConfig.is_active.is_(True),
            ModelProviderConfig.api_key != "",
        )
    )


def build_provider_from_config(
    session: Session, settings: Settings
) -> OpenAICompatibleProvider | None:
    config = get_active_config(session)
    if config is None:
        return None
    return OpenAICompatibleProvider(
        name=config.name,
        label=config.display_name or config.name,
        api_key=config.api_key,
        base_url=config.base_url,
        model=config.model,
        timeout_seconds=settings.provider_timeout_seconds,
        max_slides=settings.provider_max_slides,
        max_tokens=settings.deepseek_max_tokens,
    )


def test_provider_connection(
    base_url: str,
    api_key: str,
    model: str,
    *,
    transport: httpx.BaseTransport | None = None,
    timeout: float = PROVIDER_TIMEOUT_SECONDS,
) -> dict:
    """用最小请求验证 Key 与模型可用性；返回 {ok, latency_ms, reply/error}。"""
    url = f"{base_url.rstrip('/')}/chat/completions"
    started = time.monotonic()
    try:
        with httpx.Client(timeout=timeout, transport=transport, trust_env=False) as client:
            response = client.post(
                url,
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": "回复：连接成功"}],
                    "max_tokens": 16,
                    "temperature": 0.01,
                },
            )
    except httpx.HTTPError as exc:
        return {"ok": False, "latency_ms": 0, "error": f"连接失败：{exc}"}
    latency_ms = int((time.monotonic() - started) * 1000)
    if response.status_code >= 400:
        return {
            "ok": False,
            "latency_ms": latency_ms,
            "error": f"HTTP {response.status_code}：{response.text.strip()[:200]}",
        }
    try:
        content = (
            response.json()["choices"][0]["message"].get("content") or ""
        ).strip()
    except (ValueError, KeyError, IndexError, TypeError):
        return {"ok": False, "latency_ms": latency_ms, "error": "响应结构无法识别"}
    return {"ok": True, "latency_ms": latency_ms, "reply": content[:60]}
