# KOC Agent 部署异常调研文档（82.156.5.250）

> **用途**：供下一步向 GPT / 人工排查时引用的事实与推论整理。  
> **范围**：对照当前仓库 `koc-agent` 代码与 `docker-compose.yml` 的静态调研；**不含对线上服务器的实时探测**。  
> **说明**：文中对「你方现象总结」中部分因果链提出**需核实**之处，避免在错误前提上改代码。

---

## 1. 现象（来自你的总结，保留原文意）

### 1.1 前端 / 浏览器

- AI 相关能力无返回：Radar、Workflow、Comment Stream 等。
- 浏览器对后端 API 的请求报错为 **`502 Bad Gateway`**。
- 示例路径（注意：均为**后端** FastAPI 路由前缀，非 Next.js 自带 `/api`）：
  - `GET /api/v1/trending/radar`
  - `GET /api/v1/workflow/publish/comments/stream`

### 1.2 Docker 状态（来自你的总结）

| 服务     | 状态                          |
|----------|-------------------------------|
| frontend | Up                            |
| backend  | Up，但 **unhealthy**          |
| redis    | healthy                       |
| postgres | healthy                       |

### 1.3 你方做过的检查（来自你的总结）

- `docker logs koc-agent-backend`：启动阶段执行 `pip install`，Uvicorn 启动节奏偏慢；未明确看到「服务已就绪」类日志。
- `netstat -tulnp | grep 8000`：**`0.0.0.0:8000` LISTEN**。
- `curl http://82.156.5.250:8000/health`：**Failed to connect**（无法建立连接）。
- `docker inspect`：healthcheck 探测 `http://127.0.0.1:8000/health`，`timeout=3`（见下文与 compose 的差异），状态 unhealthy。

---

## 2. 仓库中的客观事实（与「根因假设」对照）

### 2.1 `docker-compose.yml` 中 backend 的 healthcheck（与 inspect 可能不一致）

当前仓库中 **backend** 的 healthcheck 定义为：

- **命令**：容器内执行 `python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"`  
  - 即：单次 HTTP 读取超时 **3 秒**（`urlopen` 的 `timeout`）。
- **Compose 级参数**：`interval: 10s`，`timeout: 8s`（**整条 healthcheck 命令**允许运行的上限），`retries: 5`，**`start_period: 600s`**。

含义简述：

- 在 **`start_period` 600 秒内**，healthcheck 失败**不会**把容器标为 unhealthy（给 `pip install` + 应用启动留窗口）。
- 600 秒之后，若连续多次探测失败，才会 unhealthy。

**与你总结的差异**：若 `docker inspect` 里只看到 `timeout=3` 而没有体现 `start_period: 600s`，需要以 **compose 文件 + inspect 完整 JSON** 为准；若实际运行的 compose 与仓库不一致，应以服务器上文件为准。

### 2.2 `/health` 路由实现 vs 应用启动（lifespan）

`backend/main.py` 中：

- **`GET /health`**：文档写明**不依赖 DB**，返回 `{"status": "ok"}`。

但同时应用注册了 **`lifespan`**，在 `yield` 之前会顺序执行：

- `wait_for_postgres_ready`（默认带 **整体超时 180s** 等重试逻辑，见 `backend/utils/db_health.py`）
- `init_db()`
- `wait_for_redis_ready`（默认整体超时 120s 量级）
- `init_redis()`、启动 `memory_worker_loop` 等

**调研结论（框架行为，需在脑中与现象对齐）**：

- **路由处理函数本身**不查 DB/Redis，但 **ASGI 应用是否能在「启动阶段」立刻响应第一个请求**，取决于 **Uvicorn/Starlette 在 lifespan 未完成时是否已开始接受连接并派发 `/health`**。不同版本/配置下，可能出现：
  - 启动很慢时，**在极长时间内**对 `/health` 无响应或连接被拒绝；
  - 或 **端口已 LISTEN**，但应用仍在 lifespan 中，探测行为因时机不同而通过/失败。

这一点与你总结的「`/health` 不依赖 DB 所以 healthcheck 不应失败」在**字面路由实现**上成立，在**整进程启动时序**上**不一定**成立，需要结合后端日志中 `[BOOT]` 是否已打印 `SYSTEM READY`、以及首次成功响应 `/health` 的时刻来验证。

### 2.3 `depends_on` 与 502 的关系（重要）

当前 `frontend` 对 `backend` 的依赖是：

```yaml
depends_on:
  backend:
    condition: service_started
```

即：只要 backend **容器已启动**（不要求 **healthy**），frontend 就会启动。

**因此**：在**默认这份 compose** 下，**Docker 将 backend 标为 unhealthy，并不会自动阻止 frontend 启动，也不会由 Docker 直接「代替」返回 HTTP 502。**

若浏览器侧确实收到 **502 Bad Gateway**，更常见来源是：

- 宿主机或云上的 **Nginx / Caddy / Traefik / 负载均衡 / API 网关** 将某前缀反代到 upstream，而 upstream 连接失败、拒绝连接或协议错误；
- 或 **另一层** 你未在仓库中提交的代理配置（本仓库 **未** 包含 Nginx 配置或 502 相关片段）。

**需要你方补充的事实**：浏览器地址栏是 `http://82.156.5.250:3000` 还是 `http://82.156.5.250`（80）或 HTTPS？502 的 **Response Headers** 里是否有 `Server: nginx` 等？这将决定 502 是否来自本项目的容器栈。

### 2.4 前端如何访问后端（与 502 路径的关系）

`frontend/next.config.ts` 中 **`rewrites()` 返回空数组**，注释说明 **Radar / Workflow / SSE 等走 `NEXT_PUBLIC_API_URL` 直连后端**，避免 Next 代理长连接。

因此：正常架构下，浏览器应对 **`NEXT_PUBLIC_API_URL` 所指向的主机:端口**（例如 `http://82.156.5.250:8000`）发 API 请求，**而不是**对 Next 的 `3000` 端口请求 FastAPI 路径（除非你又加了外层反代把 `/api` 转到 8000）。

**若 DevTools 里 502 的请求 URL 是 `http://82.156.5.250:3000/api/...`**，说明存在 **Next 或外层把 `/api` 代理到某 upstream** 的配置（不在当前 `next.config.ts` 的静态内容里，可能在其他部署层）。

### 2.5 `curl` 无法连接 vs 浏览器 502（需统一时间线与测试点）

你总结中同时存在：

- `curl http://82.156.5.250:8000/health` → **Failed to connect**（典型为 **TCP/网络层不可达** 或未监听公网接口）；
- 浏览器 API → **502**（典型为 **HTTP 层**有某个网关返回了 502）。

二者**并不等价**：

- **Failed to connect**：常见于安全组/防火墙未放行 **入站 8000**、监听在错误地址、或 curl 运行环境根本到不了该公网 IP。
- **502**：说明通常 **有某个 HTTP 服务器**响应了浏览器（可能是 80/443 上的反代），但认为上游错误。

**调研建议（给你问 GPT 或运维时带齐）**：

1. 在 **与你浏览器相同网络** 的机器上：`curl -v http://82.156.5.250:8000/health` 与 `curl -v http://127.0.0.1:8000/health`（后者仅在**服务器本机**执行）。
2. 在 **服务器本机**：`curl -v http://127.0.0.1:8000/health` 是否 200？
3. 浏览器里 502 的 **完整请求 URL**（含 scheme、host、port、path）。

---

## 3. 对你「根因链条」的评估（不改代码前提下的逻辑审查）

你总结的链条大致为：

> Uvicorn 已运行 → 端口在听 → healthcheck 失败 → Docker unhealthy → Compose/网关 → 前端 502

### 3.1 成立部分（可能与现象有关）

- **backend unhealthy** 与 **启动慢（pip install + lifespan）** 在经验上**可以并存**；若 600s `start_period` 后仍无法稳定命中 `/health`，unhealthy 合理。
- **runtime `pip install`** 确实会拉长「容器启动到可稳定服务」的时间，放大与 healthcheck、人工观感上的「一直没 ready」问题。

### 3.2 需谨慎采信或需证据的部分

| 论断 | 调研意见 |
|------|----------|
| 「healthcheck 的 `/health` 依赖 DB/Redis」 | **路由实现**上不依赖；**进程启动**上 lifespan 可能长时间阻塞，是否导致 `/health` 在某一阶段不可达，需用日志与抓包验证。 |
| 「Docker unhealthy 直接导致浏览器 502」 | **当前 compose 未**用 `depends_on: service_healthy`，**也未**在仓库内定义会因 unhealthy 而返回 502 的组件；**502 更需查反代/CLB**。 |
| 「外部 curl 失败与 unhealthy 同一根因」 | **不一定**。外部失败优先查 **安全组/防火墙/监听地址**；unhealthy 是 **容器内**对 127.0.0.1:8000 的探测结果。 |

---

## 4. 建议的「下一步排查清单」（给 GPT 或运维的执行顺序）

以下**不要求改代码**，仅用于缩小范围：

1. **确认 502 的真实 URL**  
   - 是 `:8000` 直连，还是 `:3000`/`80`/`443`？是否经过 CDN/CLB？

2. **网络路径**  
   - 公网 → `82.156.5.250:8000` 是否放行（安全组 + `ufw`/iptables）？  
   - 服务器本机 `curl 127.0.0.1:8000/health` 是否始终 200？

3. **backend 日志时序**  
   - 是否出现 `[BOOT] SYSTEM READY`？  
   - unhealthy 首次出现是在 `start_period` 之前还是之后？

4. **healthcheck 与 inspect**  
   - `docker inspect` 中 `Health` 的 `FailingStreak`、最近输出、是否与仓库 compose 一致（含 `start_period`）。

5. **是否存在未入库的反代**  
   - 宿主机 `nginx -T`、监听 80/443 的进程、云控制台监听器转发规则。

---

## 5. 「若后续允许改代码/改编排」时的方向（仅作备忘，本文不实施）

> 本节**不是**变更请求，仅列出与本次现象**常见相关**的改进方向，供你询问 GPT 时决策。

- **启动与探测**：区分 **liveness**（进程活）与 **readiness**（DB/Redis 就绪）；避免 lifespan 长时间阻塞导致「逻辑上想探活却探不到」的歧义（需框架层设计，不单改一行 `/health`）。
- **镜像构建**：将 `pip install` 移入 **build** 阶段，缩短容器启动时间。
- **healthcheck 参数**：在确认 `start_period` 与实际冷启动时间匹配的前提下，再调 `interval`/`timeout`/`retries`；避免只改 `urlopen` 的 3s 而忽略 600s `start_period` 的整体语义。
- **观测**：对 `82.156.5.250` 的访问路径画一条「浏览器 → （可选网关）→ 3000/8000」的图，再对齐 502 产生点。

---

## 6. 一句话摘要（给 GPT 的提要）

- 仓库内 **`/health` 本身不查 DB**，但 **lifespan 在启动阶段会等 PostgreSQL/Redis 等**，可能与「何时能稳定响应探测」有关；**compose 为 backend 配置了 600s `start_period`**，需与 `docker inspect` 及日志对照。  
- **`service_started` 不会因 unhealthy 阻断 frontend**；浏览器 **502** 强烈暗示存在 **本仓库未包含的 HTTP 网关或代理层**，或与 **公网 8000 不可达** 并存（表现为连接失败 vs 502 的差异）。  
- 建议下一步用 **同一网络下的 curl -v**、**服务器本机 curl**、**浏览器 502 的完整 URL 与 Server 头** 三线对齐，再决定是改 **网络/安全组**、改 **反代**、还是改 **启动/healthcheck 策略**。

---

*文档生成依据：`koc-agent/docker-compose.yml`、`koc-agent/backend/main.py`、`koc-agent/backend/utils/db_health.py`、`koc-agent/frontend/next.config.ts`（静态阅读）。*
