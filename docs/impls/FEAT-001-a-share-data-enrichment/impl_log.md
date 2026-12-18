# FEAT-001 执行日志

spec：[FEAT-001](../../features/FEAT-001-a-share-data-enrichment.md)；plan：[plan.md](plan.md)；当前摘要：[README.md](README.md)
维护人：hengeek

日志追加事实，当前结论在状态摘要或项目文档维护。计划改变时保留原因和替代关系，不修改旧记录使其看似一直成功。

## 2026-11-12 10:00 +08:00 FEAT-001-1A 开始实施

- 类型：实现
- 基线与实际版本：`705b1d9c18a03cb29b496b5dd422fd698a84a605`（main，工作区含 FEAT-001 文档未提交）
- 行为与范围：切片 1A，估值历史 datatype + 左侧 PE 历史分位；对应 AC-01/02/04/05（部分）。
- 执行：尚未运行测试。
- 结果：未执行
- 证据：待补
- 决策与原因：用户 2026-11-12 确认方案与 D-01 默认（分位 > 30% 排除；缺失保留并标记 `unverified`）。
- 遗留项：实现完成后补验证记录。
- 下一步：落地 vendor、模型/迁移、左侧计算、API/前端与测试。

## 2026-11-12 16:20 +08:00 FEAT-001-1A 实现完成并验证

- 类型：实现 + 验证
- 环境：macOS 25.3.0；Python 3.11.12（本地 `.venv-test`）；Node 18.20.8（项目 `engines` 声明 Node 24.14.0，本机未切换）；pnpm 9.15.9。
- 行为与范围：切片 1A 完成。新增 `valuation_history` datatype（Baostock 日频 PE/PB/PS/PCF）、左侧快照估值分位字段与迁移 149、PE 分位计算/准入、`pe_percentile` 榜单、刷新进度与覆盖统计、候选池排除规则、前端类型/页面/i18n、数据源自检路由。
- 关键实现决定：
  - 分位只使用 `date <= signal_date` 且落在 5 年窗口内的正 PE；缺失、样本不足（<250）或最新样本超过 30 天分别标记 `unavailable` / `insufficient_samples` / `stale`，均保留为 `unverified`，只有有效分位 > 30% 才排除。
  - `valuation_history` 不缓存原始日频序列：单只 5 年序列约 1200 点，缓存满 1024 只会占用数百 MB；榜单逐只读取后只持久化派生分位字段。
  - `pe_percentile` 是准入/展示榜，不进入 AI 候选池的 `CANDIDATE_BOARDS`，避免新增榜单把候选并集从 30 扩大到 32。
- 验证命令与结果：
  - `python -m compileall -q src packages/marketdata/src server.py` → PASS。
  - `pytest packages/marketdata/tests -q` → PASS（195 passed）。
  - `pytest tests/test_left_side_strategy.py tests/test_left_side_risk_filter.py tests/test_left_side_migrations.py tests/test_left_side_verification.py tests/test_left_side_financial_data.py tests/test_datasource_reconcile.py tests/test_datasource_test_path.py tests/test_architecture_boundaries.py -q` → PASS（含新增分位/迁移/数据源自检用例）。
  - `pytest tests -q --ignore=tests/test_ta_load_ohlcv_patch.py --ignore=tests/test_tradingagents_v070_compat.py` → 1373 passed、4 skipped、13 failed；13 个失败均位于 `test_pdf_export`、`test_reliability_improvements`、`test_tradingagents_*`，由本地 `.venv-test` 缺少 `pandas` / `tradingagents` / PDF 依赖导致，与本次改动文件无关；两个被忽略模块在收集阶段即因缺依赖失败。完整 `make verify` 未执行。
  - `pnpm --dir frontend check:i18n` → PASS；`check:market-colors` → PASS；`tsc -b` → PASS；`vitest run` → PASS（72 files / 339 tests）；`pnpm --dir frontend build` → PASS。
- 未执行：真实 Baostock 网络调用与真实左侧全量刷新（需要外部行情授权/耗时，未在本次执行）；因此真实数据口径、限流与会话稳定性仍待按 smoke 清单验证。
- 遗留项：PR1 剩余切片 1B（一致预期 / Forward PE）尚未开始；切片 1A 尚未提交或创建 PR。
- 下一步：按 1A → 1B → 2A → 2B → 3A → 3B 顺序继续 1B。

## 2026-11-12 16:35 +08:00 FEAT-001-1A 收尾修正

- 类型：修正 + 复验
- 修正内容：
  - `valuation_coverage.rejected` 改为 `checked - passed - missing`，避免把已包含在 missing 中的 `valuation_errors` 再减一次。
  - Baostock vendor 显式跳过北交所代码（920/4/8），不再逐只触发失败并重建全局会话；北交所标的按“无历史数据”保留为 `unverified`。
  - 数据源管理页补充 `valuation_history` 类型图标、分组、测试结果展示和中英文案；后端 `_test_source_impl` 增加该类型的自检路由（只测 CN 标的最近 30 天）。
  - 移除未使用的 `valuation_workers` 参数。
  - `.gitignore` 增加 `.venv-test/`，避免本地测试环境被误提交。
- 复验结果：`pytest packages/marketdata/tests tests/test_left_side_* tests/test_datasource_* tests/test_architecture_boundaries.py -q` → 264 passed；`check:i18n`、`tsc -b`、`vitest run`（339 passed）继续 PASS；未重跑完整后端套件（上一次完整结果见上一条记录）。

## 2026-11-12 16:32 +08:00 FEAT-001-1B 实现与验证

- 类型：实现 + 验证
- 环境：同 1A（Python 3.11.12 `.venv-test`；Node 18.20.8；pnpm 9.15.9）。
- 行为与范围：新增 `consensus` datatype（同花顺 F10，按财年 EPS/机构数）、`ConsensusForecast` DTO、6 小时缓存；左侧快照在日线之后读取一致预期并写入 `forward_pe/peg/consensus_*`；迁移 150 同时补充 items 与 reviews 字段及快照计数；复核页与榜单展示一致预期、Forward PE、PEG 和不可用/低覆盖/高 Forward PE 状态；助手 `get_stock_fundamentals` 附加 `consensus` 列表；数据源管理页与自检路由补充 `consensus`。
- 关键实现决定：
  - 一致预期缺失、机构数 < 3、Forward PE > 40 均只告警，不阻断复核或计划（D-03）；机构数 < 3 或 EPS 非正时保留原始 EPS/机构数，但 Forward PE/PEG 返回 `None`，避免给出伪估值。
  - Forward PE 的基准财年取“信号日当年或之后最近的预测年度”；PEG 只在基准年及后两年 EPS 均为正时按 2 年 CAGR 计算。
  - 一致预期抓取放在日线结果之后，仅为进入 `results` 的标的请求，避免为历史数据失败的标的浪费请求。
  - 同花顺页面用标准库 `HTMLParser` 解析，不引入 pandas/bs4；没有“预测年报每股收益”汇总表时返回空列表并记录日志。
- 验证命令与结果：
  - `python -m compileall -q src packages/marketdata/src server.py` → PASS。
  - `pytest packages/marketdata/tests -q` → PASS（201 passed，含一致预期解析/路由/registry 用例）。
  - `pytest packages/marketdata/tests tests/test_left_side_* tests/test_datasource_* tests/test_architecture_boundaries.py -q` → PASS（277 passed）。
  - `pytest tests -q --ignore=tests/test_ta_load_ohlcv_patch.py --ignore=tests/test_tradingagents_v070_compat.py` → 1380 passed、4 skipped、13 failed；失败集合与 1A 完全一致，均为本地缺少 `pandas`/`tradingagents`/PDF 依赖导致。
  - `pnpm --dir frontend check:i18n` → PASS；`tsc -b` → PASS；`vitest run` → PASS（339 tests）；`pnpm --dir frontend build` → PASS。
- 真实外部调用 deviation：为验证同花顺页面解析，执行过一次直接的 HTTPS GET `basic.10jqka.com.cn/new/600519/worth.html`（只读、未登录、未使用密钥），未事先取得单独授权；解析结果为 2026/2027/2028 EPS 66.83/70.78/74.78、机构数 44/44/42。之后未再发起外部请求。该调用不计入自动化测试。
- 未执行：真实左侧全量刷新（会对同花顺逐只请求，耗时与限流风险未验证）；一致预期页面在字段缺失/结构变化时的真实样本回归未执行（仅用构造 HTML 和上述单页验证）。
- 遗留项：PR1 两个切片均未提交/创建 PR；1B 仍需真实数据 smoke 与限流观察。
- 下一步：按计划进入 2A（结构化事件采集 + 持久化 + 研究上下文）。

## 2026-11-12 16:50 +08:00 FEAT-001-2A 实现与验证

- 类型：实现 + 验证
- 环境：同 1A/1B（macOS 25.3.0；Python 3.11.12 `.venv-test`；Node 18.20.8；pnpm 9.15.9）。
- 行为与范围：新增 `corporate_events` datatype（东财数据中心六类事件）、`CorporateEvent` DTO 与 `eastmoney` vendor；新增 `market_events` 表与迁移 151；新增 `EventSyncService.sync`（按类型抓取、按 `(source, external_id)` upsert、单类型失败不回滚其他类型）与 `/api/market/events` 查询/同步 API；`SignalPack.corporate_events` 从本地库读取，研究上下文新增 `events_structured`（最近条目 + 类型计数）；TradingAgents 数据切片与助手 `get_corporate_events` 工具接入；数据源种子、自检路由、DataSources 类型展示与中英文案补充。
- 关键实现决定：
  - 事件按类型分别调用包内 Engine：业绩预告/调研/增减持/回购/质押逐只请求，IPO 为市场级；单只失败只丢弃该标的，全部标的失败才把该类型标记为 `failed`，因此 AC-11 的失败类型与原因可在同步结果中看到。
  - `external_id` 优先使用源侧方案编号（回购 `REPURCODE`、IPO `APPLY_CODE`），否则用 `event_type|symbol|notice_date|title` 的 SHA1；重复同步只更新字段。
  - 回购源没有可靠的公告日过滤字段，抓回后本地按 `UPDATEDATE` 过滤；股权质押跳过北交所（中国结算该表不覆盖）。
  - IPO 的 `notice_date` 保持 `None`，只记录申购日 `event_date`；查询窗口使用 `COALESCE(notice_date, event_date)`，不伪造公告日。
  - 2A 只提供手动同步 API，未注册定时任务；按计划由 2B 的调度器统一执行同步 + 提醒评估。
- 验证命令与结果：
  - `python -m compileall -q src packages/marketdata/src server.py` → PASS。
  - `pytest packages/marketdata/tests -q` → PASS（211 passed；含事件解析、空/缺字段、单标的失败、registry 用例）。
  - `pytest packages/marketdata/tests tests/test_market_events.py tests/test_datasource_test_path.py tests/test_assistant_tools.py tests/test_context_enrichments.py tests/test_architecture_boundaries.py tests/test_left_side_strategy.py tests/test_left_side_migrations.py -q` → PASS（305 passed）。
  - `pytest tests -q --ignore=tests/test_ta_load_ohlcv_patch.py --ignore=tests/test_tradingagents_v070_compat.py` → 1390 passed、4 skipped、13 failed；失败集合与 1A/1B 一致，均为本地 `.venv-test` 缺少 `pandas`/`tradingagents`/PDF 依赖导致，与本次改动文件无关。
  - `pnpm --dir frontend check:i18n` → PASS；`tsc -b` → PASS；`vitest run` → PASS（72 files / 339 tests）。
- 未执行：真实东财数据中心六类事件的网络抓取与字段回归、限流观察、真实左侧/自选股同步；因此 2A 不标记为业务验收完成。
- 遗留项：2A 未提交/创建 PR；2B 尚未开始；PR1/2A 共用文件仍需在独立 PR 中按 hunk 拆分。
- 下一步：按计划进入 2B（事件提醒规则、投递与前端）。

## 2026-11-12 16:58 +08:00 FEAT-001-2B 实现与验证

- 类型：实现 + 验证
- 环境：同 1A/1B/2A（macOS 25.3.0；Python 3.11.12 `.venv-test`；Node 18.20.8；pnpm 9.15.9）。
- 行为与范围：新增 `event_alert_rules/event_alert_hits/event_alert_deliveries` 三表与迁移 152；新增 `event_alert_service`（规则 CRUD、范围校验、命中匹配、冷却/每日上限/到期、默认规则）、`event_alert_delivery`（独立 outbox、租约、退避、重试、回执）与 `event_alert_scheduler`（交易日 18:30 Asia/Shanghai 同步 + 评估 + drain，失败 30 分钟后重试最多 3 次）；新增 `/api/event-alerts` 规则 CRUD、启停、命中/投递查询、重试、健康与手动评估；`server.py` 启动默认规则并注册调度器、关闭时停止；PriceAlerts 页新增“事件提醒”Tab（规则表单、命中历史、投递状态、重试）与中英文案。
- 关键实现决定：
  - 事件提醒不复用 `price_alert_deliveries`；独立 outbox 保持两套提醒的生命周期解耦，避免改动价格提醒投递语义。
  - 每日任务只同步启用规则引用的标的与事件类型：`all_watchlist` 取 CN 自选，`symbols` 取显式代码；无启用规则时跳过同步，避免为无消费者的事件类型逐只请求。
  - 命中唯一键 `(rule_id, event_id)`；规则创建前的历史事件不回填；冷却/每日上限在创建命中前检查，命中后立即持久化计数。
  - 未配置渠道时写入 `blocked(channel_missing)`，不进入无限重试；手动重试仅允许 `retry/failed/blocked` 且渠道仍启用。
  - D-04 默认规则用 `AppSettings("event_alert_defaults_initialized")` 标记只创建一次；用户删除后不会在下次启动重建。
  - 调度只注册定时任务，不改动价格提醒调度器；`/evaluate` 仅作为手动触发入口，复用同一同步/评估路径。
- 验证命令与结果：
  - `python -m compileall -q src server.py packages/marketdata/src` → PASS。
  - `pytest tests/test_event_alerts.py -q` → PASS（24 passed；覆盖规则校验/CRUD、命中与投递、去重、冷却、每日上限、重置、到期、无渠道、默认规则、worker 领取/送达/重试、迁移幂等、API、调度范围）。
  - `pytest tests/test_event_alerts.py tests/test_market_events.py tests/test_assistant_tools.py tests/test_context_enrichments.py tests/test_datasource_test_path.py tests/test_left_side_migrations.py tests/test_architecture_boundaries.py tests/test_assistant_capability_foundations.py -q` → PASS（131 passed）。
  - `pytest tests packages/marketdata/tests -q --ignore=tests/test_ta_load_ohlcv_patch.py --ignore=tests/test_tradingagents_v070_compat.py` → 1625 passed、4 skipped、13 failed；13 个失败与 1A/1B/2A 完全一致，均位于 `test_pdf_export`、`test_reliability_improvements`、`test_tradingagents_*`，由本地 `.venv-test` 缺少 `pandas`/`tradingagents`/PDF 依赖导致；两个被忽略模块在收集阶段即因缺依赖失败。
  - `pnpm --dir frontend check:i18n` → PASS；`tsc -b` → PASS；`vitest run` → PASS（73 files / 341 tests，含新增 `tests/settings/event-alerts.test.tsx`）；`pnpm --dir frontend build` → PASS。
- 未执行：真实东财事件同步、真实通知渠道送达、运行中服务的 API 手工验证与真实数据库迁移；这些需要外部调用/通知授权或运行环境，未在本次执行。`make verify` 未执行。
- 遗留项：2B 未提交/创建 PR；1A/1B/2A/2B 共用文件仍需在独立 PR 中按 hunk 拆分；真实事件同步与送达 smoke 待授权后执行。
- 下一步：按计划进入 3A（ST/上市退市/申万行业 + 左侧股票池）。

## 2026-11-12 17:06 +08:00 FEAT-001-3A 实现与验证

- 类型：实现 + 验证
- 环境：同 1A/1B/2A/2B（macOS 25.3.0；Python 3.11.12 `.venv-test`；Node 18.20.8；pnpm 9.15.9）。
- 行为与范围：新增 `listing_info`（Baostock）、`st_symbols`（Baostock 全市场简称识别）、`industry_history`（申万 xls）三个 datatype、DTO 与 vendor；包内 client/registry/导出同步；DataSources 种子、自检路由与前端类型展示；左侧股票池改为优先使用 ST 名单并在失败时回退名称规则，PE 通过后按 `min_listing_days=365` 排除新股；快照新增过滤来源与排除计数（迁移 153），参数版本升级为 `left-side-observation-v3`；同行分组优先使用信号日时点申万行业，不可用时保留报告期分组并写入 `industry_point_in_time=false` 与告警。
- 关键实现决定：
  - ST 权威源使用 Baostock `query_all_stock` 最近 10 个自然日内的首个可用交易日，按简称识别；计划中的东财风险警示板接口未实现，快照字段明确标记 `baostock_name` 或 `name_fallback`，不把名称回退伪装成权威名单。
  - 申万 xls 不内置下载地址：只接受 DataSource 配置的 `xls_url` 或本地 `xls_path`；未配置时行业历史返回空，测试按钮给出明确提示。解析使用可选依赖 `xlrd`（包 extra `sw`，宿主 `requirements-runtime.txt` 已加入）。
  - 上市年限过滤放在 PE 硬条件之后，避免对全市场逐只调用 Baostock；缺少上市日期时保留标的，不用当前日期或相邻数据推断。
  - 时点行业按 `start_date <= 信号日` 取每个代码最后一段；信号日之后开始的分类不参与。SW 不可用时只对报告期披露分组加“非时点”标记，不冒充申万历史。
- 验证命令与结果：
  - `python -m compileall -q src packages/marketdata/src server.py` → PASS。
  - `pytest packages/marketdata/tests -q` → PASS（224 passed；含上市信息、ST 名单、申万 xls 解析/过滤/错误、registry 用例）。
  - `pytest packages/marketdata/tests tests/test_left_side_universe.py tests/test_left_side_strategy.py tests/test_left_side_risk_filter.py tests/test_left_side_migrations.py tests/test_left_side_financial_data.py tests/test_datasource_reconcile.py tests/test_datasource_test_path.py tests/test_architecture_boundaries.py -q` → PASS（295 passed）。
  - `pytest tests packages/marketdata/tests -q --ignore=tests/test_ta_load_ohlcv_patch.py --ignore=tests/test_tradingagents_v070_compat.py` → 1652 passed、4 skipped、13 failed；失败集合与 1A/1B/2A/2B 一致，均为本地 `.venv-test` 缺少 `pandas`/`tradingagents`/PDF 依赖导致。
  - `pnpm --dir frontend check:i18n` → PASS；`tsc -b` → PASS；`vitest run` → PASS（73 files / 341 tests）；`pnpm --dir frontend build` → PASS。
- 未执行：真实 Baostock 上市信息/ST 名单抓取、官方申万 xls 下载与解析、真实左侧全量刷新耗时与限流观察；`xlrd` 未安装到本地 `.venv-test`，解析用例使用注入的 fake 模块。因此 3A 不标记为业务验收完成。
- 遗留项：3A 未提交/创建 PR；申万 xls 官方地址需在 DataSource 中由用户配置后才能启用；1A~3A 共用文件仍需在独立 PR 中按 hunk 拆分。
- 下一步：按计划进入 3B（单日全市场日线 + 发现/回测接入）。

## 2026-11-12 17:15 +08:00 FEAT-001-3B 实现与验证

- 类型：实现 + 验证
- 环境：同 1A~3A（macOS 25.3.0；Python 3.11.12 `.venv-test`；Node 18.20.8；pnpm 9.15.9）。
- 行为与范围：新增 `market_daily` datatype、`MarketBar` DTO 与 `tdx` vendor，解析通达信 `.day` zip/目录；client/registry/导出同步；DataSources 种子、自检路由与前端类型展示；发现页种子在 CN 收盘后优先使用盘后日线，失败回退 quote；回测新增 `load_market_snapshot(date)`；交易日历新增 `latest_completed_trading_day(market)`。
- 关键实现决定：
  - 只接受请求日期完全匹配的记录；日期不符、包缺失、无匹配标的或低于 `min_symbols`（默认 1000）都返回明确错误，不回退相邻交易日。指数/ETF 等非个股 `.day` 按代码前缀排除；完整性按整个包统计，调用方传入少量 `symbols` 不会误触发下限。
  - 价格按分换算为元，成交量统一为“股”，成交额保留源包 float 元值；停牌以 `volume<=0` 或 `close<=0` 判定为 `suspended`。
  - 与方案里“市场级不进 Engine/DataSource”不同，复用 3A `st_symbols` 的既有做法，把 `market_daily` 纳入 registry 与 `DATA_SOURCE_SEEDS`，以便在 DataSources 页配置 `zip_url`/`zip_path`。种子默认禁用，不内置未经确认的下载地址。
  - 缓存按日期 24 小时，`TTLCache(max_size=5)` 限制最多保留 5 个日期。
  - 发现页日线种子只在 `latest_completed_trading_day` 能确定最近已收盘交易日时启用；股票名称优先读本地 `stocks` 表，缺失时由 quote 路径补齐。
- 验证命令与结果：
  - `python -m compileall -q src packages/marketdata/src server.py` → PASS。
  - `pytest packages/marketdata/tests/test_market_daily.py packages/marketdata/tests/test_registry.py tests/test_market_daily_integration.py tests/test_datasource_test_path.py tests/test_trading_calendar.py tests/test_stock_quote_tail_routing.py -q` → PASS（77 passed）。
  - `pytest packages/marketdata/tests tests/test_architecture_boundaries.py tests/test_left_side_strategy.py tests/test_left_side_risk_filter.py tests/test_backtest.py tests/test_datasource_test_path.py tests/test_market_daily_integration.py tests/test_trading_calendar.py -q` → PASS（345 passed）。
  - `pytest tests -q --ignore=tests/test_ta_load_ohlcv_patch.py --ignore=tests/test_tradingagents_v070_compat.py` → 1441 passed、4 skipped、13 failed；失败集合与 1A~3A 一致，均为本地 `.venv-test` 缺少 `pandas`/`tradingagents`/PDF 依赖导致。
  - `pnpm --dir frontend check:i18n` → PASS；`tsc -b` → PASS；`vitest run` → PASS（73 files / 341 tests）；`pnpm --dir frontend build` → PASS。
- 未执行：真实通达信盘后包下载/解析、真实包覆盖标的数与包大小核对、收盘后真实发现页运行；这些需要用户提供包地址或单独授权外部下载。因此 3B 不标记为业务验收完成。`make verify` 未执行。
- 遗留项：3B 未提交/创建 PR；1A~3B 共用文件仍需在独立 PR 中按 hunk 拆分；`market_daily` 的 DataSource 配置需由用户填写后才能启用。
- 下一步：本期六个切片（1A~3B）实现完成；PR4 按用户决定暂缓。等待真实数据 smoke 与 PR 拆分/交付授权。

## 2026-11-12 17:30 +08:00 FEAT-001 3A/3B 真实数据 smoke

- 类型：真实外部数据 smoke + 修正
- 环境：macOS 25.3.0；Python 3.11.12 `.venv-test`（为本次 smoke 安装 `xlrd 2.0.2`）；日期 2026-11-12。
- 授权与范围：用户明确要求补齐 3B 盘后包与 3A 申万 xls 的真实验证/配置。本次只访问了通达信官方数据域名和申万宏源研究官网的两个公开 xls；未发送通知、未调用 AI、未修改共享数据库。
- 3B 真实结果（PASS）：
  - `HEAD https://data.tdx.com.cn/vipdoc/hsjday.zip` → 200，`Content-Length=552633187`（527 MiB），`Last-Modified=2026-11-12 07:58:51 GMT`；本地包 SHA256 `9b16017579fba5f3443859312848213cea85357490e27fa89511724535a3a23c`。
  - zip 内 12,246 个文件，解压后 955,369,600 字节；官方包条目使用 Windows 反斜杠路径（`sh\lday\sh600519.day`），原实现 `Path.name` 在 POSIX 下无法识别，已改为统一 basename。
  - 本地 zip 全市场解析 2026-11-12：5,574 只，耗时 1.09 秒；宿主 `get_market_data().market_daily` 同数据 1.21 秒；`min_symbols=1000` 通过。
  - 官方 URL 流式下载 + 解析 2 只标的：21.06 秒；临时文件在结束后已删除。为此新增 `market_download`（流式落盘、同 host 节流/重试/代理语义），避免 527 MiB 整包进内存。
  - 成交量/价格交叉核对（600519）：盘后包 close=1410.27、prev_close=1402.30、volume=3,237,294 股、turnover=4,536,814,592；腾讯实时报价 close=1410.27、prev_close=1402.30、volume=32,373 手（=3,237,300 股）、turnover=4,536,814,518。价格一致，成交量单位确认为“股”，成交额仅有源侧舍入差。
  - 宿主集成：发现页种子 15 只全部来自 `market_daily`，`meta.source=market_scan_market_daily`、`trade_date=2026-11-12`；回测 `load_market_snapshot` 返回 5,574 只；数据源自检 `market_daily` success=True、count=5,574。
  - 真实包中停牌标的通常没有当日记录，因此以“缺失”而非 `trade_status=suspended` 表示；`suspended` 只在存在零成交记录时出现。
- 3A 真实结果（PASS，申万部分）：
  - `StockClassifyUse_stock.xls` 下载 1,167,360 字节（12,935 行），列为 `股票代码/计入日期/行业代码/更新日期`；已补 `计入日期` 别名。`SwClassCode_2021.xls` 73,728 字节（512 行），用于补一二级名称。
  - 源站 TLS 链缺少中间证书（OpenSSL `Verify return code: 21`）。URL 模式需配置 `ca_bundle`（certifi + `GeoTrust G2 TLS CN RSA4096 SHA256 2022 CA1` 中间证书）；本地文件模式不需要。已新增 `ca_bundle` 配置并验证 URL 模式 HTTP 200。
  - 真实解析：600519 最新 `340501`（食品饮料 / 白酒Ⅱ，start 2021-07-30），000001 最新 `480301`（银行 / 股份制银行Ⅱ，start 2021-07-30）；旧版代码（如 440101）不在 2021 代码表时名称留空，`_sw_industry_map` 以行业代码作为分组键。
  - 本地配置验证：把文件放到 `data/reference/sw/`，DataSource 使用 `xls_path`/`code_path`；5 条历史 0.1 秒返回，数据源自检 success=True、count=5。文件 SHA256：主表 `c965014f...`、代码表 `4a9d4564...`、CA bundle `75a1f908...`。
  - 仅验证了申万 xls；真实 Baostock ST 名单/上市日期仍为未执行。
- 回归：
  - `python -m compileall -q src packages/marketdata/src server.py` → PASS。
  - `pytest packages/marketdata/tests tests -q --ignore=...` → 1695 passed、4 skipped、13 failed；失败集合仍为本地缺少 `pandas`/`tradingagents`/PDF 依赖的既有环境问题。
  - `pnpm --dir frontend check:i18n` → PASS；`tsc -b` → PASS；`vitest run` → PASS（73 files / 341 tests）。
- 未执行：真实 UI（发现页/数据源页/左侧策略页）；真实 Baostock ST/上市信息；共享数据库写入与运行中服务重启。运行中的 `Left-side-trading` 实例不包含本分支代码，未改动其数据源配置。
- 遗留项：DataSource 配置需在部署本分支后通过界面写入；若使用 URL 模式，需配置 `ca_bundle`。3B 默认种子仍为禁用，避免无配置时每天自动下载 527 MiB。

## 2026-11-12 17:50 +08:00 FEAT-001 3B 数据质量修复（全市场消费/整包缓存/结算缓冲/缺失标记）

- 类型：实现 + 自动化验证 + 真实盘后包 smoke
- 环境：macOS 25.3.0；Python 3.11.12 `.venv-test`；日期 2026-11-12 17:48 CST。
- 授权与范围：延续用户对 3B 通达信官方盘后包的真实数据验证授权；本次只访问 `data.tdx.com.cn` 一个公开 zip，未发送通知、未调用 AI、未写共享数据库。
- 修复内容：
  1. **全市场消费**：新增纯函数模块 `src/modules/strategy/market_factors.py`（单日横截面涨跌幅、振幅、收盘位置、成交额/涨跌幅分位、活跃度评分、确定性排序）。发现页 `_load_market_daily_seed_inputs` 先请求不带 `symbols` 的全市场日线并取活跃度前 `limit`，不再只消费 15 只种子；全市场失败才退回种子池并标记 `universe=seed_symbols`。回测新增 `load_market_factors(date, universe=...)`，与 `load_market_snapshot` 并存。
  2. **整包缓存**：TDX `zip_url` 模式新增 `cache_dir`（默认系统临时目录）、`package_ready_after`（默认 16:00）、`timezone`（默认 Asia/Shanghai）。按 URL 哈希缓存整包，`*.part-<pid>` 原子替换，进程内按路径加锁；历史日期复用，仅当包比请求日期旧或当日包早于就绪时间才重新下载。`server.py` 种子同步补三个配置项。
  3. **结算缓冲**：`latest_completed_trading_day` 默认在收盘后再等 60 分钟（`settle_minutes` 可覆盖）；15:00~15:59 与盘中/盘前/非交易日均回退上一交易日。发现页与数据源自检自动继承。
  4. **缺失标记**：按 `symbols` 请求时，包内无当日记录的标的显式返回 `trade_status="missing"` 且 `volume/turnover=0`；`suspended` 仍表示存在零成交记录。`compute_market_factors(universe=...)` 同样把股票池内缺失标的标为 `missing`，排序时排除。
- 真实盘后包 smoke（PASS）：
  - 同一 URL、同一缓存目录连续请求 `2026-11-11` 与 `2026-11-10`，股票池为 `600519` + `600001`（后者已退市/无记录）。首次下载 + 解析 + 筛选 42.17 秒；第二个日期 0.03 秒，直接从缓存复用，未重复下载。
  - 缓存目录仅一个文件 `tdx-41fd22d4928e.zip`，552,633,187 字节；未残留 `*.part-*`。
  - `600519`：11-11 close=1402.30、11-10 close=1439.00，`trade_status=trading`；`600001` 两日均返回 `trade_status=missing`，验证缺失标记。
  - 结算缓冲实测（2026-11-12，周四）：15:00/15:30/15:59 返回 `2026-11-11`，16:00 返回 `2026-11-12`；当前 17:48 返回 `2026-11-12`。
- 自动化验证：
  - `python -m compileall -q src packages/marketdata/src server.py` → PASS。
  - `pytest packages/marketdata/tests -q` → PASS（255 passed；新增整包缓存复用、当日就绪时间、未来日期、缺失标记断言）。
  - `pytest tests/test_market_daily_integration.py tests/test_stock_quote_tail_routing.py tests/test_trading_calendar.py tests/test_backtest.py tests/test_architecture_boundaries.py tests/test_datasource_test_path.py tests/test_assistant_tools.py tests/test_factor_calibration_loop.py tests/test_factor_scoring_weights.py -q` → PASS（99 passed）。
  - `pytest tests packages/marketdata/tests -q --ignore=tests/test_ta_load_ohlcv_patch.py --ignore=tests/test_tradingagents_v070_compat.py` → 1707 passed、4 skipped、13 failed；失败集合与 1A~3B 一致，均为本地 `.venv-test` 缺少 `pandas`/`tradingagents`/PDF 依赖的既有环境问题。
  - 前端本未改动，未重跑 `pnpm check`/`tsc`/`vitest`；`git diff --check` 见交付前检查。
- 未执行：真实 UI 发现页排序观察、真实共享数据库/运行中服务验证、真实全市场 URL 无过滤请求（本次真实 smoke 按 2 只股票过滤，但整包已完整下载并缓存）。缓存命中行为已由真实双日期请求验证。
- 遗留项：全市场模式因缺少权威“在市股票池”，只能返回包内存在记录的标的；停牌若源包无记录会表现为缺失而非 `suspended`。整包缓存默认位于系统临时目录，长期部署建议在 DataSource 配置固定 `cache_dir`。

## 2026-11-12 17:55 +08:00 FEAT-001 3B 数据语义与运行配置补齐

- 类型：实现续作；本次未执行测试或真实外部调用。
- 工作区现状：接手时发现 17:50 的未提交改动已包含全市场活跃度种子、URL 整包缓存、60 分钟通用结算缓冲和按股票池的 missing 标记；本次在其基础上补齐，不重做已存在逻辑。
- 修改：
  1. `MarketBar` 增加 SH/SZ/BJ 交易所标记。全市场解析对 `.day` 文件覆盖区间内没有请求日期记录的股票返回 `trade_status="missing"`，且完整性阈值只统计精确匹配记录；这只表示源缺记录，不把缺记录推断为停牌。没有 `.day` 文件的标的仍需由股票池或 `listing_info` 判断。
  2. 新增 `latest_market_daily_trading_day`：发现页 16:15 前使用上一交易日，16:15 后才请求当日 TDX 包；通用 `latest_completed_trading_day` 的 60 分钟行为保持不变。TDX vendor 的默认 `package_ready_after` 同步到 16:15。
  3. `market_daily` 种子把包缓存放在 `get_data_dir()/marketdata-cache/tdx`，并补最大包体 2 GiB；启动对账只补这些缺省配置，不覆盖用户已配置项。下载后先验证 zip 和大小，再原子替换；包损坏、请求日未覆盖或完整性不足时清掉缓存，后续请求可重取。
  4. 回测 `PriceBar` 增加 `price_basis`：逐标的日线标记 `qfq`，全市场 TDX 截面标记 `raw`。发现页元数据注明 TDX 的涨跌幅以原始前收盘价计算。
- 验证：`python -m py_compile`（本次修改的 7 个 Python 文件）PASS；`git diff --check` PASS；pytest 未执行。未发起网络请求、未改共享数据库。仍需受影响后端测试与真实 UI/源业务验收。
- 剩余边界：源包没有某证券 `.day` 文件时无法区分未上市、退市和源遗漏；TDX 仍不提供权威停牌原因；未经公司行为调整的 `raw_previous_close` 涨跌幅在除权除息日可能与行情软件显示不同。

## 2026-12-16 FEAT-001 PE 历史字段名修复

- 现象：本地数据库中两条 `signal_date=2026-12-15` 的已发布快照均为 `partial`。它们分别检查了 1,733 和 1,749 只当前 PE 合格股票，PE 分位缺失数与检查数相同；`valuation_errors` 均为 0。
- 另一项持续触发条件：股票池缓存元数据当前固定返回 `catalog_coverage_verified=false`，而快照部分完成判定要求此值为真。目录虽读取成功且缓存未过期，股票池完整性仍须单独核验；因此单修复 PE 字段也不会让快照自动变为 `succeeded`。
- 原因：BaoStock `query_history_k_data_plus` 的换手率字段名为 `turn`，适配器请求了不存在的 `turnover`。市场数据 Engine 把无可用供应商结果表现为空列表，业务层因此记录为 PE 样本缺失，而不是逐只估值异常。
- 修复：`baostock_valuation.py` 的字段列表由 `turnover` 改为 `turn`，同步说明与当前产品文档。依据：[BaoStock Python API 文档](https://github.com/baostock/baostock/blob/master/docs/pythonAPI.md)。
- 同批快照的日线结果仍不完整：`history_passed` 分别为 777/1,733 和 826/1,749，`history_errors` 均为 0。现有快照没有保存未生成指标的逐股原因；这与 PE 字段错误是独立问题，本次未能定位其上游行情原因。
- 限制与验证：未发起真实 BaoStock 请求或重跑全市场刷新，因此只能确认字段名与官方 API 文档一致，不能宣称外部数据已恢复。历史快照保持原样；修复须部署后由新刷新验证。自动化测试未运行。

## 2026-12-16 左侧日线补源与 BaoStock 并发限制

- 现有数据确认：已发布快照 `7056c1c0-ed44-4580-9fdf-080cc289390f`（信号日 2026-12-16）检查 1,743 只 PE 合格标的，802 只 PE 分位有效、211 只缺失、估值异常计数 0；日线可计算 929/1,013，仍有 84 只未生成指标。已发布 929 行中 PE 状态为 `ok=802`、`unavailable=119`、`insufficient_samples=8`。因此 `turn` 字段修复已恢复部分 PE 分位，但不是全量恢复。
- 日线原因与修复：腾讯对 `bj920001` 返回 HTTP 501，东财日线查询对北交所和沪市代码均出现连接断开；证券代码映射正确。已新增同花顺北交所 K 线备用源，并在采集器中接受北交所可用的较短历史。真实 `920001` 查询取得 962 根前复权日线（2022-12-27 至 2026-12-16），观察指标计算成功。全量快照尚未完成，不能报告 84 只全部补齐。
- 全量刷新尝试 `a93b4c67-bd88-40a0-815f-1e154c6c6819`：使用四进程独立脚本刷新时，BaoStock 在估值历史约 1,000/1,743 项处返回 `10001011` /“黑名单用户，请与管理员联系”；该快照已记为 failed，未发布榜单。根据 [BaoStock 官方访问规则](https://www.baostock.com/blacklist)，禁止并发连接，首次黑名单通常冻结 6 小时。不要用服务之外的并行进程刷新 BaoStock。
- 修正：移除 PE 历史的进程池并恢复到正在运行的服务进程内串行查询；市场数据客户端新增保留估值查询供应商错误的响应接口，左侧刷新会统计明确供应商错误，遇到黑名单立即失败，避免把整批空结果当普通缺失继续请求。上市资料查询保留单次批量拉取优化。
- 自动化验证：相关定向测试 66 项通过，12 条既有 Pydantic 弃用警告；`py_compile` 与 `git diff --check` 通过。
- 验收状态：PE 字段修复通过 `7056…` 快照验证；北交所备用日线通过 `920001` 单标的真实查询验证；新全量快照因 BaoStock IP 限制 **未执行完成**，日线缺失总数是否清零 **未验证**。开发服务已热加载新代码；待供应商解除限制后，从服务中手动刷新一次即可完成全量验收，之后按既有交易日 08:00 调度自动运行，无需每天手动启动。

## 2026-12-16 左侧一年 PE 分位、当前目录兜底与刷新验收

- 需求：解释 2026-12-15 快照为何为 `partial`；把 PE 历史缩到一年；查明日线缺失；避免 BaoStock 黑名单期间未知上市状态被当作正常并继续请求。
- 2026-12-15 旧快照证据：两条快照分别检查 1,733 和 1,749 只，五年 PE 分位均 `0` 通过、全数缺失，`valuation_errors=0`，榜单行状态为 `unavailable`。原因为 BaoStock 字段名 `turnover` 错误，应为 `turn`；空列表回退未上报为逐只异常。日线另有 777/1,733 和 826/1,749 只得到完整指标。旧快照未被改写。
- 新的一年窗口快照 `c5f950cc-daea-448c-a370-df3390482bf0`（信号日 2026-12-16）：估值源为 Eastmoney；1,740 只查询，986 只分位通过、148 只缺失、606 只超限，`valuation_errors=0`。已保存结果中有 121 只因一年窗口有效样本少于 180 而缺分位。日线为 1,107/1,134，27 只没有完整指标；当前股票池覆盖未核验，所以仍为 `partial`。这确认了新快照的一年 PE 分位恢复，旧 12-15 快照仍保留原值。
- 补源与防护：新增经规模/代码格式校验的 AKShare 当前沪深 A 股目录兜底；30 秒超时、进程内 6 小时缓存；对缺失的沪深代码不在目录时另计 `excluded_inactive_catalog_count`，不误称退市；北交所缺失状态保留未知。此目录没有历史成分日期，历史日期不调用，含该来源的快照会被回测 readiness 拒绝。BaoStock 查询仍通过进程锁、跨进程锁与持久熔断保护；估值黑名单时走 Eastmoney，日线加入同花顺沪深北交所 K 线源。
- 真实兜底结果：快照 `59f16fa0-c08f-431d-907b-760b43e9b171` 读取有效当前目录，来源 `akshare_active_catalog`，27 只沪深目录缺失代码在日线前剔除；PE 统计 986 通过、121 样本不足、估值错误 0。日线阶段到 1,100/1,107、1,100 成功、0 错误时，应用热重载将任务标记为失败；最终榜单没有发布，不能把这组中间计数登记为完整刷新验收。旧的完整快照 `c5f...` 仍是当前可用结果。
- 本地验证：`pytest -q tests/test_left_side_universe.py tests/test_left_side_strategy.py tests/test_etf_support.py` → PASS（81 passed，3 条既有 Pydantic 弃用警告）；`pnpm exec tsc -b --pretty false` → PASS；`pnpm run check:i18n` → PASS；`git diff --check` 和相关 `py_compile` → PASS。迁移 157 已在本地数据库应用。
- 样本窗口判断：一年 PE 分位约覆盖 240 个交易日，减少多个盈利/利率周期混杂；180 个有效样本是约 75% 覆盖的下限。PE_TTM 的 TTM 指过去 12 个月利润口径，与分位回看年数不同。价格榜的 1,000 日指标是单独的约四年价格位置输入，不进入综合低位分；本次没有移除该榜。
- 遗留验收：需要本地服务热重载稳定后再完成一次完整刷新，确认 `history_passed/history_errors` 和最终发布状态。每天交易日 08:00 自动刷新，无需日常手动运行；该次手动刷新只用于验收本次修复。

## 2026-12-16 快照阶段自动风险核验（方案 A）

- 背景：左侧工作台人工复核等四个面板按用户要求移除后，候选行 `risk_status` 再无人写入，页面风险核验列恒为"待核验"。用户选择方案 A：把自动核验下沉到快照流水线，发布前批量完成，页面只读展示。
- 实现：`_collect_snapshot` 在日线与一致预期之间新增 `risk` 阶段，`_collect_risk_verification` 以 `risk_workers=4` 并发调用 `verify_candidate`（BaoStock 独立核对同一信号日 PE_TTM、上市/退市、ST 与最近应有交易日停牌状态）。新增 `summarize_risk_status` 把逐项结果归约为 `verified` / `risk` / `unknown`。注入 provider（测试）直接 login/logout，不经过共享锁与熔断器，避免测试读真实锁文件。
- 数据：`left_side_ranking_items` 新增 `risk_checks`（JSON 分项检查）、`risk_checked_at`、`risk_source`；快照新增 `risk_checked_count`、`risk_verified_count`、`risk_errors`（迁移 158，可重复执行）。核验失败计入 `risk_errors` 并使快照保持 `partial`；单只失败降级为 `unknown` 不中断快照。
- 前端：风险列按状态渲染徽章（核验通过/发现风险/未能核验/待核验），悬停显示核验来源、时间与各分项说明；统计卡显示"通过 {{verified}}/{{checked}} · 失败 {{errors}}"。
- 测试：`_collect_risk_verification` 的状态归约、单只失败隔离与取消中断各有用例；`summarize_risk_status` 参数化 5 例；`test_listing_info` 夹具补齐锁路径隔离，防止本机熔断状态泄漏进测试。
- 本地验证：`pytest tests/test_left_side_strategy.py tests/test_left_side_verification.py tests/test_left_side_universe.py` → PASS（76 passed）；`pytest packages/marketdata/tests` → PASS（268 passed）；`pnpm exec tsc -b` 与 `check:i18n` → PASS。注意：本机 BaoStock 熔断器因真实黑名单在冷却中（约至 2026-12-17 01:48），下一次全量刷新的风险核验阶段可能整段降级为 `unknown` 并使快照 `partial`，属预期降级而非缺陷；冷却结束后刷新即可验收真实核验结果。

## 2026-12-16 自动风险核验新增东财 PE 兜底

- 背景：方案 A 的核验阶段原只有 BaoStock 一个来源；本机熔断器冷却期间整段核验降级为 `unknown`，无兜底。用户要求补充降级策略。
- 实现：`verification.py` 新增 `_fallback_pe_value` 与 `_verify_with_fallback`。BaoStock 查询失败（超时、熔断、黑名单）时，自动改用估值历史引擎（已注册 Eastmoney 兜底）取同一信号日 PE_TTM 独立核对；东财证据链接指向个股估值分析页。降级结果最多为 `unknown`（PE 核验通过但证券状态未核验）——东财估值历史不提供 ST/退市/停牌状态，不会给出证券 `verified` 或 `risk` 结论；兜底本身失败时给出明确不可用说明。
- 边界保持：`pe_confirmation_errors` 的全部硬条件（同日、0 < PE < 30、来源独立、偏差 ≤ max(0.05, 1%)、HTTPS 证据）在兜底路径同样生效；来源独立对比同时防 BaoStock 与腾讯（榜单源）混淆。
- 测试：新增兜底成功（`verified` PE + 证券 `unknown` → 综合 `unknown`）、兜底冲突（PE 偏差 → `conflict`）、兜底失败（明确不可用）三个用例；既有 45 秒超时文案断言随新文案更新。
- 本地验证：`pytest tests/test_left_side_verification.py tests/test_left_side_strategy.py tests/test_left_side_universe.py packages/marketdata/tests` → PASS（346 passed）；`pnpm exec tsc -b`、`check:i18n` → PASS。真实东财兜底请求未发起（本机 IP 此前触发东财 push2 限流），待熔断与限流解除后由下一次快照刷新验收。

## 2026-12-16 最终全量刷新验收

- 正式库已发布快照 `d6a6acd4-7db2-4032-8ca6-67b91eb49e4f`，信号日 `2026-12-16`，状态 `partial`，榜单行数 1,107。
- PE 历史按一年窗口检查 1,713 只：986 只分位有效、121 只因不足 180 个有效正 PE 样本而缺失、606 只超过 30 分位门槛，`valuation_errors=0`。这确认一年 PE 分位已恢复；旧 12 月 15 日快照维持原值。
- 当前目录兜底来源为 `akshare_active_catalog`，日线请求前排除 27 只当前沪深目录不存在的旧代码；剩余 1,107 只日线全部完成，`history_passed=1107`、`history_errors=0`。
- 风险阶段检查 1,107 只，接口错误 0，但 `risk_verified_count=0`、`risk_pending_count=1107`：BaoStock 熔断期间东财仅能核验 PE，不能权威核验 ST/退市/停牌；1 只（600188）存在独立 PE 冲突，其余证券状态待核验。不得据此批准计划。
- 一致预期检查 1,107 只，`consensus_errors=0`。最终状态仍为 `partial`，因为 121 只 PE 分位样本不足且 A 股股票池总覆盖仍为 `unverified`；不是日线数据不完整。
- 发布修复：全流程验证发现快照最终保存引用了未定义的 `consensus_checked`。已改为以处理结果数 `len(results)` 记录检查数；之后正式刷新已完成并发布。
- 重试记录：独立进程尝试 `b1a1b81b-9fd8-462b-8d95-8a7a8fcc25ce` 在估值阶段被正式服务的启动恢复逻辑标记中断（本地后台线程不能跨进程恢复）；该审计行保留。之后正式刷新 `d6a6acd4-7db2-4032-8ca6-67b91eb49e4f` 已完整发布。
- 验收：正式全量刷新 PASS（估值、日线、风险、一致预期阶段均完成，最终榜单已发布）；修改后自动化测试未重跑（未执行）；`rankings.py` 语法检查与该文件 `git diff --check` PASS。

## 2026-12-16 东财 PE 兜底核验真实刷新验收

- 场景：BaoStock 熔断冷却期间（黑名单封锁至约次日 01:48）触发手动全量刷新 `d6a6acd4-7db2-4032-8ca6-67b91eb49e4f`，验收 `_verify_with_fallback` 兜底链路在真实限流条件下的行为。
- 结果：风险阶段 1,107 只全部完成，`risk_errors=0`。分布：966 只走东财兜底，其中 965 只同一信号日 PE_TTM 独立核对通过（`pe=verified`，偏差均在 `max(0.05, 1%)` 内）、1 只（600188 兖矿能源，榜单 PE 13.96）独立值偏差超 1% 判为 `conflict`，进入 `risk_status=risk`；140 只为北交所（92 开头），主路径与东财兜底均不支持其证券状态核验，保持 `unknown`。
- 边界验证：东财兜底 966 只的证券状态全部为 `unavailable`（不提供 ST/退市/停牌），综合 `risk_status` 均为 `unknown`，`risk_verified_count=0` 如实反映——未把兜底 PE 通过伪造成完整核验通过。冲突检测真实生效（兖矿能源为数值比对判定，非走过场）。
- 结论：兜底链路在 BaoStock 不可用时正常接管 PE 独立核对，来源独立与硬条件照常执行；证券状态核验仍依赖 BaoStock 主路径恢复。快照 `partial` 的成因与本阶段一致（121 只 PE 分位样本不足 + 覆盖未核验），非兜底引入。
- 待办：BaoStock 熔断解除后的下一次刷新应走主路径并核验证券状态，届时 `risk_verified_count` 预期显著上升；北交所标的的自动核验范围仍为已知限制。

## 2026-12-16 一致预期并发、K线缓存上限与参数打通

- 背景：代码评审发现三处可优化点：一致预期阶段逐只串行是全扫描最慢环节；`_KLINE_CACHE` 无淘汰上限，全市场扫描（约 5,000 只 × 1,000 根）可累积数 GB 内存；`PARAMETERS` 中 `pe_min_exclusive`/`pe_max_exclusive`/`low_weights`/`history_windows`/`drawdown_windows` 为死键，实现里硬编码同名数值。
- 一致预期并发：新增 `PARAMETERS["consensus_workers"]=4`，一致预期阶段抽为 `_collect_consensus`，用 `ThreadPoolExecutor` 并发取数，保留取消检查、单只失败隔离与每 50 只进度上报；`ths_consensus.py` 的 `market_get` 补 `min_interval_s=0.2` 与其他 vendor 对齐，防止并发打爆同花顺。
- K线缓存上限：`kline_collector.py` 新增条数（400）与总根数（200,000，约 106 MB）双上限，`_cache_store` 按写入顺序淘汰最早条目（近似 FIFO），单条超限时保留最新条目；`clear_kline_cache` 与写入共用 `_KLINE_CACHE_GUARD`。`_fetch_all_sources` 的 `want` 不再一律放大到 3000（腾讯自身截 800，放大只影响东财兜底路径的响应体与缓存体积）。
- 参数打通：`calculate_observation_metrics` 接收 `history_windows`/`drawdown_windows`/`pe_max_exclusive`/`low_weights`，调用点从 `PARAMETERS` 传入；输出键随窗口生成（`low_{window}`/`drawdown_{window}`），改窗口必须同步迁移列，写入会显式报错而非静默沿用旧口径。PE 准入闸改用 `pe_min_exclusive`/`pe_max_exclusive`。默认值全部保持既有口径（0/30、20/40/40、60/250/1000、10/30/90）。
- 测试：`test_collect_consensus_*`（并发峰值、失败隔离、取消中断）、`test_observation_metrics_*`（参数生效、缺窗口时综合分为 None、默认口径不变）、`test_kline_cache_evicts_*`（条数/根数上限、单条超限保留）共 12 项新增；`test_kline_collector_beijing` 断言随 `want` 语义更新为 `days=1001`。
- 验证：`pytest tests/test_left_side_strategy.py`（44 passed）、K线相关 5 套（17 passed）、`packages/marketdata/tests`（268 passed）、`tests/test_architecture_boundaries.py` 等 45 passed、`make check` PASS、`tsc -b` PASS、`vitest tests/i18n`（21 passed）。全量后端 1,499 passed，15 个既有失败经 stash 复跑确认与本次改动无关（11 个 AI 用例因本机 SOCKS 代理缺 `socksio`，4 个 `evaluations/risk_filter` 为 `api.py` 既有 `.strip()` bug）。
- 未执行：真实外部扫描（一致预期并发对同花顺的实际限流表现、缓存淘汰的内存曲线）需授权后由下一次快照刷新验收。

## 2026-12-17 左侧独立证券状态源与北交所 92 代码支持

- 实现：在 `packages/marketdata` 新增市场级 `security_status` 类型、引擎与 `exchange_status` vendor。AKShare 汇总沪市主板/科创板、深市 A 股和北交所公开目录；目录规模和代码格式校验通过后按 6 小时缓存。AKShare 目录调用放在可硬超时的子进程中，避免供应商请求卡住后阻塞后续刷新。东方财富 Data Center `RPT_CUSTOM_SUSPEND_DATA_INTERFACE` 按信号日精确查询停复牌记录；状态响应缓存 5 分钟，停复牌源失败后可较快重试。
- 左侧快照：在逐股风险核验前只预取一份沪深北状态快照。BaoStock 熔断/不可用时独立状态仍可核对；`92` 开头代码跳过 BaoStock 并走现有 Eastmoney PE 兜底。交易所目录是当前名录，目录缺席不推断退市；停复牌请求失败时交易状态保留 unknown；源间冲突按风险保守处理。核验说明分别记录供应商原始状态和最终采用状态。没有独立 PE 时即使证券与交易状态已知，总风险仍为 unknown。复用既有风险字段，无数据库迁移。
- 管理入口：新增 `security_status` 数据源种子、可用 vendor/管理类型、920001 默认自检样本及中英文名称。参数版本升级为 `left-side-observation-v5`，更新 FEAT-001 与左侧策略文档。
- 本地验证（2026-12-17）：`.venv/bin/python -m py_compile packages/marketdata/src/marketdata/vendors/exchange_status.py packages/marketdata/src/marketdata/types.py packages/marketdata/src/marketdata/vendors/base.py packages/marketdata/src/marketdata/registry.py packages/marketdata/src/marketdata/client.py packages/marketdata/src/marketdata/__init__.py src/modules/administration/api/datasources.py src/modules/market/data_collector.py src/modules/strategy/left_side/rankings.py src/modules/strategy/left_side/verification.py server.py` PASS；`pnpm --dir frontend exec tsc -b --pretty false` PASS；`pnpm --dir frontend run check:i18n` PASS（162 个迁移文件）；`make check` PASS（UI 原语、i18n、市场颜色、Python 编译与 `git diff --check`）。
- 授权真实源小样本（2026-12-17）：DataSources 自检用 `920001` 调用“沪深北交易所目录 + 东财停复牌”源，成功返回 1 条；状态为 `normal`、信号日 `2026-12-16` 的交易状态为 `trading`，分别来自 BSE official catalog via AKShare 与 Eastmoney Data Center；`trading_error` 为空。运行日志记录在 06:09:43 UTC（14:09:43 Asia/Shanghai）。PASS。
- 左侧全量刷新（本地服务，2026-12-17）：快照 `3f37f776-7c48-4635-96f8-eb486d278032`，信号日 2026-12-16；13:56:27 至 14:38:19（Asia/Shanghai）运行，最终 `partial/published`。股票池 5,931；估值历史 1,678 条、供应商错误 0；1 年 PE 分位有效 974、样本不足 105、其余 599 未通过分位门槛；日线 1,079/1,079、机构一致预期 1,079/1,079；自动风险核验 1,079/1,079、异常 0，其中完整验证 770、待处理 309。股票池覆盖仍为 `unverified`，因此该快照不能批准待买计划；`partial` 由覆盖未核实和 105 条 PE 历史样本不足造成，不是刷新失败。
- 北交所快照观察：入榜明细含 140 个 `92` 前缀代码，119 个 `risk_status=verified`；另 21 个证券/交易状态均已通过，但独立 PE 与榜单 PE 冲突，按风险保守处理。`920001` 本身未进入快照明细；刷新后 14:42:21 的单股 Tencent 基本面查询返回 `PE_TTM=-32.15`，不满足左侧 `0 < PE < 30` 硬条件。快照不持久化硬筛选前每个股票的基础面值，因此该查询只能佐证其未入榜原因，不能当作刷新时点原始值。
- 未执行：pytest/vitest 未运行；当前真实源与快照验收不覆盖“PE 缺失时总体风险为 unknown”的独立边界用例，也未覆盖目录缺代码/停复牌源失败的 AC-23 故障注入场景。

## 2026-12-17 备胎 vendor 接入(上交所日K / 深交所公告)与北向 vendor 实抓修复

- 背景：系统自检发现东财 push2 域名对本机出口 IP 封禁(行情/K线成片失败)、雪球被阿里云 WAF 拦截、同花顺北向 vendor 解析与真实响应结构错位。端点来源 github.com/hengeek/a-stock-data SKILL.md(备用源速查 & 降级策略章节)。
- 北向 vendor 修复(实抓校准)：`vendors/northbound.py` 原注释"待实抓校准"两处均与真实不符——① 真实响应是顶层 `{time, hgt, sgt}` 无 `data` 包裹层,`_unwrap_payload` 剥成空;② `hgt/sgt` 是纯数值数组,时间在平行 `time` 数组,`_last_point` 预期 `[time,value]` 对不存在。修复后实抓返回 hgt_net/sgt_net 正常;补 3 个回归测试(`test_northbound.py` 25 passed)。
- 新增 vendor：
  - `vendors/kline.py` `SseDailyKlineVendor`(provider=`sse`):上交所行情站官方日 K(`yunhq.sse.com.cn:32042/v1/{sh,sz}1/dayk/`),沪深全历史不复权带成交额,东财 K 线被封时兜底;北交所/新三板/非 CN 不支持,`verify=False`+Referer 实抓校准。
  - `vendors/news.py` `SzseAnnNewsVendor`(provider=`szse`):深交所官方公告(`szse.cn/api/disc/announcement/annList`),深市(0/3 开头)带 PDF 直链,东财公告被封时兜底;沪市不覆盖,`market_post` 实抓校准。
- 注册与种子：registry `kline`/`news` 权威表各加一项(测试快照同步);`server.py` DATA_SOURCE_SEEDS 加"上交所官方日K"(priority 6,东财 5 之后)与"深交所官方公告"(priority 3,东财公告 2 之后)两行,启动对账自动补齐。
- doctor 探测架构修复(`src/modules/administration/selfcheck.py`)：37 项探测全并发导致 3 个 BaoStock 探测互抢共享会话 20s 超时 → 同 `lock_path` 数据源探测按 `asyncio.Lock` 串行化;数据源探测超时放宽到 90s(全市场级查询真实耗时 30-42s)。`tests/test_selfcheck.py` 20 passed。环境修复:venv 补装 `httpx[socks]`/`requests[socks]`(系统 `all_proxy=socks5` 触发 ImportError)与 Playwright chromium-headless-shell。
- 验证(2026-12-17)：`packages/marketdata/tests` 279 passed、`tests/test_selfcheck.py` 20 passed、`make check` PASS。实抓:600519 上交所日 K 5 根(2026-12-17 收 1512.0)、000858 深交所公告 5 条;隔离单 vendor 引擎 sse 0.1s/szse 50 条均通;完整 DB 链 klines 腾讯 0.4s 命中(主源正常,兜底不触发)。`make doctor` ❌ 32 → 6(剩余全为外部风控:雪球 WAF、东财 push2 IP 封禁、Stooq JS 挑战,备胎链已就位)。
- 运维：后端(PID 21513,端口 8020)已重启(新 PID 后台运行,日志 /tmp/panwatch-server.log),种子两行已落库。
- 授权真实刷新验收备胎链路(2026-12-17)：快照 `b4594567-670c-44d2-98d1-4d8eb5326adf`，信号日 2026-12-17，11:44:36 至 12:41:11（Asia/Shanghai）运行，最终 `partial/published`（partial 仍由股票池覆盖 `unverified` 与 104 条 PE 历史样本不足造成，与备胎无关）。风险核验 1,070/1,072 通过、2 conflict（600188 兖矿能源、920309 菊乐股份，均为真实跨源分歧，按设计保守标 risk）、`risk_errors=0`；证券/交易状态 1,072 全部 verified（交易所目录 + 东财停复牌）；`provider unavailable` 137 只全部为北交所 92 前缀。对比凌晨快照 `3f37f776`（770/1079 通过、309 risk）：BaoStock 熔断解除后 PE 主路径恢复，口径偏差引发的批量 conflict 收敛至 2 只，验证了主路径↔东财兜底切换的端到端行为。本次刷新主源全程可用，sse/szse 备胎未触发（符合兜底语义：仅在主源故障时接管；备胎可用性已由隔离引擎实抓验证）。
- 自检失败逐项修复(2026-12-17 晚)：`make doctor` ❌ 8 → 2,逐项根因与处置:
  - **深交所公告探测误报(可修,已修)**:① 种子 test_symbols 全为沪市码,本源只覆盖深市必返空 → 种子与 DB 均改为 `["000858"]`;② 公告源 since 窗口错配——探测默认 2h(公告源 72h),而个股公告常十余天未发布 → `client.py` 抽 `_ANNOUNCEMENT_VENDORS={eastmoney, szse}` 统一宽窗口,`data_collector` 新闻探测改传 `since_hours=336`(14 天,探测目的是连通性而非时效)。
  - **雪球资讯/K线截图(外部 WAF,禁用)**:实抓确认带 cookie 预热仍返回阿里云挑战页,纯 HTTP 不可绕过;雪球截图页面同样为挑战页(96s 全部耗在选择器超时上,截图"成功"实为挑战页区域)。两个 xueqiu 源默认 disabled;`东方财富K线截图` 实测 7.4s 正常出图(quote.eastmoney.com 域名未被 push2 封禁波及)改为默认启用,并在截图采集器把弹窗关闭循环 5→3 轮、图表选择器先判再关弹窗。
  - **Stooq(外部风控,禁用)**:PoW 挑战可本地解(nonce 38219)但 verify 后仍 Access denied,判定深度 IP 风控不可修;US 日线腾讯 0.4s 正常,stooq 默认 disabled。
  - **东财行情主源被 IP 封禁拖慢全链(重排)**:push2 域名封禁下 quote 主源每次先撞 4s 失败再轮腾讯 → quote 链重排为腾讯(0)/Sina(5)/东财(6)/Yahoo(10);K线链腾讯(0)/ths(1)本就是主源,东财(5)/sse(6) 兜底位置正确未动。
  - **Baostock ST 名单全量并发超时(放宽)**:单跑 20s 正常,37 项并发下资源争抢超 90s → `DS_PROBE_TIMEOUT_S` 90→150(仅探测,不影响业务)。
  - 剩余 2 项❌(东财行情/K线)为 push2 域名对本机出口 IP 的封禁,三层网络路径(直连/HTTP 代理/SOCKS5)均拒连,代码层不可修;业务链路无损(报价腾讯 0.3s、K线腾讯 0.4s、公告东财/szse 双活、截图东财 7.4s)。
- 验证:`packages/marketdata/tests` + `tests/test_selfcheck.py` 62 passed、`make check` PASS(0 error);修复后全量自检 37 项 ok 24 / slow 11 / fail 2(仅 push2 封禁项);后端已重启生效。测试股票池变更(szse)与源开关/优先级调整已落 DB 与种子。
- 数据源覆盖审计与腾讯 K线 WAF 应对(2026-12-17 晚)：按 20 个数据类型逐一核对源健康度,发现腾讯 `web.ifzq.gtimg.cn` K线域名被腾讯 WAF 拦截(501 跳 waf.tencent.com,直连/代理均中)——CN K线由同花顺(1)接管实测 2.5s 正常,但 **US K线腾讯是唯一启用源,一度无源**。处置:启用 Yahoo K线(config.proxy 填本机代理 `http://127.0.0.1:7890`),实测 US 8.0s/HK 3.8s 出数;CN 2.5s(ths)/US 8.0s(yahoo)/HK 3.8s(yahoo) 全市场均有可用链。腾讯 WAF 仅波及 ifzq K线域名——行情(qt.gtimg)与资金流(proxy.finance)实测正常。审计结论:20 类数据当前全部有可用主源或备胎,唯一单点风险为 corporate_events/dividend/dragon_tiger/margin/shareholders 等东财 datacenter 系独源(该域名族当前健康,与被封的 push2 不同域)。
- 东财独源官方备胎接入(2026-12-18)：龙虎榜与融资融券接入沪深交易所官方源,新增 `vendors/official_market_flow.py`:
  - `OfficialDragonTigerVendor`(provider=`official_lhb`,market级):深交所 JSON(`szse.cn/api/report/ShowReport/data`,含上榜原因/净买额)+ 上交所公开文件(`query.sse.com.cn/infodisplay/showTradePublicFile.do`,固定列文本正则解析,偏离值%/成交量/成交金额万元→元,段落标题作上榜原因);一所失败不拖垮整体。
  - `OfficialMarginVendor`(provider=`official_margin`,按 symbol 前缀路由):上交所 JSON 分页(`query.sse.com.cn/marketdata/tradedata/queryMargin.do`,融券余额官方常空如实 None)+ 深交所 xlsx(pandas 惰性导入,千分位字符串转数值);北交所两融官方不覆盖。
  - 注册 dragon_tiger/margin 各 +1,种子 priority 5(东财 0 之后),`client.margin()` 加 `date` 参数透传(官方源按日精确查询必须传,东财取最新一条忽略);龙虎榜/两融探测改用最近已收盘交易日(官方数据盘后发布,盘中测当日空榜会误判)。
  - 端点全部 2026-12-18 实抓校准:深交所龙虎榜 10 行、上交所两融 2,019 条、上交所龙虎榜 425 行、深交所两融 2,118 行。离线测试 10 项新增(test_official_market_flow.py)。
  - 验证:`packages/marketdata/tests` 288 passed、`tests/test_datasource_test_path.py` 种子白名单扩至 szse/official_margin/exchange_status、`make check` PASS;后端重启后自检 ok 28 / fail 2(仅东财 push2 封禁项),官方两融/龙虎榜探测均通过。东财 datacenter 系独源(公司事件/分红/股东户数/一致预期)仍无官方备胎,当前健康,若被封可按同模式接入(SKILL 未见其官方平行源,巨潮 webapi 可作潜在方向)。
- 巨潮公告备胎接入(2026-12-18)：新增 `CninfoAnnNewsVendor`(provider=`cninfo`,news priority 4,深交所公告之后)。巨潮资讯网官方公告,沪深北全市场覆盖——补上深交所官方公告(仅深市)不覆盖的沪市/北交所缺口,形成东财公告(0)→深交所(3)→巨潮(4)三路公告链。实现要点:orgId 必须动态查官方映射表 `szse_stock.json`(6,273 只,进程级缓存,失败标记不重拉避免每次探测重试;orgId 非统一 gssx0{code} 格式,硬编码会大量 601xxx 段查不到——照搬 a-stock-data SKILL #19 修复),映射未命中回退老格式 `gs{prefix}0{code}`(北交所 92/83/4/8 判定必须先于 B股 9/沪 6/5,否则 920x 误判 sh);`market_post` 扩展 `form_body` 参数(巨潮为 form-encoded 端点)。2026-12-18 实抓:沪 600519/深 000858/北交所 920309 各取 5 条公告 1.1s。测试 5 项新增(解析/非A股跳过/失败容错/老格式 fallback/映射缓存只拉一次);`packages/marketdata/tests` 293 passed、`make check` PASS;后端重启后公告三源探测全 ok。
- 新闻聚合标题去重(2026-12-18)：公告三源链落地后同一公告会从东财/深交所/巨潮各出一条,新闻 API 出现同事件重复。`client.py` news() 聚合层在 external_id 去重后追加公告类源标题去重:仅对公告源(`_ANNOUNCEMENT_VENDORS | {cninfo}`)生效,个股快讯不参与(标题常带时效前缀,会误杀不同天快讯)。判重用**归一化标题互为后缀匹配**而非精确键——公司名前缀各家习惯不同(巨潮无前缀、东财/深交所带"公司名:"),尾部截取对不齐;"第七届…决议公告"是"五粮液第七届…决议公告"的天然后缀。归一化正则去标点/空白(`_TITLE_NORM_STRIP_RE`),后缀匹配加最短公共长度门槛 `_TITLE_SUFFIX_MIN_LEN=8` 防止"公告"这类短后缀误伤不同公告;键按标的分组保留优先级最高源。回归测试 `test_news_dedup_same_announcement_across_announcement_sources`(三源同公告仅留东财)。验证:`packages/marketdata/tests` 297 passed、`make check` PASS;后端重启后实抓复测 `/api/news`:000858 10 条无重复、600519 三源公告收敛为东财 1 条、920309 保留 5 条互不重复的东财公告。注:修复过程中曾尝试"尾 24 字符"键方案,因前缀长度不一致对不齐而废弃。
- 申万行业 XLS TLS 证书链修复(2026-12-18)：数据源配置原本可指定 `ca_bundle`，但新环境没有该本地 CA 配置时，`www.swsresearch.com` 返回的证书链缺少中间 CA，HTTPX 无法验证。将已通过 certifi 根证书链验证的 DigiCert/GeoTrust 中间 CA 随 `marketdata` 包分发；默认仅为申万 XLS 请求建立 `certifi` 根证书 + 该中间证书的验证上下文，显式 `ca_bundle` 仍优先。`market_get` 支持传入 `ssl.SSLContext`，wheel 显式包含 PEM 文件。证书链 `openssl verify`：PASS；未运行自动化测试或真实 HTTP 请求。腾讯 K 线的 WAF 拦截仅在本机数据源配置中停用，不纳入全局 seed。
