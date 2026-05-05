# KOC Agent

KOC Agent 是一个面向内容增长场景的全栈 AI Agent 项目：

- 前端：Next.js 15 + React 19 + Tailwind
- 后端：FastAPI（异步执行 + SSE 流式输出）
- 基础设施：PostgreSQL + Redis（Docker）

当前核心能力：

- Workflow 智能路由与任务规划（任务理解 / 启发式与 LLM 路由 → **strategy_engine** → **planning** DAG）
- 异步执行编排（节点级事件、分层超时、失败回传）；**Executor** 保持薄，评估与闭环由 API 层编排
- SSE 实时事件流（`GET /api/v1/workflow/stream`）；**POST /api/v1/workflow/run** 走多轮闭环（`loop_controller`）
- 前端 `/workflow` 工作台（时间线、选题两阶段、策略与结果面板）
- 记忆与策略闭环（memory / evolution / Redis 异步记忆任务）

## 架构速览（便于对照代码）

```text
route_query (router + task_understanding)
    → strategy_engine（上下文 / 增长范式 / policy 臂）
    → plan_tasks（DAG / executor_input）
    → WorkflowExecutor（topic / analysis / content 等节点）
    → evaluation → strategy_update（learning / memory / closed_loop）→ result
```

闭环控制权在 `workflow/loop_controller.py`；路由入口在 `workflow/router.py`；SSE 编排见 `api/v1/workflow.py`。

## 目录结构（简版）

```text
koc-agent/
├── docker-compose.yml
├── README.md
├── frontend/                  # Next.js App Router
│   ├── app/
│   │   ├── page.tsx
│   │   ├── workflow/
│   │   │   ├── page.tsx
│   │   │   └── workflow-workspace-page.tsx
│   │   └── components/
│   ├── .env.local             # 可选：NEXT_PUBLIC_API_URL（须与后端端口一致）
│   └── package.json
└── backend/                   # FastAPI
    ├── main.py
    ├── config.py
    ├── requirements.txt
    ├── .env.example
    ├── api/v1/
    │   └── workflow.py
    ├── agents/
    ├── workflow/
    ├── memory/
    ├── evolution/
    ├── services/
    └── models/
```

## 环境要求

- Docker Desktop（或兼容 Docker Engine）
- Python 3.11+
- Node.js 20+

---

## 快速启动（推荐：Docker 一键）

在项目根目录 `koc-agent/` 执行：

```bash
docker compose up -d
```

默认会同时启动：

- `frontend`：<http://localhost:3000>
- `backend`：<http://localhost:8000>（容器内与宿主机映射均为 **8000**）
- `postgres`：`localhost:5432`
- `redis`：`localhost:6379`

Compose 已为前端注入：

- `BACKEND_INTERNAL_URL=http://backend:8000`：供 Next **服务端 rewrites**（`/api/*` 代理）在**容器内**访问 backend，**勿删**。
- `NEXT_PUBLIC_API_URL=http://127.0.0.1:8000`：供浏览器直连 API 的旧逻辑，与宿主机映射端口一致。

若存在 `frontend/.env.local`，其中的 `NEXT_PUBLIC_API_URL` 会参与 Next 的环境合并，**须与映射端口一致**；误写端口会导致浏览器连错地址。改 `docker-compose.yml` 或 `next.config.ts` 后需**重建或重启 frontend 容器**使 rewrites 生效。

查看状态：

```bash
docker compose ps
```

停止服务：

```bash
docker compose down
```

---

## 本地开发（可选：前后端分开运行）

日常推荐仅用上一节的 **Docker Compose**。仅在需要裸跑调试时再使用本节。

### 端口约定

| 方式 | 后端端口 | 前端 `NEXT_PUBLIC_API_URL` |
|------|-----------|----------------------------|
| Docker Compose（推荐） | **8000** | `http://127.0.0.1:8000` 或 `http://localhost:8000`（compose 已注入） |
| 本机直接跑 uvicorn | 与 `--port` 一致 | 必须与 uvicorn 端口**完全一致** |

若前端报「无法连接后端」，常见原因：**后端未启动**、**Docker 未 up**、或 **`frontend/.env.local` 端口与真实 API 不一致**。

### 1) 启动 PostgreSQL 与 Redis

```bash
docker compose up -d postgres redis
```

### 2) 启动后端（FastAPI）

```bash
cd backend
python -m venv .venv
```

Windows PowerShell（激活虚拟环境）：

```powershell
.\.venv\Scripts\Activate.ps1
```

安装依赖、配置环境变量并启动（端口示例 **8000**，与 Docker 一致便于切换）：

```bash
pip install -r requirements.txt
copy .env.example .env
```

```powershell
.\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000
```

说明：较旧的 PowerShell 可能不支持 `cd ... && ...`，请分多行执行或使用 `;` 分隔。

可访问：

- 健康检查：<http://127.0.0.1:8000/health>（端口按你实际 `--port` 为准）
- OpenAPI 文档：同上主机 `/docs`

### 3) 启动前端（Next.js）

```bash
cd frontend
npm install
npm run dev
```

在 `frontend/.env.local` 中设置（与后端端口一致）：

```env
NEXT_PUBLIC_API_URL=http://127.0.0.1:8000
```

修改 `.env.local` 后请**重启** `npm run dev`，`NEXT_PUBLIC_*` 才会重新注入。

浏览器入口：

- 首页：<http://localhost:3000>
- Workflow：<http://localhost:3000/workflow>

---

## 环境变量

### backend/.env（从 `.env.example` 复制）

关键项：

- `DATABASE_URL`（默认连接本地 5432）
- `REDIS_URL`（默认连接本地 6379）
- `LLM_PROVIDER`（默认 `mock`）
- `LLM_FALLBACK_TO_MOCK`（默认 `false`，排查真实模型问题时建议保持 `false`）
- 各模型提供方密钥（如 `OPENAI_API_KEY`、`DASHSCOPE_API_KEY`）
- `TIMEOUT_WORKFLOW_SECONDS` 等（见 `config.py`，影响 POST 工作流总超时等）

### frontend/.env.local（存在时须与 API 实际端口一致）

```env
# Docker Compose：与 backend 映射一致
NEXT_PUBLIC_API_URL=http://127.0.0.1:8000
```

---

## Workflow API

### 自检（不调 LLM）

`GET /api/v1/workflow/diagnostics` — 确认 workflow 路由已挂载。

### 同步执行（多轮闭环）

`POST /api/v1/workflow/run`

常用请求字段：

- `query`：自然语言任务（可与 `selected_topic` 二选一）
- `selected_topic`：两阶段 UI 选定选题后生成正文时传入
- `intent`：如 `content`
- `user_id`、`user_feedback`

返回包含 `route`、`plan`、`result` / `final_result`、迭代策略与 `why_best` 等（详见响应模型）。

### 显式多轮

`POST /api/v1/workflow/run-loop`，可配置 `max_iterations`（1–5）。

### SSE 流式执行

`GET /api/v1/workflow/stream?query=...&user_id=...`

事件为 SSE `data: {json}`，常见 `step` 包括：

1. `task_understanding` → `routing`
2. `strategy_engine`（加载上下文、增长策略、policy 臂、合并输出）
3. `planning`
4. `execution` 与 `node`（pending / running / completed / failed）
5. `evaluation`
6. `strategy_update`（learning / memory / closed_loop / finalize 等）
7. `memory_update`
8. `result`（`status=completed` 时前端结束 loading）

连接空闲时会下发 `: keepalive` 注释行以保持代理与浏览器连接。

---

## 常见问题

### 1) 前端连不上后端

- 确认后端进程已启动，且 `GET {API_URL}/health` 可访问。
- 确认 `frontend/.env.local` 中 `NEXT_PUBLIC_API_URL` 的**端口与协议**与后端一致（Docker 与本仓库约定均为 **8000**）。
- 修改环境变量后重启 Next 开发服务器。

### 2) 超时或长时间「处理中」

- **`/stream`**：路由 / 规划 / 策略等步骤在 `api/v1/workflow.py` 中设有线程级超时；**DAG 执行**另有较长超时（量级为数百秒，以代码为准）。
- **`POST /run`**：受 `TIMEOUT_WORKFLOW_SECONDS`（默认见 `config.py`）及代码内上限约束。
- 复杂 query、LLM 慢或网络问题都会导致耗时增加；可用 `/diagnostics` 与后端日志排查。

### 3) 启动时报数据库 / Redis 错误

- 先检查 `docker compose ps`，确认 `postgres` 与 `redis` 已健康。
- 再确认 `backend/.env` 连接串与实际端口一致。

### 4) Workflow 页「Topic」一行显示「暂无」

- 该文案来自前端对 `result.topic` 缺失时的占位；**纯 content 路径或语义契约正文阶段**的响应可能只有 `content` 而没有顶层 `topic`，属前后端字段对齐问题，不代表正文未生成。
