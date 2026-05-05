# KOC Agent — AI 工作流说明（给 GPT / 协作者用）

本文档描述 **koc-agent** 后端「智能工作流」从 API 到执行的完整链路，便于你把项目上下文贴给 GPT 或新人 onboarding。

---

## 1. 如何用这篇文档问 GPT

建议粘贴时附带：

- 本文件全文或与你问题相关的章节；
- **路由与决策**：优先贴 **第 3、6 节**；
- 若改 bug：说明入口是 `POST /run` 还是 `GET /stream`，以及是否涉及「选题二阶段」；**选题页 Trending Radar**：**`GET /api/v1/trending/radar`**（**非** workflow，见 **第 2.1 节**）；**大模型连不上 / 一直是 mock**：见 **第 10 节**。

关键词（检索代码时用）：

| 关键词 | 含义 |
|--------|------|
| **端到端链路** | **Router → LoopController → strategy_engine → Planner → Executor → Evaluator → Frontend**（见第 3 节） |
| `loop_controller` | **唯一决策大脑**：执行策略注入、`execution_plan`、多轮闭环、**`run_strategy_engine`** → **`merge_strategy_into_planner_input`**、`hydrate_route_info_execution_policy`（与 inject 同源） |
| `run_strategy_engine` | **闭环内**一次性策略入口：`workflow/strategy_engine.py`；由 **`loop_controller`** 在每轮 **`plan_tasks` 前**调用 |
| `strategy_engine_run_growth` / `strategy_engine_run_policy` / `assemble_strategy_engine_output` | **SSE 路径**（**`api/v1/workflow.py`**）：分步 **`to_thread`** + 事件 **`step=strategy_engine`**，再 **`merge_strategy_into_planner_input`**，语义与闭环策略注入对齐 |
| `merge_strategy_into_planner_input` | 将策略引擎输出写入 **`planner_input`**（闭环与 SSE **`plan_tasks` 前**均调用） |
| `hydrate_route_info_execution_policy` | SSE：`route_query` 之后、`plan_tasks` 之前补齐 `execution_plan`（`workflow/loop_controller.py`） |
| `_inject_execution_policy` | 闭环内：写入 `execution_plan` + `must_produce_output` 时校正 `route` |
| `_route_info_for_forced_content` | POST 二阶段（`selected_topic` + `intent=content`）：**不经** `route_query` 构造 `route=content` |
| `semantic_contract` / `ExecutionContract` | **仅执行形态 / output_policy**（ContextVar）；**不参与 Router 路径决策** |
| `pipeline_stage` / `route_info["stage"]` | 三阶段流水线：`topic` / `decision` / `execution` |
| `score_scope` | API 兼容字段：与 **`training_scope`** 同值的训练分层标签；**不参与 UI 闸门** |
| `training_scope` | 训练分层真源 |
| `execution_scope` | **bool**：学习 / 策略记忆 / 闭环 / Strategy **折线**闸门；**`utils/evaluation_contract.normalize_evaluation`** 唯一归一 |
| `ui_scope` | `visible` \| `hidden`：**仅**前端展示是否允许露出分值等 |
| `EvaluationContract` / `normalize_evaluation` | **`utils/evaluation_contract.py`**：编排/API evaluation **唯一归一入口** |
| `should_redact_evaluation_scores_for_public_ui` | 公共视图是否清空数值分：**`not execution_scope` 或 `ui_scope == hidden`**（不用 `score_scope` 分支 UI） |
| `safe_learning_write` | **`evolution/learning_safety.py`**：dict 上下文走 **`normalize_evaluation(...).execution_scope`** |
| `expected_score_scope` | **`utils/workflow_context.py`**：`bind_expected_score_scope` / `get_expected_score_scope`；规划→执行区间内预期训练标签，挡探索向记忆持久化 |
| `expected_score_scope_for_plan` | **`workflow/learning_scope.py`**：由 **`route` + `plan_graph`** 推断 **`exploration` \| `execution`**；Loop / SSE 在 **`plan_tasks` 后** `bind_expected_score_scope(...)` |
| `route_query` / `route()` | **仅路由**（`workflow/router.py`）；**不**写 `execution_plan`，**不**读 `get_semantic_contract()` 改 route |
| `plan_tasks` | DAG 规划 |
| `WorkflowExecutor.run` | 执行器入口 |
| `evaluate_result` | **Evaluator**（`evolution/evaluator.py`） |
| `_build_final_result_payload` | 最终业务 payload 组装 |
| `sanitize_evaluation_for_public` | **`normalize_evaluation`** + **`should_redact_evaluation_scores_for_public_ui`**；同步契约字段 |
| `sanitize_for_ui` | **`utils/ui_contract_sanitizer.py`**：按 **`normalize_evaluation`** + redact 规则递归剥分 |
| `execution_result_source` | **真相源**：`POST /workflow/run` 的 **`final_result`/`result`**；SSE `step=result` 仅为 transient |
| `lastPostWorkflowResult` | 前端：最近一次 POST 响应缓存；与 **`viewedOutput`** 优先级见第 9.1 节 |
| `liveResult` | 前端：SSE **`step=result, status=completed`** 写入；**仅**流式真相；**永不**写入 `outputHistory`（第 9.1 节） |
| `preferStreamOverHistory` | 前端：新一轮 **`startWorkflow`** 后为 **`true`**，**`viewedOutput`** 暂不按 **`outputHistory`** 取值，避免第二轮仍显示上一轮正文而无法进入选题（第 9.1 节） |
| `handleRunWorkflowSuccess` | 前端：**唯一**调用 **`setOutputHistory`** 的入口（POST `/workflow/run` 成功后）；并将 **`preferStreamOverHistory`** 置 **`false`** |
| `WorkflowHistoryItem` | 前端类型：`frontend/app/workflow/workflowHistory.ts`；ChatGPT 式本地历史一条 |
| `filterOutputHistoryForExecutionScoreCurve` | **StrategyPanel**：历史折线准入（与 **`executionScoreForCurve`** 同源）：**`execution_scope === true`** **或** **`shouldShowScore(ev)`**（即 `score_scope === "execution"`）；分值优先 **`evaluation.score`**，缺失时用 **`extractExecutionFinalScoreForDisplay`**（`StrategyPanel.tsx`） |
| `WorkflowPhaseProgressNav` | 底部阶段导航：**`/workflow/topic`** · **`/workflow`** · **`/workflow/publish`**（`frontend/app/components/WorkflowPhaseProgressNav.tsx`） |
| `WorkflowStickyHeader` / `workflow-sticky-header.tsx` | **`/workflow`** 工作台粘性顶栏（Logo + 标题区） |
| `STREAM_RESULT_WATCHDOG_MS` | **`workflow-workspace-page.tsx`**：长时间未收到 **`result/completed`** 时结束 loading（默认约 **10 分钟**） |
| `resolveApiBase` | 同上：解析 **`NEXT_PUBLIC_API_URL`**；**`localhost` → `127.0.0.1`**（Windows **`::1`** 规避） |
| **`TrendingRadarPanel`** | **`frontend/app/components/TrendingRadarPanel.tsx`**：选题页雷达；**`GET`** **`{NEXT_PUBLIC_API_URL}/api/v1/trending/radar`**（**直连后端**，不经 Next rewrite，避免长 LLM 代理断链）；响应含 **`topics` / `status` / `latency_ms` / `cache_hit` / `enrichment_pending`** 等 |
| **`run_trending_radar_fast_payload` / `heuristic_topics_from_signals`** | **`backend/trending/radar_service.py`**：**HTTP 快路径**（毫秒级，无 LLM）；启发式选题 + **`score_topic`** |
| **`run_trending_radar_llm_pipeline` / `fallback_radar_topics`** | 同上：**后台 enrichment** 完整 **`analyze_trends`**→**`generate_topics_from_trends`**→规则分；结果写入 **Redis**（**`trending/radar_cache.py`**）；各 LLM 段 **try/except**；**`run_trending_radar_payload`** 为兼容别名（等同 llm pipeline） |
| **`run_trending_radar`** | 兼容：**同步跑完整 LLM 管道**，仅返回 **`topics`** 列表（脚本/旧调用） |
| **`HotTopicDiscovery` / `POST /topic/generate`** | **`frontend/.../HotTopicDiscovery.tsx`**、**`api/v1/topic.py`**、**`services/hot_topic_generate.py`**：单次热点选题（**非**雷达 DAG） |
| **`analyze_trends` / `generate_topics_from_trends`** | **`backend/trending/radar_service.py`**：仅供 **`run_trending_radar_llm_pipeline`**（后台）；两次 **`call_llm`** + 独立 **`timeout_seconds`** |
| **`next.config.ts` `rewrites`** | 默认 **空数组**：**不**再全局代理 **`/api/*`**；客户端一律 **`NEXT_PUBLIC_API_URL`** 直连 |
| `call_llm` | **唯一推荐业务入口**：`services/llm_service.py`；内部 **`get_llm_provider().generate`** + 线程超时（第 10 节） |
| `get_llm_provider` | Provider **进程内单例**：`services/llm/factory.py` |
| `parse_llm_json` | 从模型输出中抠 **JSON 对象**（代码块 / 前后杂质）：`services/llm/json_parser.py` |
| **`utils/db_health`** | **`wait_for_postgres_ready` / `wait_for_redis_ready`**：启动前 TCP + `SELECT 1` / `PING`，指数退避（见第 2.2 节） |
| **`routing_error` / `empty_route`** | **`plan_tasks`** 在缺少 **`query`/`context`/`selected_topic`** 时返回的最小可执行图元数据（`workflow/planner.py` **`_empty_route_plan_graph`**） |

---

## 2. 技术栈与仓库位置

- **后端**：FastAPI（`koc-agent/backend/main.py`），路由前缀 **`/api`**，v1 子路由 **`/api/v1`**。
- **前端**：Next.js App Router；工作流相关页面在 **`frontend/app/workflow/`**。
- **核心编排**：`workflow/loop_controller.py`、`api/v1/workflow.py`。
- **执行**：`workflow/executor.py`，状态：`workflow/state.py`。

### 2.1 前端工作流路由与布局

| 路径 | 页面 | 说明 |
|------|------|------|
| **`/workflow/topic`** | `app/workflow/topic/page.tsx` | **Trending Radar** 选题页：**`TrendingRadarPanel`**（刷新趋势 → Topic Cloud）；**首页「进入 AI 增长工作流」默认跳转至此**；点卡片写入 **`sessionStorage`**（键 **`koc_pending_workflow_selected_topic`**，见 **`app/lib/pendingWorkflowTopic.ts`**）后跳转 **`/workflow`** |
| **`/workflow`** | `app/workflow/page.tsx` → **`workflow-workspace-page.tsx`** | **内容工作台**（策略生成、SSE、历史、折叠面板等） |
| **`/workflow/publish`** | `app/workflow/publish/page.tsx` | 发布占位页 |

- **`app/workflow/layout.tsx`**：为上述路由统一挂载 **底部** **`WorkflowPhaseProgressNav`**（选题 / 内容 / 发布可点击切换）。
- **点阵背景、粘性顶栏（Logo + 标题）**在 **`/workflow`** 工作台：顶栏为 **`workflow-sticky-header.tsx`**，由 **`workflow-workspace-page.tsx`** 引入并置于 `<main>` 内；子路由页面（`/workflow/topic`、`/workflow/publish`）为简化布局。
- **前端 API 基址**：**`workflow-workspace-page.tsx`** 内 **`resolveApiBase()`** 读取 **`NEXT_PUBLIC_API_URL`**；若 hostname 为 **`localhost`**，会改为 **`127.0.0.1`**，减轻 Windows 上 **`::1` 空响应**问题。
- **Trending Radar（选题页）**（**独立 HTTP**，**不经** Router → LoopController → Planner → SSE）：
  - **前端**：**`TrendingRadarPanel`** 使用 **`resolveApiBase()`** → **`GET {API_BASE}/api/v1/trending/radar`**（**浏览器直连后端**，**不经** Next **`rewrites`**，避免 **30s+ LLM** 在 Node 代理层 **ECONNRESET / socket hang up**）。须配置 **`NEXT_PUBLIC_API_URL`** 与浏览器可达的后端地址一致（Docker 宿主机常用 **`http://127.0.0.1:8000`**）。
  - **Next**：**`frontend/next.config.ts`** 中 **`rewrites()` 默认返回 `[]`**；工作流 / SSE / 雷达均依赖 **`NEXT_PUBLIC_API_URL`**，**勿**再依赖同源 **`/api`** 长轮询代理。
  - **后端**：**`GET /api/v1/trending/radar`**（**`api/v1/trending.py`**）：
    - **快路径**：**`radar_cache_get()`**（Redis）命中 → 立即返回缓存 LLM 结果 + **`cache_hit: true`** + **`latency_ms`**。
    - **未命中**：**`asyncio.to_thread(run_trending_radar_fast_payload)`**（**无 LLM**，启发式 **`heuristic_topics_from_signals`**）→ **`status`** 多为 **`degraded`**，**`enrichment_pending: true`**；**`BackgroundTasks`** 调度 **`_radar_llm_enrichment_job`** → **`asyncio.to_thread(run_trending_radar_llm_pipeline)`** → **`radar_cache_set`**（TTL 见 **`trending/radar_cache.py`**）。HTTP **永不等待**完整 LLM。
    - **外层 `try/except`**：极端失败仍 **200** + **`fallback_radar_topics`** + **`detail`**。
    - **`run_trending_radar_llm_pipeline`**：完整两次 **`call_llm`** + 降级逻辑；**`run_trending_radar_payload`** 为其兼容别名；**`run_trending_radar`** 同步返回 **`topics`**（脚本用）。
  - **可选**：**`HotTopicDiscovery`** + **`POST /api/v1/topic/generate`**。**`/workflow`** 的 **POST/SSE** 不变。

### 2.2 启动、配置与健康检查（运维）

**Docker Compose**（`koc-agent/docker-compose.yml`）依赖顺序：

- **postgres**、**redis**：各自 **`healthcheck`**（`pg_isready` / `redis-cli PING`）。
- **backend**：**`depends_on`** postgres + redis 均为 **`service_healthy`** 后再启动；镜像内每次启动会 **`pip install`** 再 **`uvicorn`**，故配有 **`healthcheck`**（请求容器内 **`GET /health`**，`start_period` 较长）**仅用于 `docker ps` 观测**，**不要**把 **frontend** 写成 **`depends_on: backend: service_healthy`**，否则 **`docker compose up -d`** 会在首启 pip 阶段长时间阻塞。
- **frontend**：**`depends_on: backend: service_started`**（容器起来即可起前端；**`/health` 轮询**见下）。
- 全局 **`x-logging`**：json-file 轮转；Postgres **`command`** 打开 **`log_connections` / `log_disconnections`** 便于排查连接问题。
- **frontend 环境变量**（**`docker-compose.yml`**）：
  - **`NEXT_PUBLIC_API_URL=http://127.0.0.1:8000`**：**浏览器**直连后端（**workflow**、**Trending Radar**、SSE 等）；须与 **backend 映射到宿主机的端口**一致。
  - **`BACKEND_INTERNAL_URL`**：保留兼容；当前 **`rewrites` 已空**，主要不再依赖此项。
  - 若存在 **`frontend/.env.local`**，**`NEXT_PUBLIC_*`** 会与 Compose 合并；修改后需**重启 frontend**。

**后端进程入口**（`backend/main.py`）**`lifespan`** 顺序：

1. **`utils/db_health.wait_for_postgres_ready(settings.database_url)`**：指数退避重试 TCP + `SELECT 1`（默认最多 10 次、总超时约 180s），避免 DB 未就绪时 **`asyncpg ConnectionRefusedError`**。
2. **`services.db.init_db()`**：`create_all` 包在 **try/except**；失败仅打日志，进程以**降级模式**继续（`schema_initialized` 见 `services/db.py`）。
3. **`wait_for_redis_ready` → `init_redis()`**：Redis 客户端失败时 **`_redis = None`**，`memory_worker_loop` 会跳过队列消费（已有分支）。
4. 启动日志前缀：**`[BOOT]`**（含 **`DB READY` / `REDIS READY` / `SYSTEM READY`**）；配置侧有 **`[ENV DEBUG] DATABASE_URL=…`**（脱敏，见 `config.py`）。

**前端工作流页**（`workflow-workspace-page.tsx`）：在发起 SSE 前对 **`GET {API_BASE}/health`** 做**多轮重试**（固定间隔轮询，约 45 次 × 3s 间隔量级，单次请求约 8s 超时），缓解 Docker 首启 **`pip install`** 期间端口尚未监听导致的误报断连。另设 **`STREAM_RESULT_WATCHDOG_MS`（600_000 ms，约 10 分钟）**：若迟迟收不到 **`step=result` 且 `status=completed`**，前端会结束 loading，避免界面永久「处理中」（与后端 **`task_understanding`/LLM** 部分路径的超时策略解耦）。

**健康 HTTP**（根路由，不经 `/api`）：

| 路径 | 用途 |
|------|------|
| **`GET /health`** | 进程存活（**不依赖 DB**），供容器探针在 pip/启动早期探测 |
| **`GET /health/db`** | Postgres `ping` + **`schema_initialized`**；异常时 **503** |
| **`GET /health/full`** | DB + Redis + LLM 最小探测；任一项失败 **503** |

v1 聚合健康仍为 **`GET /api/v1/health`**、**`GET /api/v1/health/llm`**（见第 10.7 节）。

- **CORS**（**`main.py`**）：**`CORSMiddleware`** 的 **`allow_origin_regex`** 覆盖 **`http(s)://localhost`**、**`127.0.0.1`**、**`[::1]`**（含端口）；**浏览器直连** `API_BASE` 时依赖此项。选题雷达若走**同源 `/api`**，则主要依赖 **Next rewrites**，与 CORS 解耦。

**`config.py` 与双环境 URL**：

- **`KOC_IN_DOCKER=1`**（Compose 对 backend 注入）时，**强制**将 **`os.environ["DATABASE_URL"]`** 设为 **`postgresql+asyncpg://koc:koc@postgres:5432/koc_agent`**，避免挂载的 **`backend/.env`** 里误写 **`127.0.0.1`**。
- **`load_dotenv(..., override=False)`**：**不**用磁盘 `.env` 覆盖进程里已有键；**`pydantic-settings`** 源顺序为 **`init_settings → env_settings → dotenv_settings → secrets`**，保证 **Compose / Shell 注入的 `DATABASE_URL` / `REDIS_URL` 优先于文件**。
- 本机开发：默认 **`127.0.0.1:5432`**；详见 **`backend/.env.example`** 与根 **`README.md`**。

**Planner 空输入**（`workflow/planner.py` **`plan_tasks`**）：若 **`planner_input` 非 dict**，或 **`query` / `context` / `selected_topic` 全空**，返回带 **`routing_error`**（`error: "empty_route"`）的**最小可执行图**（含 analysis 回退节点），避免下游 **`None.get`** 式崩溃。

---

## 3. 总体数据流（最终架构）

```text
Router（理解问题）
        ↓
LoopController（唯一决策大脑：execution_plan、迭代）
        ↓
strategy_engine（增长范式 / policy → 写入 planner_input）
        ↓
Planner（生成 DAG）
        ↓
Executor（执行）
        ↓
Evaluator（评分：evaluate_result + evaluation_contract 归一）
        ↓
Frontend（HTTP/SSE 展示）
```

```text
┌─────────────────────────────────────────────────────────────────┐
│  API (api/v1/workflow.py)                                        │
│  POST /workflow/run  → run_with_feedback_loop                    │
│  GET  /workflow/stream → SSE（route_query 后 hydrate → plan…）    │
└───────────────────────────────┬─────────────────────────────────┘
                                ▼
┌─────────────────────────────────────────────────────────────────┐
│  LoopController                                                  │
│  • 闭环：_inject_execution_policy → run_strategy_engine →          │
│    merge_strategy_into_planner_input → plan_tasks → exec           │
│  • POST 二阶段：_route_info_for_forced_content（不经 Router）       │
│  • SSE：hydrate_route_info_execution_policy（与 inject 同源）      │
└───────────────────────────────┬─────────────────────────────────┘
                                ▼
              plan_tasks (planner)     WorkflowExecutor.run
```

**与 `workflow/__init__.py` 的关系**：包顶 docstring 中的「Router → LoopController → Planner…」为**精简示意**；**`strategy_engine` 在 `plan_tasks` 前注入 `planner_input`** 等细节以本文第 3、6、7 节与代码为准。

设计原则：

- **路由**与**执行策略**分离：`workflow/router.py` **只**产出 `route` / `intent` / `planner_input` **骨架**（无 `execution_plan`）。
- **`execution_plan`**、**`must_produce_output` 导致的 route 校正**仅在 **LoopController**（及 SSE 的 **hydrate**）。
- **`semantic_contract`** 只影响 **Loop / Planner / Executor** 形态，**不改变** Router 分数或短路分支。
- **`workflow/strategy_engine.py`**：在 **`plan_tasks` 前** 产出范式与 policy 决策，经 **`merge_strategy_into_planner_input`** 并入 `planner_input`。**POST 闭环**用 **`run_strategy_engine`**；**GET SSE** 在 **`api/v1/workflow.py`** 内分步调用 **`strategy_engine_*`** 并下发 **`step=strategy_engine`** 事件，合并输出后与闭环同源。
- **Planner** 只产出 DAG；**Executor** 保持薄；**Evaluator** 在闭环内由 Loop/API 编排调用。

---

## 4. HTTP API 一览（Workflow）

基础路径：`/api/v1/workflow`。

| 方法 | 路径 | 作用 |
|------|------|------|
| GET | `/diagnostics` | 自检 |
| POST | `/run` | 主入口：闭环 + JSON |
| POST | `/run-loop` | 显式多轮 |
| GET | `/stream` | SSE |

**SSE 常见 `step` 顺序（`GET /workflow/stream`，与实现大致一致）**

1. `task_understanding`（可选失败短路为 `result/failed`）  
2. `routing`（`route_query` 结果）  
3. `strategy_engine`（growth / policy 等子阶段可多次 `running`/`completed`）  
4. `planning`  
5. `execution` 与 `node`（节点 pending / running / completed / failed）  
6. `evaluation`  
7. `strategy_update`（learning → memory → closed_loop → finalize → build_payload 等子进度）  
8. `memory_update`（异步入队 Redis 等，失败多为非阻塞）  
9. `result`（`status=completed` 时前端可结束 loading）

连接空闲时服务端会下发 **SSE 注释行** `: keepalive`，减轻代理与浏览器断连。

**execution_result_source（前端必读）**

- **`POST /workflow/run`** 响应体中的 **`final_result` / `result`** 为最终真相源。
- SSE **`step=result, status=completed`** 为 **transient** 进度镜像；**不得**覆盖 POST 结果（前端用 `lastPostWorkflowResult` 等约束）。

---

## 5. 语义契约（ExecutionContract）

**文件**：`utils/semantic_contract.py`  
**绑定**：`utils/workflow_context.py`

- 描述 **执行形态**（`mode`、`output_policy`、`selected_topic` 等）。
- **对齐链路**：Router → **LoopController** → Planner → …；**不得**参与 Router 的 route/intent 决策。
- **解析**：`utils/product_intent_resolver.py`（`resolve_product_intent`、`contract_content_for_selected_topic`）。
- **谁在绑定**：LoopController（`plan_tasks` 前）、SSE **`_plan_tasks_with_bound_semantic`** 等；Router **`attach_pipeline_stage`** 仅使用 **`resolve_product_intent(text)`**，**不** `get_semantic_contract()` 做路由。

---

## 6. 路由规则（`workflow/router.py`）— 仅「理解问题」

入口：**`route_query` → `route()`**。合法路由 **`VALID_ROUTES`** = `{ topic, content, analysis, full }`。

### 6.1 Router **不做**的事

- **不**生成或写入 **`execution_plan`**（由 Loop **`_inject_execution_policy`** / SSE **`hydrate_route_info_execution_policy`**）。
- **不**根据 **`semantic_contract`** 加权关键词分数或「正文阶段短路」。
- **不**在任务理解分支里用 **`must_produce_output`** 改 **`final_intent`**（该校正在 Loop）。

### 6.2 LoopController 与 Router 的分工

| 场景 | 行为 |
|------|------|
| **POST 二阶段** `selected_topic` + `intent=content` | **`_route_info_for_forced_content`**，`route=content`，**不调用** `route_query` |
| **task_understanding 可用** | **`_route_info_from_understood_task`**（与 Router 任务分支同构的 **route**，无 `execution_plan`） |
| **否则** | `bind_semantic_contract(resolve_product_intent)` 后 **`route_query`** |

随后统一：**`_inject_execution_policy`**（闭环）或 **`hydrate_route_info_execution_policy`**（SSE），再 **`plan_tasks`**。

无效 `route` 时 Loop 仍钳制为 **`full`** 并同步 `planner_input`。

### 6.3 `route()` 内分支顺序（摘要）

1. **空 query** → `_route_legacy`（默认 topic）。
2. **`task_understanding`**：不可用 → `_route_legacy`；可用 → **`final_intent`** 来自 **`_route_from_output_semantics`** 或 **`_route_from_task_type`**，组装 `planner_input`（含 `output_semantics`、`generation_mode`、`subtasks`），**无** `execution_plan`。
3. **`_route_legacy`**：关键词 / 启发式 / 可选 LLM；**无** semantic 分数加权；**无** `execution_plan`。

### 6.4 `execution_plan` 规则（实现位置）

逻辑在 **`workflow/loop_controller.py`** 的 **`_build_execution_plan`**（由 **`_inject_execution_policy`** / **`hydrate_route_info_execution_policy`** 调用）：按 **`output_semantics`** 与当前 **`route`** 生成 `route` 步骤列表、`force_agents`、`must_produce_output`；若 **`must_produce_output` 且当前 route 为 `analysis`**，由 **Loop** 将 route 校正为 `topic` / `content` / `full`。

### 6.5 `route_info` 产物

- **`route` / `intent`**、`planner_input`（骨架）、`task_understanding`、`debug_trace`、`stage`（pipeline）。
- **`planner_input.execution_plan`**：由 **Loop / hydrate** 写入，**不是** Router 出口字段。

### 6.6 `route_info` / `planner_input` 防空（LoopController + API）

- **`_inject_execution_policy`**：`route_info` / **`planner_input`** 非 dict 时安全返回；**`task_understanding`** 为 **`None`** 或非 dict 时不调用 **`.get`**；**`output_semantics`** 仅在为 dict 时读取。
- **`run_with_feedback_loop`**：若 Router 返回 **`route_info` 非 dict**，替换为占位 **`route_info`**；**`planner_input`** 从 **`route_info`** 深拷贝失败时构造默认 dict；**`multi_intent`** 中 **非 dict / `None`** 项在构造默认 **`planner_input`** 时过滤；**`plan_tasks` 之后**若 **`plan_graph` 非 dict** 则置 **`{}`**；**`execution_plan["route"]`** 若为 list，去掉 **`None`** 再写回 **`planner_input`**。
- **`POST /api/v1/workflow/run`**：**`query` 与 `selected_topic` 均为空** → **`HTTP 400`**，`detail` 为 **`empty query`**（见 **`api/v1/workflow.py`**）。

---

## 7. 单轮内部流水线（loop 中的一轮）

### 7.0 三阶段流水线（`pipeline_stage`）

见 `workflow/stage_model.py`、`workflow/planner.py`、`workflow/executor.py`：`topic`（纯选题 DAG 裁剪）、`execution`、`decision`（标注 / 显式窗）。

### 7.1～7.5 Router → Loop → strategy_engine → Planner → Executor

与第 3 节一致：**Loop** 在 **`_inject_execution_policy` / hydrate** 之后调用 **`run_strategy_engine`**，再 **`merge_strategy_into_planner_input`**，然后 **`plan_tasks`**。SSE 见 **`api/v1/workflow.py`** 内 **`strategy_engine_run_growth`** / **`strategy_engine_run_policy`** / **`assemble_strategy_engine_output`** 再 merge。**Planner** 读 **`get_semantic_contract()`** 做 DAG 形态（如 full 两阶段首轮）。

### 7.6 评估与闭环

- **`evolution.evaluator.evaluate_result`**：**Evaluator** 核心。
- **`utils.evaluation_contract.normalize_evaluation`**：对外契约字段唯一归一。
- **`workflow.evaluation.evaluate_workflow_run`**：工作流级审计字段。
- **学习门闸**：**`normalize_evaluation(evaluation).execution_scope`**；禁止再用 **`score_scope == "execution"`** 手写 UI/学习分支。

#### 7.6.1 学习安全（`safe_learning_write`）

**`evolution/learning_safety.py`**：`dict` 上下文经 **`normalize_evaluation`**，仅 **`execution_scope === true`** 允许学习向写入；缺 scope 提示且 **`strict_missing_scope`** 时拒绝空上下文。

#### 7.6.2 预期 scope（`expected_score_scope_for_plan` + ContextVar）

1. **`expected_score_scope_for_plan(route, plan_graph)`**（**`workflow/learning_scope.py`**）：由路由与 DAG 推断本轮应为 **`exploration`** 还是 **`execution`**（例如 `route=topic|analysis` → exploration；DAG 含非 preview 的 **content** 节点 → execution）。
2. **`bind_expected_score_scope(...)`**（**`utils/workflow_context.py`**）：在 **`plan_tasks` 完成之后** 绑定 **`get_expected_score_scope()`**，供 **`memory.service`** 等在执行区间拒绝非 execution 预期的持久化；**`finally`** 中 **`reset_expected_score_scope`**。

### 7.7 对外 UI 安全契约

1. **`sanitize_evaluation_for_public`**：`normalize_evaluation` + **`should_redact_evaluation_scores_for_public_ui`**（**`execution_scope` + `ui_scope`**），**不用** `score_scope` 手写 UI 分支。
2. **`sanitize_public_workflow_payload`**：非 **execution** 向时扩展脱敏嵌套对象；镜像 **`result`/`final_result.evaluation`**。
3. **`sanitize_for_ui`**：evaluation 形节点经 **`normalize_evaluation`** + 同上 redact 规则递归剥分。
4. **`_restore_evaluation_metadata_slots`**：`sanitize_for_ui` 后回填元数据键。

**调用关系**仍覆盖 `_build_final_result_payload`、`POST /run`、`SSE completed`、`strategy_update` 等（实现见 `api/v1/workflow.py`）。

---

## 8. POST `/run` 与 GET `/stream`

| 维度 | POST `/workflow/run` | GET `/workflow/stream` |
|------|----------------------|-------------------------|
| 编排 | `run_with_feedback_loop` | event generator：`route_query` → **`hydrate_route_info_execution_policy`** → **策略引擎（growth + policy + `assemble_strategy_engine_output`）** → **`merge_strategy_into_planner_input`** → `plan_tasks` → executor；**`bind_expected_score_scope(expected_score_scope_for_plan(...))`** 在 **`plan_tasks` 之后**、异步执行 **`run_and_finalize`** 开始前（与闭环同序） |
| 入参校验 | **`query` 与 `selected_topic` 均为空** → **`400`**（`detail: "empty query"`）；二阶段正文须带 **`selected_topic`** | **`query`** 为 Query 参数 **`min_length=1`** |
| 真相源 | 响应 **`final_result`** 优先 | SSE **transient**；前端勿覆盖 POST |

---

## 9. 前端工作台（`workflow-workspace-page.tsx`）

### 9.0 UI 结构摘要（与路由配合）

- **主工作台**（**`/workflow`**）：顶部 **`WorkflowStickyHeader`**（Logo + 主副标题）；单列 **AI 输出**卡片（按 **`stage`**：`TOPIC` / `CONTENT` / `ANALYSIS`）、**StrategyAnalysisCard**、历史导航、**StrategyPanel**、**ExplainabilityPanel**、折叠 **执行细节**（Routing / Planner / Timeline）。
- **`StrategyAnalysisCard`**：**`stage === "TOPIC"`** 时不渲染（避免与选题列表重复的 Strategy 区）。
- **折叠面板统一风格**：**ExplainabilityPanel**、**StrategyPanel**、执行细节均使用 **`<details>` + summary**（靛色展开态、chip、Chevron）；Explainability 用受控 **`open` + `onToggle`**（无无效 DOM 属性）。
- **选题列表**：**`TopicSelectionPanel`** 已移除内部「系统分析完成 / 候选质量评估」提示块；标题与列表区间距 **`mt-4`**。
- **全局状态旁时间线**：**`WorkflowTimeline`** 已移除「隐藏执行分时」的三行内部说明块。

### 9.1 `viewedOutput`、POST 与 SSE（分层）

客户端把「持久化历史」「最近一次 POST」「单轮 SSE 完成态」分开，避免与 **`steps`** 时间线混写：

| 状态 | 写入来源 | 用途 |
|------|-----------|------|
| **`outputHistory`** | **仅** `POST /api/v1/workflow/run` 成功 → **`handleRunWorkflowSuccess`** | 本地 **`WorkflowHistoryItem[]`**（第 9.2 节） |
| **`lastPostWorkflowResult`** | 同上 POST 响应组装后的 payload | 与 execution_result_source 对齐的缓存 |
| **`liveResult`** | SSE **`appendStep`**：仅当 **`step === "result"` 且 `status === "completed"`** | 当前轮流式结束时的 **`data`**；**不**写 history |
| **`steps`** | SSE **`appendStep`** | ExecutionTimeline / 全局状态行等 **streaming UI** |

**`viewedOutput`**（主内容区）优先级：

1. 若 **`preferStreamOverHistory === false`** 且 **`outputHistory.length > 0`** 且 **`currentHistoryIndex`** 合法 → **`outputHistory[currentHistoryIndex].result`**；
2. 否则 **`lastPostWorkflowResult`**；
3. 否则 **`liveResult`**。

不再从 **`steps`** 推导「最终 `finalResult`」作为展示真相（避免与 history 语义耦合）。

**`preferStreamOverHistory`（避免「第二轮不给选题」的假现象）**

- 本地 **`outputHistory`** 会长期保留上一轮 POST 的正文；若 **`viewedOutput`** 始终优先历史，则 **`resultHasContent`** 先于 **`extractTopicsFromResult`** 生效，**`stage`** 会卡在 **`CONTENT`**，即使用户再次点击「生成」且 SSE 已在 **`liveResult`** 里返回了新选题列表。
- **`startWorkflow`**：在清空 **`lastPostWorkflowResult`** / **`liveResult`** / **`steps`** 等的同时 **`setPreferStreamOverHistory(true)`**，本轮以 **`liveResult`**（及随后的 POST 缓存）为准，直到 **POST 成功**（**`handleRunWorkflowSuccess`**）或用户 **翻历史**（**`goPrevHistory` / `goNextHistory` / `setHistoryByIndex`**）再 **`false`**。
- **流失败 / 超时 / health 失败 / 解析错误 / 非完成态断开** 等路径会将 **`preferStreamOverHistory`** 收回，避免永久忽略历史。

**新开一轮 SSE（生成）时**：**`setLastPostWorkflowResult(null)`**、**`setLiveResult(null)`**、**`setPreferStreamOverHistory(true)`**、**`setActiveSelectedTopic("")`**、清空 **`steps`**，避免上一轮 POST/SSE 挡住本轮展示。

### 9.2 `outputHistory`（仅 POST）

- **唯一写入路径**：选题二阶段 **`confirmTopicSelection`** 在 POST 成功后调用 **`handleRunWorkflowSuccess(payload)`** → 内部 **`setOutputHistory`**，并 **`setPreferStreamOverHistory(false)`** 恢复「历史优先」浏览。**SSE / `appendStep` / `onmessage` 不得调用 `setOutputHistory`**。
- **不依赖** **`evaluation.ui_scope`**；每次 POST 成功即入库（与后端是否标记 visible 无关）。
- **条目模型**：**`WorkflowHistoryItem`**（`frontend/app/workflow/workflowHistory.ts`）：`id`、`prompt`、`topic`、`result`、`evaluation`、`timestamp`、`indexInTopic`。
- **分组与上限**：按 **`topicGroupKey(selected_topic)`** 分桶；空选题归入 **`"default"`**；每桶 **FIFO**，最多 **`MAX_HISTORY_ITEMS_PER_TOPIC`（5）** 条（`appendWorkflowHistoryItem`）。
- **全局顺序**：合并各桶后按 **`timestamp`** 升序（旧→新）。
- **选题切换**：**`activeSelectedTopic`**（规范化字符串）相对上一轮 **发生变化** 时，自动把 **`currentHistoryIndex`** 设为该桶在全局数组中的 **最后一条**（最新）；同 topic 下连续 POST 仍由 **`handleRunWorkflowSuccess`** 将游标打到全局末尾。
- **导航**：**`goPrevHistory` / `goNextHistory` / `setHistoryByIndex`** 在全局 **`outputHistory`** 上移动；边界外不移动。

### 9.3 Strategy 与执行分（StrategyPanel）

- **折线数据源**：**`filterOutputHistoryForExecutionScoreCurve`** 与 **`executionScoreForCurve`** 一致——条目须能解析出 **执行向分值**，且 evaluation 满足 **`execution_scope === true`** **或** **`shouldShowScore(ev)`**（`score_scope === "execution"`）；分值优先 **`evaluation.score`**，否则 **`extractExecutionFinalScoreForDisplay(payload)`**。训练标签 **`training_scope`** 仍不单独驱动 UI。
- **横轴聚合**：默认按 **`WorkflowHistoryItem.prompt`** 与当前浏览条对齐（**`activeCurvePrompt`**，来自 **`outputHistory[currentHistoryIndex]?.prompt`**）；**prompt 为空**时回退按 **选题桶**（**`activeSelectedTopic`**）过滤。
- **展示**：**≥1** 条即可绘制坐标轴与点；**≥2** 条连接 **polyline**；工具提示改为图下方详情条（避免 `viewBox` 缩放错位）。**SVG** 使用较扁 **`viewBox`** + **`max-h-[220px]`** 等，避免单点场景在宽 **`min-w`** 下被竖向拉得过长；若浏览器仍见旧 class，清 **`frontend/.next`** 并重启 dev。
- **标量「execution score」列**（metrics 条）：仍仅当父组件 **`strategyDisplayPoint.score !== null`**（**`execution_scope === true`** 时解析分）。

### 9.4 选题阶段与文案

**`TopicSelectionPanel`** / **`WorkflowTimeline`** 已不再展示「系统分析完成 / 候选质量评估（内部）」类占位文案；其它选题中性表述仍以组件为准。

---

## 10. 大模型 API 调用（LLM）

本系统所有「生成式大模型」请求，在业务侧应通过 **`services/llm_service.call_llm(prompt, system=None, *, timeout_seconds=None)`** 发起（**`timeout_seconds`** 可选，用于雷达等「单次短于全局 `LLM_TIMEOUT_SECONDS`」的场景；不传则仍用全局下限 **≥5s**）；底层由 **`BaseLLMProvider.generate`** 映射到具体云厂商 HTTP / SDK。**Evaluator（`evolution/evaluator.py`）评分链路不走 `call_llm`**，与生成链路分离。

### 10.1 调用栈（从业务到 HTTP）

```text
Agent / Router / task_understanding
        ↓
call_llm（llm_service.py）
        ↓
ThreadPoolExecutor + timeout（与 llm_timeout_seconds 对齐）
        ↓
get_llm_provider()（单例，factory.py）
        ↓
BaseLLMProvider.generate → LLMResult（text / provider / model / latency_ms / tokens）
        ↓
返回 result.text 给上层
```

- **同步阻塞**：`generate` 在当前线程执行；`call_llm` 用 **单线程线程池** **`future.result(timeout=...)`** 包装，防止底层 **`requests` / SDK** 未设超时导致工作流永久挂死。
- **非流式**：当前实现均为 **单次请求拿全文**，**没有**对接 SSE token 流式输出；前端 **`GET /workflow/stream`** 流的是 **工作流步骤事件**，不是 OpenAI 式的 chat stream。

### 10.2 配置与环境变量（`config.py` / `Settings`）

配置文件路径：**`backend/.env`**（与进程 cwd 无关，见 **`config.BACKEND_ROOT`**）。启动时会 **`_apply_backend_dotenv`**：对 **`dotenv_values`** 写入 **`os.environ`** 时**跳过已存在的键**；再 **`load_dotenv(..., override=False)`**，避免挂载的 `.env` 覆盖 **Docker Compose** 已注入的 **`DATABASE_URL` / `REDIS_URL`**。**`KOC_IN_DOCKER=1`** 时强制 **`DATABASE_URL`** 指向 **`postgres:5432`**。随后 **`pydantic-settings`** 按 **`Settings.settings_customise_sources`**：**`init_settings → env_settings → dotenv_settings → secrets`**（**进程环境优先于 .env 文件**）。

**若 .env 已配置仍为 mock**：优先查 **shell / Conda / 系统环境变量** 是否注入空的 **`OPENAI_API_KEY`** 或 **`LLM_PROVIDER=mock`**，并以 **`GET /api/v1/health/llm`** 的 **`diagnostics` / `hint`** 为准。启动日志中的 **`[ENV DEBUG] DATABASE_URL=…`**（脱敏）用于核对当前解析到的库地址。

| 变量 | 作用 | 默认 / 备注 |
|------|------|-------------|
| **`LLM_PROVIDER`** | 选择实现：`openai` \| `hunyuan` \| `dashscope` \| 其它→**mock** | 默认 **`mock`** |
| **`LLM_TIMEOUT_SECONDS`** | `call_llm` 线程等待上限（秒），且 **`≥ 5`** | `30` |
| **`LLM_FALLBACK_TO_MOCK`** | **`true`**：`generate` 抛错或线程超时时回退 **`MockLLMProvider`**；**`false`**：超时返回占位句或向上抛错 | 默认 **`false`**（便于发现配置问题） |
| **`LLM_MODEL`** | 仅 **mock** 展示用模型名 | `mock-default` |
| **`OPENAI_API_KEY`** / **`OPENAI_MODEL`** / **`OPENAI_BASE_URL`** | **OpenAI 兼容** Chat Completions（见第 10.3 节） | `openai_base_url` 默认官方 `.../v1/chat/completions`，可改为 Azure / 国内聚合网关 |
| **`HUNYUAN_API_KEY`** / **`HUNYUAN_MODEL`** / **`HUNYUAN_BASE_URL`** | 腾讯混元 | 默认混元 OpenAPI 兼容地址 |
| **`DASHSCOPE_API_KEY`** / **`DASHSCOPE_MODEL`** | 阿里云 DashScope | 默认 `qwen-turbo` |

### 10.3 Provider 实现对照

| `LLM_PROVIDER` | 类 | 对外请求形态 | 请求体要点 |
|----------------|-----|--------------|------------|
| **`openai`** | `OpenAILLMProvider` | **`requests.post(endpoint, json=..., timeout=...)`** | OpenAI 风格 **`messages`**：`system` + `user`；**Bearer** `Authorization` |
| **`hunyuan`** | `HunyuanLLMProvider` | 同上 | 与 OpenAI 类似的 **`messages`**；默认 system 文案为中文助手 |
| **`dashscope`** | `DashScopeLLMProvider` | **`dashscope.Generation.call(model=..., prompt=..., api_key=...)`** | 走官方 Python SDK；**当前代码未把 `system` 传入 SDK**（与 OpenAI 分支行为不完全一致，扩展时需改 Provider） |
| **其它 / mock** | `MockLLMProvider` | 无网络 | 返回固定格式 **`[MOCK LLM RESPONSE]`** 文本，用于本地联调 |

**OpenAI 兼容说明**：`OPENAI_BASE_URL` 指向 **`.../v1/chat/completions`** 完整路径（不是 base domain 即可），与多数聚合网关一致。

**统一返回**：各 Provider 将原文填入 **`LLMResult.text`**，并在可用时填充 **`usage`** 映射的 **`prompt_tokens` / `completion_tokens`**（DashScope 使用 **`input_tokens` / `output_tokens`** 字段映射）。

### 10.4 `call_llm` 超时、降级与日志

- **初始化失败**：**`get_llm_provider()`** 内若构造真实 Provider 抛错：当 **`LLM_FALLBACK_TO_MOCK=true`** 时静默落到 **`mock-fallback`**；否则 **抛错**进程启动或首次调用失败。
- **单次调用失败**：**`generate`** 异常时，若 **`LLM_FALLBACK_TO_MOCK`** 则改用 **`get_fallback_mock_provider().generate`**；否则 **重新抛出**。
- **线程超时**：超时且 **`LLM_FALLBACK_TO_MOCK`** → mock；否则返回 **`[LLM timeout after …]`** 占位字符串（**不抛**），避免整条 DAG 无返回。
- **日志**：**`logger.info`** 打印 **provider / model / latency_ms / token**；控制台 **`print("[AGENT] calling LLM...")`** 便于本地 tail。

### 10.5 代码中谁在调用 `call_llm`（按模块）

| 调用方 | 文件 | 典型用途 |
|--------|------|----------|
| 路由（遗留 / 启发式分支） | `workflow/router.py` | 意图分类：**`topic` / `content` / `analysis` / `full`** 之一 |
| 任务理解 | `workflow/task_understanding.py` | 结构化 **`task_understanding`** JSON |
| 选题 Agent | `agents/topic_agent.py` | 批量选题 JSON / 文案 |
| 正文 Agent | `agents/content_agent.py` | 正文脚本 / 多模输出 |
| 分析 Agent | `agents/analysis_agent.py` | 分析类长文本 |
| **Trending 雷达** | `trending/radar_service.py` | **`analyze_trends`**、**`generate_topics_from_trends`**：各一次 **`call_llm`**（文件内 **`TREND_ANALYSIS_LLM_TIMEOUT_S`** / **`KOC_TOPICS_FROM_TRENDS_LLM_TIMEOUT_S`**）；**不经** `WorkflowExecutor` |
| **热点选题（可选 API）** | `services/hot_topic_generate.py` | **`POST /api/v1/topic/generate`**：单次 **`call_llm`** + **`parse_llm_json`**；**`HOT_TOPIC_LLM_TIMEOUT_S`** 可单独配置 |

**`WorkflowExecutor`** 按 DAG 调度 **workflow 内** Agents 等路径；**一轮用户 workflow 往往包含多次 `call_llm`**（例如 profile → topic → content），总耗时可显著大于单次 **`LLM_TIMEOUT_SECONDS`**，因此还有 **`config.timeout_workflow_seconds`** 等工作流级超时（见 **`api/v1/workflow.py`** 注释），与单次 LLM 超时是**不同层次**。**Trending Radar / topic/generate** 为 **HTTP 直调**，仅受各自 **`call_llm(..., timeout_seconds=...)`** 与业务降级逻辑约束。

### 10.6 模型输出中的 JSON

结构化节点常用 **`parse_llm_json(raw)`**（**`services/llm/json_parser.py`**）从模型回复中提取 **`dict`**：支持纯 JSON、markdown 围栏、以及 **`{...}`** 子串兜底。业务侧在 **`call_llm` 返回字符串**后再解析。

### 10.7 健康检查与诊断

- **`GET /health`**、**`GET /health/db`**、**`GET /health/full`**（**`main.py`**）：进程 / 数据库 schema / 全栈（含 LLM 探测）；**`/health`** 不依赖 DB，适合容器早期探活。
- **`GET /api/v1/health`**、**`GET /api/v1/health/llm`**（**`api/v1/health.py`**）：v1 聚合健康；**`/health/llm`** 在线程里 **`provider.generate("Reply with exactly one word: pong", ...)`**，用于验证 **Key / 网络 / 模型名**；响应中带 **`llm_config_diagnostics()`**（**不含密钥**），并可能返回 **`hint`**（例如进程环境变量把 **`LLM_PROVIDER`** 钉死在 **`mock`**）。
- 排查「一直是 mock / 连不上 OpenAI」：先看 **`diagnostics`** 与 **`hint`**，再核对 **`backend/.env`** 与 shell / Conda 中的 **`LLM_PROVIDER`、`OPENAI_API_KEY`** 是否被空值覆盖。

---

## 11. Agents 与 LLM（业务编排）

**Agent 文件**：`agents/topic_agent.py`、`content_agent.py`、`analysis_agent.py`；由 **`workflow/executor.py`** 按 **`plan_tasks`** 产出的 DAG 调度；生成式能力均归一为 **`call_llm`**（第 10 节）。**独立 HTTP 能力**（**`trending/radar_service`**、**`hot_topic_generate`**）同样经 **`call_llm`**，**不经** `WorkflowExecutor`（见第 2.1 节、第 10.5 节）。**`services/llm/`** 目录为 Provider 与工厂，**不应**在 Agent / 上述业务模块外绕过 **`call_llm`** 直接 new Provider（除非新增基础设施代码）。

---

## 12. 记忆、学习与消息总线

- **记忆**：`memory/service.py`、`memory/job_queue.py`；**`expected_score_scope`** + **`safe_learning_write`**。
- **策略记忆**：`evolution/learning.py`。
- **消息总线**：`agents/message_bus.py`。

---

## 13. 调试清单

1. SSE 一直 loading：未收到 `result/completed`；检查代理、`NEXT_PUBLIC_API_URL`、后端日志；前端 **`STREAM_RESULT_WATCHDOG_MS`** 到点会强制结束 loading（不代表后端已停）。
2. **无 `execution_plan`**：确认 SSE 是否在 **`route_query` 后调用了 **`hydrate_route_info_execution_policy`**。
3. POST 二阶段仍像选题阶段： **`viewedOutput`** / **`lastPostWorkflowResult`** / **`outputHistory`**（第 9.1～9.2 节）；后端 **`forced_content`** 是否走 **`_route_info_for_forced_content`**。
4. 契约与路由混淆：**semantic_contract 不应改变 Router**；查 Loop 注入与 `plan_tasks` 绑定。
5. **`outputHistory` 混入 SSE**：全文件检索 **`setOutputHistory`**，应 **仅**出现在 **`handleRunWorkflowSuccess`**（POST 成功）；SSE 只应更新 **`steps`** + **`liveResult`**。
6. **同提示词第二轮不出现选题**：检查是否仍优先 **`outputHistory`** 盖住 **`liveResult`**；确认 **`preferStreamOverHistory`** 在 **`startWorkflow`** 已为 **`true`**，且 **`stage`** 依赖的 **`viewedOutput`** 已反映本轮 SSE。
7. **`POST /run` 返回 400 `empty query`**：**`query` 与 `selected_topic` 不能同时为空**（`api/v1/workflow.py`）；二阶段正文须带 **`selected_topic`**。
8. **`plan_graph.routing_error`**：Planner 在输入过空时仍返回**可执行**最小图；若业务侧仍异常，查 **`planner_input.context`** 是否在闭环内被正确写入。
9. **浏览器仍加载旧前端 bundle**：删 **`frontend/.next`** 并重启 **`npm run dev` / frontend 容器**，再硬刷新；Compose 挂载源码不等于浏览器已拿到新 chunk。
10. **选题页「刷新趋势」失败 / ECONNRESET**：**非 workflow**；确认请求 URL 为 **`NEXT_PUBLIC_API_URL`** 直连（非 Next **`/api`** 代理）。看 **Network** 是否直达 **`127.0.0.1:8000`**（或你的 API 基址）。快路径应 **200** + **`latency_ms`**；第二次刷新若 Redis 可用应 **`cache_hit`**。**无 Redis** 时仅有启发式选题，后台仍会跑 LLM 但不写缓存。

---

## 14. 关键文件速查表

| 路径 | 职责 |
|------|------|
| `services/llm_service.py` | **`call_llm`**：统一入口、线程超时、降级策略 |
| `services/llm/factory.py` | **`get_llm_provider`** 单例、Provider 选择 |
| `services/llm/base.py` | **`BaseLLMProvider`**、**`LLMResult`** |
| `services/llm/openai.py` | OpenAI 兼容 HTTP |
| `services/llm/hunyuan.py` | 混元 HTTP |
| `services/llm/dashscope.py` | DashScope SDK |
| `services/llm/mock.py` | 本地 mock |
| `services/llm/json_parser.py` | **`parse_llm_json`** |
| `config.py` | **`Settings`**、**`llm_config_diagnostics`**、**`.env` 加载**、**`KOC_IN_DOCKER` 强锁 `DATABASE_URL`**、**`load_dotenv(override=False)`** 与 **pydantic 源顺序（env 优先于 dotenv 文件）** |
| `utils/db_health.py` | **`wait_for_postgres_ready` / `wait_for_redis_ready` / `check_postgres_ready`**（启动链路） |
| `services/db.py` | **`init_db`**（try/except）、**`schema_initialized` / `is_schema_initialized`**、**`ping_db`** |
| `main.py` | **`lifespan`**、根路径 **`GET /health`**、**`/health/db`**、**`/health/full`** |
| `api/v1/health.py` | **`GET /health/llm`** 探测 |
| `api/v1/workflow.py` | HTTP + SSE、`hydrate_route_info_execution_policy`、payload/sanitize、**`POST /run` 空入参 400** |
| `api/v1/trending.py` | **`GET /trending/radar`**：**Redis 缓存** / **`run_trending_radar_fast_payload`** + **`BackgroundTasks`** → **`run_trending_radar_llm_pipeline`**；**200** + **`latency_ms`** |
| `trending/radar_cache.py` | Redis **GET/SET**、enrichment **NX 锁** |
| `api/v1/topic.py` | **`POST /topic/generate`**：热点选题（**`services/hot_topic_generate.py`**） |
| `backend/trending/` | **Radar**：**`radar_service`**（**`run_trending_radar_fast_payload`**、**`run_trending_radar_llm_pipeline`**、**`run_trending_radar_payload`** 别名、**`heuristic_topics_from_signals`**）、`signal_collector`、`topic_ranker`、`schema` |
| `services/hot_topic_generate.py` | **`generate_hot_topics`**：`call_llm` + `parse_llm_json`（**`topics`** 包在 JSON **对象**内） |
| `frontend/next.config.ts` | **`rewrites`**：`/api/:path*` → 后端 **`BACKEND_INTERNAL_URL` / `NEXT_PUBLIC_API_URL`** |
| `frontend/app/components/TrendingRadarPanel.tsx` | 选题页雷达 UI、**`GET /api/v1/trending/radar`**、**`status`/`detail`** 信息条 |
| `frontend/app/components/HotTopicDiscovery.tsx` | （可选）**`POST /api/v1/topic/generate`** 单次热点选题 UI |
| `frontend/app/lib/pendingWorkflowTopic.ts` | 选题卡片 → **`/workflow`**：**`sessionStorage`** 键名 |
| `workflow/loop_controller.py` | **决策大脑**、**`_inject_execution_policy`**（`task_understanding` / `route_info` 防空）、**`_build_execution_plan`**、**`_route_info_for_forced_content`**、**`hydrate_*`**、**`run_strategy_engine`** 编排、**`run_with_feedback_loop`**（`route_info` 占位、`execution_plan.route` 去 **`None`**、`plan_graph` 非 dict 回退） |
| `workflow/strategy_engine.py` | **`run_strategy_engine`**（闭环）、**`strategy_engine_run_*`** / **`assemble_strategy_engine_output`**（SSE 分步）、**`merge_strategy_into_planner_input`** |
| `workflow/learning_scope.py` | **`expected_score_scope_for_plan`** |
| `workflow/router.py` | **仅路由**、`route_query` |
| `workflow/planner.py` | **`plan_tasks`**、DAG、**`_empty_route_plan_graph` / `routing_error`**（空输入安全返回） |
| `workflow/executor.py` | `WorkflowExecutor.run` |
| `evolution/evaluator.py` | **Evaluator**、`evaluate_result` |
| `utils/evaluation_contract.py` | **`normalize_evaluation`**、`should_redact_evaluation_scores_for_public_ui` |
| `utils/ui_contract_sanitizer.py` | **`sanitize_for_ui`** |
| `utils/semantic_contract.py` | **执行契约**（不改 route） |
| `utils/workflow_context.py` | **`bind_expected_score_scope`** / **`get_expected_score_scope`**、semantic contract ContextVar |
| `observability/tracing.py` | **`log_step_event`**、workflow 追踪上下文（**`api/v1/workflow.py`**、executor、memory 等） |
| `frontend/app/workflow/layout.tsx` | 工作流子布局：**底部** **`WorkflowPhaseProgressNav`** |
| `frontend/app/workflow/page.tsx` | 挂载 **`WorkflowWorkspacePage`**（内容工作台 **`/workflow`**） |
| `frontend/app/workflow/topic/page.tsx` | 选题入口页 **`/workflow/topic`** |
| `frontend/app/workflow/publish/page.tsx` | 发布占位页 **`/workflow/publish`** |
| `frontend/app/workflow/workflow-sticky-header.tsx` | 工作台粘性顶栏（Logo、主副标题） |
| `frontend/app/workflow/workflow-workspace-page.tsx` | `viewedOutput`、`preferStreamOverHistory`、`liveResult`、**POST-only** `outputHistory`、`handleRunWorkflowSuccess`、**`resolveApiBase`**、**`/health` 重试**、**`STREAM_RESULT_WATCHDOG_MS`** |
| `frontend/app/workflow/workflowHistory.ts` | **`WorkflowHistoryItem`**（含 **`prompt`**，供折线按提示词聚合） |
| `frontend/app/components/WorkflowPhaseProgressNav.tsx` | 选题 / 内容 / 发布 **路由导航** |
| `frontend/app/components/StrategyPanel.tsx` | 策略演进折叠面板、**`filterOutputHistoryForExecutionScoreCurve`**、同 prompt 评分折线 |
| `frontend/app/components/ExplainabilityPanel.tsx` | 可解释性折叠面板（受控 **`details`**） |
| `frontend/app/page.tsx` | 首页 CTA：**`/workflow/topic`** |

---

*文档版本：与仓库实现同步（Router / Loop 决策分离；**`strategy_engine`** 在 **`plan_tasks` 前** 注入 **`planner_input`**；`execution_plan` 归属 Loop + SSE hydrate；evaluation 用 **`execution_scope`/`ui_scope`**；**`expected_score_scope_for_plan` + `bind_expected_score_scope`**；**`utils/db_health`**、**`lifespan` `[BOOT]`**、根 **`/health/*`**、**`config` 双环境 URL**；**Planner / API** 空输入与 **`routing_error`**；**Compose** 前端 **`service_started`** + **`NEXT_PUBLIC_API_URL`（浏览器直连 workflow/SSE/雷达）**；**Trending Radar** 异步引擎：**`run_trending_radar_fast_payload`**、**`run_trending_radar_llm_pipeline`**、Redis **`trending/radar_cache`**、FastAPI **`BackgroundTasks`**；**`GET /api/v1/trending/radar`** 短响应 **`latency_ms`/`cache_hit`/`enrichment_pending`**；**`TrendingRadarPanel`** **直连 API**；**`next.config` `rewrites` 默认空**；**`POST /api/v1/topic/generate`**（**`hot_topic_generate`**）；**`call_llm(..., timeout_seconds=...)`**；**CORS `[::1]`**；**第 10 节** **`call_llm`/Provider**；前端 **POST 真相源**、**`liveResult`/`outputHistory`/`preferStreamOverHistory`**；**`/health` 多轮重试**、**`STREAM_RESULT_WATCHDOG_MS`**、**`resolveApiBase`**；**SSE** **`step`/`keepalive`**；**`WorkflowStickyHeader`**；StrategyPanel **折线**；layout **底部三阶段导航**；**TOPIC** 隐藏 **StrategyAnalysisCard**；**第 13 节** 雷达直连排查）。代码为准。*
