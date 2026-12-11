# 收益结果可解释性（2026-12-06）

> 后续变更见[迁移 0020 与影子结算复核](CHAIN-SHADOW-RUNBOOK.md)。下文记录 12 月 6 日的实现和测试。升级到 `0020` 后，未过闸影子也能保存带原因、收益为空的 `uncertain` 记录，原先拒绝写入的限制已解除。

> 状态：**解释层只读，无数据库迁移、无面板改动**。正式结算
> `decision_outcome`、影子结算 `shadow_outcome` 和规则影子结算
> `rule_shadow_outcome` 共用同一套解释字段。收益计算逻辑不变；只把已经存下来
> 的结果、`details` JSON 和最近一次 outcome job 的诊断结果展示出来。
>
> 另有一个小范围的写入隔离修复：`shadow.collect` / `rule_shadow.collect`
> 的持久化改为 savepoint，单条样本写入失败（例如未过闸影子的
> `uncertain` 行被现有约束拒绝）不会中止同批其他样本。

## 1. 目的

第 2 单的要求是让每条已有结果能回答：

1. 用的是哪种价格口径（`raw` / `uncertain` / `conflict` / 未提供），窗口是
   交易日历还是基准日线；
2. 哪天入场、哪天出场，记录了什么价格（原始开盘/收盘和含滑点成交价）；
3. 为什么没有计算收益（`fill_reason`、冲突证据、缺行情原因）；
4. 缺行情时持有期是否被顺延。

不新增第二套收益计算，不改结果字段或收益公式；两张影子 collector 只增加
savepoint 写入隔离；不回填旧行。

## 2. 解释字段

每条结果新增 `explanation`：

| 字段 | 含义 |
|---|---|
| `computed` | `fill_status=filled` 且 `net_return` 非空，且不是价格口径冲突 |
| `fill_status` / `fill_reason` | 原始状态与原因 |
| `reason_class` | 机器可读分类：`computed`、`price_basis_conflict`、`missing_market_data`、`missing_benchmark_data`、`no_executable_liquidity`、`queue_uncertain`、`missing_reference_close`、`position_sizing`、`incomplete_fill`、`unfilled`、`uncertain`、`unknown` |
| `why_not_computed` | 未计算时的原始原因；价格冲突统一为 `price_basis_conflict`，有成交但缺收益字段为 `net_return_missing` |
| `price_basis` / `price_basis_source` | 明细 JSON 中记录的价格口径；没有记录时明确为 `not_provided`，不从来源名称推断 |
| `window_basis` | `calendar` / `benchmark_bars` / `unknown` |
| `holding_period` | 期限、入场日、出场日、窗口口径、`shifted`、`exit_date_recorded` |
| `entry` / `exit` | 日期、行内价格、明细中的原始开盘/收盘、含滑点成交价 |
| `returns` | 已记录的 gross/net/benchmark/excess；未计算时保持 `null` |
| `evidence` | 价格冲突、缺口、排队、费用等已有明细字段 |
| `summary` | 一条中文摘要，CLI/人工快速阅读用 |

`holding_period.shifted` 只有在 `window_basis=calendar` 时才明确为 `false`；
旧行没有 `window_basis` 时为 `null`，不推断“未顺延”。

## 3. 使用方式

### 3.1 CLI

```bash
# 正式 + 两条影子，全部来源
qp signals outcomes-explain --date 2026-12-04 --markdown

# 只看正式结算的某个代码
qp signals outcomes-explain --date 2026-12-04 --code 510300 \
  --sources decision_outcome --markdown

# 输出完整 JSON 供存档
qp signals outcomes-explain --date 2026-12-04 \
  --out /tmp/outcomes-2026-12-04.json
```

参数：

- `--date`：决策日；不传时取各来源最近的结果行；
- `--code`：按标的过滤；
- `--sources`：逗号分隔，默认
  `decision_outcome,shadow_outcome,rule_shadow_outcome`；
- `--limit`：每个来源的行数上限（1–1000，默认 200）；
- `--rule-version`：只过滤规则影子版本；
- `--no-job-diagnostics`：不读 `ops.job_run`，只解释结果行；
- `--markdown` / `--out`：人读摘要或落盘。

### 3.2 现有 API

三个只读接口的每条 outcome 现在都带 `explanation`：

- `GET /api/signals/outcomes`（正式结算）
- `GET /api/signals/shadow`（未过闸反事实影子）
- `GET /api/signals/rule-shadow`（`qp-swing.v2` 规则影子）

没有新增前端页面或字段依赖；旧客户端忽略新增字段即可。

### 3.3 现有诊断输出

- 结果行：`entry_date`、`exit_date`、`entry_price`、`exit_price`、
  `fill_status`、`fill_reason`、`details`；
- `details`：`window_basis`、`price_basis`、`entry_open`、`entry_fill`、
  `exit_close`、`exit_fill`、`conflict_kinds`、`reference_close`、
  `compared_close`、`queue_state` 等；
- `ops.job_run.result`（`signals.outcomes`、`signals.shadow_outcomes`、
  `signals.rule_shadow_outcomes`）：`as_of`、`window_basis`、`skipped`、
  `calendar_holes`、`data_gaps`、`invalid_bars`、`waiting_data` 等。

CLI 报告会在每个来源下附带最近一次同名 job 的上述诊断，便于解释“为什么
没有结果行”。

## 4. 三类验收样本

测试位于 `app/backend/tests/test_outcome_explain.py`，使用
`evaluate_decision` 的真实输出构造持久化行：

1. **正常跳空照常算**：决策日收盘 1.08，次日开盘 1.04 的普通跳空；结果为
   `filled`，`computed=true`，入场 2026-11-03 开盘 1.04，出场 1.07，
   `window_basis=calendar`。
2. **价格口径冲突不写收益**：存储参考收盘 1.0 对决策日收盘 1.08；结果为
   `uncertain`，`computed=false`，`reason_class=price_basis_conflict`，
   `returns.net_return=null`，`evidence.conflict_kinds` 含
   `reference_close_mismatch`。旧行如果是 `filled` 但
   `details.price_basis=conflict`，解释层也不会把它当作已计算。两条影子路径
   也覆盖：未过闸 `shadow_outcome` 的冲突行被现有约束拒绝，job `failed`
   计数增加且不写收益；`rule_shadow_outcome` 保存 `uncertain` 行，
   `net_return=null`，解释层同样标记 `price_basis_conflict`。
3. **缺行情不顺延持有期**：缺少第 3 日出场 bar；结果为 `unfilled`，
   `reason_class=missing_market_data`，`window_basis=calendar`，
   `holding_period.shifted=false`，摘要明确“未顺延”。基准日缺失时没有结果行，
   由 `data_gaps` 诊断显示缺失日期与 `benchmark_bar_missing`，同样不重排窗口。

## 5. 已知限制

- 旧结果没有 `details.window_basis` / `price_basis` 时，解释为
  `unknown` / `not_provided`，不从来源名或跳空幅度推断。
- 旧的未成交行可能没有记录预定出场日；解释层显示
  `holding_period.exit_date_recorded=false`，保留 `horizon_sessions` 和
  `window_basis`，不重算日期。
- `signals.shadow_outcome` 的迁移 `0012` 目前只允许
  `fill_status IN ('filled','unfilled')`。如果未过闸影子遇到价格口径冲突
  （`uncertain`），写入会被数据库约束拒绝，该样本计入 job 的 `failed`，
  没有结果行可解释；savepoint 保证同批其他样本继续写入。正式表和
  `rule_shadow_outcome` 可以保存 `uncertain`。本 PR 按“不做数据库迁移”的
  要求不修改该约束。若要让该影子也能保存冲突行，需要另行评审迁移。

## 6. 只读与边界

- 解释模块只执行 `SELECT`；不更新 `decision_outcome`、影子表、`job_run`、
  日历或通知；
- `shadow.collect` / `rule_shadow.collect` 仅增加 savepoint 隔离；不改变
  收益公式、执行模型或任何已写入数值；
- 无 Alembic 迁移，无新表/新列；
- 无前端改动，无 timer/通知变更；
- 解释字段只读现有数据，不改变任何收益数值。

## 7. 验证

- `tests/test_outcome_explain.py`：23 passed，模块覆盖率 95%；
- 相关回归：`test_m7_signals.py`、`test_m12_shadow.py`、
  `test_m13_rule_shadow.py`、`test_m4_outcomes.py`、
  `test_correctness_contract_20261125.py` 全部通过；
- `ruff check` / `ruff format --check` 通过；
- 影子冲突隔离：同批第一个样本为价格冲突、第二个为正常样本；冲突样本
  `failed=1` 且无收益行，正常样本仍写入 5 个期限（`test_m12_shadow.py`）；
- `rule_shadow_outcome` 的冲突样本保存为 `uncertain`、`net_return=null`，
  解释层标记 `price_basis_conflict`（`test_m13_rule_shadow.py`）；
- 官方全量后端入口（本 PR 提交快照，2026-12-06）：通过（含本 PR 新增回归）。
