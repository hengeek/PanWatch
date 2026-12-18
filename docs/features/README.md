# 需求索引

本目录维护用户行为、范围和验收条件。实施方案写入 [实施目录](../impls/README.md)，执行事实写入实施日志，不在这里重复。

## 命名与状态

- 文件名：`<编号>-<主题>.md`，编号使用真实 Issue；无 Issue 时使用 `FEAT-001` 等唯一编号。
- 状态：`draft`、`ready`、`in_progress`、`accepted`、`shipped`、`dropped`。
- 验收条件编号为 `AC-01` 等，必须可观察、可验证，避免“工作正常”等模糊表述。
- 一份需求对应一个事实源；范围变化时修订原文件并保留重要变更记录。

## 活跃需求

新需求从 [feature-spec 样板](../templates/feature-spec.md) 复制后填写，并在下表登记。

| 编号 | 名称 | 状态 | 负责人 | 实施计划 | 更新时间 |
|---|---|---|---|---|---|
| [FEAT-001](FEAT-001-a-share-data-enrichment.md) | A 股数据接入增强 | in_progress | hengeek | [实施目录](../impls/FEAT-001-a-share-data-enrichment/README.md) | 2026-12-17 |
| [FEAT-002](FEAT-002-market-center-and-stock-detail.md) | macOS 行情中心与个股详情 | validating | 待确认 | [plan](../impls/FEAT-002-market-center-and-stock-detail.plan.md) | 2026-11-12 |
| [FEAT-003](FEAT-003-left-side-daily-automation.md) | 左侧策略每日自动更新与分析 | in_progress | hengeek | [实施方案](../impls/FEAT-003-left-side-daily-automation.md) | 2026-12-17 |
| [FEAT-004](FEAT-004-opportunity-stock-analysis.md) | 机会信号单股分析页 | in_progress | hengeek | [实施方案](../impls/FEAT-004-opportunity-stock-analysis.md) | 2026-12-16 |
| [FEAT-005](FEAT-005-watchlist-baseline-performance.md) | 关注加入时价格与以来涨跌 | in_progress | hengeek | [实施方案](../impls/FEAT-005-watchlist-baseline-performance.md) | 2026-12-16 |
| [FEAT-006](FEAT-006-opportunity-center.md) | 机会中心并列视图 | in_progress | hengeek | [实施方案](../impls/FEAT-006-opportunity-center.md) | 2026-12-17 |
| [FEAT-007](FEAT-007-dual-paper-trading.md) | 双策略模拟盘页面 | in_progress | hengeek | [实施方案](../impls/FEAT-007-dual-paper-trading.md) | 2026-12-17 |
| [FEAT-008](FEAT-008-left-side-financial-sector-models.md) | 左侧策略金融行业财务专项评分 | in_progress | hengeek | [实施方案](../impls/FEAT-008-left-side-financial-sector-models.md) | 2026-12-17 |
| [FEAT-009](FEAT-009-left-side-score-data-provenance.md) | 左侧评分数据来源与缺项展示 | in_progress | hengeek | [实施方案](../impls/FEAT-009-left-side-score-data-provenance.md) | 2026-12-17 |
| [FEAT-010](FEAT-010-ai-position-screenshot-import.md) | AI 识别持仓截图并导入 | in_progress | hengeek | [实施方案](../impls/FEAT-010-ai-position-screenshot-import.md) | 2026-12-18 |
| [FEAT-011](FEAT-011-provider-request-protection.md) | 外部数据源请求保护 | in_progress | hengeek | [实施方案](../impls/FEAT-011-provider-request-protection.md) | 2026-12-18 |
| [FEAT-012](FEAT-012-watchlist-watch-groups.md) | 关注列表展示关注分组 | in_progress | hengeek | [实施计划](../impls/FEAT-012-watchlist-watch-groups.md) | 2026-12-18 |
| [FEAT-013](FEAT-013-watchlist-holding-lifecycle.md) | 持仓与关注的互斥生命周期 | validating | hengeek | [实施方案](../impls/FEAT-013-watchlist-holding-lifecycle.md) | 2026-12-18 |
| [FEAT-014](FEAT-014-batch-stock-operations.md) | 持仓与关注列表批量操作 | in_progress | hengeek | [实施方案](../impls/FEAT-014-batch-stock-operations.md) | 2026-12-18 |

## 归档

已交付、被替代或取消的需求迁入 [archive/](archive/README.md)。仅在代码写完、评审通过或仍待验收时，不得按已交付归档。

## 相关文档

- [产品目标](../product/vision.md)
- [实施索引](../impls/README.md)
- [开发规范](../standards/development.md)
- [人工验收清单](../tests/smoke.md)
