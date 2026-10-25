# PPT 多 Agent 后端方案

> 状态：第一版已实施（2026-10-22）  
> 目标：在现有“方案确认 → 生成 Deck IR → 画布编辑 → PPTX 渲染”链路上，引入可观测、可限额、可回滚的多 Agent 协作。

## 1. 设计结论

采用“Supervisor 编排 + 专家 Agent + 确定性布局/渲染”的混合架构。

- LLM Agent 只负责需求理解、内容规划、逐页写作、视觉意图和质量审查。
- 坐标计算、IR 校验、版本写入、PPTX 渲染仍由确定性代码完成。
- Agent 之间不自由聊天，只交换经过 Pydantic 校验的结构化产物。
- 每个 run 有并发数、重试次数、token、时间和审查轮数上限。
- 当前共 6 类 Agent；默认使用同一个 provider，通过不同提示词和参数扮演不同角色。图片上传时额外触发一次 Vision Intake，后续角色只读取它的结构化结论。

这是真正的多 Agent 协作，但不会把每个普通函数都包装成 Agent。

## 2. Agent 角色

### 2.1 Supervisor Agent（主管/路由）

职责：

- 判断意图：新建、调整方案、修改单页、增加/删除页面、换风格、导出。
- 决定需要调用哪些专家 Agent，以及依赖顺序。
- 控制预算、并发、重试和降级。
- 汇总专家输出，不负责撰写具体页面内容。

输出 `RunPlan`，例如：

```json
{
  "intent": "create_deck",
  "scope": {"kind": "deck", "slide_ids": []},
  "stages": ["brief", "outline", "write", "visual", "review"],
  "requires_confirmation": true
}
```

优先用规则判断明确命令，规则无法判断时才调用模型，减少成本和误判。

### 2.2 Planner Agent（策划）

职责：

- 从用户消息、对话历史和附件中提取 `DeckBrief`。
- 生成整份 `DeckOutline`，说明每页目的、叙事关系、关键点和建议版式。
- 在首次创作时产出给用户确认的方案。

它不生成坐标，也不写完整页面正文。

### 2.3 Slide Writer Agents（逐页内容作者池）

职责：

- 按 `SlidePlan` 生成 `SlideContent`。
- 每次并行处理 2～3 页，所有 writer 使用相同接口。
- 接收相邻页面标题和整份大纲，减少页面重复和叙事断裂。
- 单页修改时只重写目标页；其他页不进入模型上下文。

这是同一类 Agent 的并行 worker，不需要为每一页定义一个永久角色。

### 2.4 Visual Director Agent（视觉导演）

职责：

- 选择内置主题、模板和页面视觉层级。
- 为每页输出语义化 `VisualSpec`，例如 `two_column`、`stat_cards`、`timeline`。
- 给出图片/图表需求和强调信息，但不输出绝对坐标、任意颜色或字体值。

视觉结果交给确定性布局引擎转换为 Deck IR。

### 2.5 Reviewer Agent（审稿/质检）

职责：

- 检查是否符合用户需求、方案和附件事实。
- 检查页间重复、逻辑缺口、标题质量、文字过载和来源缺失。
- 输出结构化 `ReviewReport`，标记 `pass | revise | block`。
- 最多触发 1 轮定向返工；只让对应 writer 重写有问题的页面。

Reviewer 不直接修改 Deck IR，避免职责混乱。

## 3. 用户链路

### 3.1 首次创建

```text
用户首次输入
  → 立即进入空白画布
  → Supervisor 路由
  → Planner 生成方案
  → 用户确认/继续修改方案
  → Writer 池并行生成逐页内容
  → Visual Director 选择主题和模板
  → Reviewer 审查
  → 有问题：定向返工一次
  → 布局引擎生成 Deck IR
  → IR 校验 + PPTX 渲染 + 版本落库
  → 画布显示结果
```

方案确认前不写入 Deck IR，不生成 PPTX。

### 3.2 AI 修改

```text
用户：“把第 3 页改成竞品对比，两栏布局”
  → Supervisor 判断 edit_slide + slide-3
  → Writer 只生成 slide-3 的新内容
  → Visual Director 只生成 slide-3 的 VisualSpec
  → Reviewer 只审查改动页及其前后页衔接
  → 布局生成 slide-3
  → DeckPatch 原子替换该页
  → 新版本 + 重新渲染
```

“换成深色商务风格”属于 `restyle`：不调用 Writer，只调用 Visual Director，再由布局引擎重排。

“导出 PPTX”属于确定性操作：不调用任何 LLM Agent。

## 4. 结构化领域模型

新增 `app/content_ir.py`，作为模型输出和 Deck IR 之间的语义层：

```python
class DeckBrief(BaseModel):
    topic: str
    audience: str
    purpose: str
    tone: str
    page_count: int
    constraints: list[str]
    source_attachment_ids: list[str]

class SlidePlan(BaseModel):
    id: str
    kind: Literal[
        "cover", "section", "bullets", "two_column",
        "image_text", "quote", "stat", "timeline", "summary"
    ]
    title: str
    intent: str
    key_points: list[str]

class DeckOutline(BaseModel):
    title: str
    narrative: str
    theme_hint: str
    slides: list[SlidePlan]

class ContentBlock(BaseModel):
    kind: Literal["heading", "paragraph", "bullets", "quote", "stat", "image", "chart"]
    text: str = ""
    items: list[str] = []
    value: str = ""
    source_refs: list[str] = []

class SlideContent(BaseModel):
    slide_id: str
    title: str
    subtitle: str = ""
    blocks: list[ContentBlock]
    speaker_notes: str = ""

class VisualSpec(BaseModel):
    slide_id: str
    template: str
    emphasis: list[str]
    asset_requests: list[dict]

class ReviewIssue(BaseModel):
    severity: Literal["info", "warning", "error"]
    slide_id: str | None
    code: str
    message: str
    suggestion: str

class ReviewReport(BaseModel):
    verdict: Literal["pass", "revise", "block"]
    issues: list[ReviewIssue]
    revise_slide_ids: list[str]
```

所有模型使用 `extra="forbid"`，并设置页数、块数和文字长度上限。

## 5. LangGraph 编排

当前 `workflow/graph.py` 只负责编译和渲染，Agent 编排应新增为 `agent/graph.py`：

```text
START
  → intake
  → supervisor_route
  ├─ create_deck → build_brief → plan_outline → wait_confirmation
  ├─ edit_slide  → load_slide_context
  ├─ restyle     → visual_director
  └─ export      → render

confirm
  → fanout_slide_writers
  → aggregate_slide_content
  → visual_director
  → reviewer
  ├─ revise（最多 1 次）→ selected_slide_writers → reviewer
  ├─ block → failed / 等待用户
  └─ pass → layout → validate → persist_version → render → completed
```

使用 LangGraph `Send` 并行分发 slide writer。SQLite 本地开发默认并发 2；生产 PostgreSQL 可提高到 3～5。并行任务不能共享同一个 SQLAlchemy Session，每个 task 使用独立 session，聚合阶段统一写库。

`wait_confirmation` 继续沿用现有 `awaiting_confirmation` 状态和确认 API。

## 6. 数据库变更

### 6.1 `agent_runs` 增加

- `input_message_id`：run 必须绑定触发它的具体消息，修复并发时“读取会话最新消息”的竞态。
- `intent`、`edit_scope_json`：Supervisor 的路由结果。
- `brief_json`、`outline_json`、`result_json`：当前 run 的关键产物。
- `provider`、`prompt_version`。
- `token_budget`、`tokens_used`、`estimated_cost`。
- `review_round`，默认 0，上限 1。

### 6.2 新增 `agent_tasks`

每个专家 Agent 的一次执行记录：

- `id`, `run_id`, `agent_type`, `status`, `sequence`
- `depends_on_json`
- `input_json`, `output_json`, `error`
- `attempt`, `model`, `prompt_version`
- `input_tokens`, `output_tokens`, `latency_ms`
- `started_at`, `finished_at`

这张表解决可观测性、重试、成本核算和失败定位问题。

### 6.3 新增 `deck_versions`

- `id`, `deck_id`, `version`
- `brief_json`, `outline_json`, `content_json`, `visual_json`, `ir_json`
- `created_by_run_id`, `label`, `created_at`
- 唯一约束 `(deck_id, version)`

每次 AI 修改或显式保存都创建新版本。应用 DeckPatch 时在一个事务里完成“版本写入 + 当前 deck 指针更新”，支持回滚。

### 6.4 附件关系

把附件从消息 JSON 引用逐步迁移为关联表 `message_attachments`。旧字段保留一个迁移周期，避免已有本地数据失效。

## 7. Provider 与提示词拆分

当前 `provider.py` 同时承担 provider、提示词、解析、重试和业务生成，升级后拆分为：

```text
app/agent/
  graph.py                    多 Agent 状态图
  state.py                    MultiAgentState
  executor.py                 预算、超时、重试、agent_tasks 记录
  providers/
    base.py                   complete_json(schema, messages, options)
    deepseek.py
    minimax.py
    mock.py
  agents/
    supervisor.py
    planner.py
    slide_writer.py
    visual_director.py
    reviewer.py
  prompts/
    supervisor.py
    planner.py
    slide_writer.py
    visual_director.py
    reviewer.py
  json_repair.py
```

Provider 只提供结构化补全能力，业务角色不再写在 provider 中。这样同一角色以后可以切换不同模型，测试也更简单。

建议初始参数：

| Agent | temperature | max tokens | 调用策略 |
| --- | ---: | ---: | --- |
| Supervisor | 0.1 | 1200 | 规则优先，模型兜底 |
| Planner | 0.3 | 3500 | 首次/方案修改时调用 |
| Slide Writer | 0.5 | 2200/批 | 2～3 页一批，并发 |
| Visual Director | 0.2 | 1800 | 全局一次 + 页面映射 |
| Reviewer | 0.1 | 2500 | 最多 2 次（首次 + 1 次复审） |

## 8. 事件与前端状态

保留现有 SSE，并增加：

- `supervisor.routed`
- `brief.ready`
- `plan.proposed`（已存在，扩充 brief 和 narrative）
- `plan.confirmed`
- `agent.task_started`
- `agent.task_completed`
- `agent.task_failed`
- `slide.content_ready`
- `review.completed`
- `review.revision_requested`
- `version.created`

前端可以显示“正在策划 / 3 个页面作者工作中 / 正在审稿 / 正在排版”，但无需暴露模型思维过程。

## 9. 可靠性与成本边界

默认硬限制：

```ini
AGENT_ARCHITECTURE=multi
AGENT_MAX_PARALLEL_WRITERS=3
AGENT_REVIEW_MAX_ROUNDS=1
AGENT_TASK_MAX_ATTEMPTS=2
AGENT_RUN_TOKEN_BUDGET=30000
AGENT_RUN_TIMEOUT_SECONDS=300
AGENT_TASK_TIMEOUT_SECONDS=90
```

- 一个 run 最多 30k token；达到预算立即停止新任务并返回可理解错误。
- 单 task 最多重试 1 次；401/403 不重试，429/5xx/超时可退避重试。
- Reviewer 最多返工 1 轮，禁止无限循环。
- 每个 Agent 只拿所需上下文，附件先摘要和按相关性选取。
- 所有 Agent 失败都写 `agent.task_failed`，不静默吞错。
- 可以降级：Visual Director 失败使用默认主题；Reviewer 失败允许带 warning 继续；Planner/Writer 失败则 run 失败。

## 10. 实施状态与后续顺序

已完成：P0 数据基础、P1 五类角色与 Writer 池、P2 有界 Reviewer、P3 第一版受控 VisualSpec 和工具白名单。当前编排器实现位于 `backend/app/agent/orchestrator.py`，工具注册表位于 `backend/app/agent/tools/registry.py`；本地仍使用 FastAPI `BackgroundTasks`，生产任务队列属于后续 P4。

### P0：并发安全与版本基础（1～2 天）

- `AgentRun.input_message_id`
- `agent_tasks`、`deck_versions`
- `content_ir.py`
- 版本创建、回滚和 DeckPatch 事务

验收：并发发送两条消息时，各 run 使用自己的消息；任意成功修改都能回滚。

### P1：Supervisor + Planner + Writer（2～3 天）

- Provider 拆分为通用 `complete_json`
- 新 Agent graph 和结构化 state
- 方案确认后 writer fan-out/fan-in
- 先复用现有 3 种布局模板

验收：8 页 PPT 由多个 writer 任务生成，`agent_tasks` 可查看每个任务状态与耗时。

### P2：Reviewer 闭环（1～2 天）

- ReviewReport
- 定向重写问题页
- 最多一轮复审和预算熔断

验收：重复/过长/缺页问题能被发现，并且只重写有问题的页。

### P3：Visual Director + 模板扩展（2～3 天）

- 新增 two-column、stat、timeline、image-text、quote 模板
- 主题和 VisualSpec
- restyle 路由

验收：同一内容可切换主题而不重写正文；目标页可切换布局。

### P4：生产任务执行（后续）

- PostgreSQL
- Redis + ARQ/Celery/Dramatiq 之一
- durable checkpoint、worker 隔离、限流和配额

本地阶段继续使用 BackgroundTasks，但 `agent_tasks` 和 checkpoint 数据结构提前保持兼容。

## 11. 验收标准

1. 首次创作先显示结构化方案，确认后至少产生 Planner、Writer、Visual、Reviewer 四类 task。
2. 8 页生成时 Writer 可并行，任一页面失败只重试该页面批次。
3. Reviewer 最多返工一次，不出现无限 Agent 循环。
4. “只改第 3 页”创建新版本，其他页面 IR 不变，可一键回滚。
5. 同一会话并发消息不会串 run、串 prompt 或覆盖错误版本。
6. 每个 task 可查询模型、耗时、token、重试和错误。
7. 没有 API Key 时，多 Agent 流程仍能通过 Mock 完整演示。
8. 真实 PPTX 渲染和现有前端 API 契约保持兼容。

## 12. 第一版范围建议

第一版只实现 5 类 Agent，不加入联网搜索 Agent、图像生成 Agent和数据分析 Agent。原因是当前产品的核心闭环是“把已有需求和附件变成结构良好的可编辑 PPT”，先把内容质量、版本安全和可观测性做稳。素材搜索、图表数据分析和企业知识库适合在 P4 之后作为可插拔专家接入。
