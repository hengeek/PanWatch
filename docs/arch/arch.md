# PanWatch 当前架构

状态：active  
更新时间：2026-12-18
详细后端规则：[src/ARCHITECTURE.md](../../src/ARCHITECTURE.md)

本文说明当前系统的组成、边界和部署形态。模块级依赖规则、HTTP router 归属和持久化细节以后端架构文档为准，本文不重复。

## 系统形态

PanWatch 是**模块化单体 + 独立前端 + 可复用 Python 包**：

```text
浏览器 / PWA
    │  HTTP / SSE
    ▼
FastAPI 应用（server.py → src/bootstrap）
    ├── src/modules/<domain>   产品业务能力
    ├── src/platform/*         技术基础设施
    └── packages/*             可独立复用的 Python 包
    │
    ├── SQLite（data/ 目录）
    ├── AI 供应商 / 本地 Ollama
    ├── 行情数据供应商
    └── 通知渠道
```

前端构建产物由后端作为静态资源提供，因此生产环境是单个 Docker 容器；前后端也可以分别启动用于开发。

## 仓库组成

| 位置 | 当前职责 |
|---|---|
| `server.py` | 进程入口：初始化数据库、调度器、通知和 FastAPI 应用，启动 Uvicorn |
| `src/bootstrap/application.py` | 唯一创建 `FastAPI` 实例并注册 router 的位置 |
| `src/modules/` | assistant、automation、market、portfolio、research、strategy（含左侧策略每日任务）、paper_trading、reporting、administration、notifications |
| `src/platform/` | persistence、ai、marketdata、events、scheduling、notifications、observability、runtime |
| `src/web/` | 跨模块复用的 HTTP 中间件与响应包装 |
| `packages/marketdata` | 多市场行情抓取、数据源主备故障转移、类型化行情值对象 |
| `packages/pan-agent-runtime` | 与业务无关的 Agent 执行内核：工具循环、审批、暂停/恢复、事件与资源限制 |
| `packages/pan-agent-token-meter` | token 预估与供应商 usage 归一化 |
| `packages/pan-agent-tool-research` | 工具数量增长时的渐进式工具发现 |
| `packages/pan-investment-research` | 基于 LangGraph 的多角色投资研究工作流 |
| `frontend/src/` | React 页面、路由、Hook、i18n 与样式 |
| `frontend/packages/api` | 前端 API 客户端与共享类型 |
| `frontend/packages/base-ui` | 基础 UI 组件 |
| `frontend/packages/biz-ui` | 业务共享 UI 组件 |
| `prompts/` | 分析和 Agent 流程的 Prompt 模板 |
| `tests/`、`frontend/tests/` | 后端/集成/架构/评测测试与前端测试 |

## 后端依赖方向

```text
web ───────────────► modules ───────────────► platform
 │                    │                         │
 │                    └─ public service / DTO ──┘
 └────────────────────────► platform
```

- `platform` 不导入 `modules`，不承载产品或投资决策。
- `modules` 可使用 `platform`，但不能直接导入另一个模块的 ORM models、repository 或 router。
- 跨模块协作通过拥有模块公开的 service、DTO 或 event。
- `web` 只做 HTTP 输入输出映射与服务装配。
- `bootstrap` 只负责启动期装配。
- `tests/test_architecture_boundaries.py` 守卫这些规则。

## 关键运行流程

### 导航级助手

```text
/assistant 页面
  → /api/assistant router
  → AssistantService
  → AgentRuntime（packages/pan-agent-runtime）
  → ModelPort + 已批准 ToolRegistry
  → runtime events → 任务持久化 + SSE → UI
```

`pan_agent` 不得导入 FastAPI、SQLAlchemy、`src.*` 或 LangChain；PanWatch 的适配器、工具和持久化位于 `src/modules/assistant`。

### 定时 Agent

```text
AgentScheduler
  → 交易所日历与 cron/interval 过滤
  → automation agent（盘前/盘中/收盘/TradingAgents）
  → 行情、新闻、上下文与模型调用
  → 运行记录 + 通知渠道
```

### 左侧策略每日任务

```text
LeftSideStrategyScheduler（应用时区 08:00）
  → 中国交易日历过滤
  → 左侧观察榜全市场快照
  → 成功/部分成功后生成前 30 个候选的 AI 报告
  → 快照与报告保存在左侧策略现有记录中
  → 每个 A 股交易日 09:35（Asia/Shanghai）为活跃左侧实验账户自动执行当日开盘模拟
  → 仅执行评分 >90 且覆盖、风险及复核证据完整通过的信号；结果写入左侧独立账本
```

每日 08:00 的研究任务不批准计划或直接执行模拟；09:35 的独立自动模拟任务只处理活跃账户，以当日有效实时报价中的开盘价模拟成交，并可按账户通知配置发送成交摘要。暂停账户不参与自动回放。盘中每 60 秒监控仍只负责已有自动持仓的实时 PE 加仓。

### 行情与提醒

```text
modules/market
  → packages/marketdata（供应商路由、主备故障转移、缓存）
  → 采集结果归一化
  → 价格提醒调度器 / 机会与发现
```

关注列表由 `modules/market` 的股票接口管理。加入时服务端尽力保存当前可用行情价及采集时间；历史记录缺少基准价时保持为空，由前端按现价计算加入以来的价格变化。

`stocks.watched` 表示标的是否属于关注列表。持仓新建、截图导入和配置包导入会将标的移出关注；删除该标的最后一条账户持仓后自动恢复关注并刷新基准价。手动加仓或删仓成功后，持仓页同时刷新关注列表与账户持仓。

`packages/marketdata` 的 HTTP 请求按供应商组共享节流与熔断状态；PanWatch 将状态保存在
`DATA_DIR/marketdata-cache/provider-request-state`，供同机进程复用。BaoStock 查询使用单独的
共享会话锁和每日内部请求预算；限流或暂时故障按既有供应商优先级切换备用源。

### 真实持仓截图导入

`modules/portfolio` 提供截图识别预览、标的对照和批量应用接口。图片只在请求期间解码并发送给用户选择的单个 AI 服务，预览阶段不写持仓；确认后由 Portfolio 在一个事务内创建必要的标的档案并更新持仓，导入标的不加入关注。标的目录校验和事务内建档通过 `modules/market/instrument_service.py` 提供的公开服务完成。

### 机会中心页面

```text
/opportunities?view=market     → 市场机会视图
/opportunities?view=left-side  → 左侧交易视图
/strategy-lab                  → 兼容跳转到左侧交易视图
```

机会中心只统一前端入口和标签切换，不合并两边的候选数据、评分、刷新任务或账户。首次访问某个视图时再挂载；已访问视图保留页面状态，切出时暂停该视图的定时请求。左侧榜单、快照和分页通过 URL 参数恢复，机会页筛选沿用原有本地存储。

### 模拟盘页面

```text
/paper-trading/market     → 市场机会模拟
/paper-trading/left-side  → 左侧交易模拟
/paper-trading            → 默认跳转到市场机会模拟
```

两个模拟页面共用前端入口和标签栏，仍由各自业务模块管理账户和成交账本。左侧交易模拟使用左侧条件计划与专属实验账户，不会读取或修改市场机会模拟账户；市场机会模拟维持原有信号来源和调度方式。

## 数据与配置

- SQLite 数据库、日志、截图、Playwright 浏览器和运行时文件位于数据目录（容器内默认 `/app/data`）。
- 全部 SQLAlchemy 表注册在 `src/platform/persistence/models.py`；engine、Session 和 `get_db` 在 `database.py`；版本迁移在 `migrations.py`。
- 配置来自环境变量、`.env`（本地）和应用设置页面；不得把真实密钥提交到仓库。
- 调度与通知静默时段使用进程时区（默认 `Asia/Shanghai`，Docker 需显式设置 `TZ`）；界面展示和提醒到期输入使用浏览器时区。

## 部署与构建

- 生产：多阶段 `Dockerfile` 构建前端和 Python 依赖，最终镜像以 Python 3.11 运行，暴露 `:8000`。
- 本地开发：`make dev-api`（:8000）+ `make dev-web`（:5183，Vite 代理 `/api`）。
- 构建：`make build VERSION=<version>` 调用 `build.sh`（Windows 为 `scripts/build.ps1`），生成 Docker 镜像。
- 发布与镜像工作流见 `.github/workflows/release.yml` 和 `docker-image.yml`。

## 当前架构决定

1. 保持模块化单体，不按领域拆微服务；以模块边界和架构测试控制复杂度。
2. Agent 执行内核、行情层和投资研究流程独立成包，避免与宿主应用、数据库和 Web 框架耦合。
3. 行情抓取只有一条路径：全部经由 `packages/marketdata`，不保留旧采集器的灰度或回退分支。
4. 前端共享组件和 UI 约定优先于页面内重复实现；用户可见文案必须国际化。
5. 数据库 schema 变更只追加可重复执行的新版本迁移，不修改已发布迁移。
6. 真实外部副作用（通知发送、模型计费、发布、部署）必须由用户明确授权。
