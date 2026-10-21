# PPT Agent Starter Monorepo

这是一个面向“完整画布编辑器”的第一阶段可运行骨架。当前前端已经可以连接 `backend/`：新建 PPT 先进入居中的 Agent 创作页，消息通过 FastAPI + SSE 进入 LangGraph 兼容的 Agent 工作流。首次创作先生成可审阅的方案，用户确认后才排版成 Deck IR、渲染 PPT 并切换到可编辑画布。未启动后端时仍保留本地演示降级模式，方便单独开发 UI。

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

### Renderer

```bash
cd renderer
npm install
npm run dev
npm test
```

### Web 前端（当前推荐：独立运行）

前端是独立的 React/Vite 画布应用，不需要启动 API、数据库、Renderer 或 Docker：

```bash
cd web
npm install
npm run dev
```

然后打开 http://localhost:3000。页面支持编辑文本和形状、插入本地图片、拖动元素、调整位置与大小、图片/形状缩放和水平/垂直翻转、新增页面；修改会自动保存到浏览器 `localStorage`，点击“导出设计稿”可以下载当前 Deck IR JSON。若 API 在 `http://127.0.0.1:8010` 可用，AI 创作会自动创建项目、Deck 和 Agent Session，并通过 SSE 接收进度和 Deck IR；保存按钮会把当前画布同步到后端。

点击“新建 PPT”会进入居中的 AI 创作首页，不会直接显示空白演示文稿。第一次提交创作需求后立即切换到编辑器并显示**空白画布**，Agent 在右侧 AI 助手面板中生成一份方案（标题 + 每页布局、标题、要点）；用户点击“确认并生成 PPT”后，后端才把方案排版成 Deck IR、渲染并填充画布。对方案不满意可以直接继续输入修改要求，新方案会替换旧方案。生成后的元素仍然可以拖动、缩放、旋转、翻转和在属性栏中修改。后端没有运行时，前端会使用本地 Mock 结果，不影响画布交互。

已有内容的演示文稿不再走方案确认，直接执行修改。编辑页的 Agent 输入框有“仅当前页 / 整份”范围开关：

- “仅当前页”会把当前选中的 slide id 作为 `target_slide_id` 发给后端，只替换这一页，其他页面原样保留；
- “整份”会重新生成整套 slides（不经过方案确认）。

同一会话会带上最近若干条历史消息（`AGENT_HISTORY_MESSAGES`，默认 12 条），因此可以连续追问“把标题改短一点”“第二页再补一个案例”等。两个聊天框都支持“📎 上传附件”：文件先上传到 `POST /api/v1/attachments`，后端提取文本（`txt/md/csv/json/pdf/docx/pptx`）后随消息一起送给模型，附件内容仅作参考资料。顶栏“导出 PPTX”会把当前画布保存到后端、触发一次渲染并下载真实的 `.pptx`。

## 第一阶段数据模型

- `projects`：工作区/项目。
- `decks`：一个可编辑 deck，`ir_json` 保存版本化的 Deck IR 快照。
- `generation_jobs`：异步生成任务及状态机（`queued -> validating -> rendering -> completed|failed`）。
- `agent_sessions`：一个项目/Deck 的 Agent 会话，状态在 `idle/running/failed` 之间切换。
- `agent_messages`：用户消息、附件引用和可选的 `target_slide_id`（仅改某一页时使用）。
- `agent_runs`：一次 Agent 运行、`mode`（`plan` 先出方案 / `apply` 直接生效）、方案内容 `plan_json`、当前步骤、`heartbeat_at`（用于回收僵死任务）和 `cancel_requested`。
- `agent_events`：可回放的进度、Deck IR 更新、渲染和取消事件，按 `sequence` 递增，前端通过 SSE 消费并支持 `Last-Event-ID` 续传。
- `attachments`：上传文件的元数据、存储路径和解析后的文本。

迁移在 `backend/alembic/versions/`：`0001_initial.py`、`0002_agent_phase1.py`、`0003_agent_editing_attachments.py`、`0004_agent_plan_confirmation.py`。API 启动时默认自动建表（`AUTO_CREATE_TABLES=true`），部署时建议只使用 Alembic；已有数据库执行 `alembic upgrade head` 即可升级到最新结构。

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

Agent 对话链路是单 Agent 的确定性流水线（不是多 Agent 协作）：

1. `POST /api/v1/agent/sessions/{id}/messages` 保存用户消息、`target_slide_id` 和附件引用，创建 run 并立即返回。**空白 deck 的首次创作**会创建 `mode=plan` 的 run；已有内容的修改创建 `mode=apply` 的 run。
2. `plan` run：后台读取历史、附件文本和当前 Deck IR，调用 MiniMax/DeepSeek（或 mock）生成语义大纲，存入 `agent_runs.plan_json`，推送 `plan.proposed`，状态停在 `awaiting_confirmation`，此时不会修改 deck、也不会渲染。
3. 用户点击确认后调用 `POST /api/v1/agent/runs/{run_id}/confirm`，run 重新进入队列；后台用保存的大纲走 `app/agent/layout.py` 确定性排版成 Deck IR——模型不输出坐标；只改某一页时仅替换目标 slide。
4. 校验 IR、写入 `agent_events`，再调用渲染器生成真实 `.pptx`，最后把 run/session 置为终态并写入助手摘要。`apply` run 跳过方案阶段，直接从第 3 步开始。

用户提交新指令时，同一会话里尚未确认的旧方案会自动作废（`run.canceled`，`reason=superseded`）。

进度通过 SSE 推送：按 `sequence` 断点续传（`Last-Event-ID`）、每 15 秒发送心跳、前端断线自动重连；`POST /api/v1/agent/runs/{run_id}/cancel` 可以请求取消，服务启动时会回收心跳过期的僵死 run。

后续可在 `prepare_render` 前插入素材检索、版式优化和人工审批节点，而无需改变 API 契约。

## API 摘要

| 方法 | 路径 | 作用 |
| --- | --- | --- |
| GET | `/healthz` | 服务和数据库存活检查 |
| POST | `/api/v1/projects` | 创建项目 |
| GET | `/api/v1/projects` | 项目列表 |
| GET | `/api/v1/projects/{project_id}/history` | 项目历史 Deck |
| POST | `/api/v1/decks` | 创建并校验 Deck IR |
| GET | `/api/v1/decks/{deck_id}` | 获取 deck |
| PATCH | `/api/v1/decks/{deck_id}` | 保存画布和标题 |
| POST | `/api/v1/decks/{deck_id}/generate` | 创建生成 job |
| GET | `/api/v1/decks/{deck_id}/download` | 下载渲染好的 `.pptx`（stub 文件返回 409） |
| GET | `/api/v1/jobs/{job_id}` | 查询 job |
| POST | `/api/v1/attachments` | 上传附件并解析文本（最大 10MB） |
| POST | `/api/v1/agent/sessions` | 创建 Agent 会话 |
| GET | `/api/v1/agent/sessions/{session_id}/messages` | 会话消息列表 |
| POST | `/api/v1/agent/sessions/{session_id}/messages` | 发送 Agent 消息并创建 run，可选 `target_slide_id` |
| GET | `/api/v1/agent/runs/{run_id}` | 查询 Agent run（含 `mode`、`plan_json`） |
| POST | `/api/v1/agent/runs/{run_id}/confirm` | 确认方案并开始生成/渲染 |
| POST | `/api/v1/agent/runs/{run_id}/cancel` | 请求取消 run（等待确认时立即生效） |
| GET | `/api/v1/agent/runs/{run_id}/events` | SSE 事件流，支持 `Last-Event-ID` 续传 |

## 下一步建议

1. 将 `ir_json` 改为事件溯源或对象存储快照，并增加 `version`/`parent_version`。
2. 用 Redis/Celery 或 LangGraph durable execution 替换进程内 `BackgroundTasks`。
3. 增加用户、组织、配额、审计日志和对象存储签名 URL，把 `attachments` 的本地存储迁到对象存储。
4. 增加图片素材库、附件可视化预览和渲染失败重试。

