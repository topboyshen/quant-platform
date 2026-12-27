# 主线内部个股相对强度与收益集中度 · 离线复算

[研究目录](README.md) · [事前协议](LEADERS.md) · [账户和归因](../app/backend/qp/research/leaders/) · [本机查看器](../app/frontend/src/views/research/LeadersStudy.vue)

第三阶段只改变同一次主线出现时买谁。先复原[第二阶段](INDUSTRY-GUIDE.md)信号。对每次新确认，在当日可用的股票中，将确认窗口开始前已跑赢同行的三只股票 A，与逐一匹配权重和成交额的三只同行 M 比较。用相同入场机会复算近期强者 L、整段强者 R 和行业 ETF F。集中度、赢家名单以及事后收益不进入分配。

## 输入与登记

按[开发指南](../app/README.md)准备环境。输入和输出使用仓库外的私有绝对路径。复算不需要数据库、外部接口、下单权限或定时任务。

- `FROZEN` 与 `PIN` 为第一阶段的 [ETF 数据和已登记摘要](TREND-GUIDE.md)。`STOCKS` 与 `STOCK_PIN` 为第二阶段的分类、历史权重、量价面板和清单摘要。
- `INDUSTRY_ROOT` 是第二阶段已封存的 `signals.csv` 最后一行的 `seal`，也可从验过摘要的第二阶段报告 `signal_root` 读取。应先校验原阶段的清单和文件。第三阶段重算全部信号并检查终值。不要用本轮回放结果反填。
- `TRADING` 与 `TRADING_PIN` 指向已冻结的成交输入和清单摘要。已有冻结包时跳过制作。制作时须与第二阶段 Qlib 修订、交易日、证券顺序和增量回执相同。读取 `open`、`close`、`factor`、`volume` 原始单精度序列，保留缺口。不将复权价格当作报价。
- 在[实验登记](../app/deploy/EXPERIMENT-MANAGEMENT-2026-12-16.md)中，先锁定代码提交、协议、三份清单、上游信号终值和全部输出。登记运行使用 `--fixed-name`。历史修订、输入缺失或核算失败需保留原始记录，修正应另立版本。不得在公共仓库上传本机回执、行情、股票名单、运行结果或个人成本。

### 制作成交输入

两个 UTF-8 CSV 都使用 ISO 日期，保留股票代码前导零。准备过程分别留存发布时点、原始来源、摘要与冲突处理记录。输入摘要证明字节一致，无法证明来源真实和当时一定可得。

| 参数 | 精确表头 | 要求 |
|---|---|---|
| `NAMES` | `published,code,name,conflict` | 在[行业面板](INDUSTRY-GUIDE.md)每个发布日期逐代码提取当期简称。多份原文有冲突时标记 1 并排除，其他为 0。全表必须与分类表一一对应。 |
| `ACTIONS` | `day,code,record,notice,cash,bonus,capital,parts` | 主板除权日、股票、股权登记日、实施公告日，每股税前现金、送股和转增股数、原始记录数。按每十股发布的数值先除十。核对发行人公告与[分红送转明细](https://data.eastmoney.com/yjfp/)的登记日、除权日及计量单位。同日多个分配方案核验后合并，使用较晚公告日。 |

`record` 必须是除权日前一开市日，每个股票除权日只保留一行。不能将晚到的公告提前记账。每日风险警示与真实权益到账日另需证据。交易税费依据、预留与敏感性假设详见[协议第三节](LEADERS.md)。

```bash
(
  cd app/backend
  python -B -m qp.research.leaders.prepare --qlib "${QLIB:?}" \
    --stocks "${STOCKS:?}" --stocks-sha256 "${STOCK_PIN:?}" \
    --names "${NAMES:?}" --actions "${ACTIONS:?}" --out "${TRADING:?}"
)
```

保留命令输出的清单摘要，核对归档来源后单独登记。不要将行情更新后重新生成的清单当成原件。

## 回放与查看

从仓库根目录运行，先设置上述变量、一个尚不存在的 `OUT` 目录和新的 `HTML` 文件路径。直接运行时使用含摘要的报告文件名。

```bash
set -eu
umask 077
(
  cd app/backend
  python -B -m qp.research.leaders \
    --dataset "${FROZEN:?}" --manifest-sha256 "${PIN:?}" \
    --stocks "${STOCKS:?}" --stocks-sha256 "${STOCK_PIN:?}" \
    --trading "${TRADING:?}" --trading-sha256 "${TRADING_PIN:?}" \
    --signal-root "${INDUSTRY_ROOT:?}" --out "${OUT:?}"
)
(cd "$OUT" && sha256sum -c SHA256SUMS)
(
  cd app/frontend
  npm run export:leaders -- "$OUT"/leaders-*.json.gz "${HTML:?}"
)
```

如使用登记模式，保持 `leaders.json.gz` 和原清单只读，另复制为 `leaders-<压缩文件的完整 SHA-256>.json.gz` 供查看器使用。“研究 → 个股强度”可导入同一文件。独立 HTML 内嵌数据并禁用外部连接。查看器会核对摘要、协议、时段、名单、盈亏、归因与决策摘要。只打开可信来源生成的 HTML。摘要本身不能证明签发者身份。

## 复核顺序

| 文件 | 复核内容 |
|---|---|
| `signals`、`events`、`rosters` | 收盘信号、同日排序和分配、当时成员、淘汰原因、三段相对强度和配对距离。配对是近似控制，核查权重与成交额比率。 |
| `outcomes`、`individual`、`contrasts` | 以次日复权开盘为起点，分别统计 5、10、20 日。全集与获分配子集分开。每组把正收益归一化后统计集中度。无正贡献为未知，缺报价不填零。 |
| `trades`、`issues`、`holdings`、`daily` | 对账开盘价、限价、整手、未成交、卖出重试、股东权益、陈旧估值和期末持仓。应收计入净资产，不可再投资或提款。 |
| `monthly`、`accounts`、`windows` | 全期与各个独立起算的滚动窗口分开。不提款净差额与允许动用本金的提款缺口分开。 |
| `costs`、`attribution`、`random` | 按对照净值计算开支终值。按股票、行业和事件各自归集 A 及 M，两边各自的合计必须还原账户净收益。随机账户也执行整手、费用和限价。 |

按事件扣除最大两项是固定流水上的归因。除以所有正差额之和与除以正负抵消后的净差额回答不同的问题。估计错过机会后的本金变化需要另作重跑，并标明事后分析。相对收益均值为组次加权，账户差额以实际模拟本金核算，两者不能直接换算。

本版仅输出停止或证据不足。所有区间都是复用历史，没有独立前瞻。任何结果都不生成信号推送、实盘指令或晋级权限。
