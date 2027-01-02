# 研究目录

[项目指南](../README.zh-CN.md) · [应用研究代码](../app/backend/qp/research/) · [研究任务入口](../app/backend/qp/jobs/research.py)

登录后先看[交易决策](../app/deploy/RESEARCH-LIBRARY.md#每日交易决策中心)中的当日安排、资金和退出提醒，再到[模拟账户](../app/deploy/RESEARCH-LIBRARY.md#信号账本)核对成交、成本和可用现金。[持仓和退出提醒](../app/deploy/RESEARCH-LIBRARY.md#持仓估值回撤和退出提醒)展示浮动盈亏、假设卖出净额与回撤。模拟账户和脱敏交割单分开显示。

只看 ETF 信号和单笔试算时，打开「更多 → 信号与归因 → 下一交易日」。查看离线模型的 20 日或 5 日快照时，打开「更多 → 研究与实验 → ETF 评分」。评分只供研究，不会生成模拟订单。两个周期分别核对[数据截止日和导入结果](../app/deploy/README.md#etf-评分更新)。

## 30 万元组合与 ETF 研究

登录后打开「研究 → 30 万元组合」。以下入口共用 `/next/research/combined`，参数决定打开哪份历史报告。当前持仓和待退出日期只在模拟账户核对。

| 想回答的问题 | 路径参数 | 核对方法 |
|---|---|---|
| 个股占用 9 万元、保留现金、全部给 ETF，哪种净盈亏和回撤更好 | 不加参数 | [分配和退出受阻](../app/deploy/RESEARCH-LIBRARY.md#资金分配和退出核账) |
| ETF 上涨时持有多久，提前退出能否少回吐 | `?plan=etf` | [五种卖法](etf_capture/PROTOCOL.md) · [复算](etf_capture/README.md) |
| 三个 ETF 席位满了，应该等待还是换仓 | `?plan=seats` | [七种处理](etf_seats/PROTOCOL.md) · [复算](etf_seats/README.md) |
| 等突破、强者优先、保护利润和等待空位各自贡献多少 | `?plan=drivers` | [四项拆解](etf_drivers/PROTOCOL.md) · [复算](etf_drivers/README.md) |
| 去掉贡献最大的月份和交易，等空位＋保护利润还能多赚、少回撤吗 | `?plan=durability` | [收益持续性](etf_durability/PROTOCOL.md) · [复算](etf_durability/README.md) |
| 旧版分开管理资金时，提款后能剩多少 | `?plan=legacy` | [旧组合核账](../app/deploy/RESEARCH-LIBRARY.md#旧组合发布时自动核账) |

**怎么比较。** 先选相同账户、样本期和费用情景。看等待本身的作用时，用 `?plan=seats&rule=wait&against=rank&view=costs` 对比「排序等空位」和「只排序」。再切到纯 ETF 对照，检查共用现金有没有改变个股成交。最大回撤率所对应的损失金额，可能与全期最大人民币回落发生在不同日期。

**怎么查原件。** 先核对资金分配报告 `allocation.json`，再依次核对 `etf.json`、`seats.json`、`drivers.json` 和 `durability.json`。每份后续报告都使用上一份**发布文件**的摘要。原件按私有配置中的输入摘要核对，发布文件按 `catalog.json` 核对。重新序列化可能改变末尾换行，不能互换两类摘要。私有行情、逐笔流水和复算包放在仓库外。

第 10 阶段研究主线组合的关键持有日，第 13 阶段研究行业间的资金选择。两者的交易对象和时点与上述 ETF 研究不同。`make study STAGE=competition` 只运行第 13 阶段。检查研究页面读取和核账逻辑可在仓库根目录执行 `make reports`，仅使用测试数据。

## 账户与成本

| 页面 | 研究问题 | 本地复算 |
|---|---|---|
| 个人月结 | 提款后还剩多少，能否对上交割单 | [月结与核账](PERSONAL-ACCOUNT.md) |
| [收益来源](RETURN-SOURCES.md) | 同风险、同仓位下，相对等权多赚多少 | [对照与归因](RETURN-SOURCES-GUIDE.md) |
| [全成本](FULL-COST.md) | 扣除交易成本、现金开支和时间折价后还剩多少 | [逐日核账](FULL-COST-GUIDE.md) |

## 趋势研究

| 阶段 | 页面与协议 | 核心问题 | 本地复算 |
|---|---|---|---|
| 01 | [市场趋势](TREND.md) | 降低风险再入场能否覆盖额外费用 | [四账户对照](TREND-GUIDE.md) |
| 02 | [行业主线](INDUSTRY.md) | 行业内部扩散能否改善 ETF 选择 | [分类与权重](INDUSTRY-GUIDE.md) |
| 03 | [个股强度](LEADERS.md) | 同等预算下，先行股能否跑赢同行和行业 ETF | [名单与成交](LEADERS-GUIDE.md) |
| 04 | [持续与衰竭](PERSISTENCE.md) | 入场和第五日复查能否减少净损失 | [逐席对照](PERSISTENCE-GUIDE.md) |
| 05 | [退潮与回调](ROTATION.md) | 能否区分主线退潮和正常回调 | [退出与资金](ROTATION-GUIDE.md) |
| 06 | [二次启动](RESTART.md) | 等待修复确认有多少价值 | [三组对照](RESTART-GUIDE.md) |
| 07 | [启动前兆](PRECURSOR.md) | 能否提前识别主线修复 | [逐次复查](PRECURSOR-GUIDE.md) |
| 08 | [领涨接力](RELAY.md) | 切换领涨股后能否覆盖换股成本 | [接力与换股](RELAY-GUIDE.md) |
| 09 | [持有与退出](HORIZON.md) | 动态退出能否改善资金使用 | [持有与机会成本](HORIZON-GUIDE.md) |
| 10 | [大行情捕获](CAPTURE.md) | 错过关键盈利日对净额有何影响 | [逐日贡献](CAPTURE-GUIDE.md) |
| 11 | [蓄势与加速](REBOUND.md) | 能否识别震荡后的二次加速 | [确认与漏判](REBOUND-GUIDE.md) |
| 12 | [等待与时间止损](PATIENCE.md) | 早退出释放的资金能否带来额外收益 | [退出时点](PATIENCE-GUIDE.md) |
| 13 | [主线资金竞争](COMPETITION.md) | 多个行业争夺名额时怎样选择机会 | [八本账与对照](COMPETITION-GUIDE.md) |

## 离线复算

第 3 至 13 阶段可在仓库根目录用一条命令复算、核对输出清单并生成离线 HTML。第 1、2 阶段仍按各自指南准备行情和分类。各阶段协议、费用和验收口径不变。

按[应用说明](../app/README.md#tests-and-ci)准备 Python 环境和前端锁定依赖，先固定协议、代码版本、输入和输出。用 `export` 设置所需变量，文件与目录使用仓库外的绝对路径。摘要用原收据中独立保存的完整小写 SHA-256，不要从待核对的文件反推。

| 变量 | 内容 | 适用阶段 |
|---|---|---|
| `FROZEN`、`PIN` | ETF 冻结目录及清单摘要 | 03–13 |
| `STOCKS`、`STOCK_PIN` | 分类、历史权重、复权行情目录及清单摘要 | 03–13 |
| `TRADING`、`TRADING_PIN` | 成交原价、权益、股票名称和状态目录及清单摘要 | 03–13 |
| `INDUSTRY_ROOT` | 第二阶段的行业信号链末条摘要 | 03–13 |
| `PARENT`、`PARENT_PIN` | 上一阶段压缩报告及其摘要 | 04–13 |
| `LEADERS_PIN` | 第三阶段压缩报告摘要 | 仅 05 |
| `TRADES_PIN` | 上一阶段报告同目录的 `trades.csv` 摘要 | 05–13 |
| `OUT`、`HTML` | 输入目录之外的新输出目录和新 `.html` 文件路径 | 03–13 |

例如，准备好第十二阶段原件及摘要以后，运行 `make study STAGE=competition`。其他阶段的命令见[趋势研究](#趋势研究)中的相应指南。只运行所选阶段，不下载数据或自动补算上游。缺参时先补齐原件或摘要。失败留下的输出目录不要覆盖。

[离线入口](../tools/study.py)调用现有 Python 模块，校验 `SHA256SUMS` 后调用原有的前端导出命令。若已有压缩报告，可直接在阶段页点「读本机文件」。登记运行仍可单独用 `python -m qp.research.<阶段名>` 加 `--fixed-name`，保留原件和清单，另复制为 `<阶段名>-<压缩文件摘要>.json.gz` 供查看。只打开可信来源的本机文件，摘要无法证明签发人。

## 随应用发布的研究脚本

[验证引擎](../app/backend/qp/research/validation/common.py)按固定目录查找阶段二至五的脚本，并记录参与计算的脚本摘要。目录名包含实验日期，移动目录会影响运行和复验。

| 研究问题 | 方法与历史证据 | 解读边界 |
|---|---|---|
| 阶段二 · 冻结规则能积累多少事件 | [长历史回放](phase2-longhistory-20261209/README.md) · [计数结论](phase2-longhistory-20261209/RESULTS-v2-20261209.md) | v2 修订发生在看到数据后。计数只回答样本量问题。 |
| 阶段三 · 扣费后超额是否稳定 | [预先登记的协议](phase3-quality-20261210/PROTOCOL.md) · [质量分析](phase3-quality-20261210/RESULTS-quality-20261210.md) | 该次分析的置信区间包含零，结论为证据不足。 |
| 阶段四 · C1–C4 候选如何比较 | [首次决策日口径](phase4-profit-candidates-20261210/COMPARISON.md) · [旧版净收益结果](phase4-profit-candidates-20261210/RESULTS-net-income-20261210.md) | 旧版 C3 和多重检验结果不能套用到新版。 |
| 阶段五 · C13 与同池等权如何比较 | [轮动对照定义](phase5-rotation-20261210/COMPARISON.md) · [旧版 C13 结果](phase5-rotation-20261210/RESULTS-c13-20261210.md) | 旧报告的 `ew_20d` 对应宽池等权。同池对照需另行计算。 |

## 只读导入源与历史快照

[数据适配器](../app/backend/qp/research/sources.py)只读访问外部库。[导入器](../app/backend/qp/research/importer.py)负责写入应用自己的研究表。旧系统的运行状态见[退役清单](../app/deploy/DECOMMISSION-ROADMAP.md)。

| 目录 | 用途 |
|---|---|
| [research-ledger](research-ledger/README.md) | PostgreSQL 预测台账与结果审核，供 `research.import_ledger` 读取。 |
| [research-system-phase2](research-system-phase2/README.md) | SQLite 预测批次与校准记录，供 `research.import_phase2` 读取。与上面的阶段二长历史回放分属不同项目。 |
| [astock](astock/README.md) | 旧 A 股晨报系统快照。维护前先读[目录规则](astock/AGENTS.md)。 |
| [etf-healthcheck-20261208](etf-healthcheck-20261208/README.md) | 离线评分健康检查，保留[报告](etf-healthcheck-20261208/REPORT.md)、规则与汇总。完整复现需要仓库外的原始输入。 |
| [quant-ai-daily](quant-ai-daily/README.md) | 2026-08-17 弃选样例。可核对数据截止、计算记录与决策回执，缺少重跑模型所需的完整输入。 |

## 复核与复现

[调仓归因和周线配对复核](ATTRIBUTION.md)说明如何对账、封存评分和处理回退期。[ETF 原模型复跑](etf-healthcheck-20261208/REPLAY.md)保留历史锚点并单独核验新增行情。

1. **核对原始输入**。查看[冻结数据格式](../app/deploy/RESEARCH-FREEZE-LAYER-2026-12-15.md)和[来源保真测试](../app/backend/tests/test_research_freeze_provenance.py)。单日成分快照无法证明历史标的池完整，缺少可见时间的记录需要另行核实。
2. **复算历史结果**。先确认[收益与成本口径](../app/deploy/RETURN-CONVENTION-2026-12-16.md)，再按[历史重算说明](../app/deploy/HISTORICAL-RECOMPUTATION-2026-12-16.md)输出到新目录。核对 [Python 与 DuckDB 对账](../app/backend/qp/research/validation/)和[统计检验](../app/backend/qp/research/statistics/)，保留原报告。
3. **即时对账**。使用已有的研究输入，在单独目录核对 [Python 与 DuckDB 的明细](../app/backend/qp/research/dualengine/evidence.py)。不用等累计天数。对账与[信号展示](../app/deploy/RESEARCH-LIBRARY.md)各自独立，均不会触发交易。

在仓库根目录启用[后端测试环境](../app/README.md#tests-and-ci)。将 `FROZEN` 指向冻结数据集，`OUTPUT` 指向独立输出目录。

```bash
cd app/backend
python -m qp.research.freeze verify --dataset "${FROZEN:?}" --json
python -m qp.research.dualengine reconcile --dataset "$FROZEN" --root "${OUTPUT:?}"
python -m qp.research.dualengine verify --root "$OUTPUT"
```

当前实现会核对源码和输入摘要。无法核对的旧报告会返回错误。
