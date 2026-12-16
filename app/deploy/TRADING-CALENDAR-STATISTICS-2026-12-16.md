# 交易性日历统一与统计口径修正 · 2026-12-16

本记录对应分支 `feat/calendar-statistical-conventions-20261216`（起点 `main`
`0be9302e1a52faae3b3ee406b0638c1fa3a89301`）。范围是生产企业侧交易日历日状态的统一，
以及绩效归因统计置信区间/历史证据截止口径的修正；不改冻结研究材料、不改历史结果、
不部署生产、不修改生产数据库或定时器、不回填记录、不改变晋级门槛或实盘边界。

## 1. 交易日历统一：单一三态契约

新增 `app/backend/qp/market/trading_calendar.py`，所有日历状态使用同一契约
`CalendarDayStatus(state, source, origin, reason)`：

| 情形 | `state` | `source` | 说明 |
|---|---|---|---|
| `market.trading_day` 显式行 `is_open=True` | `open` | `qp_calendar`/`legacy_calendar` | 唯一可证明开市的情形 |
| 显式行 `is_open=False` | `closed` | `qp_calendar`/`legacy_calendar` | 明确休市 |
| 日历已有行且为周末但缺当日行 | `closed` | `calendar_weekend` | A 股周末不开市的统一规则 |
| 工作日无行、日历存在行且在范围内 | `unknown` | `calendar_unknown` (`calendar_gap`) | 数据缺口，不当作休市 |
| 工作日无行、超出日历范围 | `unknown` | `calendar_unknown` (`calendar_not_covered`) | 不能用工作日回退推断开市 |
| 该 origin 没有任何日历行 | `unknown` | `calendar_unknown` (`calendar_missing`) | 无日历证据 |

统一前存在工作日回退（`weekday_fallback`）、缺失行视作休市（`qp_calendar_no_row`）、
缺失视为未知（`overview`/`calendar_coverage`）三种处理，现核心日状态、覆盖判定与
执行门禁全部收敛到上表；只读展示/原始日历对比及显式开盘日列表查询仍可直接读取
`TradingDay`（只选择 `is_open=True` 或按 origin 对比，语义与契约一致）：

- `qp/signals/eod.py`：`trading_day_status` 返回 `(is_open: bool | None, source)`，缺失
  工作日返回 `(None, "calendar_unknown")`；`previous_open_day` 仅取显式开盘日，不再
  用工作日推算。
- `qp/signals/outcome_pending.py`：`load_trading_sessions`、`weekday_calendar_holes`、
  `calendar_coverage` 共用日历模块的查询/缺口函数；缺少工作日行继续判为 `incomplete`，
  显式休市行不是缺口。
- `qp/jobs/market_common.py`：日历读取委托同一模块；`calendar_for_expectation` 是否
  覆盖今天由统一 `day_status` 判定，并在 meta 增加 `today_state/today_source/today_reason`；
  qp 不可覆盖时仍保留既有、显式标注的 legacy 回退（只限行情期望，不用于成交/收益窗口）。
- `qp/jobs/gates.py`：EOD 上游门禁区分 `upstream_calendar_unknown` 与明确休市
  `upstream_not_open_day`。
- `qp/jobs/signals.py`：`signals.eod`、`signals.eod_retry`、`signals.rule_shadow`、
  `signals.rotation_shadow` 在日历未知时 fail-closed（`reason=calendar_unknown` 或
  `error=calendar_day_unknown`，不运行、不伪造休市跳过记录/或按既有跳过语义仅对明确休市）；
  明确休市仍正常跳过。
- `qp/signals/watchdog.py`、`qp/signals/repair.py`：日历未知时分别返回
  `calendar_unknown` 审计失败 / `no_op(calendar_unknown)`，不继续检查或修复。
- `qp/api/overview.py`：使用统一三态生成 `session_label`，无显式开盘行不会推断开市。
- `qp/signals/acceptance.py`、`qp/signals/chain_base.py`、
  `qp/signals/rotation_shadow_plan.py`、`qp/signals/rotation_shadow_replay.py`：
  开盘日列表、后续交易日、预热历史与影子回放状态统一走同一日历函数；缺失行留作未知
  或按完整日历检查报告缺口。
- `qp/signals/chain_window.py`：计划观察日只取显式开盘日；日历不足时不使用工作日
  回退，返回 `missing_planned_sessions`/`calendar_incomplete` 且不判 PASS/final。
- `qp/jobs/market_common.py`：行情期望在统一 `day_status` 之外仍要求
  `calendar_covers(days, max_date, today)`，避免过期 qp 日历仅凭周末规则覆盖今天并
  抢先于新鲜的 legacy 回退（回归测试覆盖该场景）。
- 仍保留的边界：`qp/research/etf_score.py` 的离线分数新鲜度判断仍使用其既有工作日
  近似（注释已说明不建模节假日），不属于本次交易/执行日历门禁；`api/ops_m2.py`、
  `signals/shadow.py` 等只读开盘日列表查询保留直接 `is_open=True` SQL，语义与统一
  契约一致，且不改拥挤的展示/比较查询路径。

## 2. 统计口径修正

### 2.1 净收益与超额收益跨零分开

`qp/signals/attribution.py`：

- `_significance` 顶层移除合并的 `crosses_zero`，改为独立
  `net_crosses_zero` 与 `excess_crosses_zero`，并保留 `net`/`excess` 各自区间里的
  `crosses_zero`。不再用 OR 把两者的跨零混成一个标志。
- `_warnings` 分开判断：超额跨 0 发 `*_ci_crosses_zero`，净收益跨 0 发
  `*_net_ci_crosses_zero`（可同时出现），消息明确对应指标，不相互替代。
- `jobs.signals._attribution_text` 与 `attribution.markdown` 同时显示净收益与超额
  各自的均值/95% CI 和跨零提示，按各自区间判断是否跨 0。
- `ATTRIBUTION-SIGNIFICANCE.md` 同步更新字段与警示规则说明。

### 2.2 历史证据截止时间统一

- `attribution.report` 的 `end` 统一截断为 `min(end, as_of)`；只给 `as_of` 时 `end=as_of`，
  否则不改变原有 `end=None` 语义。
- CLI `qp chain attribution` 新增 `--as-of YYYY-MM-DD`；API
  `GET /api/signals/chain/attribution` 新增可选 `as_of` 查询参数，均传给同一
  `attribution.report`。周报任务继续使用同一 `as_of` 参数。
- 截止时刻仍为 `as_of` 次日 00:00 Asia/Shanghai（exclusive）；`as_of` 回放只读取
  当时可见修订，不读取无插入时间戳的 `trend_signal` 回退（只使用可见 attempt 的
  `raw_signals`），CLI、API、周报行为一致。

## 3. 测试与验证

- 新增 `tests/test_trading_calendar.py` 6 项：三态契约（open/closed/unknown/
  weekend/gap/not_covered/missing）、trading_day_status 不再工作日回退、
  market expectation 与 outcome coverage 对缺失工作日一致判未知、jobs/watchdog/
  repair 未知 fail-closed、过期 qp 周末不压过新鲜 legacy/不误判覆盖、chain_window
  计划观察日不使用工作日回退。
- 新增 `tests/test_attribution_conventions.py` 2 项：CLI/API/报告历史 `as_of`
  截止及 `end` 截断一致；净收益与超额跨零标志、警示、文本/markdown 分开。
- 更新 `tests/test_m4_eod.py`、`tests/test_signals_jobs.py`、`tests/test_m16_attribution.py`、
  `tests/test_attribution_weekly.py` 的旧回退/合并口径断言，并补规则影子未知与 eod 未知用例。
- 定向测试（含受影响模块与新增测试）已通过；最终全量 WSL 后端/资产回归与 CI 结果见交付回执。
- `ruff check app/backend` 与 `ruff format --check app/backend` 通过。

## 4. 边界与说明

- 日历统一只改生产代码与测试，未读取/改写生产数据库，未部署或调整定时器；原有
  `legacy` 日历在行情期望中的显式回退保留（仅限 market expectation），但成交/收益
  窗口仍只使用 `qp` 日历证明。
- 旧版 open-days-only 日历在无行工作日会得到 `unknown`，这是有意的 fail-closed 行为：
  不会再把缺失行猜成开市或休市，部署前需确保目标环境 qp 日历覆盖完整。
- 归因显著性仍是聚类稳健 95% CI 的警示，不是多重比较校正；`as_of` 是上海日期级别的
  截止（次日 00:00 exclusive），不含日内小时级 cutoff 参数。
- 未改动冻结研究文件、研究重算/统计结果、收益口径代码、迁移或生产数据。
