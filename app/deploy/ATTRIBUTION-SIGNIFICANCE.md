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
    "crosses_zero": true,
    "net": {"avg": 0.013, "ci_low": -0.015, "ci_high": 0.042, ...},
    "excess": {"avg": 0.013, "ci_low": -0.015, "ci_high": 0.042, ...}
  }
}
```

## 4. 警示规则

- `n < 30` 或 `clusters < 5`：`*_significance_insufficient`，只能作描述性参考。
- 可执行/合格样本的 95% CI 跨 0：`*_ci_crosses_zero`，不能判定为正。
- 原有的 `eligible_sample_below_threshold` 和 `outcome_stale` 仍保留。

周报文本会在“可执行/合格”块后直接显示：

```text
可执行显著性：n=1，G=1，置信区间不可计算（样本/聚类不足）
```

或：

```text
合格显著性：n=36，G=8 个入场日，平均超额 +0.91%，95% CI [-0.4%, +2.2%]；区间跨 0，不能判定为正
```

## 5. 边界

- 只解释已成熟、已成交的结果；未成交/未到期不进入样本。
- 基线（no-trigger）也有 CI，但它不是策略收益，不能据此上线。
- 置信区间不是多重比较校正；分组越多，单组“显著”越需要谨慎。
- 上线决策仍以 `qp signals go-live-gate` 为准，本文件只负责归因显著性。
