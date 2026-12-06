# 信号策略上线门禁（E2）

> 状态：**正式门禁，只读**。`qp signals go-live-gate` 通过只代表“策略样本和运行条件达到
> 最低门槛”，**不会自动开启实盘**；是否接线真实执行仍需单独评审和手动切换。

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

2026-12-06 的生产状态：

- live EOD 从 2026-11-13 开始，运行健康；
- live allowed 决策为 **0**（8 月允许的 5 笔来自 legacy 导入，不计入）；
- 因此 `G4`、`G5`、`G6`、`G7`、`G8` 均为 FAIL，结论 **FAIL**。

这是正确的：当前没有可验证的 live 策略样本，不应上线实盘。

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
