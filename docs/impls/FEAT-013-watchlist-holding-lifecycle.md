# FEAT-013 持仓与关注的互斥生命周期实施方案

状态：validating  
负责人：hengeek；更新时间：2026-12-18  
需求：[FEAT-013](../features/FEAT-013-watchlist-holding-lifecycle.md)；任务：FEAT-013

## 当前事实与目标

`stocks` 表既是关注列表也是标的档案，`positions.stock_id` 外键指向 `stocks.id`。因此「持仓中」与「关注中」此前并不互斥：`GET /api/stocks` 返回所有记录，新建持仓后标的仍显示在关注列表。

目标是不改动外键关系，用一个 `stocks.watched` 布尔标记表达关注成员资格：持仓标的 `watched=False`，清仓后自动恢复 `watched=True`，关注列表只展示 `watched=True` 的记录。

## 技术方案和边界

- `src/platform/persistence/models.py`：`Stock` 新增 `watched = Column(Boolean, nullable=False, default=True, server_default="1")`。
- `src/platform/persistence/migrations.py`：新增迁移 163 `stock_watched_flag`，`ALTER TABLE stocks ADD COLUMN watched INTEGER NOT NULL DEFAULT 1`，并把已有持仓的标的回填为 `watched=0`，让存量数据符合新规则。
- 新增 `src/modules/market/watchlist_service.py`：
  - `capture_watch_baseline(symbol, market)`：尽力采集关注基准价（复用 `md_quote_rows`）。
  - `enter_holding(db, stock)`：把标的移出关注（`watched=False`），调用方控制事务。
  - `restore_watchlist_if_unheld(db, stock_id)`：无剩余持仓时恢复 `watched=True`，刷新 `watch_price`/`watch_price_at`/`created_at` 并排到末尾，同时提交事务。
- `src/modules/portfolio/api/accounts.py`：`create_position` 调用 `enter_holding`；`delete_position` 在删除后调用 `restore_watchlist_if_unheld`；`delete_account` 先收集受影响 `stock_id`，删除账户后逐个尝试恢复。
- `src/modules/portfolio/import_service.py`、`src/modules/market/instrument_service.py`、`src/modules/automation/api/templates.py`：导入持仓时把对应标的置为 `watched=False`；新建标的默认 `watched=False`。
- `src/modules/market/api/stocks.py`：`StockResponse` 增加 `watched`；`create_stock` 对已存在但 `watched=False` 的持仓标的执行「重新加入关注」（刷新基准价与加入时间），不再返回 `stock_already_exists`。
- 关注语义读取过滤：`assistant/context_tools.py`、`assistant/tool_adapters.py`、`market/event_alert_service.py`、`market/event_alert_scheduler.py`、`market/api/events.py`、`automation/api/templates.py` 的关注查询加 `Stock.watched.is_(True)`；`market/api/watch_groups.py` 的成员输出过滤掉持仓标的。
- Agent 绑定（`server.py:load_watchlist_for_agent`）保持「绑定优先」，不受关注状态影响。
- 前端：`Stock`/`StockItem`/`DashboardWatchStock` 增加 `watched`；`Stocks.tsx` 关注 Tab 只渲染 `watched !== false` 的标的并同步计数；`Opportunities.tsx`、`OpportunityStockAnalysis.tsx`、`DiscoveryPanel.tsx` 的关注判断改用 `watched`；截图导入预览文案改为「建立档案并写入持仓，不加入关注」。
- 持仓页：手动新增/删除持仓成功后同时刷新账户持仓和标的列表，使关注状态立即同步；截图导入成功路径已同时刷新两者。

## 文件归属与集成顺序

单任务实施，修改范围：

- `src/platform/persistence/models.py`、`src/platform/persistence/migrations.py`
- `src/modules/market/watchlist_service.py`（新增）、`instrument_service.py`、`api/stocks.py`、`api/watch_groups.py`、`event_alert_service.py`、`event_alert_scheduler.py`、`api/events.py`
- `src/modules/portfolio/api/accounts.py`、`import_service.py`
- `src/modules/automation/api/templates.py`、`src/modules/assistant/context_tools.py`、`tool_adapters.py`
- `frontend/src/components/portfolio/types.ts`、`frontend/packages/api/src/{stocks,dashboard}.ts`、`frontend/src/pages/{Stocks,Opportunities,OpportunityStockAnalysis}.tsx`、`frontend/src/components/DiscoveryPanel.tsx`、`frontend/src/i18n/locales/{zh-CN,en-US}/configuration.ts`
- `tests/test_watchlist_position_lifecycle.py`（新增）、`tests/test_portfolio_screenshot_import.py`
- `frontend/tests/portfolio/Stocks-mutations.test.tsx`
- 本需求、实施文档与索引

保留工作区中 FEAT-010、FEAT-011、FEAT-012 等既有改动，不覆盖其内容。

## 验证计划

- 后端：`pytest tests/test_watchlist_position_lifecycle.py`、`tests/test_portfolio_accounts.py`、`tests/test_stock_watch_price.py`、`tests/test_etf_support.py`、`tests/test_portfolio_screenshot_import.py`、`tests/test_instrument_resolution.py`、`tests/test_architecture_boundaries.py`。
- 静态检查：`make check`、`frontend` 下 `npx tsc --noEmit`。
- 前端：`npx vitest run tests/portfolio`。
- UI 验收待人工执行：截图导入不进入关注、加仓移出关注、清仓回到关注、多账户持仓、主动加入关注。

## 执行记录

| 检查 | 结果 | 证据/说明 |
|---|---|---|
| 后端生命周期测试 | PASS | `tests/test_watchlist_position_lifecycle.py` 6 项通过。 |
| 后端相关回归 | PASS | 账户、关注价、ETF、截图导入、标的解析、架构边界测试通过。 |
| `make check` | PASS | Python 编译、UI 原语、i18n、市场色、`git diff --check`。 |
| 前端类型检查 | PASS | `pnpm --dir frontend exec tsc --noEmit` 通过。 |
| 前端 portfolio 测试 | PASS | `pnpm --dir frontend exec vitest run tests/portfolio`：9 个文件、32 项通过。 |
| 浏览器 UI 验收 | 未执行 | 待人工检查桌面/手机与中英文。 |
| 本轮后端关注/导入回归 | PASS | `.venv/bin/python -m pytest -q tests/test_watchlist_position_lifecycle.py tests/test_portfolio_screenshot_import.py tests/test_portfolio_accounts.py`：28 项通过，3 条现有 Pydantic 弃用警告。 |
| 本轮页面关注状态同步 | PASS | `Stocks-mutations.test.tsx` 覆盖加仓后关注数归零、删掉最后一条持仓后关注数恢复；包含在上述 32 项前端测试中。 |
| `git diff --check` | PASS | 无空白或补丁格式错误。 |
| 初次前端定向运行 | FAIL | 删除用例用单元素查询定位编辑按钮，但桌面/移动 DOM 同时有多个匹配项；改为等待列表并在持仓行内定位后复跑通过。 |
| 初次后端命令 `pytest -q ...` | FAIL | 系统 Python 3.9 缺少 Pillow，且无法导入项目 `src`；未收集测试。 |
| 后端命令 `.venv/bin/pytest -q ...` | FAIL | pytest console script 未将仓库根目录加入导入路径（`ModuleNotFoundError: src`）；改用文档命令 `.venv/bin/python -m pytest` 后通过。 |

## 风险、未决问题与退出条件

- 关注分组只保留成员关系，持仓期间成员被隐藏；清仓后回到关注列表但不会自动回到原分组。
- 删除持仓恢复关注时采集一次行情（尽力而为），失败不阻断恢复。
- 静态检查和自动测试通过后进入 validating；UI 验收完成前不视为业务验收通过。
