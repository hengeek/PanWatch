# FEAT-012 关注列表展示关注分组 实施方案

状态：validating
负责人：hengeek；更新时间：2026-12-18
需求：[FEAT-012](../features/FEAT-012-watchlist-watch-groups.md)；任务：FEAT-012

## 当前事实与目标

关注列表位于 `frontend/src/pages/Stocks.tsx` 的 `viewTab === 'watchlist'` 分支，当前只按市场、仅预警筛选，并按加入日期分区；关注分组数据已由 `GET /watch-groups` 提供（`frontend/packages/api/src/watch-groups.ts`），此前仅被 `WatchGroupsManager` 使用。

目标：在关注列表展示分组筛选条和行内分组标签，满足 FEAT-012 的 AC-01 至 AC-09。无后端、数据库、接口变更。

## 技术方案和边界

- `Stocks.tsx` 新增 `watchGroups` 状态，页面初始化时并行请求 `/watch-groups`；关闭 `WatchGroupsManager` 时重新拉取。
- 以 `stock_id` 构建股票到分组列表的映射，供行内标签和筛选使用。
- 新增 `watchGroupFilter` 状态：`all | ungrouped | groupId`；与现有 `stockListFilter`、`watchlistOnlyAlerts` 组合过滤。
- 默认排序且选中具体分组时，按 `WatchGroup.members.sort_order` 排序并取消日期分区；涨跌幅排序仍按原逻辑。
- 行内标签显示前两个分组名，更多显示 `+N`；点击标签切换筛选。
- 新增中英文 i18n：`allGroups`、`ungrouped`、`manage`、`nameRequired`。
- 仅修改前端；不改变 `GET/POST/PATCH/DELETE /watch-groups` 接口与数据表。

## 文件归属与集成顺序

| 文件 | 修改内容 |
|---|---|
| `frontend/src/pages/Stocks.tsx` | 分组加载、筛选状态、筛选条、行内标签、成员顺序排序 |
| `frontend/src/i18n/locales/zh-CN/configuration.ts` | 中文文案 |
| `frontend/src/i18n/locales/en-US/configuration.ts` | 英文文案 |
| `frontend/tests/portfolio/Stocks-watch-groups.test.tsx` | 分组筛选和行内标签自动化测试 |

## 验证计划与结果

| 检查 | 结果 | 说明 |
|---|---|---|
| `npx tsc -b`（frontend） | PASS | 类型检查通过 |
| `npm run check:i18n` | PASS | i18n 字面量检查与 UI primitive 检查通过 |
| `npx vitest run tests/portfolio` | PASS | 9 个测试文件、30 个测试全部通过（含新增分组测试） |
| 浏览器人工验证 | PASS | 本地 :5183 + :8020：筛选条显示全部分组/未分组/melon 及数量；行内标签显示；点击标签和筛选条均能过滤；测试分组数据已复原 |

## 风险、未决问题与退出条件

- 分组数量较多时筛选条需横向滚动；符合窄屏要求。
- 分组标签只展示前两个，完整成员关系通过筛选条或管理弹窗查看。
- 当前无未决问题；待最终验收后归档。
