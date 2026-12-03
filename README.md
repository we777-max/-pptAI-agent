# PPT Agent Starter Monorepo

这是一个面向“完整画布编辑器”的第一阶段可运行骨架。当前前端已经可以连接 `backend/`：新建 PPT 先进入居中的 Agent 创作页，消息通过 FastAPI + SSE 进入 LangGraph 兼容的 Agent 工作流。首次创作先生成可审阅的方案，用户确认后排版成 Deck IR、渲染 PPT 并切换到画布。内置布局生成的 Deck 可直接在画布上逐元素编辑（拖动、改文字/颜色/大小），也可随时切到只读预览；PPTAgent 高保真 Deck 为保证版式还原强制只读，修改统一通过右侧 AI 助手完成。支持 9 套内置风格模板（左侧模板库或输入框 `@` 引用），启用 PPTAgent 时整份生成默认输出高保真产物。未启动后端时仍保留本地演示降级模式，方便单独开发 UI。

## 目录

```text
backend/                 FastAPI + SQLAlchemy + Alembic + LangGraph
renderer/                TypeScript + PptxGenJS HTTP 渲染服务
web/                     React/Vite 画布编辑器
sample/deck.json         可直接提交的最小 Deck IR
docker-compose.yml       PostgreSQL、API、Renderer、Web
```

## 快速启动（Docker）

```bash
docker compose up --build
```

启动后：

- API 文档：http://localhost:8010/docs
- 健康检查：http://localhost:8010/healthz
- 前端画布：http://localhost:3000
- Renderer 健康检查：http://localhost:3001/healthz

创建项目、deck 并生成：

```bash
PROJECT=$(curl -s -X POST http://localhost:8010/api/v1/projects \
  -H 'content-type: application/json' \
  -d '{"name":"Demo"}' | jq -r .id)

DECK=$(jq --arg project_id "$PROJECT" '.project_id = $project_id' sample/deck.json | \
  curl -s -X POST http://localhost:8010/api/v1/decks \
    -H 'content-type: application/json' -d @- | jq -r .id)

JOB=$(curl -s -X POST "http://localhost:8010/api/v1/decks/$DECK/generate" | jq -r .id)
curl "http://localhost:8010/api/v1/jobs/$JOB"
```

生成文件会写入 Compose 的 `pptx-data` volume；API 返回 `output_path`。生产环境应把该目录替换为 S3/OSS 适配器。

## 本地开发

### Windows 一键启动

在项目根目录双击 `start-dev.cmd`，或在 PowerShell 执行：

```powershell
.\start-dev.ps1
```

脚本会自动打开后端和前端窗口，并访问 http://localhost:3000。第一次运行会创建 `backend/.venv` 并安装后端依赖，也会安装前端 `node_modules`。

### 模型配置（本地）

后端通过 `pydantic-settings` 读取 `backend/.env`，同时也支持系统环境变量（环境变量优先级更高）。首次使用：

```bash
cd backend
cp .env.example .env
```

编辑 `backend/.env`，至少填入：

```ini
AGENT_PROVIDER=auto
AGENT_ARCHITECTURE=multi
AGENT_MAX_PARALLEL_WRITERS=3
AGENT_REVIEW_MAX_ROUNDS=1
AGENT_RUN_TOKEN_BUDGET=30000
AGENT_VISION_ENABLED=true
# 可选：填入当前供应商支持图片输入的模型；留空则沿用文本模型。
AGENT_VISION_MODEL=
AGENT_VISION_MAX_IMAGES=5

MINIMAX_API_KEY=你的 MiniMax API Key
MINIMAX_BASE_URL=https://api.minimax.cn/v1   # 国际站用 https://api.minimax.io/v1
MINIMAX_MODEL=MiniMax-M3.1-Flash
```

`AGENT_PROVIDER` 可选 `auto | minimax | deepseek | mock`：

- `auto`：优先 MiniMax，其次 DeepSeek，都没有 Key 时回退本地演示模式；
- `minimax` / `deepseek`：强制使用指定 provider，Key 缺失时启动该次运行会报错；
- `mock`：只用本地演示数据。

`.env` 已被 `.gitignore` 忽略，不要提交。修改后重启后端生效。

### API

```bash
cd backend
python -m venv .venv
. .venv/bin/activate        # Windows: .venv\\Scripts\\Activate.ps1
pip install -e '.[dev]'
alembic upgrade head
uvicorn app.main:app --reload --port 8010
pytest -q
```

默认 `RENDERER_URL=local://renderer`，后端内置的 python-pptx 渲染器会把 Deck IR 直接写成真实可打开的 `.pptx`（文本、形状、图片、背景、备注都会写入）。`stub://renderer` 只写 JSON 文件用于调试，下载接口会拒绝这种文件；连接独立的 `renderer/` 服务时设置 `RENDERER_URL=http://localhost:3001`。

生成后的文件位于 `OUTPUT_DIR`（默认 `backend/data`），可通过 `GET /api/v1/decks/{deck_id}/download` 下载，前端顶栏的“导出 PPTX”就是走这条链路。

### PPTAgent 创意排版（可选）

`PPTAgent-main` 被接成独立的浏览器排版 Sidecar，不会替换现有业务 Agent、RAG、记忆或画布。启用后，新增的 Creative Designer Agent 为每页生成受控 HTML/CSS，Sidecar 使用 PPTAgent + Chromium 得到真实布局与预览，再把文本、形状和图片转回 Deck IR；非 artifact 模式下生成后仍能在网页画布中逐元素编辑，生成高保真 PPTX 产物时画布为只读预览。模型生成的 HTML 禁止脚本、事件处理器、表单、远程资源和任意主机文件访问。

先启动 Sidecar：

```powershell
docker compose -f docker-compose.pptagent.yml up --build -d
```

再编辑 `backend/.env`：

```ini
PPTAGENT_MODE=auto
PPTAGENT_SERVICE_URL=http://127.0.0.1:8091
PPTAGENT_TIMEOUT_SECONDS=180
PPTAGENT_BUILD_ARTIFACT=false
```

重启后端后访问 `http://127.0.0.1:8010/api/v1/integrations/pptagent/status`。返回 `ready` 表示创意排版已启用；`auto` 模式下，容器未启动、超时或页面校验失败都会写入 `creative.fallback` 事件并退回内置布局。验收环境可用 `required` 禁止静默降级。第一次构建镜像需要下载 PPTAgent、Chromium 与 LibreOffice，耗时会明显长于普通后端启动；正式发布前应在 `docker-compose.pptagent.yml` 中把 `PPTAGENT_REF` 从 `main` 固定到经过审查的提交或版本。

### Renderer

```bash
cd renderer
npm install
npm run dev
npm test
```

### Web 前端（当前推荐：独立运行）

前端是独立的 React/Vite 应用；模板库、参考资料、品牌规范、长期记忆、Skills 与 MCP 管理需要启动 API：

```bash
cd web
npm install
npm run dev
```

然后打开 http://localhost:3000。页面结构：左侧是导航（模板库/参考资料/品牌规范/技能插件，悬停有用途提示）与历史项目；中间画布提供「可编辑 / 不可编辑」两种模式：内置布局生成的 Deck 默认可编辑，点击元素可拖动位置，右侧「元素编辑」面板可修改文字、字号、颜色、形状、图片并插入/删除元素，编辑后自动保存；高保真 Deck 强制只读（高保真由 PPTAgent 真实排版，视觉质量更高，但为保证版式还原不开放元素级编辑）。右侧 AI 助手始终可用。

点击“新建 PPT”进入居中的 AI 创作页。输入框支持 `@` 引用：输入 `@` 会弹出「模板 + 技能」两组候选（支持 ↑/↓/Enter/Escape 键盘导航），选中模板后本次生成锁定该视觉风格，选中技能等于快速指定技能。技能下拉（创作页与 AI 面板各一处）直接显示技能描述与适用场景，不再只显示技术名称。首次提交创作需求后立即切换到编辑器并显示空白画布，Agent 在右侧生成方案（标题 + 每页布局、标题、要点）；点击“确认并生成 PPT”后，后端才把方案排版成 Deck IR、渲染并填充画布。对方案不满意可以直接继续输入修改要求，新方案会替换旧方案。

编辑页的 Agent 输入框有“仅当前页 / 整份”范围开关：“仅当前页”只重做当前选中的页面（`target_slide_id`），其余页面原样保留；“整份”重新生成整套 slides（不经过方案确认）。对话先识别 `chat / plan / apply`：寒暄、提问和需求讨论直接调用模型对话；明确要求方案/大纲时，整合历史需求与附件生成待确认方案；明确修改 PPT 时执行画布修改。明确指令走快速规则，模糊表达由当前配置的模型结合历史判断，模型不可用时默认对话。会话记忆采用“早期对话增量摘要 + 最近消息”（`AGENT_HISTORY_MESSAGES` 默认 12 条），摘要保存在会话级 `agent_memories`，保留主题、受众、页数、风格、约束和用户纠正；每次运行固定上下文快照，确认方案时复用，不读入后续消息。两个输入框都支持 📎 上传附件：文档提取文本后随消息送给模型；图片先交给图片理解 Agent，Planner、Slide Writer 和 Visual Director 只读取它的结构化结论。

右侧 Agent 面板把执行过程收敛为一张可展开的状态卡：运行时显示当前阶段和用时，结束后折叠为“共用时”；展开后可查看各角色开始/完成/耗时、图片用途结论，以及失败后的重试/降级与断线续连。前端会携带最后事件序号自动重连，后端按 `Last-Event-ID` 补发未收到的事件。输入框中 `Enter` 发送消息，`Shift+Enter` 换行（中文输入法组词时不会误发送）。导出按钮在高保真 Deck 上直接下载 PPTAgent 构建的 PPTX，其余 Deck 走内置渲染。后端没有运行时，前端会使用本地 Mock 结果。

### 风格模板

后端内置 9 套风格模板（`GET /api/v1/templates`）：新科技、杂志奢华、活泼波普、自然有机、东方古典、学术编辑、柔和渐变、深色商务、简约商务。每套模板对应一组配色、字体与构图体系（实现见 `backend/app/agent/design_language.py` 的 `STYLE_PROFILES` + `TEMPLATE_LABELS`）。使用方式：左侧「模板库」点击“用这个风格”预选，或在输入框输入 `@` 选择；发送消息时作为 `style_template` 字段传给后端，Visual Director 会用最高权重锁定该风格（`select_style_profile` 的命名 hint）。不指定模板时仍按需求关键词自动匹配。

## 第一阶段数据模型

- `projects`：工作区/项目。
- `decks`：一个可编辑 deck，`ir_json` 保存版本化的 Deck IR 快照。
- `generation_jobs`：异步生成任务及状态机（`queued -> validating -> rendering -> completed|failed`）。
- `agent_sessions`：一个项目/Deck 的 Agent 会话，状态在 `idle/running/failed` 之间切换。
- `agent_messages`：用户消息、附件引用和可选的 `target_slide_id`（仅改某一页时使用）。
- `agent_runs`：一次 Agent 运行、`mode`（`plan` 先出方案 / `apply` 直接生效）、方案内容 `plan_json`、当前步骤、`heartbeat_at`（用于回收僵死任务）和 `cancel_requested`。
- `agent_tasks`：Vision Intake、Supervisor、Planner、Slide Writer、Visual Director、Reviewer 的逐次执行记录，包含输入/输出、状态、耗时、模型和估算 token。
- `agent_events`：可回放的进度、Deck IR 更新、渲染和取消事件，按 `sequence` 递增，前端通过 SSE 消费并支持 `Last-Event-ID` 续传。
- `attachments`：上传文件的元数据、存储路径、解析后的文本及可复用的图片理解结论。
- `deck_versions`：每次 AI 生成或修改后的语义内容、视觉说明和 Deck IR 快照，可作为后续回滚基础。
- `knowledge_documents / knowledge_chunks`：参考资料（原灵感库）原文及可检索切片，返回片段时保留文档与序号引用；上传附件时可一键存入。
- `agent_memories`：项目/会话级记忆，自动记录用户明确表达的偏好，并保存隔离于其他会话的早期对话摘要；摘要只供本会话使用，不进入普通跨会话检索。
- `brand_assets`：品牌规范库——颜色（主/辅色，硬覆盖模板配色）、字体（硬覆盖排版）、Logo、语气和规范文字，供 Planner、Visual 与 Reviewer 使用。
- `agent_skills`：已安装的声明式技能、角色白名单与调用策略，不执行任意 Python/脚本。技能库提供现成 PPT 技能；项目根目录 `.dsh/skills` 与 `.agents/skills` 中的 `SKILL.md` 会被自动发现。
- `mcp_servers / mcp_tools`：远程 HTTP MCP 服务、工具 schema、启用状态和角色权限。

迁移在 `backend/alembic/versions/`，当前最新为 `0007_knowledge_memory_mcp_skills.py`。API 启动时默认自动建表（`AUTO_CREATE_TABLES=true`），部署时建议只使用 Alembic；已有数据库执行 `alembic upgrade head` 即可升级到最新结构。

## Slide IR 约定

`backend/app/slide_ir.py` 是单一事实来源，Pydantic 模型同时提供运行时校验和 JSON Schema。支持：

- 文本：多行字符串、字体、字号、对齐、颜色
- 形状：矩形、圆角矩形、椭圆、线条，填充和描边
- 图片：本地路径、URL 或 data URI，`contain|cover|stretch`
- slide 画布尺寸、背景、notes、扩展 metadata

导出 JSON Schema：

```bash
cd backend
python -c "from app.slide_ir import DeckIR; import json; print(json.dumps(DeckIR.model_json_schema(), ensure_ascii=False, indent=2))"
```

## 工作流

`backend/app/workflow/graph.py` 使用 LangGraph（未安装时自动降级到同样语义的内置 runner），节点为：

1. `validate_ir`：验证 deck IR 和元素边界。
2. `prepare_render`：补充渲染元数据，固定 job 关联信息。
3. `render_pptx`：调用 Renderer HTTP API、内置 python-pptx 渲染器（`local://`）或 stub。
4. `persist_result`：写回 job 状态和输出路径。

Agent 对话链路采用“Vision Intake + Supervisor 编排 + 专家 Agent + 确定性布局/渲染”的多 Agent 协作：

1. 接口保存用户消息并把 run 绑定到准确的 `input_message_id`，避免同一会话并发消息串任务。空白 deck 也可闲聊；明确创作先进入 `plan`，方案请求在已有 deck 中仍进入 `plan`，明确编辑进入 `apply`，其余对话进入 `chat`。
2. `Vision Intake Agent` 只接收图片二进制，输出用途、摘要、可信度和是否要用户确认；其余角色只看结构化结论。
3. `Supervisor Agent` 识别新建、整份修改、单页修改或换风格，并生成有预算和阶段边界的 `RunPlan`。
4. 编排器先按请求检索相关知识切片、项目/会话记忆和品牌规范，再从已启用技能中按场景、关键词和调用策略选择少量相关 Skill；只有选中的完整技能说明会进入模型上下文。Planner 再读取有限历史、附件、图片结论和这些带来源上下文，生成 `DeckBrief` 与语义大纲。首次创作推送 `plan.proposed` 后停在 `awaiting_confirmation`，不写 Deck IR、不渲染。
5. 用户确认后，声明式工作流按 `RunPlan.stages` 执行。单页编辑先生成紧凑语义计划；纯换风格直接复用现有正文，不再无意义地调用 Planner/Writer。`Slide Writer Agent` 按页并行，RAG 和与任务相关的 Skill 会在角色边界内读取。
6. `Visual Director Agent` 依据内容类型、用户风格词、品牌规范和相邻页面选择风格；品牌色/字体是硬约束，会直接覆盖所选模板的配色与字体，并发送 `brand.applied` 事件，选择主题、模板、构图、密度与视觉母题；不再为所有页面固定使用 `clean_business + bullets`。
7. 当 `PPTAGENT_MODE` 启用时，`Creative Designer Agent` 按页并行生成受控 HTML，且发生在最终审核之前。`Reviewer Agent` 同时检查内容存在性、需求覆盖、文字负载、模板/构图重复、素材使用和创意页覆盖；标题占位页不能再被判为成品。Sidecar 不可用时 `auto` 模式会使用 `deterministic_visual_v2` 回退，它仍会落实主题色、背景、字体与分栏/主视觉/数据/流程构图，`required` 模式则失败。
8. 工作流为每个阶段、Agent 任务和工具调用记录成对生命周期事件与 checkpoint；取消会传播到阶段/工具边界，任务总量和 Token 预留会在启动任务前阻止失控扩张，契约/预算错误不会被盲目重试。
9. 后端创建 `deck_versions` 快照，校验 IR、生成真实 `.pptx`，最后把 run/session 置为终态。Agent 不能直接写数据库、Deck IR 或触发渲染。

所有工具都集中在 `backend/app/agent/tools/` 注册，由 `ToolExecutor` 在运行时再次检查角色白名单。公共只读工具包括 run/deck/历史上下文；检索工具提供 RAG、记忆和品牌上下文；Skill 工具只返回受控工作规范；MCP 工具只有在服务、工具均启用且角色被授权时才允许调用。MCP HTTP 客户端优先使用 `2026-07-28` 无状态协议，并自动兼容 `2025-11-25` 初始化握手服务。Planner 可提交 brief/outline；Writer 只可读取页面计划并提交 `SlideContent`；Visual 只可读取模板/主题并提交 `VisualSpec`；Reviewer 只可执行质量检查并提交 `ReviewReport`。版本写入、Deck 更新和渲染属于系统能力，不注册给模型。

用户提交新的生成或修改指令时，同一会话里尚未确认的旧方案会自动作废；闲聊保留待确认方案（`run.canceled`，`reason=superseded`）。

进度通过 SSE 推送：按 `sequence` 断点续传（`Last-Event-ID`）、每 15 秒发送心跳、前端断线自动重连；`workflow.*`、`agent.task_*` 与 `tool.*` 事件可以还原完整执行链。`POST /api/v1/agent/runs/{run_id}/cancel` 可以请求取消，服务启动时会回收心跳过期的僵死 run。

后续可在 `prepare_render` 前插入素材检索、版式优化和人工审批节点，而无需改变 API 契约。

## API 摘要

| 方法 | 路径 | 作用 |
| --- | --- | --- |
| GET | `/healthz` | 服务和数据库存活检查 |
| GET | `/api/v1/templates` | 内置风格模板目录（9 套，含中文名、描述与配色） |
| GET | `/api/v1/integrations/pptagent/status` | 查询 PPTAgent Sidecar 是否关闭、不可用或已就绪 |
| POST | `/api/v1/projects` | 创建项目 |
| GET | `/api/v1/projects` | 项目列表 |
| GET | `/api/v1/projects/{project_id}/history` | 项目历史 Deck |
| POST | `/api/v1/decks` | 创建并校验 Deck IR |
| GET | `/api/v1/decks/{deck_id}` | 获取 deck |
| PATCH | `/api/v1/decks/{deck_id}` | 保存画布和标题 |
| POST | `/api/v1/decks/{deck_id}/generate` | 创建生成 job |
| GET | `/api/v1/decks/{deck_id}/download` | 下载渲染好的 `.pptx`（stub 文件返回 409） |
| GET | `/api/v1/decks/{deck_id}/versions` | 查询 Deck 的 AI 版本记录 |
| GET | `/api/v1/jobs/{job_id}` | 查询 job |
| POST | `/api/v1/attachments` | 上传文档或 PNG/JPG/WEBP 图片（最大 10MB）；图片会在提交 Agent 任务后识别用途 |
| GET/POST | `/api/v1/knowledge` | 查看或写入参考资料（创作时自动检索引用） |
| POST | `/api/v1/knowledge/search` | 返回带来源和相关度的知识切片 |
| POST | `/api/v1/knowledge/from-attachment` | 把已解析附件加入知识库 |
| GET/POST | `/api/v1/memories` | 管理项目/会话长期记忆 |
| GET/POST | `/api/v1/brand-assets` | 管理品牌颜色、字体、语气、Logo 与规范 |
| GET/POST | `/api/v1/skills` | 管理声明式 Skill，PATCH 可启用/停用 |
| GET | `/api/v1/skills/catalog` | 查看内置 PPT 技能库及安装状态 |
| POST | `/api/v1/skills/catalog/{name}/install` | 安装或重新启用技能库中的 Skill |
| POST | `/api/v1/skills/recommend` | 根据本次 PPT 需求推荐相关 Skill |
| GET/POST | `/api/v1/mcp/servers` | 管理 HTTP MCP 服务 |
| POST | `/api/v1/mcp/servers/{server_id}/discover` | 发现并同步 MCP tools/list |
| GET/PATCH | `/api/v1/mcp/tools` | 查看或授权 MCP 工具 |
| POST | `/api/v1/agent/sessions` | 创建 Agent 会话 |
| GET | `/api/v1/agent/sessions/{session_id}/messages` | 会话消息列表 |
| POST | `/api/v1/agent/sessions/{session_id}/messages` | 发送 Agent 消息并创建 run，可选 `target_slide_id`、`skill_names`、`style_template` |
| GET | `/api/v1/agent/runs/{run_id}` | 查询 Agent run（含 `mode`、`plan_json`） |
| GET | `/api/v1/agent/runs/{run_id}/tasks` | 查询各专家 Agent 的任务、耗时、token 和错误 |
| POST | `/api/v1/agent/runs/{run_id}/confirm` | 确认方案并开始生成/渲染 |
| POST | `/api/v1/agent/runs/{run_id}/cancel` | 请求取消 run（等待确认时立即生效） |
| GET | `/api/v1/agent/runs/{run_id}/events` | SSE 事件流，支持 `Last-Event-ID` 续传 |

## 下一步建议

1. 增加版本回滚 API 和 `parent_version`，让前端可以一键恢复历史版本。
2. 用 Redis/Celery 或 LangGraph durable execution 替换进程内 `BackgroundTasks`。
3. 增加用户、组织、配额、审计日志和对象存储签名 URL，把 `attachments` 的本地存储迁到对象存储。
4. 接入可选的素材搜索、图像生成和数据分析 Agent，并继续使用工具白名单隔离权限。

