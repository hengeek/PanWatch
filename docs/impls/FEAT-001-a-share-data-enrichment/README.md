# FEAT-001 A 股数据接入增强 · 实施状态摘要

状态：implementing（既有切片保持原验收状态；3C 独立证券状态源已通过 920001 真实样本，完整刷新为 partial；PE 缺失与 AC-23 故障边界仍待验收；PR4 暂缓）
负责人：hengeek；更新时间：2026-12-17
需求：[FEAT-001 spec](../../features/FEAT-001-a-share-data-enrichment.md)
详细计划：[plan.md](plan.md)
执行日志：[impl_log.md](impl_log.md)

## 一句话目标

把 `a-stock-data` 中与我们产品缺口匹配的能力，按 PanWatch 现有边界移植进 `packages/marketdata` 和对应模块。原计划 PR1~PR3 三个主题、六个切片；另补充 3C 左侧独立证券状态与 92 代码核验。PR4（发现/研究增强）暂缓，方案保留。

## 切片与状态

| 主题 | 切片 | 交付 | 状态 |
|---|---|---|---|
| PR1 估值与一致预期 | 1A | 估值历史 vendor + 左侧 PE 分位 | implemented（本地验证 PASS；真实 Baostock smoke 未执行） |
| PR1 | 1B | 一致预期 vendor + Forward PE/PEG + 前端 | implemented（本地验证 PASS；真实数据 smoke 未执行） |
| PR2 结构化事件 | 2A | 事件采集、持久化、研究上下文 | implemented（本地验证 PASS；真实东财 smoke 未执行） |
| PR2 | 2B | 事件提醒规则、投递、前端 | implemented（本地验证 PASS；真实通知送达未执行） |
| PR3 股票池与横截面 | 3A | ST/上市退市/申万行业 + 左侧股票池 | implemented（本地验证 PASS；真实申万 xls PASS；真实 Baostock ST/上市信息未执行） |
| PR3 | 3B | 单日全市场日线 + 发现/回测接入 | implemented（本地验证 PASS；真实通达信盘后包 PASS；全市场因子/整包缓存/结算缓冲/缺失标记已补；UI 未执行） |
| PR3 左侧自动核验补充 | 3C | 独立证券状态源 + 92 开头代码 | partial（920001 实源自检 PASS；快照含 140 个 92 代码、119 个风险完整通过；PE 冲突样本按风险处理；PE 缺失与 AC-23 故障边界未覆盖） |
| ~~PR4 发现与研究增强~~ | 4A | 题材/涨停/板块资金/行业/人气 + 发现页 | deferred（用户 2026-11-12 确认暂不实施） |
| ~~PR4~~ | 4B | 筹码/大宗/巨潮公告 + 工具与上下文 | deferred |

## 当前事实（方案依据）

- 行情抓取唯一路径是 `packages/marketdata`；宿主通过 `src/platform/marketdata/marketdata_client.py` 的 `get_market_data()` 使用。
- 包内已有 `quote`、`kline`、`capital_flow`、`events`、`flash_news`、`news`、`fundamentals`、`dragon_tiger`、`margin`、`shareholders`、`dividend`、`northbound`、`valuation_history`、`consensus`、`security_status` 等 datatype；其中 `margin/shareholders/dividend/northbound` 尚无宿主消费者。
- 左侧观察榜流程（1B 后）：股票列表 → 名称过滤 ST → `fundamentals` 取 PE(TTM) → `0 < PE < 30` → `valuation_history` 计算 1 年 PE 分位（至少 180 个正 PE 样本；有效分位 > 30% 排除，缺失保留标注）→ 1001 日前复权 K 线 → `consensus` 读取一致预期并计算 Forward PE/PEG → 七个价量榜 + PE 分位榜。
- 结构化公司事件（2A 后）：`corporate_events` datatype 从东财数据中心按类型/标的抓取 → `EventSyncService` 以 `(source, external_id)` 幂等写入 `market_events` → `SignalPack.corporate_events` 从本地库读取 → 研究上下文输出 `events_structured`，TradingAgents 数据切片与助手 `get_corporate_events` 可直接消费。2A 只提供手动同步 API；定时同步与事件提醒在 2B。
- 事件提醒（2B 后）：`EventAlertScheduler` 每个交易日 18:30（Asia/Shanghai）只同步启用规则涉及的标的与事件类型，随后 `evaluate_event_alerts` 按范围/类型/重要度匹配并写入 `event_alert_hits`（唯一键 `(rule_id, event_id)`）；投递写入独立的 `event_alert_deliveries` outbox，由 `EventAlertDeliveryWorker` 复用 `NotifierManager` 发送，渠道缺失时保留 `blocked(channel_missing)`。规则支持冷却、每日上限、到期与启停；D-04 默认规则只在首次启动创建一次。前端入口为 PriceAlerts 页“事件提醒”Tab。
- 股票池过滤（3A 后）：`st_symbols` 由 Baostock 最近可用交易日的全市场简称识别 ST/*ST/退市整理，失败时回退名称规则；`listing_info` 使用 Baostock 上市/退市日期，PE 硬条件通过后排除上市不足 `min_listing_days`（默认 365 天）的标的；快照记录 `universe_filter_source/observed_at`、`excluded_new_listing_count` 与 `listing_filter_source`。`industry_history` 默认配置申万官方“全部行业分类”xls 与代码表（`xls_url`/`code_url`），也支持本地 `xls_path`/`code_path`；官方分类文件只有行业代码，代码表用于补一二级名称，旧版代码不在 2021 代码表时保留行业代码作为分组键。同行比较优先使用信号日时点分类；不可用时保留报告期披露分组并标记 `industry_point_in_time=false`，不冒充历史行业。
- 盘后全市场日线（3B 后）：`market_daily` datatype 解析 DataSource 配置的通达信 `.day` 包（zip 或解压目录，`zip_url`/`zip_path`），只接受请求日期完全匹配的记录；`MarketBar` 标出 SH/SZ/BJ 与 `trading`/`suspended`/`missing`，其中 `missing` 只表示源文件覆盖期内没有精确日期记录，不推断停牌。全市场请求按精确匹配记录数校验 `min_symbols`（默认 1000），包缺失/日期不匹配/不完整时返回明确错误，绝不回退相邻交易日。发现页种子优先请求全市场日线，按 `market_factors` 的成交额/涨跌幅分位活跃度排序取前 N，失败才回退种子池与 quote；回测新增 `load_market_snapshot(date)` 与 `load_market_factors(date, universe=...)`，前者明确标记原始未复权价格，区间回测仍走逐标的前复权 K 线。URL 模式整包缓存默认位于应用数据目录，历史日期复用；发现页在 16:15 前使用上一交易日，通达信缓存将当日包视为就绪的时间默认也是 16:15。
- 自动风险状态（3C 后）：`security_status` 每次左侧刷新只抓一次当前沪深北交易所目录和信号日精确停复牌记录，结果共享给并发核验。交易所目录只代表当前名单；缺失不推断退市。BaoStock 不查询 92 开头代码，PE 仍单独走估值兜底；PE 缺失时总体风险状态仍为 unknown。状态源冲突按风险处理，停牌源失效时交易状态保持 unknown。
- 数据源合法集合为「包内 vendor ∪ `server.py` 的 `DATA_SOURCE_SEEDS`」；只加 vendor 不加 seed 会被 `reconcile_data_sources` 判定为孤儿并删除。
- `packages/marketdata` 必需依赖为 `httpx`；`baostock`、`akshare` 由宿主运行时依赖提供。`valuation_history` 使用可选 `baostock` extra，证券状态适配器声明可选 AKShare extra，宿主通过 `requirements-runtime.txt` 安装。

## 需要用户先确认的决策

见 spec 的“待确认决策”D-01 ~ D-07。未确认前不改左侧准入语义，默认值仅作为方案假设。

## 下一步

1. 按 smoke 清单用真实 Baostock / 同花顺数据跑一次小样本与一轮左侧全量刷新，核对估值序列、一致预期页面、缺失态、耗时与限流；未执行前 1A/1B 不标记为业务验收完成。
2. 用真实东财数据中心对 2A 的六类事件各跑一次小样本，核对字段、日期、链接、限流与部分失败记录；未执行前 2A 不标记为业务验收完成。
3. 用真实通知渠道对 2B 做一次授权后的送达验证（规则命中 → outbox → 渠道接受/失败/重试），未执行前 2B 不标记为业务验收完成。
4. 3A 的申万官方 xls 与代码表已用真实文件验证 PASS；仍需用真实 Baostock 验证 ST 名单与上市日期，并观察左侧全量刷新耗时。未执行前 3A 不标记为业务验收完成。
5. 3B 的真实通达信盘后包已验证 PASS（包大小、覆盖标的数、日期、成交量单位、两日期缓存复用、缺失标记）；仍需在启动本分支后的真实 UI/发现页观察一次收盘后全市场排序与回退路径。
6. 3C 已完成 `920001` 目录/停复牌真实样本与一次全量左侧刷新；仍需用 PE 缺失样本验证总体风险为 `unknown`，并覆盖目录缺代码、停复牌源失败和日期不精确（AC-23）。当前快照因覆盖未核实和 105 条 PE 历史样本不足发布为 `partial`；`920001` 因 PE_TTM 为负不满足榜单硬筛选，未进入该快照明细。
7. PR4 暂不排期；启用时重新确认 D-06 与数据源可用性，再拆 4A/4B。
