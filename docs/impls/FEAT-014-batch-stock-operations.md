# FEAT-014 持仓与关注列表批量操作实施方案

状态：implementing  
负责人：hengeek；更新时间：2026-12-18  
需求：[FEAT-014](../features/FEAT-014-batch-stock-operations.md)；任务：FEAT-014

## 当前事实与目标

`Stocks.tsx` 的持仓表格与关注列表目前只有逐行操作：

- 持仓行可编辑/删除单条持仓，接口为 `DELETE /api/positions/{position_id}`。
- 关注行可单条删除股票，接口为 `DELETE /api/stocks/{stock_id}`。
- 关注分组已有 `PUT /api/watch-groups/{group_id}/members`，但该接口整体替换成员列表；关注分组响应会隐藏持仓中的成员，直接复用可能丢失隐藏成员。

目标是在不改动现有单条操作语义的前提下，增加前端多选与后端批量接口，并为批量加入分组提供追加成员的原子操作。

## 技术方案和边界

### 后端

- `src/modules/portfolio/api/accounts.py`
  - 新增 `PositionBatchDeleteRequest`、`PositionBatchCreateRequest` / `PositionBatchItem`。
  - `POST /positions/batch-delete`：校验 id 列表、一次删除多条持仓，按 `stock_id` 去重后调用 `restore_watchlist_if_unheld`，返回删除数量与恢复关注的股票 id。
  - `POST /positions/batch`：校验目标账户、股票存在性、重复股票、同账户已有持仓；整批创建持仓，调用 `enter_holding` 让标的退出关注，返回创建数量。
- `src/modules/market/api/stocks.py`
  - 提取 `_delete_stock_records`，单条删除与新增 `POST /stocks/batch-delete` 共用价格提醒、Agent 绑定、关注分组关系清理。
  - 批量接口先验证所有 id 存在且不存在持仓，再整批删除，避免部分成功。
- `src/modules/market/api/watch_groups.py`
  - 新增 `GroupMembersAdd` 与 `POST /watch-groups/{group_id}/members/add`：按现有成员最大 `sort_order` 追加，忽略已存在成员，保留其他成员关系；继续使用 `version` 乐观锁。
- 单批上限：删除 500 条、创建持仓 200 条、加入分组 500 条（与现有分组成员上限一致）。

### 前端

- 新增共享原语 `frontend/packages/base-ui/src/components/ui/checkbox.tsx`，用带主题色的原生 checkbox 统一外观。
- `frontend/src/pages/Stocks.tsx`
  - `selectedPositionIds` / `selectedWatchStockIds` 两组选择状态；持仓与关注切换时各自保留，数据刷新后剔除失效 id。
  - 持仓 Tab：每行复选框、全选/清除选择、批量删除持仓按钮；桌面表格与移动卡片都渲染复选框。
  - 关注 Tab：每行复选框、全选当前筛选结果、批量添加持仓/批量加入分组/批量删除关注按钮。
  - 批量删除复用 `useConfirm` 二次确认；成功后刷新股票列表、持仓摘要与关注分组。
  - 单条删除持仓后同样刷新 `stocks`，保证 FEAT-013 的“回到关注”立即反映在关注 Tab。
- 新增 `frontend/src/components/portfolio/BatchPositionDialog.tsx`：目标账户选择 + 每只股票成本价/数量输入，前端校验后调用 `POST /positions/batch`。
- 新增 `frontend/src/components/portfolio/BatchWatchGroupDialog.tsx`：选择已有分组，调用 `POST /watch-groups/{group_id}/members/add`。
- i18n：`stocksPage.batch.*` 同步 zh-CN / en-US。
- 关注列表当前分组筛选只影响“全选”范围，不影响已选集合；批量操作栏显示选中数量，避免筛选中隐藏项被误解为未选。

## 文件归属与集成顺序

单任务实施，修改范围：

- `src/modules/portfolio/api/accounts.py`、`src/modules/market/api/stocks.py`、`src/modules/market/api/watch_groups.py`
- `frontend/packages/base-ui/src/components/ui/checkbox.tsx`（新增）
- `frontend/src/components/portfolio/BatchPositionDialog.tsx`、`BatchWatchGroupDialog.tsx`（新增）
- `frontend/src/pages/Stocks.tsx`
- `frontend/src/i18n/locales/{zh-CN,en-US}/configuration.ts`
- `tests/test_batch_stock_operations.py`（新增）
- `frontend/tests/portfolio/Stocks-batch-operations.test.tsx`（新增）
- 本需求、实施文档与索引

保留工作区中 FEAT-010、FEAT-011、FEAT-012、FEAT-013 等既有改动，不覆盖其内容。

## 验证计划

- 后端：`pytest tests/test_batch_stock_operations.py`、`tests/test_watchlist_position_lifecycle.py`、`tests/test_portfolio_accounts.py`、`tests/test_architecture_boundaries.py`。
- 静态检查：`make check`、`cd frontend && npx tsc --noEmit`。
- 前端：`cd frontend && npx vitest run tests/portfolio`。
- UI 验收待人工执行：桌面/移动、亮色/暗色、多账户持仓全选、批量删除持仓、批量关注操作、批量添加持仓表单校验。

## 执行记录

2026-12-18：持仓与关注页面已接入多选框、全选/清除选择、批量操作栏和批量表单弹窗；桌面表格与移动卡片均有行选择入口。自动测试、静态检查及浏览器验收本轮未执行，仍按下表待验收。


| 检查 | 结果 | 证据/说明 |
|---|---|---|
| 后端批量接口测试 | 待执行 |  |
| 后端相关回归 | 待执行 |  |
| `make check` | 待执行 |  |
| `npx tsc --noEmit` | 待执行 |  |
| 前端 portfolio 测试 | 待执行 |  |
| 浏览器 UI 验收 | 未执行 | 待人工检查桌面/手机与中英文 |

## 风险、未决问题与退出条件

- 批量加入分组使用追加接口，避免整体替换导致被隐藏的持仓成员丢失。
- 批量添加持仓失败时保持原子性，不留下部分持仓；前端逐行校验提前拦截常见错误。
- 批量删除关注仍禁止删除有持仓的股票，与单条删除保持一致。
- 静态检查和自动测试通过后进入 validating；UI 验收完成前不视为业务验收通过。
