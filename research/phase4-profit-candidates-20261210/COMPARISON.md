# 阶段四 · 候选规则比较说明（草案）

> 当前实验为 `phase4.first-decision.v2`，尚未重算历史收益。下列计数来自阶段二归档。
> 2026-12-10 的 `RESULTS-phase4-20261210.md` 和 `RESULTS-net-income-20261210.md`
> 保留旧口径，不能作为本版 C3 或多重检验的结果。
> 本文件仍是候选口径说明；不修改阶段二/三任何文件；阶段三协议 SHA-256 仍为
> `f2e10d91fec654d1fee3baa2cd0d2d0706627437e6e528ee6ff1ae57613989ce`。
> 结果属同数据后验探索；未授权 v2 shadow / 上线。

## 1. 问题

在同一段长历史（2020-01-02..2026-11-13）上，4 个事先限定的候选规则里，
有没有一个**扣完成本后的绝对净收益稳定为正**？

- 只产生 **v2 假设**，不回答能不能上线、不接实盘、不启动 shadow。
- 主指标改为绝对净收益；相对 510300 超额降为辅助。
- 4 个候选写死；跑完不得新增、不得替换。

## 2. 主指标

- **主指标**：T+20 周聚类的**平均净收益 `A`** 与**中位净收益 `A_med`**（扣成本）。
- **辅助**：相对 510300 的超额 `E` / `E_med`、净收益胜率、平均事件 MDD（只报告）。
- 超额不再作为主判定；MDD 不进入判定。

## 3. 4 个候选（写死）

| ID | 规则 | 事件来源 | 事件数 | 决策日 |
|---|---|---|---:|---|
| **C1** | v1 全部 `allowed_any=True` 事件（基线） | 阶段二 `events.csv` | **281** | 首次 allowed 决策日 |
| **C2** | 首次档位为 `critical`、同一周内回落后被放行 | C1 子集 | **44**（T+20 成熟 43） | 首次 allowed 决策日 |
| **C3** | 首次触发即被拦截、`allowed_first=False` 的周线 MACD 事件 | 阶段二 `events.csv` | **305**（541 − 236） | `first_decision_date` |
| **C4** | 换触发：日线 MACD 金叉（同 v1 宏观门） | 已生成，见 `C4-DEFINITION.md` | 全量 2,405 / allowed 1,070 | 日线金叉当日（已锁定） |

### 3.1 C3 决策日字段

已核对 `events.csv` 字段含义，**无待确认项**：

- `data_date` 是周线柱标签；`first_decision_date` 是事件首次触发的决策日。
- 阶段二生成逻辑：`research/phase2-longhistory-20261209/replay.py:584`，
  `first_decision_date` 取事件第一行的 `decision_date`。
- 样例：510300 `data_date=2019-12-27`、`first_decision_date=2020-01-02`；
  512010 `data_date=2021-05-21`、`first_decision_date=2021-05-21`、`allowed_dates=2021-05-27`。
- 68 个事件的 `first_decision_date` 与 `data_date` 不同；C3 必须用 `first_decision_date`，
  不能用 `data_date`。
- C3 只看首次触发当日是否被拦截。后续放行不会删除或更改已发生的 C3 决策。
  复用阶段三计算时，将首次决策日填入候选自身的 `allowed_dates` 作为反事实入场锚点，原表不变。
- 旧 C3 用事后才能确定的 `allowed_any=False` 筛选 260 个事件。新版仅在
  `meta.weekly_protocol.historical_C3` 报告其定义和数量，不参与收益计算、Holm 检验或晋级。
- 三候选入口和四候选入口共享周线候选定义，分别保留三项、四项检验家族。
  四候选输出默认改为 `phase4_comparison_first_decision_v2.json`，两个入口都拒绝覆盖已有文件。

### 3.2 C4 日线 MACD 定义

**现有代码里有 MACD 指标原语，但没有冻结的日线 MACD 事件规则。**
**定义已锁定并生成事件表：见 `C4-DEFINITION.md`；全量 2,405（allowed 1,070 / blocked 1,335）。**

可引用的出处：

- `app/backend/qp/signals/indicators.py:45`：`macd(closes, fast=12, slow=26, signal=9)`，
  EMA 首值种子（`adjust=False`）；`:102` 的 `weekly_golden_cross` 只用于完成周线。
- `signals/trading-radar/radar/swing/trend_strategy.py:43`：`compute_macd`
  用 `ewm(span, adjust=False)`（首值种子）；`:53` 的 `_is_golden_cross` 判定
  「前一根 DIF≤DEA，当前 DIF>DEA」；`:287` 只把它用于周线。
- `signals/trading-radar/QuantDinger/backend_api_python/app/services/backtest.py:2692`：
  通用 MACD(12,26,9)，`ewm(adjust=False)`。
- `signals/trading-radar/QuantDinger/backend_api_python/app/services/market_data_collector.py:547`：
  MACD(12,26,9)，但 EMA 用 **SMA 种子**；`docs/INDICATOR_DEFINITIONS_CN.md` 也按 SMA 种子记录。

因此 C4 在算收益前必须锁定：

1. 参数：12/26/9（与现有实现一致）；
2. EMA 种子：首值种子还是 SMA 种子（仓库两种都有，会翻转边际金叉）；
3. 日线口径：快照 `adj_close`；窗口/暖机根数（建议与生产一致约 280 根，待锁定）；
4. 金叉判定：前一根 DIF≤DEA 且当前 DIF>DEA；
5. 事件去重：`(code, 日线金叉日期)`，每日最多 1 个；与周线事件按
   `(code, 决策日所在 ISO 周)` 对齐重叠；
6. 决策日：日线金叉当日收盘后；入场为下一交易日开盘；
7. 已另行生成 `daily_macd_events.csv`：2,405 行，SHA-256 `d6b684…`；
   全量触发 2,405、allowed 1,070、blocked 1,335；C4 候选默认取 `allowed_any=True`（1,070），
   blocked 保留。事件表路径见 `C4-DEFINITION.md`。

`signal_days.csv` 已核对：2,422 行，全部是 `weekly_macd_golden_cross`，没有日线 MACD 事件。

### 3.3 重叠报告

- 按原始事件键 `(code, data_date)`，C2 ⊂ C1（44 个事件）。C1 和 C3 重叠 45 个事件，
  其中 44 个也属于 C2。C3 在首次拦截日决策，C1/C2 等到首次放行日才决策。
  不同决策日可能落在不同 ISO 周，按周统计的重叠数与按原始事件键统计的数量可能不同。
- C4 可能与 C1/C2/C3 重叠；C4 事件表生成后，按
  `(code, 决策日 ISO 年-周)` 计算两两重叠事件数。
- 每个候选单独统计；另给 4×4 重叠矩阵（上三角），不把重叠事件合并成新候选。

## 4. 沿用阶段三口径

直接引用 `research/phase3-quality-20261210/PROTOCOL.md` §5 与 §4.3，不复制改写：

- 入场 = 决策日的下一个交易日开盘；出场 = 入场日算第 1 天，第 H 个交易日收盘；
  H ∈ {5,10,20}，主判定 **T+20**。
- 价格：快照 `adj`（SHA-256 `2a6071dccb5d6b7a0c1fe7c267e2dd5a77bbbb5e20f7a6ad94286e496aad6121`）。
- 成本：佣金 0.03%（最低 5 元）+ 滑点 0.05%；双倍成本 0.06%（最低 10 元）+ 0.10%；
  印花税 0；名义本金 1,000,000；一手 100 份。
- 统计单位：周聚类（按**决策日**所在 ISO 周，同周等权）为主；`nonoverlap_20`、`episode` 为辅助。
- Bootstrap：周聚类 block bootstrap，10,000 次，seed `20261210`；双侧 p 对「平均净收益 = 0」。
- 缺失/未到期：按 horizon 单独标记，不当 0；512010@2021-05-21 的 T+20 按缺失单列。
- 阶段四主指标只需要标的自身的净收益。若仅基准缺价，已知净收益仍计入成熟样本和周聚类，
  相对超额留空，另报 `n_missing_benchmark`。没有有效周样本时收益与金额留空。
  不足两个周样本时 p 值留空，该候选不能晋级，Holm 校正仍使用原检验家族的大小。

**各候选的决策日**：

- C1/C2：首次 **allowed** 决策日（阶段三 §4.3）；
- C3：`first_decision_date`（首次触发日）；
- C4：日线金叉当日（待锁定）。

## 5. 「值得做成 v2 假设」的标准（探索标准，非上线标准）

一个候选同时满足以下全部，才算「值得作为 v2 假设」：

1. T+20 周聚类 `A > 0` 且 `A_med > 0`；双倍成本下仍都 > 0。
2. 样本：C1 ≥30 个周聚类；C2/C3/C4 ≥12 个周聚类；且至少 3 个有样本年份。
3. 留掉任意一年后，平均净收益不翻负。
4. 多重检验：4 个候选作为一个家族，对「平均净收益 = 0」的 bootstrap 双侧 p
   做 Holm 校正，α=0.05。
5. 不满足 → 写「不值得作为 v2 假设」；不得放宽标准、不得事后改家族或阈值。

C4 必须与其余 3 个候选在同一家族中比较；若 C4 事件表/定义未锁定，则**整个比较不执行**，
不能把 C4 删掉后用 3 个候选跑。

## 6. 赚钱尺度（每个候选都报）

- **每年不重叠的机会次数**：用 `nonoverlap_20` 计数（主）；`episode` 计数作辅助。
  报告逐年次数与有样本年份的中位数。
- **单次金额**：`中位净收益 × 300,000`（按 30 万本金、单标的满仓折算）。
- **满仓容量与复利**：按入场日、代码、事件日期排序。缺入场价的交易无法建仓，跳过。
  能建仓的首笔交易占用资金到第 20 个交易日收盘。若此后缺少退出价，仍然跳过重叠的入场，
  在 `capacity.n_unpriced_selected` 中计数，受影响年份和包含该年的整段复利及金额留空。
  这项模拟与按标的统计的 `nonoverlap_20` 分开展示。
- **对照**：家庭月开支约 **30,000 元**。
- 口径限制：单次、单标的、满仓；不考虑并发、资金分配、复利、滑点变化；
  不是收益预测。
- 若 4 个候选都不达标，结论写：
  **「周线 MACD + ETF 这条路本身撑不起覆盖开支的目标。」**

## 7. 后验披露

4 个候选是在看过阶段二计数和阶段三质量结果之后选的；尤其 C2 在阶段三已经看到
T+20 中位净收益 **+1.49%**（阶段三已公布数字，本文件不重新计算）。这是同数据上的探索，
不是盲测。任何正向结果都必须再经独立样本（2027 live 或未用过的留出期）确认，
才能作为 v2 shadow 依据。

## 8. 边界

- 不改冻结 v1 的阈值（VIX 17.5 / US10Y 4.55 / 原油 88.5）、规则和 40 ETF 池。
- 不提交、不 push、不部署、不发 Telegram、不写生产库、不启动 v2 shadow、不接实盘资金。
- 历史结果不计入 live 样本，不改变 `go-live-gate` 的 FAIL。
- 本版只更新研究规则和可复现测试。保留阶段二、三冻结材料和既有结果文件。

## 9. 执行前锁定清单

- [x] C4 参数、EMA 种子、日线窗口、金叉判定、事件去重、决策日、重叠口径（§3.2，见 `C4-DEFINITION.md`）。
- [x] C4 `daily_macd_events.csv` 已生成：2,405 行，SHA-256 `d6b684…`；allowed 1,070。
- [x] C3 已确认使用 `first_decision_date`；无待确认。
- [x] C1/C2 周聚类使用首次 allowed 决策日；C3 使用 `first_decision_date`。
- [x] 赚钱尺度采用 `nonoverlap_20` 为主、`episode` 为辅。
- [ ] 另存新版历史收益结果，核对首次拦截、后续放行和事后切片的事件数量。
