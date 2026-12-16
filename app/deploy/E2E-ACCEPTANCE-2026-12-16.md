# 端到端验收 · 2026-12-16

本记录对应分支 `feat/e2e-acceptance-20261216`，起点为最新 `main` 合并提交
`932163d1251261fa14a54bda6437328a20efff78`（PR #203 持续双引擎自然对账阶段）。
范围是把原有 Playwright 页面冒烟扩展为**跨端逐事件核对**：同一组确定性测试夹具在
后端数据库 → HTTP API → 浏览器渲染 UI 三条链路上逐事件、逐字段核对；不改生产数据、
不部署生产、不改变业务逻辑或既有页面行为。

## 1. 目标与现状

此前 `app/frontend/e2e/smoke.mjs` 只验证登录与每个顶层页面能渲染页面壳/卡片/表格且
无 4xx/5xx，不核对页面表格中的具体业务事件是否与后端和 API 一致。本阶段新增：

- 后端测试专用夹具与判定 oracle：`app/backend/tests/e2e_fixture.py`；
- 后端契约测试：`app/backend/tests/test_e2e_acceptance_contract.py`；
- Playwright 逐事件验收脚本：`app/frontend/e2e/acceptance.mjs`；
- 可单测的比较/格式化库：`app/frontend/e2e/acceptance_lib.mjs` 及
  `acceptance_lib.test.mjs`；
- UI 稳定测试钩子（`data-testid` 包裹层与行 `id`），不改变接口/字段/展示文案；
- CI `frontend` 作业运行 JS 比较库测试，`frontend-smoke` 作业在隔离的 `qp_smoke`
  数据库注入夹具后同时运行原有 smoke 与新的 `npm run acceptance`。

## 2. 确定性夹具与逐事件覆盖

`tests/e2e_fixture.py` 仅在隔离测试数据库运行（CLI 强制数据库名包含 `test`、
`smoke` 或 `e2e`，且只清理/写入固定测试 ID），向 `signals` 表写入固定数据并生成
同一份机器可读 oracle JSON（`--seed --out <path>`）：

- **EOD 运行 + 目标决策（`/signals` 页面，`runs`）**
  - 2 条运行事件（`880001` success/emitted、`880002` partial/blocked），覆盖日期、
    尝试次、状态、结论、信号/放行/拦截计数等 8 个渲染列。
  - 两次运行共对应 6 条目标决策事件（3 + 3）：覆盖 `allowed/blocked/data_failed/no_trigger`、
    不同风险处理/风险等级/原因、缺失 `reference_close`、无风险等级等分支。
  - Playwright 点击每个运行行打开抽屉，逐条核对 API `/api/signals/runs/{id}` 与抽屉
    “目标决策”表的 5 列（代码/名称/状态/风控/原因）；每条决策都按事件键核对。
- **结果事件（`/signals/outcomes` 页面，`outcomes`）**
  - 8 条结果事件覆盖 6 个决策、horizon 1/3/5、blocked/allowed/no_trigger/data_failed
    对应的收益角色（可执行/未过闸反事实/非信号研究）、已批准/未批准、已成交/未成交、
    缺失收益/基准/超额、以及入学依据 `consistent`（多 horizon 一致）、`insufficient`
    （单 horizon/无已成交）与 `conflict`（entry_open/entry_fill 跨 horizon 冲突）。
  - 逐事件核对 12 个渲染列：代码、名称、决策日、持有、收益角色、记录净收益、获准记录
    收益、确认成交收益（未校验）、基准、超额、成交、入场依据文本（含冲突明细行）。
- **规则影子样本（`/signals/rule-shadow` 页面，`rule_shadow`）**
  - 2 条 `qp-swing.v2` 样本及 4 条 forward outcome：使用生产真实
    `signal_type=volume_breakout_ma60_2x` 与规则诊断 `detail`；覆盖 warning/critical
    风险标签、量比数值（2.50/3.25）、已成交不同收益、未成交、缺失 horizon 的“待到期”、
    反事实收益文本及头部统计 `共 2 条 · 结果 4 条 · 最后样本 2025-05-07`。
  - 逐事件核对 11 个渲染列及 summary 文本。

合计 **18 条事件级记录**（2 运行 + 6 决策 + 8 结果 + 2 规则影子）在三条端上核对。
oracle 由夹具常量按产品展示规则独立计算（不调用 API 实现或前端代码），因此能发现
API 过滤/字段/标签/排序错误或前端绑定/格式/缺失行问题。

## 3. 跨端核对流程

1. **后端数据库 → 夹具 oracle 契约（pytest）**
   `test_e2e_acceptance_contract.py` 在测试数据库注入夹具并重复注入（幂等），直接查询
   `signals.eod_run/target_decision/decision_outcome/rule_shadow_*` 验证行数；再以
   `TestClient` + `signals:read` 服务令牌请求 `/api/signals/runs`、
   `/api/signals/runs/{id}`、`/api/signals/outcomes`、`/api/signals/rule-shadow`，对
   每个 oracle 事件做递归字段子集核对（允许 API 额外返回未展示字段，但要求键集合、
   顺序、字段值一致）并核对 rule-shadow summary；结束时清理夹具，不污染其他测试。
2. **夹具/API/UI 逐事件验收（Playwright `npm run acceptance`）**
   - 读取 `QP_E2E_FIXTURE` oracle JSON；使用现有登录流程建立会话；
   - 通过认证的 `context.request` 直接请求每页 API，核对事件总数、顺序、唯一性及
     每条事件的预期字段（`compareApiRows`/`compareExpected`）；
   - 导航到每个页面，等待表格渲染，提取表头文字与每一行的稳定 key（`id` 前缀）和
     全部单元格 `innerText`（空白规范化），逐行逐列与 oracle 的显示期望比较
     （`compareHeaders`/`compareUiRows`），同时核对页面摘要计数文本；
   - 对每个运行事件点击行打开抽屉，核对 `/api/signals/runs/{id}` 返回的 run/decisions
     以及抽屉目标决策表的表头、事件顺序和每条决策的全部单元格；
   - 任意 API 非 200、页面未捕获异常、表头/行列/单元格/摘要不一致都会输出具体
     `page.event: field/cell expected vs got` 并以非 0 退出；全部通过输出
     `ACCEPTANCE PASS (18 events verified across DB/API/UI)`。
3. **UI 测试钩子**
   - `Outcomes.vue`/`RuleShadow.vue`/`Runs.vue` 仅增加：
     - 外层 `<div data-testid="outcomes-table|rule-shadow-table|runs-table">`；
     - 行 `id`：`outcome-row-<id>`、`rule-row-<id>`、`run-row-<id>`、
       `decision-row-<code>`（经 Naive UI `row-props` 传给真实 `<tr>`）；
     - 抽屉内 `data-testid="run-drawer"`（带 `data-run-id`）与
       `data-testid="run-decisions-table"`。
   - 不改变列定义、取值、格式化、请求路径、排序或交互行为；既有 Vitest 组件测试
     全部保持通过。

## 4. 验证结果

- 后端契约：`pytest tests/test_e2e_acceptance_contract.py` → 2 passed（真实
  Postgres 测试库、迁移后全链路 + 测试库隔离白名单校验）。
- 前端：`npm run lint`、`npm run test`（14 文件 **125 passed**）、
  `npm run test:e2e`（Node test 5 passed：空白规范化、嵌套子集与类型严格比较、
  API 数量/顺序/重复/字段差异、UI 单元格/缺失行/额外行差异、表头差异）、
  `npm run build`（vue-tsc + vite）全部通过。
- 本地 WSL 全链路（隔离临时 `qp_e2e_local` 数据库 + 真实 uvicorn + vite preview +
  Playwright Chromium）：原有 `npm run smoke` **SMOKE PASS**，新 `npm run acceptance`
  **ACCEPTANCE PASS（18 events verified across DB/API/UI）**，逐页输出
  `outcomes: API + UI verified 8 events`、`rule_shadow: API + UI verified 2 events`、
  `runs: API + UI verified 2 events`、`runs.880002/880001: API + drawer verified
  3/3 decisions`。
- 全量 WSL 后端/资产回归：提交 `93ba08f` 为 **1489 passed, 7 warnings**；审查修复
  提交 `0de7053` 为 **1490 passed, 7 warnings**，退出码 0。
- 独立审查（提交 `93ba08f`）判 REJECT 后修复：使用合法风险等级 `ok`、真实
  `volume_breakout_ma60_2x` 与规则 `detail`；新增真实 `no_trigger` 决策/结果事件使
  总核对事件达到 18；数据库夹具守卫改为精确名称白名单 + 本机 host 校验并在
  seed/cleanup/CLI 内统一强制；oracle/契约补齐时间戳（按瞬间比较）、`signal_type`、
  `reference_close`、explanation、rule summary，后端比较类型严格并断言精确 total/行
  顺序、夹具 JSON 往返、token/session 清理；Playwright 增加夹具格式校验、base 尾斜杠
  归一化、时间戳按瞬间比较和空事件处理。最终增量复验与 CI 见交付回执。

## 5. 边界与限制

- 本阶段是**测试/验收能力**扩展，不改业务代码、不改数据库迁移/schema、不部署生产、
  不修改生产数据或冻结研究证据；夹具脚本拒绝在非 test/smoke/e2e 数据库运行。
- 逐事件核对范围为信号运行/决策、决策结果、规则影子样本三个事件密集页面（共 18
  条事件、全部可见列及 drawer 决策）；其他页面仍由原有 smoke/组件测试覆盖，未宣称
  所有页面都已逐事件核对。
- 夹具使用独立测试数据库，`acceptance.mjs` 对事件总数/顺序做精确匹配，不能在含其他
  真实数据的数据库上直接冒充当验收；浏览器验收只验证 DOM 文本/事件映射，不做像素级
  截图比对。
- 所有修改均通过隔离夹具/合成数据验证，不依赖生产密钥、真实通知或实盘接口。
