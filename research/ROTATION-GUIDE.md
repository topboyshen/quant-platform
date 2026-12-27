# 行业延续、主线退潮与强势股回调复算指南

[第五阶段事前协议](ROTATION.md) · [第四阶段复算](PERSISTENCE-GUIDE.md) · [研究目录](README.md)

本阶段把行业方向、个股是否下跌和提前退出是否有利分开核算。原三席和行业名额不动。识别主问题看延续与退潮两组回调股未来的同行超额差，资金主问题看标准连续账 R 减 A，最后扣新增开支终值。行业退潮时整组退出 G 仅作反证。没有新增样本或实盘接口。

## 输入与身份

沿用[第四阶段](PERSISTENCE-GUIDE.md)的项目环境和独立保存的收据。以下变量使用绝对路径或原始小写 SHA-256。行情、名单、账户、实验目录、HTML 和报表均放在仓库外。

| 参数 | 来源 |
|---|---|
| `FROZEN`、`PIN` | ETF 冻结数据目录及清单摘要 |
| `STOCKS`、`STOCK_PIN` | 历史分类、权重、个股复权行情目录及清单摘要 |
| `TRADING`、`TRADING_PIN` | 成交原价、状态、名称与权益目录及清单摘要 |
| `INDUSTRY_ROOT` | 第二阶段行业信号链末条摘要 |
| `LEADERS_PIN` | 第三阶段压缩报告摘要，与第四阶段登记内容一致 |
| `PARENT`、`PARENT_PIN` | 第四阶段压缩报告和此前另行保管的压缩文件摘要 |
| `TRADES_PIN` | 与第四阶段报告同目录的 `trades.csv` 摘要，来自原先封存的产物清单 |
| `OUT`、`HTML` | 不存在的新目录及新 HTML 路径，位于输入目录以外 |

切勿根据待验证的文件临时生成期望值。压缩报告和成交文件只提供身份、上游时间线和复算对照。判断本身重读原始冻结资料。每次确认与三席配对、原两次判断、复查后标签、四本标准账的成交及逐日余额必须能对上。数据版本、代码、协议和输出路径全都固定后再运行。

## 在本机生成

在已激活项目 Python 环境、已安装前端锁定依赖的仓库根目录执行。登记运行在命令末尾加 `--fixed-name`，压缩内容相同，文件名固定为 `rotation.json.gz`。普通方式如下。

```bash
set -eu
umask 077
(
  cd app/backend
  python -B -m qp.research.rotation \
    --dataset "${FROZEN:?}" --manifest-sha256 "${PIN:?}" \
    --stocks "${STOCKS:?}" --stocks-sha256 "${STOCK_PIN:?}" \
    --trading "${TRADING:?}" --trading-sha256 "${TRADING_PIN:?}" \
    --signal-root "${INDUSTRY_ROOT:?}" --leaders-sha256 "${LEADERS_PIN:?}" \
    --parent "${PARENT:?}" --parent-sha256 "${PARENT_PIN:?}" \
    --trades-sha256 "${TRADES_PIN:?}" --out "${OUT:?}"
)
(cd "$OUT" && sha256sum -c SHA256SUMS)
(
  cd app/frontend
  npm run export:rotation -- "$OUT"/rotation-*.json.gz "${HTML:?}"
)
```

在“研究 → 退潮与回调”导入 `rotation-<完整小写摘要>.json.gz`。登记方式保留原件，另复制一份按压缩文件摘要命名供浏览器读取。文件名校验不证明签发人。只打开可信来源的本地页面。导出页含私人数据，打开后无需联网。

## 逐项核对

| 表 | 核对内容 |
|---|---|
| signals、events、reviews | 原新确认、分配或拒绝原因、是否到达复查日 |
| breadth、forecasts | 同行逐股收盘、剔除三席、有效覆盖、严格过半、市场与个股涨跌、复查封存顺序 |
| universe、outcomes | 固定合格池第 6 和 21 日复权开盘、全池排名、剔除三席的同期等权、收复和尾部 |
| event_outcomes、diagnostics、robustness | 席位先在同次事件内平均、再对事件等权，交叉条件、去行业或年份的主差 |
| daily、monthly、accounts、trades、holdings、issues | 各账户余额、仓位、费用、权益、委托、受阻和持仓净贡献 |
| legs、matched | 每天前收和开盘交易后两次持仓金额、隔夜与日内变动、缩到共同金额后的净差 |
| seats、attribution | 提前卖出、未成交、早退席位和其余席位对实际净差的贡献 |
| windows、costs、random | 每个重置窗口和提款差额、完整月配对重抽、两组随机退出及重复路径 |

1. “识别结果”卡片固定在回调股，比较延续减退潮。页面顶部固定原分配与标准费用。下方可切全部机会、未回调和不限制个股。未获分配也可能出现同一次主线中的重复机会，不能据此扩大可交易样本。
2. “复查记录”先隐藏事后结果。切换区间或事件后再次隐藏。第 5 日收盘确认后，最早按第 6 日开盘模拟卖出。第 21 日开盘评价，期间最低只用第 6 至 20 日收盘。排名仍含三席。行情不足时保留空值。
3. “账户比较”区分模拟计划与真实记入模拟账的成交。早退席位的净差可能含入场预算和整手差异。峰谷损失取各自最大回撤率所在区间，不能把不同日期的回撤率当成人民币损失。
4. “等额核算”对每段按较小起始市值缩放两账的持仓变动，保留全部交易费。分段共同金额净差与未匹配部分相加必须等于实际净差。若一方空仓，共同金额为零。累计缩放另列，不匹配时点。两者都没有重做交易，不能直接作为可执行策略。
5. “开支与提款”区分不提款下的名义利润、相对 A 的终值差和单独的提款试算。两段历史各自计算，完整月重抽不含尾部残月。窗口存在重叠。实际现金、时间折价和可接受亏损未确认。
6. “证据边界”查看六档反证及关键摘要。检查历史可见性、独立样本、对照、成本和停止条件。任何分组或辅助账的好结果均无权替换主指标。不要据事后结果反向交易。

## 工程检查

```bash
(cd app/backend && python -m pytest -q --run-assets tests/test_rotation.py)
(cd app/frontend && npm test -- src/views/research/RotationStudy.spec.ts src/views/research/ResearchLayout.spec.ts)
make docs
```

合成例覆盖同涨同跌、平盘、同行不足、未到复查日、拒单重试、随机数量匹配、两段本金和归因。正式实验还需独立核对输入清单、同版本重复运行、逐表比对和新旧资料的可见性。不要把合成测试计为投资观察。
