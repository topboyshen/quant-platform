# 主线潜伏、震荡蓄势与二次加速复算指南

[第十一阶段事前协议](REBOUND.md) · [第十阶段复算](CAPTURE-GUIDE.md) · [研究目录](README.md)

十日仍亏，应该继续等吗？先检查当时能否区分蓄势和走弱，再比较首次能按信号退出后的剩余涨幅。最后用实际成交模拟核对两种判断的代价。

## 冻结输入

使用第十阶段相同的项目环境、原始数据和各自独立保留的摘要。报告、名单、账本和实验目录保存在仓库外。先登记协议、干净版本和所有输入输出。不要用待验证文件自己生成的摘要代替原收据。

| 变量 | 含义 |
|---|---|
| `FROZEN`、`PIN` | ETF 冻结目录和清单摘要 |
| `STOCKS`、`STOCK_PIN` | 分类、历史权重及个股行情目录和清单摘要 |
| `TRADING`、`TRADING_PIN` | 原价、权益、名称和状态目录及清单摘要 |
| `INDUSTRY_ROOT` | 第二阶段行业信号链根摘要 |
| `PARENT`、`PARENT_PIN` | 第十阶段压缩报告及其 SHA-256 |
| `TRADES_PIN` | 第十阶段报告同目录的 `trades.csv` 摘要 |
| `OUT`、`HTML` | 输入目录之外尚不存在的输出目录和单文件报告路径 |

全部路径使用绝对路径，摘要用完整小写十六进制。在仓库根目录激活项目 Python 环境，安装前端锁定依赖后执行以下命令。

```bash
set -eu
umask 077
(
  cd app/backend
  python -B -m qp.research.rebound \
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
  npm run export:rebound -- "$OUT"/rebound-*.json.gz "${HTML:?}"
)
```

登记运行可给 Python 命令加 `--fixed-name`，保留原件，另复制一份按 `rebound-<压缩文件的完整小写 SHA-256>.json.gz` 命名后导入或导出。浏览器在本地读取。摘要仅核对内容与文件名是否一致。报告包含私人数据，只打开可信来源的文件。

## 在「研究 → 蓄势与加速」核对

1. 选择本机报告或打开离线 HTML，在主样本和早期反证间切换。先看原获配的机会，再看含未分配的全部机会。后者只作价格对照。十日落后且可评分才进入识别，终值未知的组不进入命中表。到期涨幅至少 10% 才记大行情。假设命中率等于留下组中大行情的占比，召回率以两组所有大行情为分母。差值区间按完整入场月连续重抽，保留空月。
2. 行业确认收盘为 t。三席均分最初本金，t+1 开盘为起点。第 j 个持有日的涨幅到 t+j+1 开盘才完整。第一轮只看至 t+11 开盘和至 t+10 的同行信息。收窄、守底、共振各一票，十日落后且满两票归蓄势。证据不足保留原仓位。t+11 收盘决定、t+12 开盘首次尝试退出。中间涨跌无法避开。
3. 查看逐日修复和加速的顺序。二次加速要求突破前十日高点，且两日涨幅贡献超过零和前十日最大两日贡献。第二轮按 t+16 收盘时已知的前十五日路径判断，最早 t+17 开盘尝试退出。分清事后分类、确认前发生的上涨和确认后可得的价格变化。中途断价时只记录缺口前的首次事件，到期标签可单独按首尾有效价格判断。
4. 逐次复查原三席、同行覆盖和票数。先看第一轮，切到第二轮再揭晓结果。切换观察对象时证据回到第一轮。遇到未知值请查原始表，不把缺失当作失败或零收益。
5. 标准账 B 只退走弱组。K 持满，L 退全部可判落后组，I 反向保留走弱组。F 在 B 基础上复核蓄势，A 把全部可判落后组留到第二轮。二次确认未加速且证据充分时才早退。C 沿用上期连续退潮留最强，T / Q 固定持有十日或十五日。各账沿用原名额，退场不补。仅 B 加费或推迟早退时，其他账保留标准条件。
6. B−K 等于多等蓄势的 B−L 加上全部可判落后早退的 L−K。单次反转检验重放其余订单，包含后续预算变化。随机对照在相同机会中固定保留数量。滚动一年从空仓起算，窗口重叠，提款可动用本金。额外个人开支和亏损上限尚未确定。两个时段均反复用于研究，没有独立前瞻样本。

## 结果索引

| CSV 表 | 核对内容 |
|---|---|
| signals、events | 行业信号、原资格及名额 |
| forecasts、breadth、confirmations | 第一轮判断、同行池与第二轮独立记录 |
| seats、comparisons | 原三席逐日开盘、首次时序与到期结果 |
| diagnostics、profile、robustness | 分类、各组发生率及剩余涨幅、逐日记录、剔除检验 |
| trades、holdings、issues | 各账成交、持仓净贡献及受阻原因 |
| accounts、daily、monthly、windows、costs | 账户、日月账、滚动年度及开支情景 |
| legs、matched | 分段本金、同额净差 |
| attribution、breakdown、influence、random | 逐机会净额、分组、单次反转、随机保留 |

matched 的隔夜与日内分别按双方较小本金折算，保留全部交易费，`A_` 前缀代表所选对照。attribution 中 total、wait、exit 依次为 B−K、B−L、L−K。influence 的 difference 是反转后盈亏减 B，direct 是该次机会的变化，downstream 为其余机会合计变化。

上述命令和网页只用于本机复核，不读写运行服务。合成测试见 `app/backend/tests/test_rebound.py` 和 `app/frontend/src/views/research/ReboundStudy.spec.ts`。
