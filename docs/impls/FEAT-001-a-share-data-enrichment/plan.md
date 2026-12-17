# FEAT-001 A 股数据接入增强 实施方案

状态：implementing（既有切片已实现；左侧独立证券状态与 92 代码补充正在实施和验收；PR4 暂缓）
负责人：hengeek；更新时间：2026-12-17
需求：[FEAT-001 spec](../../features/FEAT-001-a-share-data-enrichment.md)
任务：项目内 `FEAT-001`
大型项目当前摘要：[README.md](README.md)

> **本期范围：PR1~PR3（切片 1A~3B）。PR4（4A/4B）已由用户于 2026-11-12 确认暂缓，方案保留在本文作为后续启用参考，不参与本期排期与验收。**

## 当前事实与目标

### 当前事实

- 行情抓取唯一路径是 `packages/marketdata`。`MarketData` 为每个 datatype 建一个 `Engine`，vendor 由 `packages/marketdata/src/marketdata/registry.py` 的 `VENDOR_CLASSES_BY_TYPE` 决定，配置由宿主 `DbConfigProvider` 从 `DataSource` 表读取。
- 现有 datatype：`quote`、`kline`、`capital_flow`、`events`、`flash_news`、`news`、`fundamentals`、`dragon_tiger`、`margin`、`shareholders`、`dividend`、`northbound`、`security_status`。
- 宿主消费者：`src/modules/assistant/tools.py`、`src/modules/research/signals/signal_pack.py`、`src/modules/automation/tradingagents/agent.py`、`src/modules/strategy/left_side/*`、`src/modules/market/api/discovery.py`。
- 左侧观察榜：`LeftSideRankingSnapshot` / `LeftSideRankingItem` / `LeftSideCandidateReview`；`rankings.py::_collect_snapshot` 顺序为股票列表 → 名称过滤 ST → `fundamentals` → `0 < PE(TTM) < 30` → 1001 日 K 线 → 七榜。参数版本 `left-side-observation-v1`。
- 数据源合法集合为「包内 vendor ∪ `server.py::DATA_SOURCE_SEEDS`」；`reconcile_data_sources` 会删除不在合法集合中的行。
- 数据库变更走 `src/platform/persistence/migrations.py` 的版本化迁移；只追加，不修改已发布迁移。
- `packages/marketdata` 的必需依赖为 `httpx`；证券目录适配器通过可选 `security_status` extra 使用 AKShare，并在 vendor 边界转换为类型化 dataclass。

### 目标

在不改变现有 quote/kline/news 主备链的前提下，新增八类数据能力，并让左侧策略、事件提醒、发现页、研究上下文和助手工具消费这些数据。所有外部抓取仍只落在 `packages/marketdata` 或其宿主适配层，不把 HTTP 代码写进业务模块。

## 技术方案和边界

### 分层

```text
外部 HTTP / TCP 源
  → packages/marketdata/vendors/*（解析、限流、重试、类型化 DTO）
  → packages/marketdata/client.py（按 datatype 路由，主备与指标）
  → src/platform/marketdata/marketdata_client.py（DbConfigProvider + 单例）
  → modules/* service / SignalPack / context_builder / left_side / discovery
  → API → 前端
```

- `packages/*` 不导入 `src.*`、FastAPI、SQLAlchemy 或数据库。
- 新的业务工作流（事件提醒、左侧准入、发现聚合）放在 `src/modules/<domain>`。
- 数据库写入只发生在宿主；包内不持久化。
- 前端只消费模块 API，不直接调用外部数据源。

### 新增 datatype 与数据形态

符号级（走 `Engine` + `DataSource`，必须加 seed）：

| datatype | vendor | 主要 DTO | 阶段 | 说明 |
|---|---|---|---|---|
| `valuation_history` | `baostock` | `ValuationPoint` | 1A | 日频 `pe_ttm/pb/ps_ttm/pcf/turnover_rate/trade_status/is_st` |
| `consensus` | `ths` | `ConsensusForecast` | 1B | 年度一致预期 EPS、机构数、观测时间 |
| `corporate_events` | `eastmoney` | `CorporateEvent` | 2A | 类型、公告日、事件日、摘要、重要性、URL、原始字段 |
| `listing_info` | `baostock` | `ListingInfo` | 3A | `ipo_date/out_date/status` |
| `industry_history` | `sw` | `IndustryPeriod` | 3A | 申万行业代码变迁（含生效日） |
| `concept_blocks` | `eastmoney` | `ConceptBlock` | 4A（暂缓） | 个股所属行业/概念/地域、板块代码、涨跌幅 |
| `block_trade` | `eastmoney` | `BlockTrade` | 4B（暂缓） | 成交价/量、买卖营业部、溢价率 |
| `announcements` | `cninfo` | `Announcement` | 4B（暂缓） | 标题、公告日、PDF 链接、分类 |

市场级（通过无 symbol 的请求获取；其中 `st_symbols`、`market_daily`、`security_status` 走 `Engine`/`DataSource`，便于配置、缓存和健康度）：

| 方法 | 源 | 阶段 | 说明 |
|---|---|---|---|
| `st_symbols()` | 东财 push2，失败退 baostock | 3A | 当日 ST/*ST 名单与来源 |
| `market_daily(date)` | 通达信官网盘后包 | 3B | 单日全市场日线（含成交额） |
| `security_status(date)` | 沪深北交易所目录 + 东财 Data Center | 3C | 当前证券/ST 状态与信号日停复牌 |
| `hot_reasons()` | 同花顺 | 4A（暂缓） | 强势股 + 题材归因 |
| `limit_up_pool(date)` | 东财 push2ex | 4A（暂缓） | 涨停/炸板/跌停/昨涨停 |
| `board_fund_flow(...)` | 东财 push2 | 4A（暂缓） | 行业/概念/地域 × 今日/5/10 日 |
| `industry_rank()` | 东财 | 4A（暂缓） | 行业涨跌与家数 |
| `hot_rank()` | 同花顺/东财 | 4A（暂缓） | 人气榜、概念命中 |

每轮左侧刷新只预取一次 `security_status(date)` 全市场结果，再分发给逐只核验。

本地计算（无外部抓取）：

| 能力 | 落点 | 阶段 | 说明 |
|---|---|---|---|
| 筹码分布 | `src/platform/marketdata/chip_distribution.py` | 4B（暂缓） | 纯函数，输入日 K + 换手率，输出获利比例/平均成本/成本区间/集中度；用 stdlib 实现，不引入 numpy |

### vendor 实现约束

- HTTP 一律使用 `marketdata.http.market_get`（宿主代理、host 节流、退避重试、错误收集）。东财源 `min_interval_s` 不低于 0.5 秒，并复用连接；批量任务串行。
- 解析默认不用 pandas/numpy。`security_status` 的 AKShare 交易所目录接口返回 DataFrame，仅在 vendor 边界转为记录并映射到 DTO，不向包调用方暴露 DataFrame；其余供应商仍使用标准对象/字典解析。`baostock` 通过惰性 `import` 和模块级锁使用，避免并发会话冲突；声明为可选 extra。
- 申万 `.xls` 解析需要 `xlrd`。方案：包内新增可选 extra `sw = ["xlrd>=2.0"]`，宿主 `requirements-runtime.txt` 增加 `xlrd>=2.0`。3C 的证券目录依赖走可选 `security_status` AKShare extra，并由宿主运行时依赖提供；两个 extra 都需在交付说明中列明。
- 通达信盘后包用 `zipfile` + 二进制解析，不引入 mootdx。
- 每个 vendor 至少覆盖：正常解析、空响应、字段缺失、日期不匹配、异常响应五种测试；测试通过 monkeypatch `market_get` 或注入 fake 模块，不访问网络。

### 宿主接线

1. `packages/marketdata/src/marketdata/types.py`：新增 DTO。
2. `.../registry.py`：注册 datatype → vendor 类。
3. `.../client.py`：新增 client 方法；市场级方法直接调用 vendor 函数。
4. `packages/marketdata/src/marketdata/__init__.py`：导出新 DTO（供宿主类型标注）。
5. `server.py::DATA_SOURCE_SEEDS`：为每个符号级 datatype 增加默认行（name/type/provider/config/enabled/priority/supports_batch/test_symbols）。市场级 datatype 不加。
6. `src/platform/marketdata/marketdata_client.py`：仅在需要 DTO → 旧结构转换时增加薄适配；不复制业务逻辑。
7. `src/modules/administration/selfcheck.py` / `doctor`：新源纳入自检与健康展示。
8. 前端 `DataSources` 页无需改结构，新 type 会随 API 返回；补 i18n 类型名。

### 缓存与限流

- 估值历史、行业史、上市信息：进程内 TTL 缓存（估值历史 12 小时，行业史 24 小时，上市信息 24 小时），缓存键含 symbol。
- 一致预期：TTL 6 小时。
- 结构化事件：按 `notice_date` 增量同步，重复同步由数据库唯一键去重。
- 市场级情绪数据：页面级短缓存 30~60 秒；盘后数据缓存到下一交易日。
- 全市场日线：解析结果按日期缓存 24 小时，最多保留 5 个日期；URL 模式另在 `cache_dir` 缓存整包（PanWatch 默认应用数据目录，独立调用时回退系统临时目录），历史日期复用同一包，仅当包比请求日期旧或当日包早于 `package_ready_after`（默认 16:15 Asia/Shanghai）时重新下载；下载有最大字节数限制并原子替换。

### 数据库变更

只追加迁移。预计新增/修改：

- `left_side_ranking_items`：`pe_percentile`、`pe_percentile_window`、`pe_percentile_samples`、`pe_history_start`、`pe_history_source`、`pe_history_observed_at`、`pe_percentile_status`、`forward_pe`、`peg`、`consensus_eps`、`consensus_year`、`analyst_count`、`consensus_source`、`consensus_observed_at`、`industry_code`、`industry_resolved_at`、`listing_date`、`is_st`。
- `left_side_ranking_snapshots`：`excluded_new_listing_count`、`universe_filter_source`、`universe_filter_observed_at`、`valuation_coverage`（JSON）。
- 新表：`market_events`、`event_alert_rules`、`event_alert_hits`、`event_alert_deliveries`。
- 索引：`market_events(source, external_id)` 唯一；`market_events(symbol, notice_date)`；`event_alert_hits(rule_id, created_at)`；`event_alert_deliveries(status, next_attempt_at, lease_until)`。

迁移必须可重复执行（`_add_column_if_missing` / `CREATE TABLE IF NOT EXISTS` / `_create_index_if_missing`），并在测试中验证旧库升级与新库直建两种路径。

## 分阶段方案

### 1A 估值历史 + 左侧 PE 分位

**范围**

- 新增 `valuation_history` datatype、`baostock` vendor、`ValuationPoint` DTO。
- 左侧 `rankings.py` 接入估值历史，计算信号日前 1 年 PE(TTM) 分位；2026-12-16 用户调整窗口为 1 年、最低样本数为 180，原因见最新执行日志。
- 快照/榜单 API 返回分位字段；前端左侧页新增“PE 分位”榜与详情展示。
- 参数版本升级为 `left-side-observation-v2`。

**关键实现**

- `ValuationPoint`：`date, pe_ttm, pb, ps_ttm, pcf, turnover_rate, trade_status, is_st`，全部可空。
- `MarketData.valuation_history(symbol, *, start, end)` 返回按日期升序的列表。
- `rankings.py` 新增纯函数 `calculate_pe_percentile(points, as_of, window_years, min_samples)`；只使用 `date <= signal_date` 的点，避免未来数据。
- 分位定义：`count(pe <= current_pe) / count(valid_pe) * 100`；`pe <= 0` 不参与样本。样本不足返回 `None` 并置 `pe_percentile_status="insufficient_samples"`。
- 准入规则按 D-01：绝对 PE 初筛不变；分位可用且 > 30% 时排除；分位缺失时保留但标记 `unverified`。参数写入 `PARAMETERS`，旧快照保留 `v1` 参数。
- 新增榜单排序 `pe_percentile`（升序）。`low_composite` 权重本期不变（D-02）。

**文件影响**

- `packages/marketdata/src/marketdata/{types,registry,client,__init__}.py`
- `packages/marketdata/src/marketdata/vendors/baostock_valuation.py`（新）
- `packages/marketdata/tests/test_valuation_history.py`（新）
- `src/modules/strategy/left_side/rankings.py`
- `src/platform/persistence/{models,migrations}.py`
- `tests/test_left_side_rankings.py`（或现有对应测试）
- `frontend/src/pages/LeftSideStrategy.tsx`、相关组件、`i18n/locales/{zh-CN,en-US}`

**完成标准**

- 1A 的 AC-01、AC-02、AC-05 自动化通过。
- 旧快照可读，参数版本可见（AC-04 的一部分）。
- 无网络时榜单其余字段仍生成，失败在快照计数与日志中可见。

**实施记录（2026-11-12）**

- 实际签名：`MarketData.valuation_history(symbol, *, market="CN", start_date=None, end_date=None)`；默认截至今天的 5 年。
- `valuation_history` Engine 不缓存原始序列（TTL 0）：单只 5 年约 1200 个点，1024 条缓存会占用数百 MB；派生分位随快照持久化。
- 新增 `pe_percentile_max_age_days=30`：最新有效样本过旧时标记 `stale`，不参与准入也不排除。
- `pe_percentile` 仅作为展示/准入榜，不加入 `CANDIDATE_BOARDS`，防止 AI 候选并集因新增榜单扩大。
- 验证证据见 [impl_log.md](impl_log.md)。

### 1B 一致预期 + Forward PE/PEG

**范围**

- 新增 `consensus` datatype、`ths` vendor、`ConsensusForecast` DTO。
- 左侧候选复核与榜单展示一致预期；计算 Forward PE/PEG。
- 助手 `get_stock_fundamentals` 增加一致预期字段。

**关键实现**

- `ConsensusForecast`：`symbol, fiscal_year, eps_avg, analyst_count, source, observed_at`。
- 解析同花顺一致预期页面；只保留数值完整、年度明确的记录；页面结构变化时返回空并记录错误，不猜测。
- `forward_pe = signal_close / eps_next_fy`；`peg` 仅在 FY1~FY3 EPS 均为正且可计算 CAGR 时生成，否则 `None`。
- 复核规则按 D-03：缺失、机构数 < 3、Forward PE > 40 均只产生告警字段，不阻断；`eps <= 0` 标记不可用。
- 写入 `left_side_ranking_items` / `LeftSideCandidateReview` 的对应字段；序列化 API 增加 `consensus` 块。

**文件影响**

- `packages/marketdata/...`（consensus vendor、registry、client、types）
- `src/modules/strategy/left_side/{rankings,workflows,api}.py`
- `src/modules/assistant/tools.py`（基本面工具附加字段）
- 前端左侧页详情与 i18n
- `server.py`（seed）

**完成标准**

- AC-03 自动化通过；机构数不足与缺失状态可见。
- 现有基本面工具输出兼容旧字段。

**实施记录（2026-11-12）**

- 实际实现使用标准库 `HTMLParser` 解析同花顺 F10 汇总表，不引入 pandas/bs4；找不到“预测年报每股收益”表时返回空列表。
- 基准财年取信号日当年或之后最近的预测年度；机构数 < 3 或 EPS 非正时保留原始一致预期，但 Forward PE/PEG 为 `None`。
- 一致预期抓取在日线结果之后执行，只覆盖进入 `results` 的标的；迁移 150 同时补充 items、reviews 和快照计数。
- 验证证据见 [impl_log.md](impl_log.md)。

### 2A 结构化事件采集 + 研究上下文

**范围**

- 新增 `corporate_events` datatype、`eastmoney` vendor、`CorporateEvent` DTO。
- 新增 `market_events` 表与同步服务。
- Event 进入 `SignalPack`、`context_builder`、TradingAgents 数据切片和助手工具。

**关键实现**

- 事件类型：`earnings_forecast`、`institution_survey`、`holder_trade`、`buyback`、`pledge`、`ipo`。
- `CorporateEvent`：`source, external_id, event_type, symbol, name, title, summary, event_date, notice_date, importance, url, payload`。
- `external_id` 由源侧 ID + 类型构成；无源侧 ID 时用 `sha1(type|symbol|notice_date|title)`，保证幂等。
- `EventSyncService.sync(symbols, since_days)`：按类型调用包，事务内 upsert；单源失败不回滚其他源。
- `market_events` 唯一键 `(source, external_id)`；查询按 `symbol`、`event_type`、`notice_date`。
- SignalPack 新增 `corporate_events: EventsSnapshot`；context_builder 输出 `events_structured` 块，包含最近 N 条与按类型计数。
- TradingAgents 的 `agent.py` 数据切片增加 `md.corporate_events(...)`，失败时使用空列表。
- 助手新增 `get_corporate_events` 工具，沿用只读权限。

**文件影响**

- `packages/marketdata/...`（events vendor、registry、client、types）
- `src/modules/market/event_service.py`（新）
- `src/modules/market/api/events.py`（新）
- `src/platform/persistence/{models,migrations}.py`
- `src/modules/research/{context_builder.py,signals/signal_pack.py}`
- `src/modules/automation/tradingagents/agent.py`
- `src/modules/assistant/{tools,tool_descriptors,tool_metadata,result_builder}.py`
- `server.py`（seed、同步任务注册）
- `src/bootstrap/application.py`（router）

**完成标准**

- AC-06、AC-07、AC-11 自动化通过。
- 单源失败不影响其他事件类型。

### 2B 事件提醒 + 投递 + 前端

**范围**

- 事件提醒规则、命中、投递表和服务。
- 调度任务：交易日收盘后同步并评估提醒。
- PriceAlerts 页新增“事件提醒”Tab。
- API：规则 CRUD、命中/投递查询、重试。

**关键实现**

- `event_alert_rules`：`name, enabled, scope(all_watchlist/symbols), symbols(JSON), event_types(JSON), min_importance, notify_channel_ids(JSON), cooldown_minutes, max_triggers_per_day, expire_at`。
- `event_alert_hits`：`rule_id, event_id, trigger_snapshot, notify_success, notify_error`；唯一键 `(rule_id, event_id)`。
- `event_alert_deliveries`：与价格提醒 outbox 同构（`event_id, channel_key, channel_id, status, attempts, max_attempts, next_attempt_at, lease_until, lease_token, error_code, delivered_at`）。
- 投递 worker：新增 `src/modules/market/event_alert_delivery.py`，复用 `NotifierManager` 与租约/退避模式；**不修改现有 `price_alert_deliveries` 表**。若实现中发现可安全抽取公共 outbox，再单独提重构 PR。
- 调度：`EventAlertScheduler` 在交易日 18:30（Asia/Shanghai）执行同步 + 评估 + drain；失败按 30 分钟退避重试 3 次。注册位置参考 `PriceAlertScheduler`（`server.py` 启动/关闭流程）。
- 默认规则按 D-04：自选股；业绩预告、增减持、回购、质押默认开启；调研默认关闭；IPO 日历默认不生成个股提醒。
- 内容模板：类型、标题、事件日/公告日、来源、链接、`Event ID`；不含持仓。
- 前端：规则表单、启停、最近命中与投递状态；中英文案；失败态可重试。

**文件影响**

- `src/modules/market/{event_alert_service,event_alert_scheduler,event_alert_delivery}.py`（新）
- `src/modules/market/api/event_alerts.py`（新）
- `src/platform/persistence/{models,migrations}.py`
- `server.py`、`src/bootstrap/application.py`
- `frontend/src/pages/PriceAlerts.tsx`、组件、i18n
- `tests/test_event_alerts*.py`（新）

**完成标准**

- AC-08、AC-09、AC-10 自动化通过；真实送达另行授权验收。
- 未配置渠道时 `blocked`，不重试到无限。

**实现记录（2B）**

- 提醒规则/命中/投递三表由迁移 152 幂等创建；命中与投递不复用价格提醒表。
- 每日任务只同步启用规则引用的标的与事件类型：`all_watchlist` 规则取 CN 自选，`symbols` 规则取显式代码；无启用规则时跳过同步。
- 手动 `POST /api/event-alerts/evaluate` 复用同一同步/评估路径；投递重试只允许 `retry/failed/blocked` 且渠道仍启用。
- 规则删除依赖外键级联清理命中与投递（生产连接启用 `PRAGMA foreign_keys=ON`）。

### 3A ST / 上市退市 / 申万行业史 + 左侧股票池

**范围**

- 新增 `listing_info`、`industry_history` datatype，市场级 `st_symbols()`。
- 左侧股票池使用 ST 名单、上市年限、信号日时点行业。
- 快照记录过滤来源与计数。

**关键实现**

- `st_symbols()`：东财风险警示板为主，baostock 名称筛选为备；返回 `{symbol, name, observed_at, source}`。
- `listing_info(symbols)`：baostock `query_stock_basic`；字段 `ipo_date/out_date/status`。
- `industry_history(symbol)`：申万 `.xls` 解析；字段 `industry_code, l1_code, l2_code, start_date, update_date`；有效区间由下一条记录的 `start_date` 推导。
- 左侧 `_is_name_excluded` 改为 `_resolve_universe_filters`：优先 ST 名单，失败回退名称并标记 `source`；上市不足 `min_listing_days`（默认 365）排除。
- `financial_data.py::_peer_metrics` 使用 `sw_industry_as_of(code, signal_date)` 获取同行行业；无法取得时标记 `industry_point_in_time=false`，并在 `financial_missing` 增加原因。
- 快照新增 `excluded_new_listing_count`、`universe_filter_source`、`universe_filter_observed_at`；API 序列化与前端展示。
- 参数版本升级为 `left-side-observation-v3`。

**文件影响**

- `packages/marketdata/...`（baostock listing、sw vendor、registry、client、types）
- `packages/marketdata/pyproject.toml`（可选 extra `sw`）、`requirements-runtime.txt`（`xlrd`）
- `src/modules/strategy/left_side/{rankings,financial_data,workflows,api}.py`
- `src/platform/persistence/{models,migrations}.py`
- `server.py`（seeds）
- 前端左侧页过滤统计与 i18n
- 测试：ST 回退、上市年限、PIT 行业、xls 解析 fixture

**完成标准**

- AC-12、AC-13、AC-14 自动化通过。
- 行业史解析失败时不影响榜单生成，只标记缺失。

**实现记录（3A）**

- ST 名单当前以 Baostock 最近可用交易日全市场简称为权威源，失败回退本地名称规则；计划中的东财风险警示板接口未实现，快照通过 `universe_filter_source` 明确区分 `baostock_name` / `name_fallback`。
- 申万 xls 不内置下载地址：DataSource 配置必须提供 `xls_url` 或本地 `xls_path`，避免猜测官方接口；未配置时行业解析返回空，同行分组回退报告期披露并标记 `industry_point_in_time=false`。
- 上市年限过滤放在 PE 硬条件之后，避免为全市场逐只调用 Baostock；缺失上市日期时保留标的，不用当前日期推断。
- 快照新增 `excluded_new_listing_count`、`universe_filter_source`、`universe_filter_observed_at`、`listing_filter_source`（迁移 153），参数版本升级为 `left-side-observation-v3`。
- 真实申万官方“全部行业分类”xls 只有 `股票代码/计入日期/行业代码/更新日期` 四列，已补 `计入日期` 别名；一二级名称需另配 `SwClassCode_2021.xls`（`code_url`/`code_path`）。旧版行业代码不在 2021 代码表时保留代码作为分组键。源站证书链缺少中间证书，URL 模式需配置 `ca_bundle` 指向包含 GeoTrust 中间证书的 PEM；本地 `xls_path` 不受影响。


### 3C 左侧自动风险核验独立证券状态源

**范围与行为**

- 新增 `security_status` datatype、`SecurityStatus` DTO 和 `exchange_status` vendor；DataSource 默认启用并提供独立自检。
- AKShare 调用沪市主板/科创板、深市 A 股、北交所公开代码名单，识别当前上市状态与 ST/*ST 简称。名单按最低规模阈值校验并缓存 6 小时；带硬超时的子进程隔离 AKShare 中未声明网络超时的请求。某个代码缺席只标记 unknown，不推断退市。
- 东方财富 Data Center `RPT_CUSTOM_SUSPEND_DATA_INTERFACE` 按信号日精确查询停复牌。该请求不使用 push2 行情接口；若停复牌数据不可用，证券目录结果保留，交易状态 unknown。
- 左侧刷新在并发核验前预取一次全市场状态。HS 证券继续使用 BaoStock PE/状态主路径，独立目录补充状态；92 开头代码跳过 BaoStock，PE 走现有 Eastmoney 估值兜底。全市场状态响应缓存 5 分钟，停复牌数据出错后可及时重试。
- 无独立 PE 或独立状态数据时，不将未知转为正常；source disagreement 记为风险冲突，交易状态冲突按 suspended 处理。
- 当前交易所名单不是历史成分，evidence 保存观测时刻；指定日期停牌查询精确使用 signal_date，不使用相邻交易日替代。旧快照不重算。
- 全链复用现有 risk 字段和迁移，不新增 DB schema；左侧参数版本升级为 `left-side-observation-v5`。

**验收条件**

- AC-22：BaoStock 熔断或 92 代码时，小样本仍能取得独立证券状态；PE 不可用时综合风险仍为 unknown。
- AC-23：目录缺失、停复牌源异常和信号日数据缺失均保持 unknown，并展示数据源/原因。
- 真实样本至少包含一个 92 代码；全市场刷新作为单独业务验收，不包含在本次小样本接入验证内。

### 3B 单日全市场日线 + 发现/回测接入

**范围**

- 新增市场级 `market_daily(date)`，解析通达信盘后包。
- 接入发现页种子与横截面因子计算。
- 不做批量历史回补。

**关键实现**

- 下载当日 zip（官方约 527 MiB），解析沪深北日线；校验行数下限与请求日期；日期不符或包缺失返回明确错误。
- `MarketBar`：`symbol, date, exchange, open, high, low, close, volume, turnover, prev_close, trade_status`。`exchange` 标记 SH/SZ/BJ；`missing` 只表示该 symbol 的历史覆盖区间内没有请求日期记录，不推断为停牌；全市场解析会标记源文件覆盖期内的日期缺记录。成交量口径统一为“股”，在 DTO 注释和测试中固化；科创板源单位差异在解析层换算。
- 缓存按日期，最多 5 个日期，数据目录下的临时缓存；不在仓库写入。
- 发现页：`entry_candidates._load_market_scan_seed_inputs` 在 CN 16:15 后优先使用 `market_daily` 全市场截面，按成交额和绝对涨跌幅分位活跃度取种子；16:15 前使用上一交易日，源失败回退现有 discovery。
- 回测：`backtest/data_adapter.py` 增加 `load_market_snapshot(date)`，供横截面因子使用；现有逐标的 `load_price_history` 不变。
- 明确边界：回测历史区间仍逐标的取前复权 K 线；全市场日线只做单日截面。

**文件影响**

- `packages/marketdata/...`（tdx package parser、client、types）
- `src/modules/strategy/entry_candidates.py`
- `src/modules/strategy/backtest/data_adapter.py`、相关因子测试
- `src/modules/market/api/discovery.py`（如需要暴露数据时间）
- 测试：zip fixture、日期不匹配、成交量单位、缓存上限

**完成标准**

- AC-15、AC-16 自动化通过。
- 小量真实样本验证需单独授权，记录请求日期与包大小。

**实现记录（3B）**

- 包内新增 `market_daily` datatype、`MarketBar` DTO 和 `tdx` vendor；解析 zip 或解压目录中的 sh/sz/bj `.day` 文件，只把请求日期完全匹配的 32 字节记录作为可交易数据；落在 `.day` 覆盖区间内但没有精确记录时返回 `missing`，日期不匹配时不读相邻交易日。
- 包完整性用 `min_symbols`（默认 1000）校验；指数、ETF 等非个股文件按代码前缀过滤。价格按分换算为元，成交量固定为“股”，成交额保留源包 float 元值。
- 与方案中“市场级不进 Engine/DataSource”不同，3B 复用现有 `st_symbols` 做法：`market_daily` 进入 registry 与 `DATA_SOURCE_SEEDS`，便于通过 DataSources 页配置 `zip_url`/`zip_path`、测试和启停。种子填有通达信官方 `zip_url` 但默认禁用，避免未启用时自动下载约 527 MiB 包。
- 缓存按日期 24 小时，Engine 的 `TTLCache` 上限设为 5 个日期。
- 真实官方包约 552,633,187 字节（527 MiB），含 12,246 个文件、解压后约 955 MB；zip/URL 改为按条目流式读取，单个 `.day` 从文件尾部反向查找请求日期。真实全市场 2026-11-12 解析出 5,574 只，本地 zip 约 1.1 秒；URL 下载加解析约 21 秒。官方 zip 用 Windows 反斜杠路径，解析前统一转 basename。
- 发现页 `_load_market_scan_seed_inputs` 在 CN 16:15 后优先取最近可用交易日的**全市场**日线（不传 `symbols`），用 `market_factors` 按成交额与绝对涨跌幅的横截面分位计算活跃度并取前 `limit` 只；全市场请求失败才退回种子股票池。股票名称优先读本地 `stocks` 表，缺失再用 quote 数据补齐；日线不可用时自动回退原有 quote 路径。
- 回测新增 `load_market_snapshot(date)` 与 `load_market_factors(date, universe=...)`：前者映射为 `PriceBar` 并设置 `price_basis="raw"`（`tradable` 由 `trade_status` 决定）；逐标的 `load_price_history` 使用 `price_basis="qfq"`，两类价格不可直接混算。
- 请求 `symbols` 时，包内无当日记录的标的显式返回 `trade_status="missing"`（`volume/turnover=0`），与停牌的 `suspended` 区分；全市场模式标记各 `.day` 文件历史覆盖范围内的缺记录。没有 `.day` 文件的退市/未上市标的无法在全市场结果里判定，需用 `listing_info` 或调用方股票池补充。
- URL 模式整包缓存：按 URL 哈希落到 `cache_dir`，PanWatch 默认配置为应用数据目录下 `marketdata-cache/tdx`，`*.part-<pid>` 原子替换；历史日期复用已下载包，当日包需晚于 `package_ready_after`（默认 16:15）才算就绪，进程内按缓存路径加锁避免并发重复下载。缓存损坏、源包不含请求日或解析不完整时移除缓存，下次请求重新取包。
- `latest_completed_trading_day` 通用结算缓冲默认 60 分钟；另有 `latest_market_daily_trading_day` 只对 TDX 盘后日线增加 16:15 就绪门槛，避免把源更新时间误当作交易所收盘时间。
- `MarketBar` 新增交易所标记；`trade_status="missing"` 只描述源记录缺口，不将缺口推断为停牌。发现页元数据注明 `change_pct_basis="raw_previous_close"`。

### 4A 发现页题材/涨停/板块资金/行业/人气（暂缓）

> 本节为后续启用参考，本期不实施。

**范围**

- 新增市场级情绪方法与 `concept_blocks` datatype。
- 发现页新增视图与来源/时间展示。
- 助手工具：`get_market_sentiment`、`get_limit_up_pool`、`get_concept_blocks`。

**关键实现**

- 方法返回类型化 DTO：`HotReason`、`LimitUpItem`、`BoardFlowItem`、`IndustryRankItem`、`HotRankItem`、`ConceptBlock`。
- 东财涨停池按 `date` 参数；非交易日返回空并标注。
- 板块资金流支持 `board_type`（industry/concept/region）和 `period`（today/5d/10d）；只返回源侧提供的字段，缺失为 `None`。
- API：新增 `src/modules/market/api/sentiment.py`，路由前缀 `/api/market/sentiment`，在 `bootstrap/application.py` 注册。
- 前端：Opportunities 页新增 Tab（强势/题材、涨停池、板块资金、行业排名、人气榜）；复用现有表格/卡片组件；空态、错误态、数据时间；中英文案。
- 助手工具注册 descriptor/metadata，默认只读。

**文件影响**

- `packages/marketdata/...`（sentiment vendor、concept blocks vendor、client、types）
- `src/modules/market/api/sentiment.py`（新）
- `src/bootstrap/application.py`
- `src/modules/assistant/{tools,tool_descriptors,tool_metadata}.py`
- `frontend/src/pages/Opportunities.tsx`、组件、i18n
- 测试：各端点解析、错误态、路由与工具权限

**完成标准**

- AC-17、AC-18、AC-21（新增部分）自动化通过。
- 市场级源失败时页面不显示伪造数据。

### 4B 筹码 / 大宗 / 巨潮公告（暂缓）

> 本节为后续启用参考，本期不实施。

**范围**

- 筹码分布纯函数与 API/工具。
- `block_trade`、`announcements` datatype。
- 研究上下文与助手工具接入。

**关键实现**

- `chip_distribution(bars, turnover_rates, *, grid_size=300)`：三角分布权重、衰减、获利比例、平均成本、90%/70% 成本区间、集中度、筹码峰。输入不足返回 `None` 与原因。
- `block_trade` 按 symbol 取最近 N 条；字段含成交价/量、买卖营业部、溢价率。
- `announcements` 走巨潮：标题、公告日、分类、PDF 链接；`external_id` 用公告 ID 或 URL 哈希。
- SignalPack/context_builder 增加 `chip_distribution`、`block_trades`、`announcements`；TradingAgents 数据切片按需加入。
- 助手工具：`get_chip_distribution`、`get_block_trades`、`get_announcements`；结果带来源与时间。
- 前端：分析详情/机会页按需展示；若本期不做可视化，至少 API 与工具可用，并在 spec 中记录。

**文件影响**

- `src/platform/marketdata/chip_distribution.py`（新，纯函数）
- `packages/marketdata/...`（block trade、cninfo vendor、registry、client、types）
- `src/modules/market/api/{sentiment,news}.py` 或新路由
- `src/modules/research/{context_builder.py,signals/signal_pack.py}`
- `src/modules/assistant/{tools,tool_descriptors,tool_metadata}.py`
- `server.py`（seeds）
- 前端相关展示与 i18n
- 测试：筹码计算边界、公告去重、PDF 链接、工具输出

**完成标准**

- AC-19、AC-20、AC-21 自动化通过。

## Roadmap

| 阶段 | 交付目标 | 前置依赖 | 关联 AC | 状态 |
|---|---|---|---|---|
| 1A | 估值历史 + PE 分位 | 无 | AC-01/02/04/05 | implemented（本地验证 PASS；真实 Baostock smoke 未执行） |
| 1B | 一致预期 + Forward PE/PEG | 1A 的字段与迁移 | AC-03 | implemented（本地验证 PASS；真实数据 smoke 未执行） |
| 2A | 事件采集 + 持久化 + 研究上下文 | 无（可与 1B 并行，但共享文件需排队） | AC-06/07/11 | implemented（本地验证 PASS；真实东财 smoke 未执行） |
| 2B | 事件提醒 + 投递 + 前端 | 2A | AC-08/09/10 | implemented（本地验证 PASS；真实通知送达未执行） |
| 3A | ST/上市退市/申万行业 + 股票池 | 无（依赖 1A 的快照字段结构） | AC-12/13/14 | implemented（本地验证 PASS；真实 Baostock/申万 smoke 未执行） |
| 3B | 单日全市场日线 + 发现/回测 | 无 | AC-15/16 | proposed |
| 3C | 左侧独立证券状态 + 92 代码核验 | 既有左侧风险核验 | AC-22/23 | implementing |
| 4A | 发现页题材/涨停/资金/人气 | 无 | AC-17/18/21 | deferred（PR4 暂缓） |
| 4B | 筹码/大宗/公告 | 4A 的路由与前端 Tab 结构（可复用） | AC-19/20/21 | deferred（PR4 暂缓） |

## 文件归属与集成顺序

- 本期串行集成：1A → 1B → 2A → 2B → 3A → 3B。每个切片独立 PR、独立验收；后一个切片基于前一个合入后的 main。PR4（4A/4B）暂缓，启用时另排顺序。
- 公共文件单一所有者：
  - `packages/marketdata/src/marketdata/{registry,client,types,__init__}.py`：由当前切片实现者负责；其他切片不得并行修改。
  - `server.py::DATA_SOURCE_SEEDS`：由当前切片实现者追加；合并冲突时以后合入者负责重排。
  - `src/platform/persistence/{models,migrations}.py`：每个切片只追加自己的迁移版本；版本号按合入顺序递增。
  - `src/bootstrap/application.py`：2B、4A、4B 各自只追加自己的 router import 与 include。
  - `frontend/src/i18n/locales/{zh-CN,en-US}`：同一 PR 内成对修改，避免 key 漂移。
- 若需要并行：2A 与 3B 文件重叠最少，可并行；1B 与 2A 共享 `types.py`/`registry.py`，必须排队。
- 每个切片在 PR 描述中列出实际修改文件、规模（生产文件数/行数）与是否超过 `docs/pr-policy.zh-CN.md` 的 20 文件/800 行门槛；超限时在该主题内继续拆分。

## 单 mission 执行简报

每个切片开工前补齐以下字段（普通功能可合并在本计划，不单独建 brief）：

| 字段 | 要求 |
|---|---|
| 任务编号 | `FEAT-001-<切片>`，如 `FEAT-001-1A` |
| 关联需求 | spec 链接 + 对应 AC |
| 基线 | 合入前 main 的完整 SHA |
| 分支/worktree | 独立分支；数据库与数据目录隔离 |
| 前置接受状态 | 前置切片已合入并验证 |
| 最小阅读上下文 | 本计划对应章节、`packages/marketdata/src/marketdata/{client,engine,registry}.py`、目标模块入口 |
| 允许修改范围 | 本切片“文件影响”列出的文件；公共文件按“文件归属”排队 |
| 契约约束 | 不改已发布迁移；不引入 pandas/numpy；新依赖需单独说明；外部抓取只走包或平台适配层 |
| 验证命令 | 见“验证计划” |
| 外部条件 | 真实源调用、真实通知送达需单独授权；默认全部 mock |
| 交付格式 | PR 按仓库模板填写 Background/Changes/Scope/Validation/Acceptance evidence/Boundaries and risks/Follow-up；附 `Tested commit` |
| 升级条件 | 源站不可用、字段结构与样本不符、范围超预算、产品决策未确认时暂停并回报 |

## 验证计划

### 每个切片必须执行

```bash
make check
make test
pnpm --dir frontend exec vitest run        # 涉及前端时
make verify                                # 合入前或最终集成 head
```

针对性测试：

```bash
python -m pytest packages/marketdata/tests/test_valuation_history.py
python -m pytest packages/marketdata/tests/test_consensus.py
python -m pytest packages/marketdata/tests/test_corporate_events.py
python -m pytest packages/marketdata/tests/test_universe_meta.py
python -m pytest packages/marketdata/tests/test_market_daily.py
# 以下属于暂缓的 PR4，启用时再执行
# python -m pytest packages/marketdata/tests/test_sentiment.py
# python -m pytest packages/marketdata/tests/test_chip_distribution.py
python -m pytest tests/test_left_side_rankings.py tests/test_event_alerts.py tests/test_architecture_boundaries.py
```

前端：

```bash
pnpm --dir frontend check:ui
pnpm --dir frontend check:i18n
pnpm --dir frontend check:market-colors
pnpm --dir frontend build
```

### 断言重点

- vendor：正常/空/缺字段/日期不匹配/异常响应；不访问网络。
- 左侧：分位只使用信号日前数据；样本不足不通过；旧快照可读；参数版本正确。
- 事件：去重、冷却、每日上限、过期、渠道缺失、重试退避、隐私字段不进入通知。
- 股票池：ST 来源回退、上市年限边界（364/365 天）、PIT 行业无数据时的标记。
- 全市场日线：日期校验、成交量单位、缓存上限、包缺失不返回相邻日。
- 前端：新 Tab 的空态/错误态/加载态；中英文 key 完整；明暗主题与移动端。

### 人工验收

- 左侧页：新旧快照、分位榜、一致预期缺失态。
- 事件提醒：规则创建 → 模拟命中 → 投递状态；真实通知单独授权。
- 发现页：各 Tab 的数据时间与失败态。
- 研究上下文/助手：新增数据的可追溯来源与权限。

### 证据记录

- 每条 AC 记录 `PASS` / `FAIL` / `未执行`，附环境、命令、提交 SHA、数据日期。
- 真实外部调用单独记录，不把 mock 通过写成真实源验证。
- 通知送达必须区分“模拟投递”和“真实渠道送达”。

## 风险、未决问题与退出条件

| 风险/问题 | 处理 | 退出条件 |
|---|---|---|
| 东财/同花顺/巨潮接口风控或字段漂移 | 串行限流、退避、字段缺失显式标记、健康检查 | 连续失败超过阈值时停用该源并告警，不阻塞其他源 |
| baostock TCP 会话并发冲突 | 模块级锁、惰性导入、失败重试一次 | 锁等待超时返回空并记录，不阻塞榜单 |
| 申万 `.xls` 结构变化 | 解析前校验列名；缺列直接报错 | 报错并在快照标记 `industry_point_in_time=false` |
| 一致预期覆盖不足 | 机构数阈值与缺失标记 | 不把缺失当 0；复核仅告警 |
| 左侧准入规则改变导致榜单骤变 | 参数化 + 版本化 + 灰度对比 | D-01 未确认前不启用硬过滤 |
| 全市场日线包体积/日期错配 | 单日缓存、行数校验、日期校验 | 不返回错误日期数据；超时回退现有种子 |
| 事件提醒打扰 | 默认类型收敛、冷却、每日上限、可停用 | 用户可一键停用；无渠道时 blocked |
| 范围超 PR 预算 | 八个切片独立交付 | 单切片超过 20 文件/800 行时继续拆分 |
| 新依赖 `xlrd` | 仅在申万解析使用，声明可选 extra | 未获批准时，3A 的行业史改为可插拔但默认关闭 |

### 待确认后置

- D-01 ~ D-07 未确认时，相关切片的默认行为保持“仅展示/告警”，不改变准入或默认通知范围。
- 若 D-01 选择“仅排序”，1A 不排除任何标的，只新增榜单与字段。
- 若 D-04 选择“仅站内”，2B 不注册投递 worker，只保留站内事件列表。

## 变更记录

| 日期 | 变更 | 原因 |
|---|---|---|
| 2026-11-12 | 建立 FEAT-001 spec 与本计划 | 用户确认 PR1~PR4 范围，要求落成实施方案 |
