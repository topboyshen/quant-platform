# 轨道 D · 首个 live allowed 记录卡（模板）

> 目的：窗口打开时不临时补口径。出现第一条 live、allowed、`raw_trigger_count>0` 的决策时，
> **当天**按本模板记录；T+20 到期后再补结果列。
> 这不是策略验证，也不改变 `go-live-gate` 的样本口径；它只是把「首个 allowed」的事实固定下来。

## 1. 触发条件（必须同时满足）

- `signals.eod_run.legacy_run_id IS NULL`，`status='success'`，`failed_count=0`；
- 该 run 的 `signals.target_decision.decision_state='allowed'`；
- `raw_trigger_count>0`；
- `risk_level` 为 `ok`，或为 `growth_blocked` 且标的为非成长；
- 不是手工回放、不是 legacy 导入、不是 shadow。

> 口径提醒（2026-12-08 用户澄清）：判断「窗口是否打开」看 VIX 不再 critical
> （且不是数据缺失 warning）并且当天有非成长 trigger；不必等 VIX/US10Y/原油三项都 ok。
> US10Y ≥ 4.55 时档位是 `growth_blocked`，非成长标的仍可 allowed。

## 2. 记录卡（追加到 `app/deploy/FIRST-LIVE-ALLOWED-LOG.md`）

### 2.1 事实

| 字段 | 值 |
|---|---|
| 决策日 `decision_date` | |
| EOD run id / 触发方式 | |
| 决策 id `target_decision.id` | |
| 代码 / 名称 / 板块 | |
| 是否成长（`gate_action` 判定） | |
| 信号类型 / 周期 | `weekly_macd_golden_cross` / `W` |
| 周线 `data_date`（完成周标签） | |
| DIF / DEA / weekly_close | |
| `risk_level` | |
| VIX / US10Y / 原油（值 + 来源 + `source_timestamp` + `available_at`） | |
| `risk_action` / `reason_code` | |
| `position_limit`（0.3 / 0.6 / 1.0） | |
| 参考收盘 `reference_close` / `reference_price_basis` | |
| 当日是否进入 `notify.outbox` / 投递状态 | |

### 2.2 前瞻

| 字段 | 值 |
|---|---|
| 入场日（决策日后的下一个交易日） | |
| 入场价口径（下一交易日开盘 / 复权口径） | |
| T+20 到期日（入场日算第 1 个交易日，第 20 个交易日收盘） | |
| `decision_outcome.id`（T+20） | |
| `fill_status` / `net_return` / `excess_return` | |
| 对账状态（`origin` / `rule_version` / 是否修订） | |

### 2.3 备注

- 窗口背景：当天 VIX 是否刚从 critical 回落；US10Y / 原油是否仍在阈值上。
- 为什么是这只标的：板块、名称命中哪条非成长规则。
- 数据质量：是否有缺失字段、是否用了缓存值、是否 `oil_ambiguous`。
- 任何临时口径都必须写在这里，不能只留在聊天记录。

## 3. 只读查询（生产 nnG8，按需执行）

```sql
-- 最新 live EOD run
select id, run_date, status, failed_count, legacy_run_id
from signals.eod_run
where legacy_run_id is null
order by id desc
limit 5;

-- 首个 live allowed 决策
select d.id, d.run_id, d.decision_date, d.code, d.name, d.sector,
       d.decision_state, d.raw_trigger_count, d.risk_level,
       d.risk_action, d.reason_code, d.reference_close,
       d.reference_price_basis, d.raw_signals_json
from signals.target_decision d
join signals.eod_run r on r.id = d.run_id
where r.legacy_run_id is null
  and r.status = 'success'
  and d.decision_state = 'allowed'
  and d.raw_trigger_count > 0
order by d.decision_date, d.id
limit 10;

-- 当日风险快照
select id, run_id, decision_at, level, values_json, sources_json,
       source_timestamps_json, available_at_json, missing_fields_json
from signals.risk_snapshot
where run_id = :run_id;

-- 成熟后的 T+20 结果
select id, decision_id, horizon_sessions, fill_status,
       entry_date, exit_date, net_return, excess_return, origin, rule_version
from signals.decision_outcome
where decision_id = :decision_id and horizon_sessions = 20;
```

## 4. 记录纪律

1. **当天记录**：首次 allowed 出现当天写入事实列；不要等 T+20 再补。
2. **不回溯改写**：后续对账/修订另起一版，保留原行。
3. **不夸大**：一条 allowed 不是「策略验证」；门禁仍要求 ≥30 个成熟唯一事件。
4. **不触发通知/执行**：本记录卡只读；不改变 `QP_SIGNALS_NOTIFY_MODE`，不接线实盘。
5. **保存查询证据**：SQL 文本、run id、决策 id、时间戳一起留在记录里，便于独立复核。
