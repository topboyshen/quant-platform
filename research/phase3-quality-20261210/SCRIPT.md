# 阶段三质量分析脚本 · 用法与口径映射

> 只读分析脚本。实现冻结协议 `PROTOCOL.md`（SHA-256 `f2e10d91…`）；
> 不修改协议、冻结记录、`replay.py`、冻结 v1 或生产状态。

## 1. 环境

在 **WSL Ubuntu-24.04** 中运行（默认输入是 WSL 路径）：

```bash
cd /mnt/c/Users/Administrator/Documents/Codex/Repositories/quant-platform/research/phase3-quality-20261210
```

依赖：Python 3.12 标准库；`qp.signals.universe` 从仓库 `app/backend` 读取 40 ETF 池。
不复制原始数据进 git。

## 2. 命令

### 2.1 输入自检（默认，不算收益）

```bash
python3 quality_analysis.py selfcheck
# 或
python3 quality_analysis.py
```

只校验并打印：

- `PROTOCOL.md` SHA-256 是否等于 `f2e10d91…`；
- `FREEZE-20261210.json` 里的 `protocol_sha256` 是否一致；
- 快照 SHA-256 是否等于 `2a6071…`；
- `events.csv`：总行数 541、`allowed_any` 281、`allowed_any` 的 `first_level`
  `ok=208 / growth_blocked=29 / critical=44`；全表 `first_level` `ok=208 / growth_blocked=39 / critical=294`；
- `512010@2021-05-21` 是否在 `allowed_any` 事件中；
- 日历开市日 1,663；
- `adjust_factor` 的 `adj_open` / `adj_close` 空值计数。

不计算、不打印任何收益、超额、胜率、CI、回撤或判定。

### 2.2 分析（需另行授权）

```bash
python3 quality_analysis.py analyze \
  --out /home/quant/quant-runs/phase3-quality-20261210/analysis-$(date +%Y%m%d).json \
  --confirm-analysis
```

- `--confirm-analysis` 是硬门；没有它脚本拒绝运行。
- 输出为单个 JSON（不是 `RESULTS-*.md`），包含协议要求的汇总统计。
- 不写生产库、不发通知、不改冻结文件。

## 3. 协议映射

| 协议节 | 脚本实现 |
|---|---|
| §2 研究问题 | `full_sample` / `timing_slices` / `sectors` / `years` 的聚合结果 |
| §3 数据与口径 | `DEFAULT_EVENTS` / `DEFAULT_SNAPSHOT`；`cmd_selfcheck` 校验哈希与计数；快照只读打开 |
| §3.4 缺失 | `HorizonResult.status`：`matured` / `pending` / `missing_price` / `unfillable` / `missing_benchmark`；按 horizon 独立 |
| §4.1 事件 | `load_events`：`allowed_any=True`，`event=(code,data_date)` |
| §4.2 首次档位切片 | `timing_slices`：`ok` / `growth_blocked` / `critical`（按 `first_level`） |
| §4.3 week cluster | `week_key` + `cluster_results`：按首次 allowed 决策日 ISO 周等权 |
| §4.3 nonoverlap_H | `nonoverlap_results`：同 code 入场间隔 ≥H 个交易日 |
| §4.3 episode | `episode_results`：同 code 相邻首次 allowed 日间隔 <20 个交易日合并，取首个事件 |
| §4.4 事件身份不稳 | 只输出聚合统计，不输出单事件收益清单 |
| §5.1 入场/出场 | `horizon_result`：首次 allowed 次日开盘入场；入场日算第 1 日，第 H 日收盘出场 |
| §5.2 收益/成本 | `PRIMARY_COST` / `DOUBLE_COST` / `simulate`；gross 与 net 分开；超额 = event_net − benchmark_net（510300，同日期/成本/本金） |
| §5.3 MDD | `mdd_for`：`adj_close` 从入场开盘到出场收盘的峰谷回撤，不含成本；只报告 |
| §6.1 确认性家族 | `CONFIRMATORY_FAMILY`：full + ok + growth_blocked + critical，T+20，4 个检验 |
| §6.2 年度切片 | `years` + `stability_checks.annual_median_excess` |
| §6.3 板块切片 | `sectors` + `sector_holm`，标 `exploratory=True` |
| §7 Bootstrap | `bootstrap_stat`：week cluster block bootstrap，10,000 次，seed 20261210，percentile 95% CI |
| §7 Holm | `stable_holm`：确认性家族 4 项；板块 13 项单独 Holm（探索性） |
| §8.1 判定 | `classify`：样本不足优先；E/E_med/E_lo；A/A_med；超额胜率；double-cost；期限结构；Holm |
| §8.2 切片 | `classify(..., min_clusters=12)`；切片自己的 stability |
| §8.3 多 horizon | T+20 主判定；T+5/T+10 期限结构一致性；不单独签发 |
| §9 结论分支 | `classification`：`quality_holds` / `quality_fails` / `relative_only` / `insufficient` / `stability_classification_unresolved` |
| §10 边界 | 只读；不改 v1/协议/引擎；不 commit/push/部署/Telegram/生产库 |

## 4. 稳定性冲突的处理

`PROTOCOL.md` 的 §2.2 与 §8.1 对「稳定性不通过」的归类尚未统一：

- §2.2：稳定性不通过 → 不足以判断；
- §8.1：留一法翻负、年度稳定性中位数为负 → 质量站不住。

脚本的处理（2026-12-10 用户确认）：

- 逐项输出年度中位超额、正年份数、留一年、留一板块；
- 只有 `base == "quality_holds_pending_stability"` 且稳定性不通过时，才输出
  `stability_classification_unresolved`，并给出
  `readings.section_2_2 = "insufficient"` 与 `readings.section_8_1 = "quality_fails"`；
- 若 base 已是 `insufficient` 或 `relative_only`，保持该判定为 final，不改未决；
- 若 base 是 `quality_fails`，保持 `quality_fails`；
- 若稳定性通过且 base 是 `quality_holds_pending_stability`，final 为 `quality_holds`。

## 5. 输出 JSON 结构（分析模式）

```text
meta             协议/冻结/快照/事件哈希，bootstrap 次数与 seed，成本模型
inputs           事件数、日历天数、first_level 计数
full_sample      h5 / h10 / h20 / h20_double_cost / nonoverlap / episode
timing_slices    full / ok / growth_blocked / critical：各 horizon 指标、h20 double-cost、
                 切片 stability、Holm、base_classification
sectors          13 个板块的 T+20 指标，exploratory
sector_holm      13 项 Holm（探索性）
years            年度中位超额与 cluster 数
stability        年度、留一年、留一板块、all_ok
classification   base / reason / final / readings（若冲突未决）
```

所有指标均为聚合统计；不输出单事件收益清单，不做事件研究。

## 6. 明确不做

- 不生成 `RESULTS-*.md`；
- 不修改 `PROTOCOL.md`、`FREEZE-20261210.json`、`replay.py`、冻结 v1；
- 不 commit、不 push、不部署、不发 Telegram、不写生产库；
- 不把历史反事实写成正式 live 样本，不改变 `go-live-gate` 的 FAIL。
