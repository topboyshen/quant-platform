# 归因统计显著性（E5）

> 目的：避免把 4 天板块轮动或 1 笔 allowed 样本当成“策略转正”。周报、CLI 和 API
> 现在同时给出按**入场日聚类**的 95% 置信区间和样本不足警示。

## 1. 为什么按入场日聚类

同一交易日入场的多只 ETF 共享市场/风格冲击，不是独立样本。把 140 条日度决策
当成 140 个独立观测会严重高估显著性。归因按 `entry_date` 聚类：
- 同一 `entry_date` 的收益先视为一个簇；
- 用簇残差和计算均值的稳健标准误；
- 有效样本量看 **clusters（入场日数）**，不是行数。

## 2. 计算方法

对指标 `x`（净收益或超额）：

```text
mean = Σx / n
variance(mean) = G/(G-1) * Σ_g (Σ_{i∈g}(x_i - mean))^2 / n^2
SE = sqrt(variance(mean))
95% CI = mean ± t(0.975, G-1) * SE
```

- `G` 为不同 `entry_date` 的数量；`G<=1` 时无法估计，CI 返回空。
- `t` 使用标准 97.5% Student-t 分位数表；`G-1` 在表行之间取更保守的一行。
- 行级均值仍是报告的点估计；CI 只修正相关性带来的标准误。

## 3. 报告字段

`significance` 出现在归因 JSON、周报 payload、CLI markdown 和 API 响应中：

```json
{
  "cluster": "entry_date",
  "method": "cluster-robust 95% t",
  "min_clusters": 5,
  "executable": {
    "n": 6,
    "clusters": 3,
    "insufficient": true,
    "net_crosses_zero": true,
    "excess_crosses_zero": true,
    "net": {"avg": 0.013, "ci_low": -0.015, "ci_high": 0.042, "crosses_zero": true},
    "excess": {"avg": 0.013, "ci_low": -0.015, "ci_high": 0.042, "crosses_zero": true}
  }
}
```

顶层不再给出合并的 `crosses_zero`；净收益与超额分别用 `net_crosses_zero` /
`excess_crosses_zero` 以及各自区间的 `crosses_zero` 表示，二者不会相互代替或做 OR。

## 4. 警示规则

- `n < 30` 或 `clusters < 5`：`*_significance_insufficient`，只能作描述性参考。
- 超额的 95% CI 跨 0：`*_ci_crosses_zero`，不能判定超额为正。
- 净收益的 95% CI 跨 0：`*_net_ci_crosses_zero`，不能判定净收益为正。
  两类警示独立判断，可同时出现；不会因为净收益跨 0 就误报超额跨 0，反之亦然。
- 原有的 `eligible_sample_below_threshold` 和 `outcome_stale` 仍保留。

## 4.1 历史证据截止时间一致

- `attribution.report(..., as_of=日期)`、CLI `qp chain attribution --as-of YYYY-MM-DD`、
  API `GET /api/signals/chain/attribution?as_of=YYYY-MM-DD` 与周报任务使用同一截止参数。
- 截止时刻为 `as_of` 次日 00:00 Asia/Shanghai（exclusive）；只使用该时刻前已记录且
  `evaluation_as_of` / `entry_date` / `exit_date` 不晚于 `as_of` 的结果修订。
- 报告的 `end` 统一截断为 `min(end, as_of)`；只给 `as_of` 不给 `end` 时 `end=as_of`。
- `as_of` 回放不读取没有插入时间戳的 `trend_signal` 回退，只使用可见 attempt 的
  `raw_signals`，与周报历史复算保持一致。

周报文本会在“可执行/合格”块后直接显示：

```text
可执行显著性：n=1，G=1，置信区间不可计算（样本/聚类不足）
```

或：

```text
合格显著性：n=36，G=8 个入场日，平均净收益 +0.50%，95% CI [-0.8%, +1.8%]；区间跨 0，不能判定为正；平均超额 +0.91%，95% CI [-0.4%, +2.2%]；区间跨 0，不能判定为正
```

净收益与超额分别判断/显示；某一个区间不可计算时会单独标出，不会用另一个指标替代。

## 5. 边界

- 周报本期和上期各自按上海日期复盘，共用上线门禁的记录链查询。先按可见时刻截断，
  再选当时的有效尝试、资格及最新结果修订。复盘仅使用该次决策留存的信号类型。
  未指定复盘日的归因查询仍展示最新修订，日期范围只限定决策日。
- 原生成交若缺少尝试绑定，或退出日与记录中的预计到期日冲突，
  在 `sample.unverified_native_fills` 单列，不计入绩效。
  资格结论与成交都对应所选尝试，后续失败重试不会覆盖先前成功尝试的资格。
  归因仍保留迁移记录、手工样本和研究基线，按决策统计。上线门禁只按自然批次的
  获准事件统计，并合并同一周信号的多次日度决策，两者的总数可能不同。
- 导入记录和原生尝试指向同一运行、交易日和代码时，归因与快照进度只计原生记录。
  即使原生成交被撤销，也不启用导入副本。历史导入共用一个决策 UID 时，状态、资格和
  收益分别核对源决策及原始成交记录，不能把早一次尝试的收益移交给另一次尝试。
  仅有迁移记录的真实历史仍可用于归因。手工样本可以用于研究，不能推进定时快照的成熟进度。
- 若旧导入器遗漏同日多次尝试的状态或收益，先在隔离副本上用
  `qp chain import-history --since YYYY-MM-DD` 预览范围。预览的新收益数不含仅缺状态的尝试。
  在启用记录链的副本上加 `--apply` 可按源决策补齐，复核每次尝试的状态、资格、
  收益和 `reconcile`，再重复导入检查幂等性。缺少源记录时不能推算补齐。
- 只解释已成熟、已成交的结果；未成交/未到期不进入样本。
- 基线（no-trigger）也有 CI，但它不是策略收益，不能据此上线。
- 置信区间不是多重比较校正；分组越多，单组“显著”越需要谨慎。
- 上线决策仍以 `qp signals go-live-gate` 为准，本文件只负责归因显著性。
