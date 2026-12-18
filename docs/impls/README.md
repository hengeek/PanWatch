# 实施索引

本目录维护技术方案、执行日志、状态摘要和可交接 brief。需求行为与验收条件在 [需求目录](../features/README.md)，当前系统结论在 [当前架构](../arch/arch.md)。

## 组织方式

| 任务规模 | 产物 |
|---|---|
| 小修复 | 在 Issue/PR 或原任务记录中写清范围、实现与验证，不强制新建目录 |
| 普通功能 | `docs/impls/<编号>-<主题>.md`，可合并方案、日志和交接字段 |
| 大型需求 | `docs/impls/<编号>-<主题>/`，包含 `README.md`（状态摘要）、`plan.md`、`impl_log.md`，按需增加 `briefs/` 与 `trace.md` |

状态：`proposed`、`ready`、`implementing`、`validating`、`completed`、`superseded`。

## 活跃实施

新任务从 [implementation-plan 样板](../templates/implementation-plan.md) 复制后填写，并在下表登记。

| 编号 | 名称 | 状态 | 负责人 | 需求 | 更新时间 |
|---|---|---|---|---|---|
| [FEAT-001](FEAT-001-a-share-data-enrichment/README.md) | A 股数据接入增强 | implementing | hengeek | [FEAT-001](../features/FEAT-001-a-share-data-enrichment.md) | 2026-12-17 |
| [FEAT-002](FEAT-002-market-center-and-stock-detail.plan.md) | 行情中心与个股详情 | validating | 待确认 | [FEAT-002](../features/FEAT-002-market-center-and-stock-detail.md) | 2026-11-12 |
| [FEAT-003](FEAT-003-left-side-daily-automation.md) | 左侧策略每日自动更新与分析 | validating | hengeek | [FEAT-003](../features/FEAT-003-left-side-daily-automation.md) | 2026-12-17 |
| [FEAT-004](FEAT-004-opportunity-stock-analysis.md) | 机会信号单股分析页 | implementing | hengeek | [FEAT-004](../features/FEAT-004-opportunity-stock-analysis.md) | 2026-12-16 |
| [FEAT-005](FEAT-005-watchlist-baseline-performance.md) | 关注加入时价格与以来涨跌 | validating | hengeek | [FEAT-005](../features/FEAT-005-watchlist-baseline-performance.md) | 2026-12-16 |
| [FEAT-006](FEAT-006-opportunity-center.md) | 机会中心并列视图 | validating | hengeek | [FEAT-006](../features/FEAT-006-opportunity-center.md) | 2026-12-17 |
| [FEAT-007](FEAT-007-dual-paper-trading.md) | 双策略模拟盘页面 | implementing | hengeek | [FEAT-007](../features/FEAT-007-dual-paper-trading.md) | 2026-12-18 |
| [FEAT-008](FEAT-008-left-side-financial-sector-models.md) | 左侧策略金融行业财务专项评分 | implementing | hengeek | [FEAT-008](../features/FEAT-008-left-side-financial-sector-models.md) | 2026-12-17 |
| [FEAT-009](FEAT-009-left-side-score-data-provenance.md) | 左侧评分数据来源与缺项展示 | validating | hengeek | [FEAT-009](../features/FEAT-009-left-side-score-data-provenance.md) | 2026-12-17 |
| [FEAT-010](FEAT-010-ai-position-screenshot-import.md) | AI 持仓截图导入 | validating | hengeek | [FEAT-010](../features/FEAT-010-ai-position-screenshot-import.md) | 2026-12-18 |
| [FEAT-011](FEAT-011-provider-request-protection.md) | 外部数据源请求保护 | implementing | hengeek | [FEAT-011](../features/FEAT-011-provider-request-protection.md) | 2026-12-18 |
| [FEAT-012](FEAT-012-watchlist-watch-groups.md) | 关注列表展示关注分组 | validating | hengeek | [FEAT-012](../features/FEAT-012-watchlist-watch-groups.md) | 2026-12-18 |
| [FEAT-013](FEAT-013-watchlist-holding-lifecycle.md) | 持仓与关注的互斥生命周期 | validating | hengeek | [FEAT-013](../features/FEAT-013-watchlist-holding-lifecycle.md) | 2026-12-18 |
| [FEAT-014](FEAT-014-batch-stock-operations.md) | 持仓与关注列表批量操作 | implementing | hengeek | [FEAT-014](../features/FEAT-014-batch-stock-operations.md) | 2026-12-18 |

## 模板

- [实施方案](../templates/implementation-plan.md)
- [执行日志](../templates/implementation-log.md)
- [项目状态摘要](../templates/project-status.md)
- [单任务 brief](../templates/phase-brief.md)
- [追溯与归档](../templates/trace-and-archive.md)

## 归档

已交付、被替代或取消的实施文档迁入 [archive/](archive/README.md)。归档不授予合并、发布或部署权限。

## 相关文档

- [开发规范](../standards/development.md)
- [技能索引](../skills.md)
- [人工验收清单](../tests/smoke.md)
