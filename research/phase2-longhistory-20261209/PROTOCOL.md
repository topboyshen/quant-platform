# 阶段二 · 轨道 A/B 长历史只读回放协议（预注册草案 v1）

> 状态：**草案，未经用户授权不执行全历史回放**。本文件在跑出任何 A/B 结果之前锁定口径；
> 用户点头后先记录本文件 SHA-256，再执行 `fetch → validate → run`。
> 上一阶段收口的是工程与管道；本阶段只回答「冻结的 v1 到底能不能攒够样本」。

## 0. 一句话

用 2020-01-02..2026-11-13 可得的历史日线，按**冻结 v1 规则**逐日回放 40 只 ETF 的
周线 MACD 触发与宏观风控档位，统计「窗口打开频率 × 非成长触发」的独立事件频率，
并用 T+20 事后结果做**反事实**描述；不改阈值、不改池、不接实盘。

## 1. 不做什么

- 不改 v1 阈值、规则、40 ETF 池；日线放量保持关闭（`DAILY_BREAKOUT_ENABLED=False`）。
- 不部署、不 push、不发 Telegram、不连实盘、不写生产库。
- 回放、反事实、shadow 都不计入正式 live 样本，不改变 `go-live-gate` 的 FAIL 结论。
- 不把「历史上曾经 allowed」解读为「策略已验证」；门禁仍以 live allowed + 成熟 T+20 为准。

## 2. 数据源与冻结

| 用途 | 来源 | 冻结值 | 说明 |
|---|---|---|---|
| ETF 日线（主，生产同源） | Eastmoney `push2his`，`klt=101`，`fqt=1`（前复权） | 40 只必须齐全；逐 code 落缓存并记 SHA-256 | 与生产 EOD 首选源、首选复权口径相同 |
| ETF 日线（冻结兜底/反事实） | `/home/quant/quant-runs/etf-training-20261124/inputs/etf_master.sqlite` | SHA-256 `2a6071dccb5d6b7a0c1fe7c267e2dd5a77bbbb5e20f7a6ad94286e496aad6121` | 40 codes，`bar` 与 `adjust_factor` 各 94,400 行；`adj_*` 为总收益调整。qfq 未齐时用它跑主回放；T+20 反事实收益也用它 |
| ETF 日线（口径核验） | Eastmoney `fqt=0`（不复权）+ 快照 raw | 尽力逐 code 落缓存并记 SHA-256；至少 20 只跨板块样本 | 2026-12-09 已核对 23 只：raw 在快照与 Eastmoney 之间 **逐日完全一致**，差异只来自复权方法 |
| 宏观（主） | Yahoo chart 日线 `^VIX` / `^TNX` / `CL=F`，`range=15y` | 运行时落缓存并记 SHA-256 | 与生产 `FetchRiskValues` 同源 |
| 宏观（核验） | FRED `VIXCLS` / `DGS10` / `DCOILWTICO` | 运行时落缓存并记 SHA-256 | 独立官方日值，用于档位一致性核对 |
| 交易日历 | 快照 `calendar` 表（origin=qp），`is_open=1` | 随快照冻结 | 2020-01-02..2026-11-13 共 **1,663** 个开市日 |
| 规则代码 | `qp.signals.indicators.weekly_golden_cross`、`qp.signals.risk.gate_action`、`qp.signals.macro.evaluate_risk` | 以执行时仓库提交为准，记录 `git rev-parse HEAD` | 直接 import，不复制、不改写 |

口径选择（在跑结果前锁定）：

- 若 Eastmoney qfq 40 只齐全 → 主回放用 qfq（生产同源）。
- 若限流导致 qfq 不齐 → 主回放退回快照 `adj`（40 只齐全、冻结可复现），并用已取得的 qfq 样本量化
  「复权方法」差异。2026-12-09 的 23 只样本显示：raw 数据完全一致，qfq 与 adj 的事件集合
  相差 **9 减 14 增**（2020–2026，23 只合计），集中在分红较多的 8 只。该差异作为 B 轨道结果单列，
  不作为停止条件。

已知限制：

- 快照 meta 标注 `production_gate=blocked: official adjustment factors/point-in-time universe not yet reconciled`。
  它只用于本研究，不用于生产门禁结论。
- 40 ETF 池是 2026-11-12 冻结的**当期池**；历史上部分 ETF 尚未上市。回放是「用今天的池子回看历史」，
  存在幸存者/成分偏差。
- 快照复权是总收益指数，不是生产 Eastmoney qfq。MACD 对价格序列的**乘法缩放不变**，
  两者理论上应给出相同交叉；仍以 Eastmoney qfq 交叉核验。

## 3. 时钟与可见性（防止前视）

- 决策时点：T 日 **15:30 CST**（EOD）。
- **VIX / US10Y**：15:30 CST 时美股未开盘，生产 `regularMarketPrice` 等于 T 之前最后一个美国交易日的收盘。
  回放取严格早于 T 的最后一条日线。已用 2026-11-09..11-12 的生产 fixture 逐日核对：
  VIX/US10Y 与 `risk_snapshot` 一致到小数点后 3 位。
- **原油**：生产在 15:30 CST 拿到的是 WTI 期货亚洲时段盘中价（期货近 24 小时交易），日线无法精确复原。
  - 主口径：T 之前最后一条 `CL=F` 收盘（因果、保守）。
  - 敏感性：T 日 `CL=F` 开盘（07:00 CST 已可见）。
  - 若两值位于 88.5 阈值两侧，标记 `oil_ambiguous=true`，主口径与敏感性各跑一次并列出差异事件。
- **缺失**：某宏观值在 T 之前没有任何历史 → `None`，按 `evaluate_risk` 原顺序进入
  `warning` / `growth_blocked`。使用「严格早于 T 的最后一条」即生产「最近一次可得报价」的日频等价；
  不做额外期限裁剪（美国长假时生产同样会显示数日前的收盘）。

## 4. 规则复现

每个决策日 T、每只 ETF：

1. 取截至 T 的最后 **280 根日线**（生产默认抓取约 280 根；窗口敏感性另测 250/320）。
2. 要求最后一根 K 线日期 == T（否则 `data_failed`，不计触发），且日线数 ≥ 65
   （生产 `evaluate_target` 的 `MA_LONG + 5`）。
3. 调用 `weekly_golden_cross`：完成周（W-FRI，right/right）、首值种子 EMA、
   `MIN_WEEKLY_BARS=35`；只有周线 MACD，日线放量关闭。
4. 调用 `evaluate_risk({vix, us_10y, crude_oil})`，顺序与生产一致：
   - VIX `> 17.5` → `critical`
   - 三项全缺 → `warning`
   - US10Y `>= 4.55` 或 原油 `> 88.5` → `growth_blocked`
   - 部分缺 → `warning`
   - 否则 → `ok`
5. 调用 `gate_action(level, sector, name)`：
   - `critical` / `warning` / 未知 → 全拦
   - `growth_blocked` → 拦成长（sector ∈ 成长/硬科技/港股科技，或名称含 半导体/芯片/科技/创业/科创），
     非成长放行
   - `ok` → 全放
6. 决策：有触发且门放行 → `allowed`；有触发但全拦 → `blocked`；无触发 → `no_trigger`；
   无当日 K 线 → `data_failed`。

**事件定义**：`(code, signal_type, period, data_date)`，与生产 `signal_key` 完全相同。
周线 MACD 在同一个完成周内连续多日触发只算 **1 个事件**（`data_date` 为周线标签，通常是周五）。

- `allowed_any`：事件窗口内任一天 `allowed`（主口径；对应生产会记下一条 live allowed 决策）。
- `allowed_first`：首次触发日即 `allowed`（并列报告，不作主结论）。

## 5. 产出

`run` 目录下：

- `risk_days.csv`：每个决策日的 VIX/US10Y/原油、观测日、风险档、`oil_ambiguous`。
- `signal_days.csv`：逐日触发明细（未去重），含 `data_date`、DIF/DEA、档位、门、决策。
- `events.csv`：去重后的事件表，含 `allowed_any/first`、触发天数、首次/末次日期。
- `counterfactual.csv`：`allowed_any` 事件的 T+20 反事实（下一交易日开盘入场，入场日算第 1 个
  交易日，第 20 个交易日收盘出场；佣金 0.03% 最低 5 元、滑点 0.05%、ETF 印花税 0、100 份一手、
  每组 100 万元；同时算 510300 基准）。
- `cross_counts.csv`、`clusters.csv`：轨道 B 的来源分解。
- `summary.json`：按年/按板块/按档位的汇总、数据质量、敏感性。
- `report.md`：由 `summary.json` 渲染的表格骨架；解释性结论在授权后另行撰写。
- `inputs/eastmoney_check.json`：`crosscheck` 的 qfq/raw 口径差异（不属于 `run` 目录）。

所有输出带 `data_anchor`：快照 SHA-256、宏观缓存 SHA-256、日历 SHA-256、代码提交 SHA。

## 6. 轨道 B：trigger 稀的来源分解

- 按 code、按年、按板块的事件数；每只 ETF 首个「35 个完成周」日期（池内可用标的随时间变化）。
- 同一 ISO 周的多 code 聚集；同一 code 连续金叉的间隔分布。
- 口径敏感性：
  - 快照 `adj` vs `raw`（分红/拆股调整影响）；
  - 快照 `adj` vs Eastmoney `qfq`（复权方法影响）。2026-12-09 预检：23 只样本的 raw 数据
    在快照与 Eastmoney 之间逐日完全一致（0 mismatch）；qfq 与 adj 的事件集合相差
    **9 减 14 增**，集中在分红较多的 8 只（512010、159941、512480、510500、512890 等）；
  - 窗口 250 / 280 / 320 根（EMA 种子影响）。
- 说明：`run --sensitivity` 的 `basis_raw` 在 `--basis qfq` 时比较的是「qfq 主口径 vs 快照 raw」，
  同时包含数据源与复权差异；同源 raw 的逐日对比以 `crosscheck` 为准。
- 输出为 `cross_counts.csv`、`clusters.csv`、`sensitivity.json`；结论文字在 A/B 结果出来后写。

## 7. 预注册判定（看结果前锁定）

记：

- `E_y` = 第 y 年 `allowed_any` 唯一事件数（去重 `code + data_date`）。
- `W_y` = 第 y 年至少 1 个 allowed 事件的 ISO 周数。
- `P_y` = 第 y 年独立 episode 数：同一 code 的 allowed 事件若相隔 < 20 个交易日，合并为 1 个 episode。

判定规则（建议值，用户可在冻结前调整；冻结后不得因结果改口）：

| 条件 | 结论 |
|---|---|
| `median(E_y) >= 12` 且至少 4 年 `E_y >= 6` | v1 具备 2–3 年内攒到 30 个成熟事件的潜力；C 不急，继续 live 收集 |
| `4 <= median(E_y) < 12` | v1 积累偏慢；值得预注册 1–2 条 v2 shadow 候选（不放宽风控阈值） |
| `median(E_y) < 4` | v1 结构性稀；v2 预注册优先 |
| 附加：`median(W_y) < 4` | 机会窗口本身稀；v2 先解决「窗口频率」，而不是只改 trigger |

同时报告 `P_y` 作为独立样本的下界；正式门禁仍只认 live allowed 的成熟 T+20。

## 8. 验证与停止条件

执行全量前必须全部通过：

1. **M4 fixture 复现**：2026-11-09 / 11-10 / 11-11 / 11-12（生产 EOD，`created_at` 为 UTC `...Z`）
   的周线信号集合 `(code, data_date)` 与 `trend_signals.json` 完全一致；11-12 的
   DIF/DEA/weekly_close 到 4 位小数一致（已用快照 `adj` + 280 根窗口验证通过）。
   - 2026-08-21 / 08-27 / 09-24 / 10-23 / 10-27 是 legacy 07:30 CST 盘前导出，口径不同
     （日线放量开启、周线标签不同），**不作为**本回放的验证目标，仅保留为历史 fixture。
2. **宏观对齐**：上述 4 个 M4 日的 VIX/US10Y 与 `risk_snapshot` 差值 < 0.01；
   原油主口径与生产盘中值差值 ≤ 1.5（已知代理误差）。
3. **数据完整性**：窗口内**已上市**标的的 K 线覆盖率 ≥ 99%（未上市标的不计为缺失）；
   日历与 510300 K 线日期在窗口内一致。
4. **敏感性**：250/280/320 窗口下 allowed 事件集合差异 ≤ 2 个；超过则停止并解释。
5. **口径敏感性已量化**：23 只样本的 raw 逐日一致；qfq vs adj 的事件差异（9 减 14 增）
   已写入 B 轨道报告，不据此修改主口径。
6. 任一失败 → 停止，不产出 A/B 结论。

## 9. 解释边界

- 历史回放是**反事实**，不是 live 样本；不得用于上线、不得替代门禁。
- 2020–2026 的宏观 regime、ETF 池构成、交易成本都与当前不同；结论只回答「按这套冻结规则，
  历史上能产生多少可放行事件」，不外推收益。
- 快照与生产复权口径的差异、原油代理误差、幸存者偏差都在报告中单列。

## 10. 授权与冻结

- 用户明确点头后：记录本文件 SHA-256 → `fetch`（宏观 + Eastmoney 交叉核验）→ `validate`
  （fixture + 宏观 + 完整性）→ `run`（全历史）→ 写 `report.md` 与结论。
- 未点头前只允许：数据可得性检查、M4 fixture 验证、脚本自测；**不产出全历史 A/B 结果**。
