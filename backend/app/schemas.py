from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, computed_field

from .slide_ir import DeckIR


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class ProjectRead(ProjectCreate):
    model_config = ConfigDict(from_attributes=True)
    id: str
    status: str
    created_at: datetime | None = None


class DeckCreate(BaseModel):
    project_id: str
    title: str = Field(min_length=1, max_length=200)
    ir: DeckIR


class DeckRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    project_id: str
    title: str
    status: str
    ir: DeckIR
    pptx_path: str | None = None
    version: int = 1
    created_at: datetime | None = None


class DeckUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    ir: DeckIR | None = None


class AgentSessionCreate(BaseModel):
    project_id: str
    deck_id: str


class AgentSessionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    project_id: str
    deck_id: str
    status: str
    created_at: datetime | None = None


class AgentAttachment(BaseModel):
    # 上传接口返回的附件 id；老客户端仍可以只传文件名。
    id: str | None = Field(default=None, max_length=36)
    name: str = Field(min_length=1, max_length=255)
    size: int = Field(default=0, ge=0)
    content_type: str = Field(default="application/octet-stream", max_length=160)


class RegionHint(BaseModel):
    """画布圈选的区域（英寸坐标，原点在页面左上角）。"""

    x: float = Field(ge=0)
    y: float = Field(ge=0)
    w: float = Field(gt=0)
    h: float = Field(gt=0)


class AgentMessageCreate(BaseModel):
    content: str = Field(default="", max_length=12000)
    attachments: list[AgentAttachment] = Field(default_factory=list, max_length=10)
    # 用户可在聊天框中显式指定技能；为空时继续使用自动路由。
    skill_names: list[str] = Field(default_factory=list, max_length=6)
    # 指定后只改写这一页；为空表示整份演示文稿重新生成。
    target_slide_id: str | None = Field(default=None, max_length=64)
    # @模板 引用的风格模板 id（见 GET /templates）；为空时按需求自动匹配风格。
    style_template: str | None = Field(default=None, max_length=64)
    # 画布圈选的区域；Writer 会把修改聚焦到该区域。
    region: RegionHint | None = None


class AgentMessageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    session_id: str
    role: str
    content: str
    attachments: list[dict] = Field(default_factory=list)
    target_slide_id: str | None = None
    created_at: datetime | None = None


class AgentRunRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    session_id: str
    deck_id: str
    status: str
    mode: str = "apply"
    current_step: str | None = None
    error: str | None = None
    plan_json: dict | None = None
    cancel_requested: bool = False
    input_message_id: str | None = None
    intent: str | None = None
    edit_scope_json: dict | None = None
    provider: str | None = None
    token_budget: int = 30000
    tokens_used: int = 0
    review_round: int = 0
    created_at: datetime | None = None


class AgentTaskRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    run_id: str
    agent_type: str
    status: str
    sequence: int
    input_json: dict
    output_json: dict | None = None
    error: str | None = None
    attempt: int
    model: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


class DeckVersionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    deck_id: str
    version: int
    label: str
    created_by_run_id: str | None = None
    created_at: datetime | None = None


class AttachmentRead(BaseModel):
    id: str
    name: str
    size: int
    content_type: str
    preview: str | None = None


class AgentEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    run_id: str
    sequence: int
    event_type: str
    payload: dict
    created_at: datetime | None = None


class JobRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    deck_id: str
    status: str
    current_step: str | None = None
    error: str | None = None
    output_path: str | None = None
    created_at: datetime | None = None


class KnowledgeCreate(BaseModel):
    project_id: str | None = None
    title: str = Field(min_length=1, max_length=240)
    content: str = Field(min_length=1, max_length=200000)
    source_type: str = Field(default="text", max_length=32)
    source_name: str | None = Field(default=None, max_length=255)
    metadata: dict = Field(default_factory=dict)


class KnowledgeFromAttachment(BaseModel):
    attachment_id: str
    project_id: str | None = None
    title: str | None = Field(default=None, max_length=240)


class KnowledgeRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    project_id: str | None
    title: str
    source_type: str
    source_name: str | None
    status: str
    metadata_json: dict
    created_at: datetime | None = None


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    project_id: str | None = None
    limit: int = Field(default=6, ge=1, le=20)


class SearchHit(BaseModel):
    id: str
    title: str
    content: str
    score: float
    source: str | None = None
    metadata: dict = Field(default_factory=dict)


class MemoryCreate(BaseModel):
    project_id: str | None = None
    session_id: str | None = None
    key: str = Field(min_length=1, max_length=160)
    memory_type: str = Field(default="fact", max_length=32)
    content: str = Field(min_length=1, max_length=12000)
    tags: list[str] = Field(default_factory=list, max_length=20)
    importance: float = Field(default=0.5, ge=0, le=1)


class MemoryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    project_id: str | None
    session_id: str | None
    key: str
    memory_type: str
    content: str
    tags_json: list
    importance: float
    created_at: datetime | None = None
    updated_at: datetime | None = None


class BrandAssetCreate(BaseModel):
    project_id: str | None = None
    name: str = Field(min_length=1, max_length=200)
    asset_type: str = Field(min_length=1, max_length=32)
    value: dict = Field(default_factory=dict)
    attachment_id: str | None = None
    enabled: bool = True


class BrandAssetUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    value: dict | None = None
    enabled: bool | None = None


class BrandAssetRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    project_id: str | None
    name: str
    asset_type: str
    value_json: dict
    attachment_id: str | None
    enabled: bool


class McpServerCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    endpoint: str = Field(min_length=1, max_length=2000)
    transport: str = Field(default="http", pattern="^http$")
    config: dict = Field(default_factory=dict)
    enabled: bool = False


class McpServerUpdate(BaseModel):
    endpoint: str | None = Field(default=None, max_length=2000)
    config: dict | None = None
    enabled: bool | None = None


class McpServerRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    transport: str
    endpoint: str
    config_json: dict
    enabled: bool
    status: str
    last_error: str | None
    last_checked_at: datetime | None


class McpToolRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    server_id: str
    name: str
    description: str
    input_schema_json: dict
    enabled: bool
    allowed_roles_json: list


class McpToolCall(BaseModel):
    arguments: dict = Field(default_factory=dict)
    role: str = Field(default="supervisor", max_length=48)


class McpToolUpdate(BaseModel):
    enabled: bool | None = None
    allowed_roles: list[str] | None = Field(default=None, max_length=8)


class SkillCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(min_length=1, max_length=2000)
    instructions: str = Field(min_length=1, max_length=16000)
    input_schema: dict = Field(default_factory=dict)
    allowed_roles: list[str] = Field(default_factory=lambda: ["planner"], max_length=8)
    category: str = Field(default="自定义", max_length=80)
    when_to_use: str = Field(default="", max_length=1000)
    keywords: list[str] = Field(default_factory=list, max_length=20)
    model_invocable: bool = True
    user_invocable: bool = True
    enabled: bool = True


class SkillUpdate(BaseModel):
    description: str | None = Field(default=None, max_length=2000)
    instructions: str | None = Field(default=None, max_length=16000)
    allowed_roles: list[str] | None = Field(default=None, max_length=8)
    category: str | None = Field(default=None, max_length=80)
    when_to_use: str | None = Field(default=None, max_length=1000)
    keywords: list[str] | None = Field(default=None, max_length=20)
    model_invocable: bool | None = None
    user_invocable: bool | None = None
    enabled: bool | None = None


class SkillRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    description: str
    instructions: str
    input_schema_json: dict
    allowed_roles_json: list
    enabled: bool
    source: str

    @computed_field  # type: ignore[prop-decorator]
    @property
    def when_to_use(self) -> str | None:
        # 描述元数据保存在 x-skill 扩展里，展开成字段方便前端下拉直接展示。
        metadata = (self.input_schema_json or {}).get("x-skill", {})
        value = metadata.get("when_to_use") if isinstance(metadata, dict) else None
        return str(value) if value else None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def category(self) -> str | None:
        metadata = (self.input_schema_json or {}).get("x-skill", {})
        value = metadata.get("category") if isinstance(metadata, dict) else None
        return str(value) if value else None


class SkillRecommendRequest(BaseModel):
    query: str = Field(min_length=1, max_length=4000)
    limit: int = Field(default=5, ge=1, le=12)


class ModelProviderCreate(BaseModel):
    name: str = Field(min_length=1, max_length=48, pattern=r"^[a-z0-9][a-z0-9-]*$")
    display_name: str = Field(min_length=1, max_length=80)
    base_url: str = Field(min_length=1, max_length=300)
    api_key: str = Field(default="", max_length=400)
    model: str = Field(default="", max_length=120)


class ModelProviderUpdate(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=80)
    base_url: str | None = Field(default=None, min_length=1, max_length=300)
    # None 表示保持已存储的 Key 不变；空字符串表示清除。
    api_key: str | None = Field(default=None, max_length=400)
    model: str | None = Field(default=None, max_length=120)
    enabled: bool | None = None
    is_active: bool | None = None
