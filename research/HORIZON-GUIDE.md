# 主线持有与退出复算指南

[第九阶段事前协议](HORIZON.md) · [第八阶段复算](RELAY-GUIDE.md) · [研究目录](README.md)

行业确认收盘为第 0 日。把原三席按相同规则在第 1 日开盘买入，分别问三个问题。哪几段贡献了收益？连续退潮后继续持有还赚不赚钱？提前卖完后补进新的主线，能否改善整个账户？

## 冻结输入

使用第八阶段相同的项目环境、原始数据和各自独立保留的摘要。报告、名单、账本和实验目录保存在仓库外。先登记协议、干净版本和所有输入输出。不要用待验证文件自己生成的摘要代替原收据。

| 变量 | 含义 |
|---|---|
| `FROZEN`、`PIN` | ETF 冻结目录和清单摘要 |
| `STOCKS`、`STOCK_PIN` | 分类、历史权重及个股行情目录和清单摘要 |
| `TRADING`、`TRADING_PIN` | 原价、权益、名称和状态目录及清单摘要 |
| `INDUSTRY_ROOT` | 第二阶段行业信号链根摘要 |
| `PARENT`、`PARENT_PIN` | 第八阶段压缩报告及其 SHA-256 |
| `TRADES_PIN` | 第八阶段报告同目录的 `trades.csv` 摘要 |
| `OUT`、`HTML` | 输入目录之外尚不存在的输出目录和单文件报告路径 |

全部路径使用绝对路径，摘要用完整小写十六进制。在仓库根目录激活项目 Python 环境，安装前端锁定依赖后执行以下命令。

```bash
set -eu
umask 077
(
  cd app/backend
  python -B -m qp.research.horizon \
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
  npm run export:horizon -- "$OUT"/horizon-*.json.gz "${HTML:?}"
)
```

登记运行可给 Python 命令加 `--fixed-name`，保留原件，另复制一份按 `horizon-<压缩文件的完整小写 SHA-256>.json.gz` 命名后导入或导出。浏览器在本地读取。摘要仅核对内容与文件名是否一致。报告包含私人数据，只打开可信来源的文件。

## 在「研究 → 持有与退出」核对

1. 用本机压缩文件导入，或直接打开离线 HTML。切换近期与早期，比较原分配与所有机会。四段各有五个交易日，仅用五个开盘时点三席均完整的共同事件。分段均值之间会重新等权，累计值直接从首个开盘算起，两者不能相加。颜色或高低不表示建议持有期限。
2. 选择一次事件，按第 5、10、15 日收盘顺序查看行业与同行。要连续两个五日区间退潮才能触发主规则。揭晓后看下一个开盘至第 21 日开盘的剩余涨幅，负值表示早退避开下跌，正值表示错过反弹。未触发、超界或缺价时无此数值。价格诊断不考虑成交。
3. 对比 K 持满二十日、D 确认后早退但维持原名额、R 同样早退且允许新机会。D−K 是提前卖出影响，包含仓位预算变化。R−D 才是可重新分配的影响。提前卖完不会自动带来下一笔交易，至少要等次日。新获配也可能没有买成，或挤占别的机会。查看新增、挤出和共同获配的净差之和是否等于 R−D。
4. 查看固定 5、10、15 日的 F、T、Q 以及首次退潮 S。用 X−T 复核固定十日提早腾位的结果。只有 R 对 K 参与主判断。复用同一历史，不能按最高盈利挑选策略。账户按实际开盘约束及原价记账，受阻重试可能推迟退出。
5. 切换交易条件、费用和提款假设。仅 R 加费或推迟早退时，对照不动。滚动年度按空仓重新分配，月提款可动用本金。窗口重叠，真实个人开支和最大亏损上限仍待确定。

## 结果索引

| CSV 表 | 核对内容 |
|---|---|
| signals、events | 原信号时钟、资格、二十日占位 |
| forecasts、reviews、breadth | 逐次信号、各观察日状态和固定同行池价格 |
| seats、comparisons、diagnostics、robustness | 原三席开盘、分段收益、退出后的涨跌、分组与剔除检验 |
| trades、holdings、issues | 八账成交、持仓净贡献及受阻原因 |
| accounts、daily、monthly、windows、costs | 连续账户、月账、年度窗口及开支折算 |
| legs、matched、attribution、random | 分段本金、同额收益、逐机会净差、打乱持有期的对照 |

matched 对 R 和指定账户分别按隔夜、日内较小投入折算，保留双方全部交易费用，`A_` 开头的列属于对照。attribution 表中 total、exit、reuse、ten 依次是 R−K、D−K、R−D、X−T。released 是首个提前可用日，空白包括没提前腾位和边界未观察到。随机对照保留完整机会的持有期总分布，实际获配和成交会变化。历史置换分布无法给出未来盈利概率。

上述命令和网页只用于本机复核，不读写运行服务。合成测试见 `app/backend/tests/test_horizon.py`。
