# C4 日线 MACD 事件表 · 定义与生成记录（2026-12-10）

> 状态：**定义已锁定用于事件表生成；未用于收益计算**。
> 阶段四比较仍未执行、未冻结；本文件只记录事件定义、输入/输出哈希与事件计数，不含收益。

## 1. 定义（锁定）

| 项 | 取值 |
|---|---|
| 标的池 | 冻结的 40 ETF（`qp.signals.universe.TARGETS`） |
| 价格 | 阶段二冻结快照 `etf_master.sqlite` 的 `adj_close`（SHA-256 `2a6071…`） |
| 日历 | 阶段二 qp 日历，2020-01-02..2026-11-13，1,663 个开市日 |
| 日线窗口 | 每个决策日 T 取截至 T 的最后 **280 根**日线；至少 **65 根**才参与 |
| MACD | **12/26/9**；EMA **首值种子**（`adjust=False`），直接调用 `qp.signals.indicators.macd` |
| 金叉判定 | 前一根 `DIF <= DEA`，当前 `DIF > DEA` |
| 事件 | `(code, data_date=T)`；每个 code 每个交易日最多 1 个；`days_triggered=1` |
| 决策日 | 日线金叉当日 T（收盘后）；入场为下一交易日开盘（比较时再用，本文件不计算） |
| 风险档 | 阶段二 `risk_days.csv` 在 T 日的 `level` |
| 门 | `qp.signals.risk.gate_action(level, sector, name)`；`allowed_any = allowed_first = (gate=="allowed")` |
| 输出 | 全量触发事件表（含 blocked）；C4 候选默认取 `allowed_any=True` |

### 1.1 与周线事件的口径对齐

- 周线事件在同一个完成周内会连续多日触发；日线金叉只发生在**当日**，没有「同周后续放行」的持久化。
- 因此本表的 `allowed_any` 是**金叉当日**的风险门结果，不是「同一 ISO 周内任一天 allowed」。
  若阶段四比较要采用「同周内任一天 allowed」的周线式口径，必须在比较前另行锁定；
  本表只提供逐日 `first_level` / `gate`，可在此基础上重算。
- 事件去重与周线一致：`(code, data_date)`；日线事件不跨日重复。

### 1.2 EMA 种子说明

- 选 **首值种子**，与冻结 v1 的 `qp.signals.indicators.macd` 以及
  `radar/swing/trend_strategy.py:43` 的 `compute_macd` 一致。
- 仓库另有 **SMA 种子**实现（`QuantDinger/.../market_data_collector.py:547`，
  `INDICATOR_DEFINITIONS_CN.md`）；本表未采用。两种种子会翻转边际金叉，
  若改用 SMA 种子，必须重新生成事件表并重新锁定，不能与本表混用。

## 2. 输入

| 输入 | 值 |
|---|---|
| 快照 | `etf_master.sqlite`，SHA-256 `2a6071dccb5d6b7a0c1fe7c267e2dd5a77bbbb5e20f7a6ad94286e496aad6121` |
| 风险日表 | 阶段二 `run-20261209/risk_days.csv`，SHA-256 `53660a93b54729b7953634862256e56ce2ef7d2669d865dd96fd6357c9d4ae33` |
| 日历 | 1,663 个开市日，2020-01-02..2026-11-13 |

## 3. 输出

| 输出 | 值 |
|---|---|
| 事件表 | `/home/quant/quant-runs/phase4-profit-candidates-20261210/daily_macd_events.csv` |
| 行数 | **2,405** |
| 事件表 SHA-256 | `d6b684455db58412f6e56424e312c21fd288ac2b391ad752f12980b7d29b236f` |
| 汇总 JSON | `.../daily_macd_events_summary.json`，SHA-256 `45a113e21c168260c0640e2278066816b23bd834ab40d779c372d9408fdb5704` |
| 清单 | `.../daily_macd_events_manifest.json` |

事件表列：
`code,name,sector,data_date,first_decision_date,last_decision_date,days_triggered,signal_type,period,dif,dea,close,first_level,gate,allowed_any,allowed_first`

## 4. 事件计数

| 项 | 数量 |
|---|---:|
| 全量触发（含 blocked） | **2,405** |
| `allowed_any=True`（C4 候选默认） | **1,070** |
| `allowed_any=False` | **1,335** |
| 首次档位 `ok` / `growth_blocked` / `critical`（全量） | 929 / 223 / 1,253 |
| 其中 allowed 的档位 | `ok` 929、`growth_blocked` 141、`critical` 0 |
| 唯一 code | 40 |
| 唯一事件日期（全量） | 970 |
| allowed 唯一事件日期 | 417 |
| allowed 的 ISO 周数 | **171** |
| 重复 `(code, data_date)` | 0 |

年度事件数（全量 / allowed）：

| 年 | 全量 | allowed |
|---|---:|---:|
| 2020 | 261 | 31 |
| 2021 | 337 | 137 |
| 2022 | 346 | 4 |
| 2023 | 383 | 226 |
| 2024 | 378 | 304 |
| 2025 | 385 | 236 |
| 2026（至 11-13） | 315 | 132 |

数据质量：

- 决策日 1,663；40 code 的日槽位 66,520；
- `data_ok` 62,685；`not_listed` 3,826；`data_failed` 9；`insufficient_bars` 755（含在 `data_ok` 内）；
- 未上市标的按未上市处理，不计为缺失。

## 5. C4 候选默认口径

- C4 = 日线 MACD 金叉 + 同一 v1 宏观门，默认取 `allowed_any=True`（**1,070** 个事件），
  与 C1 的 allowed 口径一致；blocked 的 1,335 个事件保留在表中，供参考或另行定义。
- allowed 事件覆盖 171 个 ISO 周、40 个 code、7 个有样本年份（2022 年只有 4 个），
  满足阶段四「C4 ≥12 个周聚类、≥3 个有样本年份」的样本前置条件（周聚类数在比较时再按
  week cluster 口径计算）。
- 本表不计算入场/出场、收益、超额、胜率、CI、MDD；阶段四比较另行授权。

## 6. 边界

- 不改冻结 v1 的阈值/规则/40 ETF 池；不修改阶段二/三文件。
- 不提交、不 push、不部署、不发 Telegram、不写生产库、不启动 v2 shadow、不接实盘。
- 历史事件不计入 live 样本，不改变 `go-live-gate` 的 FAIL。
