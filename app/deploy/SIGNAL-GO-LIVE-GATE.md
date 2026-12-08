# 信号策略上线门禁（E2）

> 状态：**正式门禁，只读**。`qp signals go-live-gate` 通过只代表“策略样本和运行条件达到
> 最低门槛”，**不会自动开启实盘**；是否接线真实执行仍需单独评审和手动切换。
> 同理，`signals.acceptance` 的 PASS / `natural_pass=true`、EOD 出现 trigger、
> shadow 命中都不等于可实盘，见 §5.1 与 §5.2。

## 1. 目的

解决“周报总体平均被基线稀释、无法判断策略是否值得上线”的问题。门禁只使用
**live EOD 的 allowed 决策**和**已成熟的 T+20 结果**，不使用 3700 条 no-trigger
基线，也不使用 legacy 导入样本。

## 2. 数据口径

- 只统计 `signals.eod_run.legacy_run_id IS NULL` 的 live 运行，且运行状态为
  `success`、`failed_count=0`。
- 只统计 `target_decision.decision_state='allowed'` 且 `raw_trigger_count>0`
  的决策。
- 只统计 `decision_outcome.horizon_sessions=20`、`fill_status='filled'`、
  `net_return` / `excess_return` 非空的结果。
- **事件去重**：同一 `(code, signal_type, detail.data_date)` 的日度重复决策合并为
  一个事件；取该事件最早一笔已成交的 T+20 结果。周线 MACD 连续 5 天触发不会
  被算成 5 笔独立样本。
- 净收益/超额已包含费用和滑点；未成交、未到期、价格口径冲突都不计入。

## 3. 门禁条件

| 检查 | 条件 | 阈值 |
|---|---|---|
| `G1_eod_healthy` | 最新 live EOD 为 `success`、`failed_count=0`、已结束 | 必须 |
| `G2_acceptance` | 最新 `signals.acceptance` 为 `succeeded` 且 `ok!=false` | 必须 |
| `G3_macro_data` | 最新风控快照不同时缺失 VIX / US10Y / 原油 | 必须 |
| `G4_outcome_freshness` | 最近 T+20 入场日距今 ≤14 天 | 14 天 |
| `G5_matured_t20_events` | 成熟 T+20 唯一事件数 ≥30 | 30 |
| `G6_t20_avg_excess` | T+20 平均超额 >0 | 0 |
| `G7_t20_median_excess` | T+20 中位超额 >0 | 0 |
| `G8_t20_win_rate` | T+20 胜率 ≥50% | 50% |

全部 PASS 才是 `PASS`；任一 FAIL 都是 `FAIL`，并在 `blocking` 中列出。

## 4. 运行

```bash
sudo -u qp bash -c 'set -a; . /etc/qp/qp.env; set +a; \
  /opt/qp/current/venv/bin/qp signals go-live-gate --markdown'
```

- 默认输出 JSON；`--markdown` 输出表格；`--out <path>` 同时落盘。
- 退出码：`0` = PASS，`1` = FAIL，`2` = 运行错误。
- `--as-of YYYY-MM-DD` 用于复盘指定日期。

## 5. 当前生产预期

2026-12-08 的生产状态：

- live EOD 从 2026-11-13 开始，运行健康；
- `signals.acceptance` 已在 2026-12-07、2026-12-08 自然验收 PASS（`natural_pass=true`）；
- 但 live allowed 决策仍为 **0**（8 月允许的 5 笔来自 legacy 导入，不计入）；
- 因此 `G4`、`G5`、`G6`、`G7`、`G8` 均为 FAIL，结论 **FAIL**。

这是正确的：验收 PASS 与策略可实盘是两件事；当前没有可验证的 live 策略样本，不应上线实盘。

## 5.1 常见误读：验收 PASS ≠ 可实盘

| 信号 | 实际含义 | 能否作为可实盘依据 |
|---|---|---|
| `signals.acceptance` PASS / `natural_pass=true` | 当日定时验收按自然时序完成，检查项与通知链路通过；只是门禁 `G2` 的前置条件 | 否 |
| EOD 出现 trigger / allowed 信号 | 策略产生了候选或被风控拦截的决策；只有 live、allowed 且成熟 T+20 才进入门禁样本 | 否（本身） |
| `qp signals go-live-gate` PASS | 样本数量与 T+20 绩效达到最低门槛 | 否；仍需单独评审和手动切换 |
| shadow / counterfactual 命中 | 用于验证被风控拦截的信号 | 否；不可执行 |
| legacy 导入的 allowed 样本 | 历史导入，不是 live 运行 | 否；门禁明确排除 |

## 5.2 legacy / live / shadow 口径

| 来源 | 识别方式 | 计入门禁 |
|---|---|---|
| live EOD allowed | `eod_run.legacy_run_id IS NULL`、`status='success'`、`decision_state='allowed'`、`raw_trigger_count>0`，且有成熟 T+20 结果 | 是 |
| legacy 导入 | `eod_run.legacy_run_id IS NOT NULL` | 否 |
| no-trigger 基线 | `decision_state!='allowed'` 或 `raw_trigger_count=0` | 否 |
| shadow / counterfactual | `shadow_signal` / `shadow_outcome` | 否；不可执行 |

`natural_pass=true` 只描述验收运行与投递质量，不改变上述样本口径。

## 6. 变更与边界

- 阈值是代码常量（`qp/signals/go_live_gate.py`）；调整必须走 PR，并记录原因。
- 门禁只读；不写业务表、不发通知、不切换执行。
- shadow 样本（`shadow_signal` / `shadow_outcome`）用于验证被风控拦截的信号，
  **不能替代** allowed 样本门禁。
- 真实执行接线、资金/账户、风控 override 流程是独立上线条件，不在本门禁内。

## 7. 验证

- `tests/test_go_live_gate.py`：通过样本、重复事件去重、legacy 排除、结果陈旧、
  负超额、宏观缺失、验收失败。
- 生产：`qp signals go-live-gate --markdown` 必须返回 FAIL 且
  `live_allowed_decisions=0`。
