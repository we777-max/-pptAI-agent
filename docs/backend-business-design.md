# 后端业务层详细方案

> 状态：设计稿，待评审后再动手写代码。
> 范围：把当前「Mock 外壳」补成可交付的 PPT Agent 业务主链路。不涉及前端视觉改版。

---

## 1. 目标

让下面这条链路真正跑通，而不是演示：

```
用户一句话
  → DeepSeek 生成大纲（多页）
  → 逐页生成语义内容
  → 布局引擎把语义内容排成 Deck IR
  → python-pptx 渲染出可打开的 .pptx
  → 落版本、可下载、可继续多轮修改
```

验收标准：

1. 输入「做一份 8 页的 2026 年 Q3 经营复盘，偏管理层汇报」，得到 8 页、内容相关、无越界、可正常打开的 PPTX。
2. 同一会话继续输入「第 3 页换成两栏对比」，只改第 3 页，其余页不变，版本号 +1。
3. 没有配置 API Key 时，自动退回 Mock，接口契约不变。

---

## 2. 现状与差距

| 层 | 现状 | 差距 |
| --- | --- | --- |
| 语义层 | 无 | 没有大纲、页面语义内容模型；LLM 无处落脚 |
| 生成 | `MockAgentProvider` 固定三段元素 | 无真实模型、无提示词、无结构化校验 |
| 布局 | Mock 直接写死坐标 | 无模板、无文本测量、无溢出处理 |
| 渲染 | `stub://` 写 JSON 改后缀 | 无真实 PPTX |
| 版本 | `Deck.version` 自增即丢 | 无版本表、无回滚 |
| 多轮 | 只读最新一条消息 | 无上下文、无编辑意图 |
| 附件 | 仅元数据 | 无上传、无解析 |
| 任务 | 进程内 `BackgroundTasks` | 无恢复、无取消、无重试 |

核心判断：**现在的 `DeckIR` 是展示层模型（绝对坐标），不能让大模型直接产出。** 必须加一层语义内容模型 + 确定性布局引擎，否则模型要同时负责「写什么」和「放哪」，质量不可控，且容易触发 `slide_ir.py` 的越界校验直接失败。

---

## 3. 目标架构

```
┌────────────────────────────────────────────────────┐
│ API 层  routes.py                                  │
│  projects / decks / versions / agent / jobs / SSE  │
├────────────────────────────────────────────────────┤
│ 编排层  agent/orchestrator.py                      │
│  plan_outline → generate_slides → layout → render  │
├──────────────┬─────────────────┬───────────────────┤
│ 生成层        │ 布局层           │ 渲染层             │
│ deepseek.py  │ layout/engine.py│ render/pptx.py    │
│ prompts.py   │ templates.py    │ (python-pptx)     │
│ json_repair  │ textfit.py      │                   │
├──────────────┴─────────────────┴───────────────────┤
│ 领域模型                                           │
│ content_ir.py（语义）  slide_ir.py（展示/IR）       │
│ models.py（持久化）                                │
└────────────────────────────────────────────────────┘
```

数据流：

```
AgentMessage
  → DeckOutline            (LLM, 1 次)
  → SlideContent[]         (LLM, 每批 2~3 页)
  → SlideIR[]              (布局引擎, 确定性)
  → DeckIR                 (组装 + 校验)
  → .pptx + DeckVersion    (渲染 + 落库)
```

`DeckIR` 仍然是单一的渲染契约，前端不用改；新增的是它上游的语义层。

---

## 4. 领域模型

### 4.1 新增语义模型 `app/content_ir.py`

```python
class SlidePlan(BaseModel):
    id: str
    kind: Literal["cover", "section", "bullets", "two_column",
                  "image_text", "quote", "chart", "summary"]
    title: str
    key_points: list[str] = []      # 2~5 条，给生成层做约束
    intent: str = ""                # 这一页要表达什么，给生成层看

class DeckOutline(BaseModel):
    title: str
    subtitle: str = ""
    audience: str = ""
    tone: str = "专业"
    theme_hint: str = "浅色商务"
    slides: list[SlidePlan]         # 3~20 页

class ContentBlock(BaseModel):
    kind: Literal["heading", "paragraph", "bullets", "quote", "image", "chart", "stat"]
    text: str = ""
    items: list[str] = []
    level: int = 0
    source: str = ""                # image/search 用
    value: str = ""                 # stat 用

class SlideContent(BaseModel):
    id: str
    kind: str
    title: str
    subtitle: str = ""
    blocks: list[ContentBlock]
    speaker_notes: str = ""
```

约束：

- `DeckOutline.slides` 3~20 页，超出直接截断/报错，控制成本。
- `SlideContent.blocks` 每页最多 6 个块；正文文本总长上限（如 600 字），超出由生成层要求模型压缩，而不是布局层硬塞。
- 所有模型 `extra="forbid"`，与 `slide_ir.py` 保持一致。

### 4.2 持久化表变更

新增：

| 表 | 字段 | 说明 |
| --- | --- | --- |
| `deck_versions` | id, deck_id, version, outline_json, ir_json, created_by_run_id, label, created_at | 每次成功生成/显式保存落一版；唯一约束 (deck_id, version) |
| `attachments` | id, message_id, filename, content_type, size, storage_key, parsed_text, status, created_at | 替代 `AgentMessage.attachments` 里的裸 JSON，保留旧字段做兼容 |

修改：

| 表 | 变更 |
| --- | --- |
| `decks` | 加 `version:int=1`（当前版本指针，避免从 ir_json 里猜） |
| `agent_runs` | 加 `outline_json`、`result_json`、`edit_scope`、`cancel_requested` |
| `agent_sessions` | 结束时回写 `status`（`idle/running/failed`），修掉现在永远 `running` 的问题 |

迁移：`alembic/versions/0003_business_layer.py`，回填所有现存 deck 的 version=1，并把当前 `ir_json` 写一条 `deck_versions`。

---

## 5. 生成层（DeepSeek）

### 5.1 配置 `app/config.py`

```ini
DEEPSEEK_API_KEY=
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-flash                 # 即 DeepSeek-V4.1-Flash-1017
DEEPSEEK_TIMEOUT_SECONDS=120
DEEPSEEK_MAX_SLIDES=20
AGENT_PROVIDER=auto                           # auto | deepseek | mock
```

注意事项：

- 模型 ID 必须写 **`deepseek-flash`**。`deepseek-v4.1-flash` 是已过期的 beta 名称，直接传会报错；旧名 `deepseek-v4-flash` 仍可路由，但底层已由 V4.1-Flash 承接。
- `base_url` 用 `https://api.deepseek.com`（官方同时接受带 `/v1` 的写法），裸 httpx 调用时拼接 `/chat/completions`。
- `auto` 的语义：有 Key 用 DeepSeek，没有就用 Mock，并在 run 事件里注明 `provider=mock`，避免前端把假数据当真的。

### 5.2 Provider 接口

保持 `provider.py` 里的 `generate()` 不动，新增更细的接口，编排层依赖它：

```python
class AgentProvider(Protocol):
    name: str
    def plan_outline(self, req: AgentRequest, current: DeckIR | None) -> DeckOutline: ...
    def generate_slide(self, plan: SlidePlan, outline: DeckOutline,
                       req: AgentRequest, context: list[str]) -> SlideContent: ...
```

`MockAgentProvider` 同步实现这两个方法：按 prompt 生成 4~6 页固定结构，保留现有「无后端也能演示」的能力。

### 5.3 调用方式

- 用已有的 `httpx` 调 `POST {base}/chat/completions`，不引入新 SDK（用 `openai` SDK 也可以，但没必要多一个依赖）。
- 请求参数：`model=deepseek-flash`、`temperature=0.4`、`max_tokens`（DeepSeek 用这个字段，不是 `max_completion_tokens`）、`messages=[system, user]`、`response_format={"type": "json_object"}`。
- DeepSeek 的 JSON 模式要求提示词里出现 “json” 字样并给出格式示例，否则可能返回空内容或非 JSON；空 `content` 一律按失败处理。
- 主路径用 `json_object` + 本地 Pydantic 校验；`json_schema` 只在确认账号支持后作为可选开关，不作为依赖。
- V4.1-Flash 上下文足够大，不需要分块；页数仍限制在 20 页以内控制成本和质量。

### 5.4 结构化输出与修复

```
raw = call_deepseek(prompt)
if not raw.strip(): raise EmptyCompletion
text = strip_markdown_fence(raw)          # ```json ... ```
data = json.loads(text)
model = Outline/Content.model_validate(data)
```

任一步失败 → 带上 `ValidationError` 原文重试一次（「你的输出有以下错误：…，只输出修正后的 JSON」）→ 再失败则该页退回模板内容并记录 `run.warning` 事件。最多 2 次，避免无限烧 token。

其他错误：

| 情况 | 处理 |
| --- | --- |
| 429 / 5xx | 指数退避重试 2 次（1s、2s） |
| 401 / 403 | 立即失败，事件里提示检查 Key，不降级 Mock（避免掩盖配置错误） |
| 超时 | 重试 1 次，仍失败则整个 run 失败 |
| 内容过短/页数不符 | 由 Pydantic 约束兜底，不额外调模型 |

### 5.5 提示词

三个模板放 `agent/prompts.py`：

1. **outline**：角色（资深演示文稿策划）+ 用户需求 + 明确要求「只输出 json」+ 一个完整 JSON 示例 + 页数/每页 key_points 数量约束。
2. **slide**：大纲 + 当前页 plan + 上一页标题（保证衔接）+ 明确要求「只输出 json」+ JSON 示例 + 字数上限。
3. **repair**：原始输出 + 校验错误 + 「只返回修正后的 json，不要解释」。

三个模板都显式包含 “json” 一词并给出示例，满足 DeepSeek JSON 模式的触发条件。

提示词里明确：**不要输出坐标、字体大小、颜色**；这些由布局层负责。这是语义层和展示层的分界线。

---

## 6. 布局层

### 6.1 职责

`layout/engine.py` 接收 `SlideContent + theme`，输出 `SlideIR`。纯函数、无 IO、可单测。

### 6.2 模板

`layout/templates.py` 注册表，每种 `kind` 一个函数：

| 模板 | 结构 |
| --- | --- |
| `cover` | 大标题 + 副标题 + 底部信息条 |
| `section` | 章节序号 + 标题 + 一句导语 |
| `bullets` | 标题 + 3~5 条要点（支持二级） |
| `two_column` | 标题 + 左右两栏（对比/并列） |
| `image_text` | 左图右文或上文下图 |
| `quote` | 居中大字引言 + 出处 |
| `stat` | 2~4 个大数字卡片 |
| `summary` | 标题 + 三条结论 + 结束语 |

画布 13.333×7.5 英寸，安全边距 0.6 英寸，标题基线区 0.9~1.7，正文区 1.9~6.7。所有模板共享一组网格常量，避免每个模板各写一套。

### 6.3 文本适配 `textfit.py`

不引入字体渲染依赖，用保守估算：

```
中文每字宽 ≈ font_size * 1.0 pt
西文每字宽 ≈ font_size * 0.55 pt
可用宽度/高度 → 行数 → 是否溢出
```

策略按优先级：

1. 字号在 `[18, 32]` 内逐级下调（每次 -2）。
2. 仍溢出 → 减少条目（保留前 N 条），并给 `slide.notes` 追加「已省略 X 条」。
3. 仍溢出 → 拆分页面（仅 bullets 模板）。

结果写进 `element.metadata`，方便调试和后续前端提示。

### 6.4 主题

`theme` 先支持一组内置主题（`light_business` / `dark` / `warm`），字段：背景色、标题色、正文色、强调色、字体。模型只给 `theme_hint`，映射到内置主题，不允许自由颜色值——否则配色必然失控。

---

## 7. 渲染层

用 `python-pptx` 在进程内渲染，替换 `stub://`。理由：

- 少一个服务、少一套部署；
- `RendererClient` 已经是抽象点，替换实现不影响调用方；
- README 里承诺的 TS renderer 短期不补，等有独立扩缩容需求再拆。

映射：

| IR | python-pptx |
| --- | --- |
| slide.width/height | `prs.slide_width/height`（英寸 → Emu） |
| background | slide background fill |
| TextElement | textbox，`word_wrap=True`，段内多行拆分 |
| ShapeElement | `add_shape`，矩形/圆角/椭圆；`line` 用 connector 或细矩形 |
| ImageElement | `add_picture`，本地路径或下载后的临时文件；`contain/cover` 用裁剪框模拟 |
| rotation / flip | 对应 XML 属性 |
| notes | `slide.notes_slide.notes_text_frame.text` |

已知限制（写进文档，不在本期解决）：渐变、阴影、透明度动画、艺术字。透明度通过 `a:alpha` XML 支持，其余忽略。

输出路径：`data/{deck_id}/{version}.pptx`，新增 `GET /api/v1/decks/{deck_id}/download` 返回 `FileResponse`，下载名用 deck.title。

---

## 8. API 变更

新增：

| 方法 | 路径 | 作用 |
| --- | --- | --- |
| GET | `/api/v1/decks/{deck_id}/download` | 下载当前版本 PPTX |
| GET | `/api/v1/decks/{deck_id}/versions` | 版本列表 |
| POST | `/api/v1/decks/{deck_id}/versions/{version}/restore` | 回滚 |
| POST | `/api/v1/agent/sessions/{session_id}/attachments` | multipart 上传 |
| POST | `/api/v1/agent/runs/{run_id}/cancel` | 请求取消 |
| DELETE | `/api/v1/decks/{deck_id}` | 删除 deck |
| DELETE | `/api/v1/projects/{project_id}` | 删除项目 |

修改：

- `DeckRead` 增加 `version`、`outline`、`download_url`。
- `AgentRunRead` 增加 `provider`、`edit_scope`、`outline`。
- SSE 事件新增 `outline.ready`、`slide.ready`（payload 带 `index` 和该页 IR），前端可逐页上屏。

SSE 同时改造：

- 同步生成器 → `async def` + `asyncio.sleep`，配合 `await request.is_disconnected()`；
- 支持 `Last-Event-ID` 请求头，断线重连不丢事件；
- 终态判断保留，但增加心跳注释帧（`:\n\n`）防代理超时。

---

## 9. 编排与多轮

### 9.1 单次 run

```
intake           读取消息、附件文本、当前 deck
plan_outline     LLM → DeckOutline        → 事件 outline.ready
generate_slides  分批 LLM → SlideContent[] → 每页事件 slide.ready
layout           布局引擎 → SlideIR[]      → 事件 deck.ir_updated
validate         DeckIR 校验（含边界/元素数）
render           python-pptx → 文件
persist          写 Deck + DeckVersion + run 终态
```

每步沿用现有 `_progress()` 的写法，事件类型不变，前端无需改动就能继续工作。

### 9.2 多轮编辑

不能继续「拿最新一条消息重新生成整份」。改为：

1. 组装上下文：会话最近 6 条消息 + 当前 outline + 选中页的 `SlideContent`（需在 IR 的 `metadata` 里保留 `content_json`，或按版本反查）。
2. 轻量意图判断（规则优先，LLM 兜底）：`regenerate_deck | add_slide | edit_slide | restyle | export`。
3. `edit_slide`：只让模型重写该页 `SlideContent` → 布局 → 替换该页 → 新版本。
4. `add_slide`：生成新 `SlidePlan` + `SlideContent`，插入指定位置。
5. `restyle`：不调模型，换主题重排全部页。
6. `export`：直接走下载。

`AgentRun.edit_scope` 记录 `{kind, slide_id}`，方便前端展示「本次只改了第 3 页」。

### 9.3 附件

只做「文本可提取」的格式：`.txt/.md/.pdf/.docx`。上传后解析为纯文本存 `attachments.parsed_text`，截断到 20k 字，拼进 outline 提示词。`.pptx` 作为参考模板解析文字，本期不做版式复用。

---

## 10. 任务与可靠性

本期不引入 Redis，先把单机做对：

- run 开始时写 `heartbeat_at`；启动时扫描 `queued/running` 且心跳超时的 run，标记 `failed` 并写事件。
- `cancel_requested` 在每个 stage 之间检查，命中则终止并写 `run.canceled`。
- `run_agent` 幂等：同一 run 重复执行时若已终态直接返回。
- `append_event` 的 `max(sequence)+1` 改为 `SELECT ... FOR UPDATE` 或捕获唯一冲突后重试，避免并发撞约束。
- 下一阶段再接 `arq`/Celery + Redis；接口不变，只换 `_run_agent_background` 的实现。

---

## 11. 目录结构（新增）

```
backend/app/
  content_ir.py              语义内容模型
  layout/
    __init__.py
    engine.py                模板分发、组装 DeckIR
    templates.py             8 个版式
    textfit.py               文本测量与收缩/拆页
    theme.py                 内置主题
  agent/
    provider.py              接口 + Mock（改造）
    deepseek.py              DeepSeek 适配器
    prompts.py               3 个提示词模板
    json_repair.py           去围栏、解析、校验、修复重试
    orchestrator.py          outline → slides → layout
  render/
    pptx.py                  python-pptx 渲染
  services/
    renderer_client.py       stub / 本地渲染切换（改造）
    storage.py               文件路径与下载（预留 S3 接口）
tests/
  test_content_ir.py
  test_layout.py
  test_textfit.py
  test_deepseek_provider.py  httpx.MockTransport
  test_pptx_render.py        渲染后用 python-pptx 回读断言
  test_orchestrator.py
```

依赖新增：`python-pptx>=0.6.23`。不新增其他运行时依赖。

---

## 12. 分阶段实施

### P1 生成层 + 语义层（3~4 天）

- `content_ir.py`、`config.py`、`deepseek.py`、`prompts.py`、`json_repair.py`
- Mock 实现新接口
- 单测：JSON 修复、超时/429/401 分支、页数约束

验收：给定 prompt 能拿到合法 `DeckOutline` 和每页 `SlideContent`；无 Key 时走 Mock。

### P2 布局层（3~4 天）

- `layout/*` 全套 + 8 个模板 + `textfit`
- 单测：每模板输出无越界、字数上限、缩小/拆页分支

验收：任意 `SlideContent` 都能稳定产出通过 `slide_ir` 校验的 `SlideIR`，且视觉上有基本层次。

### P3 渲染 + 下载（2 天）

- `render/pptx.py`、`download` 接口
- 单测：生成文件可被 python-pptx 重新打开，页数/文本/图片数量一致

验收：8 页示例能下载并正常打开。

### P4 编排 + 多轮 + 版本（3~4 天）

- `orchestrator.py` 替换 `run_agent` 的硬编码流程
- `deck_versions`、回滚、`edit_scope`
- SSE 改造

验收：第 1 节的三条验收标准全部通过。

### P5 附件、取消、可靠性（2~3 天）

- 附件上传/解析、取消、心跳恢复
- P6（后续）：用户/配额/对象存储/队列

总计约 2.5~3 周（单人）。P1~P3 完成即可演示真实生成与导出；P4 之后才算「可迭代」。

---

## 13. 风险与取舍

| 风险 | 应对 |
| --- | --- |
| DeepSeek JSON 模式可能返回空内容/坏 JSON | 显式要求 “json” + 示例；空内容按失败处理；校验 + 最多 2 次修复 + 模板兜底 |
| 布局质量需要反复调 | 模板少而稳（8 个），先保证不越界、层级清晰，再谈美观 |
| 中文文本测量偏差 | 保守估算 + 允许 -2 字号缓降；渲染后不溢出是硬指标 |
| token 成本 | 大纲 1 次 + 每批 2~3 页；页数上限 20；修复最多 2 次 |
| 进程内任务丢失 | 心跳 + 启动扫描；队列留到 P6 |
| python-pptx 能力边界 | 主题只做纯色/透明度；渐变、阴影、动画明确不支持 |
| 旧数据兼容 | 迁移回填 version=1；`DeckIR` 契约不变，前端零改动 |

---

## 14. 待确认

1. **模型与 Key**：确认使用 `deepseek-flash`，并提供 `DEEPSEEK_API_KEY`（没有 Key 时自动走 Mock）。
2. **渲染位置**：确认用后端 `python-pptx`，不再补 TS renderer 服务。
3. **模板范围**：8 个模板是否覆盖你的业务场景，是否需要「表格」「时间线」。
4. **附件优先级**：P5 是否可延后到有真实用户之后。

---

## 参考资料

- DeepSeek 首次调用 API：<https://api-docs.deepseek.com/zh-cn/>
- DeepSeek JSON Output：<https://api-docs.deepseek.com/guides/json_mode/>
- DeepSeek 模型与价格（`deepseek-flash` = V4.1-Flash-1017）：<https://api-docs.deepseek.com/quick_start/pricing>
