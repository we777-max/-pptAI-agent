from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/ 目录：无论从仓库根目录还是 backend/ 启动，都能找到同一份 .env。
BACKEND_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    app_name: str = "PPT Agent API"
    database_url: str = "sqlite:///./ppt_agent.db"
    # local:// 使用内置 python-pptx 渲染；stub:// 仅写 JSON，用于调试；也可以指向外部渲染服务。
    renderer_url: str = "local://renderer"
    output_dir: str = "./data"
    # 本地开发便利开关；部署到共享数据库时应设为 false，只依赖 Alembic 迁移管理 schema，避免两处定义漂移。
    auto_create_tables: bool = True
    request_timeout_seconds: float = 30.0
    agent_poll_interval_seconds: float = 0.25
    agent_run_timeout_seconds: int = 300
    agent_sse_heartbeat_seconds: int = 15
    agent_history_messages: int = 12

    # 附件：单文件大小、提取文本上限。文本会注入提示词，必须截断以控制 token 成本。
    attachment_max_bytes: int = 10 * 1024 * 1024
    attachment_max_text_chars: int = 20000

    # auto: 优先 MiniMax，其次 DeepSeek，最后本地演示；也可显式指定单个 provider。
    agent_provider: Literal["auto", "minimax", "deepseek", "mock"] = "auto"

    # MiniMax（OpenAI 兼容接口）
    minimax_api_key: str | None = None
    minimax_base_url: str = "https://api.minimax.cn/v1"
    minimax_model: str = "MiniMax-M3.1-Flash"
    minimax_timeout_seconds: float = 180.0
    minimax_max_slides: int = 10
    minimax_max_tokens: int = 8192
    # MiniMax 对 response_format 支持不稳定，默认关闭；靠提示词 + 本地 JSON 解析校验。
    minimax_json_mode: bool = False

    # DeepSeek（备用 provider）
    deepseek_api_key: str | None = None
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-flash"
    deepseek_timeout_seconds: float = 180.0
    deepseek_max_slides: int = 10
    deepseek_max_tokens: int = 8192

    # 同时加载 backend/.env 和当前工作目录的 .env；后者优先，系统环境变量优先级最高。
    model_config = SettingsConfigDict(
        env_file=(BACKEND_DIR / ".env", ".env"),
        env_prefix="",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()

