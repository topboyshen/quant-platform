# 主线分歧与二次启动复算指南

[第六阶段事前协议](RESTART.md) · [第五阶段复算](ROTATION-GUIDE.md) · [研究目录](README.md)

本阶段验证等待入场的价值。先用第 5 日的行业状态和个股回调筛出候选。在第 10 日收盘检查行业 ETF 和原同行是否一起转强。S 只买确认修复的回调股，W 买入最初筛出的全部回调股。两者都在第 11 日开盘尝试成交。I 在第 6 日开盘就尝试买入。三者都在原第 21 日开盘尝试卖出。

## 冻结输入

使用第五阶段相同的项目环境、原始数据和各自独立保留的摘要。报告、名单、账本和实验目录保存在仓库外。先登记协议、干净版本和所有输入输出。不要用待验证文件自己生成的摘要代替原收据。

| 变量 | 含义 |
|---|---|
| `FROZEN`、`PIN` | ETF 冻结目录和清单摘要 |
| `STOCKS`、`STOCK_PIN` | 分类、历史权重及个股行情目录和清单摘要 |
| `TRADING`、`TRADING_PIN` | 原价、权益、名称和状态目录及清单摘要 |
| `INDUSTRY_ROOT` | 第二阶段行业信号链根摘要 |
| `PARENT`、`PARENT_PIN` | 第五阶段压缩报告及其 SHA-256 |
| `TRADES_PIN` | 第五阶段报告同目录的 `trades.csv` 摘要 |
| `OUT`、`HTML` | 输入目录之外尚不存在的输出目录和单文件报告路径 |

全部路径使用绝对路径，摘要用完整小写十六进制。在仓库根目录激活项目 Python 环境，安装前端锁定依赖后执行以下命令。

```bash
set -eu
umask 077
(
  cd app/backend
  python -B -m qp.research.restart \
    --dataset "${FROZEN:?}" --manifest-sha256 "${PIN:?}" \
    --stocks "${STOCKS:?}" --stocks-sha256 "${STOCK_PIN:?}" \
    --trading "${TRADING:?}" --trading-sha256 "${TRADING_PIN:?}" \
    --signal-root "${INDUSTRY_ROOT:?}" \
    --parent "${PARENT:?}" --parent-sha256 "${PARENT_PIN:?}" \
    --trades-sha256 "${TRADES_PIN:?}" --out "${OUT:?}"
)
(cd "$OUT" && sha256sum -c SHA256SUMS)
(
  cd app/frontend
  npm run export:restart -- "$OUT"/restart-*.json.gz "${HTML:?}"
)
```

登记运行可给 Python 命令加 `--fixed-name`，保留原件，另复制一份按 `restart-<压缩文件的完整小写 SHA-256>.json.gz` 命名后导入或导出。浏览器在本地读取。摘要仅核对内容与文件名是否一致。报告包含私人数据，只打开可信来源的文件。

## 阅读结果

在“研究 → 二次启动”导入压缩文件，或直接打开单文件报告。

1. 先对比主样本和早期反证。分母按机会计算，同次回调席先等权。原分配是主口径，全部机会包含重叠与未获名额的情况。第十日未知的机会不进入未确认组。独立前瞻样本仍为零。
2. 逐次复查时先看两次行业判断、同行覆盖、回调席和计划，再揭示第 11 至 21 日结果。成交额比仅代表交易活跃度。计划不代表成交，未买入的席位没有实际持仓盈亏。
3. 核对 S 与 W 的期末净资产差，再看 W 与 I 的等待差。S、W 的同额比较逐段缩小本金并保留实际费用，不能消除选股或时点风险。随机对照从当期 W 可行动席抽取与 S 数量相同的席，属于事后比较。
4. 选择费用、迟买及个人开支情景。每个滚动 12 个月窗口重置账户，提款可动用本金。连续账、滚动账、随机组合都基于同一历史，窗口重叠。实际开支和风险上限需要独立确定。

| 对账表 | 内容 |
|---|---|
| signals、events、forecasts、breadth | 原信号与分配、封存判断及剔除三席后的同行价格 |
| universe、seats、diagnostics、robustness | 同行后验、每席表现、两种口径、分组和逐行业逐年剔除 |
| accounts、monthly、daily、trades、issues、holdings | 资产、现金、逐笔成交、受阻、权益与持仓 |
| legs、matched | 隔夜和日内资金、费用、同额差和未匹配差。matched 中 book 为对照账，A_ 前缀表示该对照，未加前缀为 S |
| attribution、costs、windows、random | 按次拆分 S−W 和 W−I、开支情景、滚动窗口、等数量随机组合 |

未达事前标准即停止本版盈利候选。即使历史通过也没有实盘授权。页面和命令都不连接交易系统，不改动日历、服务或观察任务。
