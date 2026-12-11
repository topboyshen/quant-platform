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

- 沿 `chain_attempt.run_id` 核对原生、归属已确认的 `timer` 批次。对同一决策优先取
  已成功的尝试，同级取最近完成的一次。只接受 `legacy_run_id IS NULL`、
  `status='success'`、`failed_count=0`，手工补跑和历史导入均排除。
- 要求该尝试在冻结资格规则下为 `eligible`，且有触发、风控获准、
  `target_decision.decision_state='allowed'` 和 `raw_trigger_count>0`。
- 门禁和归因共用 `qp/signals/chain_read.py`。按截止日先选该尝试可见的最新
  `chain_outcome` 修订，再判断是否已成交、已成熟、净收益和超额都有效。
  最新修订撤销时，禁止退回旧收益或旧 `decision_outcome`。
  缺少 `source_attempt_id` 的原生成交不能证明归属，列为未核实。
  已知预计到期日与实际退出日冲突的成交同样排除。
- 采集原生成交时，按当时的 qp 开市日历把决策后的首个开市日和第 N 个开市日
  记入修订的 `source_ref`。成交的入场日和退出日必须分别与两端一致。
  旧修订缺少该字段时，只能用同一尝试已保存的 T+1 和 T+N 待到期记录核实。
  证据不全的成交列为未核实，后补交易日不会改写旧报告。详见
  [PR 166 回归验收记录](P1-PR166-2026-12-11.md)。
- **事件去重**：同一 `(code, signal_type, detail.data_date)` 的日度重复决策合并为
  一个事件；取该事件最早一笔已成交的 T+20 结果。周线 MACD 连续 5 天触发不会
  被算成 5 笔独立样本。缺少信号类型、信号日期晚于决策日、明细与触发数量不符时，
  该笔记录列为未核实，不能补足 30 个事件的门槛。
- 净收益/超额已包含费用和滑点；未成交、未到期、价格口径冲突都不计入。

## 3. 门禁条件

| 检查 | 条件 | 阈值 |
|---|---|---|
| `G1_eod_healthy` | 最新自然 EOD 已结束、来源已核实、为 `success` 且 `failed_count=0`。目标数、实际评估数、可核对的决策数与冻结标的池一致 | 必须 |
| `G2_acceptance` | 当天上海时间 17:50 的定时验收成功，`ok=true`，`A1_run` 对应 G1 的日期与运行 ID，质量为 `natural` 或有自动投递凭据的 `retry_recovered` | 必须 |
| `G3_macro_data` | 同一自然 EOD 的风控快照中，VIX、US10Y、原油至少一项有有效数值，已有的观测和可用时间不晚于风控决策 | 必须 |
| `G4_outcome_freshness` | 最近有效 T+20 退出距复盘日 0 至 14 个自然日，无逾期未采集、未核实或可能已到期却缺少日期的事件 | 14 天 |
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
- `--as-of YYYY-MM-DD` 默认取上海当天。复盘截止于指定日的次日零点之前。
  同时检查业务日期、运行完成时间、资格评估时间、结果评估日、退出日及修订写入时间。
  跨午夜后才完成的运行不能提前用于证明成功。后续更正不会改写更正之前的结论。
- JSON 的 `sample.event_evidence` 可逐事件查到决策、运行、尝试、修订和状态。
  `latest_exit_date` 衡量结果覆盖到哪一天，`latest_collected_at` 记录所选有效结果
  最近的采集时刻。补采旧价格不会刷新退出日。
- `due_events` 按已知预计到期日统计，缺少预计日的结果用实际退出日。
  到期日当天仍允许采集，次日起仍待采集或已标记逾期的事件进入 `overdue_events`。
  没有可证日期的事件单列为 `unknown_maturity_events`，不推算节假日。
  其中从决策日起已过至少 20 个自然日的待采集事件可能已经到期，
  单列为 `unresolved_maturity_events` 并阻断 G4。这里用自然日判断最早可能到期的下界，
  实际到期日仍由交易日历决定。
  `pending_events` 含逾期未采集，`invalid_events` 单列未成交或已撤销的结果。
- 手工和 API 触发的 EOD 记入独立手工批次。定时重试只重试当日定时首跑留下的
  数据缺口。手工验收不替代定时验收，缺少对应运行证据的旧验收无法通过 G2。
  对旧版缺少来源标记的运行，若截止时可见的 EOD 作业结果以 `run_id` 证实由手工或 API
  触发，即使写入定时批次也要排除。A6 只接受定时运行可解释的共享信号，按标的、
  信号类型、周期和数据日核对。
- 未启用记录链时，日报读取交易证据完整的原始结果。后续历史导入不会抹掉原日报，
  已有原生尝试或后续撤销的标的不能退回原成交。判断范围限于当时可见的同一次运行和标的。
  后续对账若重新确认成交，只有属于该次尝试、日期符合原始交易日历的最新有效修订才可
  恢复计数。撤销期间的历史日报仍保持排除。
- 日报、日终验收和积压统计均按每天最后一次定时尝试取数。日报与合并报告都保留
  `attempts.latest.run_id`。回执若指向其他尝试，A8 失败。旧版无批次字段的回执只有
  在当日仅有一次运行时才可按日期归属。G2 还核对验收作业 ID 和结果生成时间，
  防止事后重评替换原始验收。自动重发需有定时来源、成功消息编号和按时送达的回执。
- 只设置风险等级的覆盖文件不能提供 G3 所需的宏观数据。若现场刷新，
  `decision_at` 记录应用风险规则的时刻，刷新期间收到的有效数据可以参加判断。

## 5. 历史示例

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
| 自然 EOD 及其成功重试 | 满足第 2 节全部条件，且有成熟 T+20 结果 | 是 |
| 手工补跑或归属不明 | `chain_batch.source='manual'` 或缺少可核实的记录链 | 否 |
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

- 在隔离测试库运行 `python -m pytest -q tests/test_go_live_gate.py tests/test_attribution_weekly.py`。
  覆盖完整 20 个模拟交易日、跨午夜、长假、重试、缺失来源、采集延迟、价格更正、
  负超额、事件去重和验收失败。测试中的通过样本仅用于验证程序逻辑。
