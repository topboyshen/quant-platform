# 记录链影子窗口与切换 Runbook

状态（2026-11-15）：P1–P5 已上线；**P6 影子窗口 2026-11-16 ~ 11-20**；P7 受控切换未开始。
设计冻结与数据字典见 mirasim 文档 `f7744dd34a`。

## 1. 每日时间表（Mon–Fri，CST）

| 时间 | 事件 | 归属 |
|---|---|---|
| 15:30 | EOD 双写（`signals.eod`，QP_RECORD_CHAIN=1） | qp timer |
| 15:36 | 影子样本记录（`signals.shadow_record`） | qp timer |
| 15:40 / 15:50 | watchdog 终态审计 | qp timer |
| 15:48 | EOD 重试（仅 data_unavailable 且零信号） | qp timer |
| 15:55 | 记录链快照（`signals.chain_snapshot`，含 compare） | qp timer |
| 16:05 | 对账自动化（`qp-chain-shadow-check-20261116`） | mirasim 自动化 |
| 16:12 | 5 日窗口表（`signals.chain_window`） | qp timer |
| 16:15 / 16:45 | 影子结果（`signals.shadow_outcomes`） | qp timer |
| 16:30 | 指数收盘 | qp timer |
| 17:40 | 日报合并投递（`daily-combined`） | qp timer |
| 17:50 | M4 不变量验收（A1–A10） | qp timer |

## 2. 每日核对命令

```bash
# 窗口表（FAIL 时退出码 1；IN_PROGRESS/待运行退出码 0）
sudo -u qp bash -c 'set -a; . /etc/qp/qp.env; set +a; \
  /opt/qp/current/venv/bin/qp chain window --markdown'

# 当日快照与对账
sudo -u qp bash -c 'set -a; . /etc/qp/qp.env; set +a; \
  /opt/qp/current/venv/bin/qp chain compare --date YYYY-MM-DD'

# 绩效归因（20 日成熟结果；只读查询）
sudo -u qp bash -c 'set -a; . /etc/qp/qp.env; set +a; \
  /opt/qp/current/venv/bin/qp chain attribution --horizon 20 --markdown'
```

每周一 08:30 `qp-signals-attribution.timer` 会运行
`signals.attribution_weekly`：只读计算六维归因，按 ISO 周写入一条
`attribution-weekly:<year>-W<week>` outbox（live 模式发 Telegram，shadow 模式只落库）。
同一周重复运行只入队一次。Telegram 简报显示过去七个完整自然日的信号检查、拦截、放行和采集情况。
实盘评估进度沿用上线门禁。风控复盘使用同一周到期且已有可用结果的 20 日模拟记录，另列待核对或缺失的结果。
截至周末已可见的各持有期入场信息冲突时，该条结果待核对，不计入模拟收益。只有短期结果的仍算缺少 20 日结果。
详细绩效可在「信号 → 策略对比」查看，逐条模拟结果可在「信号 → 影子样本」查看。

PASS 条件：当天 EOD run 已到终态（`success`/`partial` 且 `finished_at` 非空）、快照 `status=complete`、
五项漏斗计数与 `target_decision` 一致、`loss` 三项为 0；未到 16:12 的当天显示“待运行/进行中”，
不提前给 PASS/FAIL。5 个计划交易日全部评估后才给最终结论；窗口未满 5 日时 `verdict=IN_PROGRESS`，
页面显示“已通过 x/5 个计划交易日”。`engineeringLoss` 非零即 FAIL，先定位再补证。

### PR #166 升级兼容检查

新版快照写入 `eod_run_ids`。旧版 `qp-chain.v1` 快照没有这一字段时，读取端只对
摘要、业务日、截止时刻、版本及批次相符的完整快照恢复身份。所有标的都必须有匹配的
`funnel/checked` 明细、原生决策 UID 和原始运行引用，且发布时只能证明一次定时尝试。
原始快照和摘要保持不变。发布前已经出现多次尝试或凭据缺失时，对账保留
`snapshot_identity` 差异。不得用相同的漏斗数量或后来一次补跑替它通过。

迁移 `0019` 保留按来源决策唯一的约束，移除影子样本按日期和代码唯一的约束。
同日再次触发时，旧样本和结算记录保留供审计，汇总、列表、采集和窗口按当时有效的
定时尝试取数。旧样本若没有运行号，必须能通过源决策外键确认身份。
升级演练时先核对迁移版本和旧样本数量，再验证同日重试后的有效样本与旧结算隔离。
存在同日同代码的多条历史时，降级会拒绝恢复原唯一约束，避免丢失审计数据。
旧写入器依赖旧唯一约束，不能直接与升级后的表结构混用。

规则影子若由离线补录先写入，定时作业仅在原始行情诊断与存储精度核对一致时补齐风控和运行号。
冲突返回 `rule_shadow_evidence_conflict`，上游尝试已被取代时返回 `superseded_eod`。
两种情况均撤回本批写入，保留已有证据。

### 影子结算与决策显示复核（迁移 `0020`）

`0020` 只替换 `signals.shadow_outcome` 的状态约束，不执行补采或历史更新。
升级时先验证旧记录保持不变，再检查新写入。价格口径冲突或排队无法确认时，
`uncertain` 的原因必须包含非空白字符，毛收益、净收益、基准收益和超额收益全部为空。
这类行计入已记录期限，不能作为成交或可执行收益。存在这类证据时降级会中止，
应保留记录和新约束。既有结果不会被重复采集覆盖。

核对两次定时任务的 `ops.job_run.result`。从有效定时决策开始，按交易日历逐个计算
1、3、5、10、20 个交易日的期限，`coverage.expected = recorded + missing`。
`coverage.uncertain` 是已记录期限中的不确定项。`coverage.oldest_missing_date`
是最早缺失的到期日。若 `coverage.unrecorded_samples` 大于零，先按
`coverage.unrecorded_decision_ids`（最多 100 条）核对上游 `signals.shadow_record`。
缺少影子样本的已到期期限也计入缺口。结果采集不会代建样本或改写旧记录。

每个样本只核对决策日之后至第 20 个交易日或采集截止日的日历，以较早者为准。
窗口内缺少必要的日历记录时，任务汇总数量为 `null`，该样本显示“日历待核”。
其余可确认的样本继续结算，状态不受分页影响。默认每轮最多处理 500 个样本，
优先为最新交易日到期的样本预留至多一半额度，剩余额度按交易日轮转处理积压。

标的和基准均按实际需要的日期尝试备用源。同一样本的不同期限共用入场日和入场价，
按参考价的存储精度比较：参考价正好是 0.01 元的整数倍时，按 0.01 半入比较；
参考价带厘位（0.001）时按 0.0001 比较。腾讯 qfq 会把最新交易日的复权价按分
取整，等新交易日出现后再以厘位重发同一根日线；0.001 的重发修订不是价格口径
冲突。2026-12-04 至 12-10 的 510050 样本即此情况：15:30 存下的参考价是
2.8900，结算时同一决策日收盘已重发为 2.891/2.887/2.891/2.892，按 0.01
比较均落在 2.89。只有按该精度仍不相等时才记 `reference_close_mismatch`。
各行情源独立计算，不能拼接不同来源的入场价和退出价。
全部标的源失效时查看 `failures[].attempts`。行情滞后、历史过短、无效报价或
入场证据冲突时查看 `data_gaps`，受影响期限留待重试。只有至少两个来源的有效
行情均跨过该日且一致缺少该日记录，才沿用内部缺行情的未成交判断。
即使基准可用，样本失败或仍有到期缺口都导致任务失败，命令行返回非零。
成功样本会保留。逐样本排查可查 `failures` 中的样本编号、失败阶段和异常类型。
再次运行只写缺失期限，不补造收益。

总览会识别旧任务中外层成功但内部失败的记录，保留旧记录原值。
连续两次定时失败复用 `job_consecutive:signals.shadow_outcomes` 运维告警，
同一通知模式下，每对定时运行编号只提醒一次，旧版按小时入队的同一对也计入去重。
手工补跑成功后仍等待定时任务确认恢复。新的定时失败构成新组合时，即使在同一小时也会提醒。
影子样本本身不产生交易通知，
正式验收 A7 和正式收益的统计范围不变。

决策列表、ETF 研究池与收益归因的风控分组只在数据完整且信号触发时展示放行或拦截。
未触发或数据失败显示不适用，证据不全时不推断放行。风险筛选在分页前生效。
列表与详情只对已准入的放行样本检查结算证据。主周期记录完全缺失，或到期日过后
仍只有待成熟占位时提示缺证。到期日当天留给采集，不能用早先尝试的结果替代。
列表和详情按 `snapshot_id` 绑定同一次发布。详情的 `selected` 返回所选尝试的最新有效
结算状态，历史修订仍可核查。同一决策重新发布后，不得用新运行的证据替换旧快照。
历史影子记录即使留有收益值，若解释标为价格口径冲突或 `computed=false`，页面不显示收益。
审计历史原样保留，不能按原始二值风险标记单独计算放行数。

## 3. 验收矩阵

| 分支 | 隔离证据（CI，Linux） | 自然运行状态 |
|---|---|---|
| 身份唯一 / 重试不增决策 | `test_register_run_materialises_only_allowed`、`test_retry_appends_attempts_not_decisions`、`test_register_run_is_idempotent_across_sessions` | 待 11-16 起观察 |
| 多持有期同身份 | `test_register_run_materialises_only_allowed`（5 个 horizon 同一 uid） | 待观察 |
| 部分失败批次 | 历史 4 条 `run_incomplete`；`test_history_import...` 的 partial 日 | 历史已覆盖，自然待 |
| 风险拦截 | 历史 10 条 `risk_blocked` + 影子样本页 | 历史已覆盖，自然待 |
| 未成交 / 到期未采集 | `test_expired_reconciliation_appends_revision`、`test_due_queue_skips...` | 自然未覆盖 |
| 归属未知（UNKNOWN） | `test_snapshot_flags_unknown_attribution` | 自然未覆盖（当前全部 confirmed） |
| 规则 / 标的池切换 | `test_snapshot_ignores_other_policy_versions`、`test_universe_version_follows_trade_date` | 自然未覆盖 |
| 快照重放 / digest 稳定 | `test_snapshot_build_buckets_and_replay` | 待观察 |
| 历史导入幂等 / 原业务日期 | `test_history_import_dry_run_then_apply_is_idempotent` + migration `0013` | 已完成（4,860 行回填） |
| 并发写入 | 以跨 session 重复写入覆盖；无真实多线程压测 | 自然未覆盖 |

自然期间未出现的分支，在切换申请里按“隔离回归已覆盖、自然运行未覆盖”标注，不得写成已验证。

## 4. P7 受控切换清单

**读取开关（已实现，默认关）**：`/etc/qp/qp.env` 设 `QP_CHAIN_READS=1` 并重启 `qp-api`，ETF 研究池改为读当日记录链快照（响应 `source=chain`，页面顶部提示快照 id/状态）；该日无快照时默认回退旧表，响应标记 `source=legacy_fallback`、`fallback=true`、`stale_or_fallback=true`，页面显示警告。设 `QP_CHAIN_READS_FALLBACK=0` 可恢复严格空列表（`source=chain`、`snapshot=null`）。收盘字段记录链不存储，显示为 `—`；信号列改用触发数。回退：置 `0` 重启，无需数据回滚。开关只在下列条件全部满足后打开。

1. 窗口 5/5 PASS（`qp chain window` 退出码 0，`days_pass == days_total`）。
2. 冻结精确镜像：release、`RELEASE_SHA`、`QP_RECORD_CHAIN`、资格/统计策略版本、标的池版本。
3. ETF 研究池页签改为读快照（`/api/signals/chain/*`），旧 `target_decision` 读取降级为兼容视图；保留 `signal_compare` 历史口径对照。
4. 写集只增不改：不回填、不重算历史收益、不恢复旧生产者。
5. 回退：切回旧读取入口（页面配置），新增记录保留供调查；不做数据回滚。
6. 切换后首个交易日核对：页面/API/窗口表同一快照计数一致。

## 5. 边界与说明（截至 2026-11-15）

- 历史 1,160 条决策的尝试已按 `target_decision.run_id → eod_run` 回填（`engine_version=legacy.v0`，`source_decision_id` 指向源行）；旧系统没有更细的执行时间，`started_at/completed_at` 取对应 run。
- `input_evidence_sha256` 为决策输入的稳定摘要（run|日期|代码|数据状态|触发数|信号数|收盘），native 与历史导入写入，migration `0014` 回填；可用同一表达式在 SQL 重算核对。
- `chain_evidence_link` 已接线：`register_run` 为每条 native 决策写一条 `sidecar_kind=db_row` 的证据链接，`sidecar_path=signals.target_decision:run=<id>:code=<code>`；`expected_sha256` 取决策输入摘要，`observed_sha256` 从 `target_decision` 行重算。行存在且一致为 `db_state=present / sidecar_state=verified`，行缺失为 `missing / pending`，字段变化为 `present / failed`。该表只增不改；同一决策重跑不会重复插入。
- 外部副档（非数据库行）仍预留：未来接入时新增 `sidecar_kind` 与路径，不改现有 `db_row` 语义。详情 API `/api/signals/chain/decision/{uid}` 与页面抽屉展示证据链接。
- 详情 API 只在**单条决策**上按 `db_row` 证据只读展开 legacy `target_decision` / `trend_signal`，返回 `legacy_evidence`（`source=legacy_target_decision`、`chain_native=false`、`verified` 取证据状态）；快照和列表不加载明细，主链保持轻量。证据行缺失时返回 `available=false` 和原因，不伪造信号。
- 日报链路已按需求删除，方案中的“日报读同一快照”不再适用；窗口表与页面承担展示。
- P6 影子窗口（11-16 ~ 11-20）与 P7 切读仍未完成，切换条件见 §3/§4。

## 6. v2 规则影子（M13，2026-11-15）

离线回测显示当前周线 MACD 无稳定 edge，2 倍量日线突破（R4b）是唯一在非 2024 年份为正的规则。
v2 先以影子方式并行，**不改变实盘决策与通知**。

- 规则：`qp-swing.v2` = 收盘上穿 MA60，成交量 ≥ 2× 20 日均量；同标的 5 个交易日内只记一次。
- 表：`signals.rule_shadow_signal` / `rule_shadow_outcome`（migration `0015`），与 `target_decision`、记录链、通知完全隔离。
- 交易日 15:37 运行 `signals.rule_shadow`。16:00 核对当日收盘批次，已完整扫描则记录 `already_covered` 与首轮任务编号，否则重新扫描一次。16:17 运行 `signals.rule_shadow_outcomes`。
- 手工运行 `qp signals rule-shadow --date YYYY-MM-DD` 或使用 `--since YYYY-MM-DD --until YYYY-MM-DD` 回填。两种方式都要求最近 61 个开市日的行情完整，写入独立的 `qp-swing.v2.replay`，与自动样本分开计算冷却期。旧样本保持原版本。
- `qp signals rule-shadow --outcomes` 结算定时样本，追加 `--replay` 只结算手工回放。若不同期限的入场事实矛盾，暂停写入冲突结果并记录 `target_entry_conflict`。
- 页面：信号 → 规则影子；API `/api/signals/rule-shadow`。
- 晋级：成熟样本 ≥30、5/10 日超额中位数为正、胜率 >50%，且 2024-09-24 类事件单独标注后仍为正；不达标淘汰，不直接上 live。

### 限期观察

从 2026-12-23 到 2027-01-06 共 10 个交易日。每天上海时间 17:00 后用只读快照核验，异常时报告具体日期、任务、标的和原因。到期汇总后给出去留建议，不自动改变实盘、删除样本或延长观察。

```bash
cd /
sudo -u qp /opt/qp/current/venv/bin/python -I -B -m qp.signals.rule_shadow_review \
  --start 2026-12-23 --end 2027-01-06
```

- 每个交易日须有当日定时收盘批次，40 只 ETF 均可计算。首源行情过期、历史不足或量无效时逐源重试，使用同一来源的完整序列。覆盖不足撤回当批写入，记录 `rule_shadow_incomplete_coverage`。完整检查且 `triggered=0` 属于正常结果。
- 单独统计首轮异常后恢复的日期。新样本按 `generation_job_id` 和 `eod_run_id` 核对，排除手工录入、历史回填与补绑。结算按实际交易日检查 T+1/3/5/10/20，缺报价的到期窗口保持待采，已有结果保持不变。
- `issues` 表示存在异常，命令退出码为 1。`pending` 表示尚未到期且未发现异常，`healthy` 表示观察期的运行检查通过。首日样本的 T+10 最早在 2027-01-07 到期，期内仅评估运行质量与实际触发情况，未成熟与未成交均不计入收益样本。
