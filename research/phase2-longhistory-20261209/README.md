# 阶段二 · 轨道 A/B 长历史只读回放（已执行）

> 状态：**2026-12-09 已执行 v1，并按建议立 v2、通过敏感性门、签发计数口径形式结论**。
> v1 描述性结果见 [`RESULTS-20261209.md`](RESULTS-20261209.md)；v2 门与形式结论见
> [`RESULTS-v2-20261209.md`](RESULTS-v2-20261209.md)。
> v2 标注 **post-hoc gate amendment**；事件级清单仍不可用于事件研究。
>
> 2026-12-10 qfq 补齐尝试：Eastmoney 本机 IP 封禁，**40/40 未补齐**；用 23 只真 qfq 同口径
> 对照 + 40 只 Yahoo 复权跨源对照复核，结论仍为 `v1_sufficient`。
> 详见 [`RESULTS-qfq-20261210.md`](RESULTS-qfq-20261210.md)。

## 目的

上一阶段收口的是工程与管道。真正卡住的是证据：live 从未 allowed，trigger 唯一事件只有 2 个。
本轨道不改冻结的 v1，而是用多年历史只读检验「冻结规则到底能不能攒够样本」，再决定是否预注册 v2。

- **A（主线）**：把 18 个 live 日扩到数据可得的多年；同一套冻结规则（40 ETF、仅周线 MACD、
  VIX 17.5 / US10Y 4.55 / 原油 88.5）；统计窗口频率、与 trigger 的重叠、非成长在
  `growth_blocked` 下能否 allowed、独立事件每年几个，以及当时放行的 T+20 反事实。
- **B（主线）**：分解 trigger 稀的来源：规则特性、池子构成、数据口径、周/板块聚集。
- **D（随手准备）**：首个 live allowed 的记录卡，见 `RECORD-TEMPLATE-FIRST-LIVE-ALLOWED.md`。
- **C（待 A/B 结果）**：v2 平行 shadow 预注册；本目录不涉及。

## 文件

| 文件 | 作用 |
|---|---|
| `PROTOCOL.md` | v1 预注册协议：数据源、时钟、规则复现、事件去重、产出、判定规则、停止条件 |
| `PROTOCOL-v2.md` | v2 协议：仅修订敏感性门（事件身份 → 决策输入稳定性 S1–S5） |
| `FREEZE-20261209.json` / `FREEZE-v2-20261209.json` | 两次冻结记录：协议/引擎/仓库/快照哈希与默认口径 |
| `replay.py` | 回放引擎：`fetch` / `validate` / `crosscheck` / `run` / `selftest`；直接 import 冻结规则函数 |
| `v2_gate.py` | v2 敏感性门：跑五个锁定变体并计算 S1–S5；只读导入 v1 引擎 |
| `qfq_sample_check.py` | 23 只真 Eastmoney qfq 与快照 adj 的同口径对照 |
| `yahoo_basis.py` | 40 只 Yahoo 复权口径构建（跨源复核，不是 Eastmoney qfq） |
| `VALIDATION.md` | 准备记录：数据锚点、fixture 复现、宏观对齐、管线冒烟 |
| `RESULTS-20261209.md` | v1 全历史回放结果、协议状态、B 轨道分解与建议 |
| `RESULTS-v2-20261209.md` | v2 门结果与计数口径形式结论 |
| `RESULTS-qfq-20261210.md` | qfq 补齐尝试、23 只真 qfq 与 40 只 Yahoo 复权复核 |
| `RECORD-TEMPLATE-FIRST-LIVE-ALLOWED.md` | 轨道 D 记录模板 |
| `.gitignore` | 本地缓存与字节码 |

原始数据不提交，放在 WSL：

```text
/home/quant/quant-runs/phase2-longhistory-20261209/
  inputs/            # 宏观、Eastmoney 样本、日历、manifest.json
  smoke-20261209/    # 5 日管线冒烟输出（不是 A/B 证据）
```

ETF 日线有两种口径（选择顺序已在协议中锁定）：

1. **Eastmoney 全历史前复权（生产同源）**：40 只齐全时优先；
2. **冻结快照（总收益调整）**：qfq 不齐时的兜底，也是 T+20 反事实的收益口径。

```text
/home/quant/quant-runs/etf-training-20261124/inputs/etf_master.sqlite
SHA-256 2a6071dccb5d6b7a0c1fe7c267e2dd5a77bbbb5e20f7a6ad94286e496aad6121
```

## 已验证的关键事实

1. **规则复现到小数点后 4 位**：用快照 `adj_*` + 截至 T 的最后 280 根日线，复现
   2026-11-09..11-12 的生产 EOD 周线信号；集合完全一致，DIF/DEA/weekly_close 最大绝对差 **0.0**。
2. **宏观可见性对齐**：VIX/US10Y 用「T 之前最后一个美国交易日收盘」，与生产 fixture
   一致到 0.001。原油生产用的是亚洲时段盘中价，日线只能代理：四个样本误差 0.13–1.25，
   协议因此把原油单列为 `oil_ambiguous` 敏感性项。
3. **数据完整**：快照 40 codes、94,400 根 bar 与 94,400 行 adjust factor 一一对应；
   2020-01-02..2026-11-13 共 1,663 个 qp 开市日；5 日冒烟覆盖率 1.0。
4. **复权口径差异已量化**：23 只样本里，快照 raw 与 Eastmoney raw **逐日完全一致（0 mismatch）**；
   qfq 与快照 `adj` 的事件集合相差 **9 减 14 增**（2020–2026），集中在 8 只分红较多的 ETF。
   生产用 qfq，因此 40 只齐全时主回放用 qfq，否则退回 adj 并单列该差异。

## 本次执行（2026-12-09）

```bash
cd research/phase2-longhistory-20261209
python3 replay.py validate                                   # PASS
python3 replay.py run --sensitivity \
  --out /home/quant/quant-runs/phase2-longhistory-20261209/run-20261209
python3 replay.py run --oil-proxy day_open \
  --out /home/quant/quant-runs/phase2-longhistory-20261209/run-20261209-dayopen
```

采用口径：主窗口 `2020-01-02..2026-11-13`；280 根；快照 `adj`（qfq 仅 23/40，限流未补齐）；
原油前收 + `oil_ambiguous` 双跑；窗口 250/320、快照 raw、qfq（23 只）做敏感性。

产出：`risk_days.csv`、`signal_days.csv`、`events.csv`、`counterfactual.csv`、
`cross_counts.csv`、`clusters.csv`、`summary.json`、`report.md`，以及结果解读
[`RESULTS-20261209.md`](RESULTS-20261209.md)。

## v2 门结果（2026-12-09）

`PROTOCOL-v2.md` 的 S1–S5 全部通过：

- `median E_y`：基线 45；变体 42–47（相对差 ≤6.67%）；
- `E_y≥6` 年数：五个变体均为 6/7；
- `median W_y`：24（变体 23–25）；`median P_y`：44（变体 42–47）；
- 判定分支：五个变体均为 **`v1_sufficient`**；
- 事件身份对称差 101/68/54/3，只报告、不设门。

形式结论（post-hoc gate amendment）：**v1 在正常年份具备攒到 30 个成熟事件的潜力；
C（v2 shadow 预注册）不急，继续 live 收集。** 该结论只回答样本生成，不回答 alpha。

完全前瞻确认（可选）：qfq 40/40 补齐后，用 `--basis qfq` 重跑，并在 `PROTOCOL-v3` 中
预注册同一 S1–S5 门，再签发。详见 [`RESULTS-v2-20261209.md`](RESULTS-v2-20261209.md)。

## qfq 补齐（2026-12-10）

Eastmoney 本机 IP 被封（连已成功的 510300 也空回）；Tencent qfq 只回 640 根、BaoStock 仅部分
代码有复权因子、快照重建等价于 adj；空间组网没有从空间，也没有 SSH 出口。已做的两条复核：

- **23 只真 Eastmoney qfq vs adj**：allowed 167 vs 163，对称差 4；`median E` 26 vs 25（3.85%），
  W/P 相同，分支相同。
- **40 只 Yahoo 复权 vs adj**：allowed 281 vs 277，对称差 28；`median E` 45 vs 43（4.44%），
  W/P 差 4.2%/4.5%，分支相同；反事实中位数两者都是 -0.53%。

真 qfq 40/40 仍待 Eastmoney 解封后补跑；当前计数结论对复权口径稳健。详见
[`RESULTS-qfq-20261210.md`](RESULTS-qfq-20261210.md)。

## 边界

- 只读研究；不写生产库、不连实盘、不发通知、不 push。
- 历史回放与 T+20 反事实不计入 `signals.go_live_gate` 的 live 样本，也不构成上线依据。
- 40 ETF 池是 2026-11-12 冻结的当期池，历史回放存在幸存者/成分偏差；快照 meta 的
  `production_gate=blocked` 只在报告里作口径保留，不用于生产结论。
