# FEAT-004 统一个股分析页实施方案

状态：implementing  
负责人：hengeek；更新时间：2026-12-16  
需求：[FEAT-004](../features/FEAT-004-opportunity-stock-analysis.md)；任务：FEAT-004

## 当前事实与目标

机会候选和策略信号展示在 `frontend/src/pages/Opportunities.tsx`，左侧策略榜单和执行工作流位于 `LeftSideStrategy.tsx`、`LeftSideOperations.tsx`。前端已有策略信号、左侧榜单、实时报价、自选股和个股洞察 API；`/analysis/:symbol/:date` 展示 TradingAgents 已生成的深度分析报告，语义不同。

目标是提供统一详情路由 `/opportunities/stock/:market/:symbol`，所有产品页面的股票名称均可进入。页面始终展示 K 线和当前可用行情；按入口展示机会信号快照或左侧榜单快照。普通入口没有信号时，仍能查看 K 线、报价及个股诊断入口。

## 技术方案和边界

- 前端新增 `OpportunityStockAnalysis` 页面；机会卡片带入信号 ID 和快照日期，左侧工作台带入榜单、快照 ID 和榜单名次。
- 页面嵌入共享 `InteractiveKline`；当前报价使用 `insightApi.quote`；自选读写使用 `stocksApi.list/create`；AI 诊断复用 `StockInsightModal`。
- 不新增持久化数据；策略信号列表增加可选 `signal_id` 和 `stock_symbol` 参数，分别用于精确恢复信号和查找该股票最新信号；左侧榜单接口增加可选 `symbol` 参数，用于按快照恢复单只候选。也不新增导航主菜单或回测入口；没有的数据展示空值提示。
- 新页面文案加到 `configuration` 中文和英文资源；通过 `page-loaders.ts` 与 `App.tsx` 注册懒加载路由。
- 股票名称统一进入详情；左侧入口保留榜单和快照上下文，返回时回到原页面。机会入口带入准确的机会信号；现有研报路由和左侧审批/交易流程保持原职责。

## 文件归属与集成顺序

单任务实施，无并行写入。预计修改：

- `frontend/src/pages/Opportunities.tsx`
- `frontend/src/pages/LeftSideStrategy.tsx`
- `frontend/src/pages/LeftSideOperations.tsx`
- `frontend/src/components/StockAnalysisLink.tsx`
- `frontend/src/pages/OpportunityStockAnalysis.tsx`（新增）
- `frontend/src/pages/Stocks.tsx`、`Dashboard.tsx`、`DiscoveryPanel.tsx`、`PaperTrading.tsx`、`PriceAlerts.tsx`
- `frontend/src/components/ResearchReport.tsx`、`ResearchEvidenceBoard.tsx`
- `frontend/src/router/page-loaders.ts`
- `frontend/src/App.tsx`
- `frontend/packages/api/src/recommendations.ts`
- `frontend/packages/api/src/left-side.ts`
- `src/modules/research/api/recommendations.py`
- `src/modules/strategy/left_side/api.py`
- `src/modules/strategy/strategy_engine.py`
- `frontend/src/i18n/locales/{zh-CN,en-US}/configuration.ts`
- 本需求与实施文档及其索引

不修改 FEAT-003 左侧策略自动化实现和工作区配置；本任务只读取其生成的左侧快照。

## 验证计划

- 按项目规范执行 `pnpm check:ui`、`pnpm check:i18n`、`pnpm check:market-colors`、受影响的前端测试和 `pnpm build`。
- 浏览器检查机会卡和左侧榜单进入、普通股票入口、浏览器刷新、无报价/无信号/无计划、加入自选和重复进入、AI 弹窗、中文/英文、桌面/窄屏。
- 检查 `/analysis/:symbol/:date` 与 `/strategy-lab` 的既有路由行为未被改写。

## 风险、未决问题与退出条件

- 刷新恢复通过 `signal_id` 精确筛选并核对市场、代码；不以同一股票的其他信号替代。
- 单股回测目前没有等价接口，因此本次不展示回测操作。
- 完成实现、手工页面验收及文档状态更新后转为 validating；所有 AC 接受后再标记 shipped 并按规范归档。

## 变更记录

- 2026-12-16：依据机会页现有职责和截图信息结构确定详情页位置与范围。
- 2026-12-16：扩展为跨页面个股入口，加入 K 线、左侧快照分析及没有机会信号时的空状态。
