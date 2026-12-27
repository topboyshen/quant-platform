# 强势股持续性与衰竭风险复算指南

[第四阶段协议](PERSISTENCE.md) · [第三阶段复算](LEADERS-GUIDE.md) · [研究目录](README.md)

这个实验分别检验两件事。事前预警能否区分未来落入同行末三的股票？按预警留现金，模拟账户最终能否多留下钱？两件事可以得到不同答案。唯一盈利主检验为主样本、标准费用、连续不提款的 P 减 A，再减相对全留的新增开支终值。复查退出及其他反证均不能替代主检验。

## 先核对原件

用[第三阶段指南](LEADERS-GUIDE.md)中的绝对路径和独立封存的摘要。要求项目 Python 环境、前端锁定依赖和可信的本机工作目录。行情、身份、账户明细和内嵌结果的 HTML 仅在仓库外保存。

| 参数 | 内容 |
|---|---|
| `FROZEN`、`PIN` | ETF 冻结目录及清单摘要 |
| `STOCKS`、`STOCK_PIN` | 分类、权重、复权行情所在目录及清单摘要 |
| `TRADING`、`TRADING_PIN` | 原价、成交状态、名称和权益目录及清单摘要 |
| `INDUSTRY_ROOT` | 独立封存的第二阶段末条信号摘要 |
| `PARENT`、`PARENT_PIN` | 第三阶段压缩报告及原收据中压缩文件的完整 SHA-256 |
| `OUT`、`HTML` | 尚不存在的输出目录和离线页面文件。二者均在输入以外。 |

先按[实验登记说明](../app/deploy/EXPERIMENT-MANAGEMENT-2026-12-16.md)固定协议、代码、参数、上游身份和输出，再运行历史实验。上游报告限普通文件，压缩后最多 32 MB，解压后最多 64 MB。程序校验上游版本、历史范围与输入身份，只保留信号、事件及三份对照账户的摘要用于比对。判断程序的输入限当日可见行情和原事件名单。缺原件、摘要不符或对照账发生变化时停止运行，先找出对应的原版本。不要用新跑出的摘要替换原收据。

## 在本机重放

从仓库根目录运行。普通模式的压缩文件名包含校验值，登记模式在命令末尾加 `--fixed-name`，固定输出为 `persistence.json.gz`。两种模式的压缩内容相同。

```bash
set -eu
umask 077
(
  cd app/backend
  python -B -m qp.research.persistence \
    --dataset "${FROZEN:?}" --manifest-sha256 "${PIN:?}" \
    --stocks "${STOCKS:?}" --stocks-sha256 "${STOCK_PIN:?}" \
    --trading "${TRADING:?}" --trading-sha256 "${TRADING_PIN:?}" \
    --signal-root "${INDUSTRY_ROOT:?}" \
    --parent "${PARENT:?}" --parent-sha256 "${PARENT_PIN:?}" \
    --out "${OUT:?}"
)
(cd "$OUT" && sha256sum -c SHA256SUMS)
(
  cd app/frontend
  npm run export:persistence -- "$OUT"/persistence-*.json.gz "${HTML:?}"
)
```

登记模式保留原件与 `SHA256SUMS`。另将压缩文件复制为 `persistence-<完整小写摘要>.json.gz` 供“研究 → 持续与衰竭”读取或传给导出命令。查看器在浏览器本机校验文件名摘要、时点、三项判据、名次分组、日账和结论。摘要无法证明签发人。仅打开来自可信工作区的报告和 HTML。导出时页面内嵌全部数据并禁止外部连接。

## 读懂 19 张表

| CSV | 复核要点 |
|---|---|
| `signals`、`events` | 对齐第三阶段，每次主线新确认保留原始分配结果。即便后来提前退出也不重排。 |
| `forecasts` | 一行一个判断。按 `event`、`code`、`offset` 定位股票和时点。先看 `asof`、`peers`、六个收盘和五个成交额，再检查三项布尔值与分数。判断日收盘之后的数据不可用。 |
| `universe`、`outcomes` | 前者覆盖当时的合格同行，后者按原三席保留预警与后验标签。用 `forecast` 对应判断的 `seal`。复查只评第六日至第二十一日开盘。相对排名、复权价格变化与路径跌幅各自检查分母。 |
| `diagnostics`、`grades`、`transitions` | `admitted` 包含未买成的获分配计划。另查所有具备三席的机会。末三预警命中率分母是有名次的预警，召回率分母是有判断的末三。无有效分母留空。 |
| `accounts`、`monthly`、`daily` | 核对期末净资产、月度开支折算与标准连续账。交易账户初始本金相同，单独约束可用资金。净资产包括未到账权益。 |
| `trades`、`issues`、`holdings` | 按实际模拟成交核对整手、滑点、佣金、税费、权益、未成交、卖出重试和期末未平仓。主动放弃记录为 `held_cash`。 |
| `seats`、`attribution` | 一次机会的三席各自入账。避亏减错过盈利再加保留席位预算变化，应逐分等于 P 减 A。固定账贡献扣除不重跑资金。 |
| `windows`、`costs`、`random` | 12 个月独立重置，不提款和提款分别重放。新增费用情景只作用于不提款比较。随机对照按每次计划数量抽取，实际仓位另查。 |

实际个人开支、可承受亏损与新样本均不得从历史回放推定。统计区间基于重叠且相关的历史，不能推算未来盈利概率。查看器没有下单、晋级或改动日历的入口。
