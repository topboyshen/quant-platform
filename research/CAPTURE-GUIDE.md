# 主线大行情捕获复算指南

[第十阶段事前协议](CAPTURE.md) · [第九阶段复算](HORIZON-GUIDE.md) · [研究目录](README.md)

收益是由少数机会贡献的吗？哪些持有日贡献最大？连续退潮后，保留当时最强的一席能否留住后续涨幅？行业确认收盘为第 0 日，价格观察统一从第 1 日开盘开始。

## 冻结输入

使用第九阶段相同的项目环境、原始数据和各自独立保留的摘要。报告、名单、账本和实验目录保存在仓库外。先登记协议、干净版本和所有输入输出。不要用待验证文件自己生成的摘要代替原收据。

| 变量 | 含义 |
|---|---|
| `FROZEN`、`PIN` | ETF 冻结目录和清单摘要 |
| `STOCKS`、`STOCK_PIN` | 分类、历史权重及个股行情目录和清单摘要 |
| `TRADING`、`TRADING_PIN` | 原价、权益、名称和状态目录及清单摘要 |
| `INDUSTRY_ROOT` | 第二阶段行业信号链根摘要 |
| `PARENT`、`PARENT_PIN` | 第九阶段压缩报告及其 SHA-256 |
| `TRADES_PIN` | 第九阶段报告同目录的 `trades.csv` 摘要 |
| `OUT`、`HTML` | 输入目录之外尚不存在的输出目录和单文件报告路径 |

全部路径使用绝对路径，摘要用完整小写十六进制。在仓库根目录激活项目 Python 环境，安装前端锁定依赖后执行以下命令。

```bash
set -eu
umask 077
(
  cd app/backend
  python -B -m qp.research.capture \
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
  npm run export:capture -- "$OUT"/capture-*.json.gz "${HTML:?}"
)
```

登记运行可给 Python 命令加 `--fixed-name`，保留原件，另复制一份按 `capture-<压缩文件的完整小写 SHA-256>.json.gz` 命名后导入或导出。浏览器在本地读取。摘要仅核对内容与文件名是否一致。报告包含私人数据，只打开可信来源的文件。

## 在「研究 → 大行情捕获」核对

1. 导入本机文件，或直接打开离线 HTML。切换近期与早期。先看原获配机会，再按交易日看净值变化。前三占比只用所有正贡献的合计作分母。有效项数是正贡献份额平方和的倒数。按机会扣掉前三后的余额保持原有订单不变，另列保留名额但跳过买入的重放，后者允许后续预算改变。交易日不能直接删掉重做成交。
2. 在持有日图切换全部完整路径与大行情。三席按起始资金等分，日贡献以初始本金为分母。二十日相加等于首尾涨幅。每个机会各自扣除贡献最大的三个正向日，日序可能不同。个别中间缺价时仍能按端点认定大行情，但不进入逐日分析。首尾不全则标签未知。价格统计可切换所有机会，实际账只包含原获配。
3. 比较连续退潮留最强一席 C、全退 D、留末席 W、留上涨股 E 与持满 K。另列首次退潮退出 S、固定十日 T 和十五日 Q。捕获比例只对同一批事后涨幅达到 10% 的事件算两账实际净额之比。它可以超过 100%，还要结合其他事件和未知事件的净额，才能得到总盈亏。若这些事件在 K 合计非正，则比例留空。
4. 逐次复查第 5、10、15 日收盘时能够看到的行业、同行和原三席情况，先判断再揭晓。检查实际退出是否比信号晚，核对卖出后至原到期的价格变化。随机对照在相同确认点保留一席，未成交不补。方向差、相同投入差和退潮后个股配对差是不同指标。
5. 对照五档费用与执行假设。标准账 C−K 等于留股影响 C−D 加上全退影响 D−K。仅 C 加费或推迟早退时对照保持不动。滚动年从空仓开始，窗口重叠。月取款允许动用本金。真实额外开支和账户亏损上限待定。所有结果属于历史诊断，不能把事后最好的几天、涨幅或排名作为进场条件。

## 结果索引

| CSV 表 | 核对内容 |
|---|---|
| signals、events | 行业信号、原资格及名额 |
| forecasts、reviews、breadth | 保留决策、收盘复核、同行池 |
| seats、comparisons、diagnostics、profile、robustness | 三席开盘、事后标签、逐日贡献、配对与剔除检验 |
| trades、holdings、issues | 各账成交、持仓净贡献及受阻原因 |
| accounts、daily、monthly、windows、costs | 账户、日月账、滚动年度与个人开支情景 |
| legs、matched、attribution、random | 分段本金、同额收益、逐机会净差、随机留一席 |
| focus、impact | 收益集中度、大行情净额、跳过盈利机会的重放 |

matched 对 C 和对照按隔夜、日内各自较小投入折算，保留全部交易费，`A_` 开头的列属于对照。attribution 表中 total、retained、exit 依次为 C−K、C−D、D−K。focus 表中的 missed 为 K 最赚钱三个交易日对应账户实际贡献合计。impact 表中 downstream 为跳过买入重算的利润减去静态扣减后的利润。

上述命令和网页只用于本机复核，不读写运行服务。合成测试见 `app/backend/tests/test_capture.py`。
