# 研究目录

[项目指南](../README.zh-CN.md) · [应用研究代码](../app/backend/qp/research/) · [研究任务入口](../app/backend/qp/jobs/research.py)

维护日常研究流程从应用代码开始。这里保留研究协议、计算脚本、历史报告和导入系统的源码。复核旧结论时，先确认报告日期、实验版本和原始输入。

[信号账本](../app/deploy/RESEARCH-LIBRARY.md#信号账本)把定时 ETF 提醒接入同一个 30 万元模拟账户，按事件核对首次成交、费用、可用现金与到期净额。入口位于“研究 → 信号账本”。[持仓估值与退出提醒](../app/deploy/RESEARCH-LIBRARY.md#持仓估值回撤和退出提醒)展示盘中或收盘参考、浮盈亏、假设卖出净额与账户回撤。脱敏实盘交割在浏览器内单列。

[个人账户月结](PERSONAL-ACCOUNT.md)提供独立的历史模拟。可以分别检查持仓损益、每月提款、成本和最大回撤，并在本地核对脱敏交割单。入口位于“研究 → 个人月结”。

[收益来源验证](RETURN-SOURCES.md)固定同风险约束的等权对照、同仓位拆分、费用情景和停止条件，单独保留 AI 前向观察的证据边界。[运行与核对](RETURN-SOURCES-GUIDE.md)说明如何生成离线报告并验收既有观察。

[个人账户全成本](FULL-COST.md)固定 30 万元独立现金副本、低换手对照和逐日外部开支的核算方式。[复算指南](FULL-COST-GUIDE.md)说明如何生成本地账本、核对既有封存证据并在“研究 → 全成本”查看。

[市场趋势与择时](TREND.md)锁定同一动量篮子和四账户，分别跟踪降低风险、重新参与和额外费用。[复算指南](TREND-GUIDE.md)说明固定池回放、逐日名册核验和“研究 → 市场趋势”离线报告。

[行业趋势与市场主线](INDUSTRY.md)单独检验行业内部扩散是否改善同仓位的 ETF 选择。[复算指南](INDUSTRY-GUIDE.md)说明分类和权重的可见时点、共同候选、五账户账差及“研究 → 行业主线”本机报告。

[主线内部个股相对强度与收益集中度](LEADERS.md)比较相同主线和资金预算下的先行股、配对同行与行业 ETF。[复算指南](LEADERS-GUIDE.md)说明如何复用封存信号、核算权益与限价成交，在“研究 → 个股强度”分开查看事前名单、事后赢家和到账资金。

[强势股持续性与衰竭风险](PERSISTENCE.md)固定第三阶段原始三席，检验入场放弃和第五日复查能否识别同行末三，核算避开的亏损、错过的盈利与完整账户净差。[复算指南](PERSISTENCE-GUIDE.md)说明如何核对两次判断的可见时点、重放八种账户，在“研究 → 持续与衰竭”逐席查看。

[行业延续、主线退潮与强势股回调](ROTATION.md)固定第五日收盘，用行业 ETF 和剔除原三席的同行广度识别状态。检验提前退出是否省下损失，在相同资金暴露下是否保留增量。[复算指南](ROTATION-GUIDE.md)说明如何在“研究 → 退潮与回调”按次复盘和核对资金。

[主线分歧与二次启动](RESTART.md)比较第十日确认修复、同日无条件等待和第五日初筛后立即参与，分开衡量识别和等待的价值。[复算指南](RESTART-GUIDE.md)说明“研究 → 二次启动”的逐次复查、六本账户与离线报告。

[主线修复的早期识别与启动前兆](PRECURSOR.md)在第五日收盘封存判断，用第十日修复率和第六日同开盘账户比较检验早期信息的价值。[复算指南](PRECURSOR-GUIDE.md)说明如何使用「研究 → 启动前兆」逐次揭示后验、拆解误报和漏报、核对成本。

[主线内部的资金接力与领涨股切换](RELAY.md)用固定成分池比较成交额份额、涨幅排名和事后领涨来源，分开核对新资金选择与已持仓换股。[复算指南](RELAY-GUIDE.md)说明如何在「研究 → 领涨接力」复查替换订单、净回款、成本和提款缺口。

[主线趋势的持有周期、动态退出与资金机会成本](HORIZON.md)比较持有原三席、提前退出和重新分配的逐日净资产。[复算指南](HORIZON-GUIDE.md)说明如何在「研究 → 持有与退出」核对分段收益、退潮证据、腾位和被挤出的机会。

[主线趋势的收益集中度、关键持有日与大行情捕获能力](CAPTURE.md)检验连续退潮后保留原三席中最强的一席。[复算指南](CAPTURE-GUIDE.md)说明如何在「研究 → 大行情捕获」核对逐日贡献、漏掉盈利机会的影响和实际账户净额。

[主线潜伏、震荡蓄势与二次加速](REBOUND.md)检验十日落后后的三票判断和二次确认。[复算指南](REBOUND-GUIDE.md)介绍如何在「研究 → 蓄势与加速」按当时可见信息逐步复查、核对漏判和九组账户。

[主线等待、时间止损和资金效率](PATIENCE.md)检验推迟退出及提前释放名额的净贡献。[复算指南](PATIENCE-GUIDE.md)介绍如何在「研究 → 等待与时间止损」核对十个退出时点、十组账户及后续机会。

[主线之间的资金竞争与机会选择](COMPETITION.md)检验行业成交额占比增长和同日优先次序的全成本净贡献。[复算指南](COMPETITION-GUIDE.md)说明如何在「研究 → 主线资金竞争」核对入场、八本账和三种对照。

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
3. **复核自然观察**。按[调度凭证规则](../app/deploy/NATURAL-OBSERVATION-PROVENANCE-2026-12-18.md)核对冻结输入、引擎指纹和[归档明细](../app/backend/qp/research/dualengine/evidence.py)。手工回放不增加自然观察日。双引擎一致只表明计算可对账。研究对账与[下一交易日的信号显示](../app/deploy/RESEARCH-LIBRARY.md)相互独立，均不会触发交易。

在仓库根目录启用[后端测试环境](../app/README.md#tests-and-ci)。只读检查已有归档时，将 `FROZEN` 指向提供日历的冻结包目录，`OBS` 指向完整观察归档根目录，并以 `YYYY-MM-DD` 设置观察首日 `START` 和截止日 `AS_OF`。归档引用的原始冻结包也需可读。

```bash
cd app/backend
python -m qp.research.freeze verify --dataset "${FROZEN:?}" --json
python -m qp.research.dualengine verify --root "${OBS:?}"
python -m qp.research.dualengine window --root "$OBS" --dataset "$FROZEN" \
  --start "${START:?}" --as-of "${AS_OF:?}"
```

[窗口命令](../app/backend/qp/research/dualengine/cli.py)在观察未满和检查失败时都可能返回 2。应读取 JSON 的 `status`、`missing_days`、`failed_days` 和 `errors`，并与规则影子的观察进度分开记录。
