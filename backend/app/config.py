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
    # 多 Agent 编排边界。single 保留兼容开关；multi 为默认业务流程。
    agent_architecture: Literal["single", "multi"] = "multi"
    agent_max_parallel_writers: int = 6
    agent_max_parallel_designers: int = 2
    agent_review_max_rounds: int = 1
    agent_task_max_attempts: int = 2
    agent_workflow_max_tasks: int = 72
    agent_task_token_reserve: int = 128
    agent_run_token_budget: int = 30000
    agent_task_timeout_seconds: int = 90

    # PPTAgent 创意排版引擎。off 完全禁用；auto 异常时回退到内置布局；
    # required 用于验收环境，外部服务失败会让本次任务失败。
    pptagent_mode: Literal["off", "auto", "required"] = "auto"
    pptagent_service_url: str = "http://127.0.0.1:8091"
    pptagent_timeout_seconds: float = 180.0
    pptagent_build_artifact: bool = False

    # 附件：单文件大小、提取文本上限。文本会注入提示词，必须截断以控制 token 成本。
    attachment_max_bytes: int = 10 * 1024 * 1024
    attachment_max_text_chars: int = 20000

    # 自动配图：为 image_text 页检索素材。PEXELS_API_KEY 留空时用 Openverse（免 Key）。
    image_library_enabled: bool = True
    pexels_api_key: str | None = None
    image_library_timeout_seconds: float = 15.0
    image_library_max_images: int = 6
    # 图片上传后才触发 Vision Intake；使用与文本模型兼容的视觉模型端点。
    agent_vision_enabled: bool = True
    agent_vision_model: str | None = None
    agent_vision_max_images: int = 5

    # 本地 RAG / 长期记忆。检索使用可解释的词法相关度，不依赖外部向量数据库。
    rag_top_k: int = 6
    rag_chunk_chars: int = 800
    rag_chunk_overlap: int = 120
    memory_top_k: int = 5
    # MCP 仅支持显式注册、启用的 HTTP JSON-RPC 服务。生产环境建议关闭私网地址。
    mcp_timeout_seconds: float = 15.0
    mcp_allow_private_networks: bool = True

    # auto: 优先 MiniMax，其次 DeepSeek，最后本地演示；也可显式指定单个 provider。
    agent_provider: Literal["auto", "minimax", "deepseek", "mock"] = "auto"

    # 界面配置的自定义供应商（OpenAI 兼容）使用的参数。
    provider_timeout_seconds: float = 180.0
    provider_max_slides: int = 10

    # 导出 PPTX 的电影感预设：页面转场 + 自动换片 + 展台循环（写进 OOXML，PowerPoint 直接生效）。
    pptx_transition: Literal["off", "fade", "push", "wipe"] = "fade"
    pptx_auto_advance_seconds: int = 5
    pptx_loop_show: bool = True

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

    # 逗号分隔的跨域来源；留空时使用本地开发默认值，部署到服务器时填真实域名。
    cors_origins: str = ""
    # 对外开放接口 (/api/v1/open/* 和 /mcp) 的可选访问密钥；留空表示局域网/本地免鉴权。
    external_api_key: str | None = None
    # 对外返回下载链接时的基础地址（如 http://172.30.39.107:3000 或 https://ppt.example.com）；留空则自动从请求头推断。
    public_base_url: str = ""

    # 同时加载 backend/.env 和当前工作目录的 .env；后者优先，系统环境变量优先级最高。
    model_config = SettingsConfigDict(
        env_file=(BACKEND_DIR / ".env", ".env"),
        env_prefix="",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()
