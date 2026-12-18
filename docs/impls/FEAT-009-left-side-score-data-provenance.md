# FEAT-009 左侧评分数据来源与缺项展示实施方案

状态：validating
负责人：hengeek；更新时间：2026-12-18
需求：[FEAT-009](../features/FEAT-009-left-side-score-data-provenance.md)；任务：项目内功能需求

## 当前事实与目标

`workflows._boards_payload()` 为模型构造冻结候选输入，分数保存于报告 `candidate_scores`。此前候选评分输入没有快照绑定的财务预填、日线技术指标与同日资金流，也没有逐分项来源/字段覆盖信息。

## 技术方案和边界

- 新增 `LeftSideRankingItem.score_data`，用版本号和信号日将自动补齐结果绑定到观察快照，并由 migration 161 为已有数据库加列。
- 每日调度在快照成功/部分成功后，为综合低位榜最多 30 个候选复用 AKShare 点时财务预填、KlineCollector 日线指标、现有东财/新浪资金流；行情数据并发上限为 4，财务预填串行以避免对公共源形成并发压力。
- 日线和资金流在 Engine 选源阶段校验响应：K 线必须包含信号日，资金流必须日期一致且含 `main_net_inflow`。不满足条件的主源响应记为失败并继续尝试下一启用源；零净流入是有效值。当前默认资金流源为东财（优先级 0）和新浪（优先级 5），两者都启用；该顺序沿用管理员的 `DataSource` 配置。日线指标仅在存在信号日当天 K 线时计算；供应商返回的缺失值保持为空；新浪不提供的大/中/小单继续标为未提供。
- 同快照结果按数据版本、信号日和分项重试状态复用；只对可恢复缺项再尝试一次，已有成功分项不重复抓取。日线负缓存允许本次对缺信号日或历史条数不足的重试绕过一次；三秒等待后仍未恢复的字段保留缺项，报告继续提交。手动/后续调用遇到仍可重试的同快照缺项时也受两次总尝试上限约束。
- 财务预填跳过逐只 BaoStock 登录，只进入明确标记为暂估的评分输入；人工复核数据优先，自动数据不会把复核状态改为通过。
- 银行/券商专项输入从 AKShare 的东方财富 F10 财务分析指标行读取，限定与利润表相同的报告期及信号日前公告日期；银行映射 ROE、不良贷款率、拨备覆盖率、资本充足率和核心一级资本充足率，券商映射 ROE、风险覆盖率、资本杠杆率、流动性覆盖率和净稳定资金率。源字段缺失或日期不匹配时不合成默认值。
- `LOAN_PROVISION_RATIO` 在公开 F10 镜像中的中文口径存在差异；自动映射仅接受不低于 100% 的值作为拨备覆盖率，低值保留缺项，不冒充有效的 0 分。券商上述风控字段属于监管指标，按同一报告期披露值读取，不从通用财务指标推算。[CSRC 风险控制指标办法](https://www.csrc.gov.cn/csrc/c106256/c1653957/content.shtml)
- 这条源仍可能不含某个监管指标；此时该行业候选盈利分/总分继续为空。保险及其他金融模型、受限现金和短债附注不在本次自动范围内。
- 将补齐后的 `score_data` 放入冻结候选、AI Prompt 与报告输入指纹；四项 `score_data_basis` 元数据同时记录来源与字段覆盖。旧报告兼容回退保持原样，不改变评分权重和批准门槛。
- 对没有历史元数据的报告，在读取 API 时基于当前快照和复核记录动态补充，并标记 `current_state`。
- 前端在四条分数下增加可展开的来源、已提供字段、缺失项和本次未提供类别；完善中英文 i18n。
- 报告 JSON 增加可选字段；新列通过向前兼容迁移添加，不回写旧报告。

## Roadmap

| 阶段 | 交付目标 | 前置依赖 | mission/brief | 接受条件与人工检查点 | 状态 |
|---|---|---|---|---|---|
| P1 | 后端生成与兼容性读取四项评分依据 | FEAT-009 | 本文 | AC-01、AC-02、AC-03 | validating |
| P2 | 前端分项展示与中英文文案 | P1 | 本文 | AC-01、AC-04 | validating |
| P3 | 每日调度自动采集点时财务、技术和资金流 | P1、P2 | 本文 | AC-05 至 AC-09；模拟源测试和迁移兼容性检查 | validating |

## 文件归属与集成顺序

单一任务修改 `src/modules/strategy/left_side/workflows.py`、左侧报告页面、API 类型、zh-CN/en-US 文案、产品说明和本需求/计划索引。保留工作区中其他未提交改动。

## 单 mission 执行简报

- 基线：当前 PanWatch 工作区；已有大量未提交修改，修改前后保留这些文件。
- 允许范围：左侧策略报告评分依据、快照绑定的数据补齐、每日任务集成、对应文档和 i18n。
- 自动化验证全部使用模拟行情/财务数据；不访问外部数据源，不调用真实 AI，不发送通知。
- 保持旧报告兼容；新增 ranking item JSON 字段通过新 migration 前向添加。

## 验证计划

- 运行目标后端、marketdata vendor/client 测试及 `make check`，检查编译、i18n、迁移、供应商缺项和调度顺序。
- 用模拟数据审查财报暂估、信号日技术指标、同日资金流是否进入冻结候选与报告指纹；检查旧报告 `current_state` 标识。
- 真实浏览器视觉检查未执行时不记录为通过。

## 验证记录

环境：本地工作区；自动化验证使用 SQLite 与模拟供应商，不连接真实行情或 AI。日期：2026-12-18。

| 状态 | 检查 | 结果 |
|---|---|---|
| PASS | `.venv/bin/python -m pytest -q packages/marketdata/tests/test_engine.py packages/marketdata/tests/test_client.py tests/test_kline_collector_cache.py tests/test_kline_fetch_coalesce.py tests/test_marketdata_flagon_caching.py tests/test_datasource_reconcile.py tests/test_left_side_score_data.py tests/test_left_side_migrations.py tests/test_left_side_financial_data.py tests/test_capital_flow_routing.py tests/test_collectors_hardening.py packages/marketdata/tests/test_capital_flow_vendor.py` | 72 passed（有 12 条既有 Pydantic deprecated-config 警告）。模拟验证主源过期 K 线被拒绝、资金流日期/核心字段不合格时切换到备用源、0 净流入作为有效值、默认东财/新浪备用链启用、同快照只重试缺项一次、短历史绕过负缓存重新取数且成功分项不重抓、耗尽后不再请求并继续报告。 |
| PASS | `make check` | UI 原语、i18n 键与市场颜色检查通过。 |
| PASS | 受影响 Python 文件 `py_compile`；`git diff --check` | 编译和 diff 空白检查通过。 |
| FAIL（历史记录，2026-12-17） | 扩大回归时另加运行 `tests/test_left_side_strategy.py` | 当时该文件两项测试失败：独立模拟交易预期成交数为 1、实际 0；风险核验 mock 不接受当前实现传入的 `security_status_record` 参数。工作区后续更新了过期的测试基线；本次全量后端运行中左侧策略测试通过。 |
| 未执行 | 真实 08:00 定时触发、真实行情源及真实 AI 报告 | 自动化验证不连接外部行情/AI；需在服务实际运行到交易日 08:00 后检查日志、快照和报告。 |
| 未执行 | 浏览器视觉检查 | 本轮没有实际 UI 视觉验收。 |

## 风险、未决问题与退出条件

来源元数据描述该分项关联的数据记录和字段覆盖，不代表 AI 按固定规则使用所有已提供字段。公共源字段不足、日期不匹配或源失败会在冻结输入中保留为缺项；不会把不可得数据伪造成零。自动预填不会自动通过人工复核或让所有候选都获得可计算的盈利质量分。

## 变更记录

2026-12-17：扩展为每日快照前 30 候选自动补齐点时财务、日线技术和同日资金流；结果与报告输入绑定。模拟流程和目标自动检查已通过，真实 08:00 运行观察仍待执行。
2026-12-18：将信号日与资金流核心字段校验前置到供应商选择阶段，无效响应自动切换到下一数据源；对同快照可恢复缺项增加一次重试，并记录尝试/耗尽状态。69 项目标测试、`make check`、Python 编译与 diff 空白检查通过；未调用真实行情源或 AI。

### 2026-12-18 工作区复核补充

- `make verify`：PASS；静态检查、全量后端与前端测试通过。此前 3 个 `tests/test_evaluations_api.py` 失败是固定日期夹具超过 API 默认 90 天查询窗口，改为相对当前日期后单文件 4/4 通过。
- 本次评分数据、金融财务、行情供应商、迁移与左侧策略用例均通过全量后端运行。
- 前端 Vitest 355 项通过，TypeScript 检查和生产构建通过；五个 Python 包测试目录共 468 项通过。
- 真实 08:00 调度、真实行情源、AI 调用和浏览器视觉验收仍未执行。
