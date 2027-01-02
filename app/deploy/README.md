# 部署、运行与验收

[应用开发与测试](../README.md) · [每日时间表](../../ARCHITECTURE.md#4-production-daily-timeline-scheduled-cst) · [历史记录](#历史记录)

开发站的当前版本以 `/opt/qp/current` 指向、发布清单和 `/api/health` 返回的版本及数据库状态为准。当日质量与投递回执在系统总览 `/next/overview`，任务记录在 `/next/ops`。历史报告和投递档案保留原链接。

## 常用操作

| 要做的事 | 从这里开始 | 核对内容 |
|---|---|---|
| 复验开发候选版 | [验收指南](DEVELOPMENT-REVIEW-2026-12-25.md) · [隔离复验脚本](bin/qp-verify-development) · [端到端验收](E2E-ACCEPTANCE-2026-12-16.md) | 使用隔离测试库，分别核对数据库、API 和浏览器结果。 |
| 构建发布包 | [发布文件对照](RELEASE-SCOPE.md) · [依赖锁](DEPLOY-LOCK.md) · [依赖审计规则](DEPENDENCY-POLICY.md) · [构建虚拟环境](bin/qp-release-venv) | 核对候选提交、运行依赖及前端构建产物。 |
| 验证、切换或回退 | [清单核验](bin/qp-verify-release) · [切换手册](RELEASE-ACTIVATION.md) · [激活脚本](bin/qp-release-activate) | 切换前备份并核对迁移版本。自动回退覆盖代码和虚拟环境，数据库、系统脚本与单元另行处理。 |
| 核验备份与恢复 | [恢复手册](BACKUP-RESTORE-RUNBOOK.md) · [恢复演练](bin/qp-restore-drill) | 分别核对 03:50 本机日备、04:15 本机导出及 Unraid 实收凭证。季度演练在独立集群恢复本机日备，分别看恢复点、业务验收及清理结果。 |
| 排查任务或告警 | [同日上游检查](JOB-GATES.md) · [告警规则](ALERT-RULES.md) · [已知限制](KNOWN-LIMITATIONS.md) | 从 `ops.job_run` 找到任务及上游运行，再核对实际消费的文件和数据日期。 |
| 排查 ETF 评分过期 | [生成与导入](#etf-评分更新) · [公司行动只读预演](ETF-CORPORATE-ACTION-REHEARSAL-2026-12-06.md) | 分别核对 20 日和 5 日评分的截止日、覆盖和内容。 |
| 排查行情、信号或结算 | [Qlib 交接](QLIB-INCREMENTAL-VERIFICATION.md) · [记录链与影子结算](CHAIN-SHADOW-RUNBOOK.md) · [收益解释](OUTCOME-EXPLAINABILITY-2026-12-06.md) | 核对行情来源、交易日、决策归属及生效修订。 |
| 核对报告与通知 | [投递状态](NOTIFY-DELIVERY-STATES-2026-12-06.md) · [真实通知开关](M4-LIVE-RUNBOOK.md) · [Telegram 出口](TELEGRAM-EGRESS-HA.md) | 区分任务完成、消息入队与送达。测试环境也可能启用真实投递。 |
| 查看次日信号与研究报告 | [个人研究网页与会话核验](RESEARCH-LIBRARY.md) | 核对收盘记录、信号去重、模拟账与私有附件。 |
| 查看信号与归因 | [下一交易日](RESEARCH-LIBRARY.md) · [轮动影子](C13-ROTATION-SHADOW-RUNBOOK.md) · [归因显著性](ATTRIBUTION-SIGNIFICANCE.md) | 定时收盘批次完整且数据可用时显示新信号和重复提醒。17:50 独立验收数据与投递质量。信号与归因均不授权交易。 |

### 配置与实现

- [环境变量示例](qp.env.example)、[Nginx 入口](nginx/qp-next-locations.conf)、[systemd 单元](systemd/)、[API 服务](systemd/qp-api.service)和[任务模板](systemd/qp-job@.service)用于对照主机实际配置。检查生效单元时一并查看覆盖配置。
- [工具目录](bin/)包含发布、恢复、依赖审计和网络工具。[部署测试](tests/)覆盖出口与路由，[后端测试](../backend/tests/)包含单元文件和发布脚本检查。
- 网络切换与诊断可查 [Mihomo 主备](MIHOMO-FAILOVER.md)、[SSH 配置](ssh/)、[独立出口示例](telegram-independent.yaml.example)和[周度探测查询](telegram-egress-week.sql)。

## ETF 评分更新

在 `/next/research/etf-score` 切换 20 日和 5 日，先看各自的「数据截止」和「可评分标的」。当天计划生成前，页面可能显示上一交易日。两个周期独立导入，单个周期成功不能证明另一个周期完整。

1. **检查生成。** 按[时间表](../../ARCHITECTURE.md#4-production-daily-timeline-scheduled-cst)查看主机 `qp-etf-score-daily.service` 的两次计划及实际日志。先核实独立日历 `/opt/qp-score/trading-calendar.tsv` 覆盖目标日期，再查 `latest.json`（20 日）和 `latest-5d.json`（5 日）。文件位置见[导入任务](../backend/qp/jobs/research.py)及生效的 `QP_ETF_SCORE_INBOX`。
2. **检查导入。** 对照[定时器](systemd/qp-research-etf-score.timer)和 `ops.job_run` 中 `research.etf_score_import` 的结果。`no_score_file` 表示两份都缺失。只缺一份时任务仍可能成功，须确认 `imports` 中同时有 `20d` 和 `5d`，且各自成功。`duplicate` 表示已有相同快照。核对 `research.etf_score_run` 的周期、截止日和批次，再对照明细覆盖与评分内容摘要。
3. **遇到公司行动。** 保留原始失败和跳过记录，先核对公告、除权除息日、原始价格与因子，按[只读预演第 3 节](ETF-CORPORATE-ACTION-REHEARSAL-2026-12-06.md#3-重算口径)检查受影响日期。仅追加分红记录会遗漏因子变化。预演不改主库，排查期间不补跑或覆盖历史批次。
4. **复核结果。** 以自然生成及导入的两份快照为准，另查研究报告、投递回执和独立数据质量检查。保留首次失败时间和恢复时间。

## 研究数据与即时核对

2026-12-31 起，开发项目取消信号链、规则影子、收益归因及双引擎的观察日计数和定时复核。
信号和账户按已有数据直接展示，发布只检查程序和运行环境。
15:55 信号快照、17:50 独立数据质量与投递验收、18:10 研究比对、18:15 研究输入冻结继续运行。
收益到期仍按交易日历计算。没有到期价格的样本不能当作收益。

| 检查顺序 | 对应资料 |
|---|---|
| 1. 确认输入来源 | [研究数据冻结](RESEARCH-FREEZE-LAYER-2026-12-15.md) · [外部证据清单](EVIDENCE-MANIFEST.md) · [前复权口径](NATURAL-QFQ-STRICT-2026-12-18.md) · [分页完整性](NATURAL-QFQ-PAGINATION-2026-12-21.md) |
| 2. 确认调度来源 | [冻结定时器](systemd/qp-research-freeze-daily.timer) · [规则信号生成](systemd/qp-signals-rule-shadow.timer) |
| 3. 按需检查结果 | [DuckDB 独立验证](RESEARCH-VALIDATION-2026-12-15.md) · [开发版对账说明](CONTINUOUS-DUAL-ENGINE-RECONCILIATION-2026-12-16.md) |
| 4. 复算研究结论 | [收益口径](RETURN-CONVENTION-2026-12-16.md) · [交易日历](TRADING-CALENDAR-STATISTICS-2026-12-16.md) · [统计验证](STATISTICAL-VALIDATION-2026-12-16.md) · [历史重算](HISTORICAL-RECOMPUTATION-2026-12-16.md) |
| 5. 追溯实验 | [实验管理](EXPERIMENT-MANAGEMENT-2026-12-16.md) · [研究流程验收](RESEARCH-COMPLETION-2026-12-17.md) |

## 历史记录

下列材料保留当时的版本、开关和执行范围。复盘时按日期取证。涉及旧组件时，先查[退役路线与组件清单](DECOMMISSION-ROADMAP.md)，草案和历史操作记录不构成停服授权。

### 工程评审与阶段手册

- 2026-12-18 的[调度来源记录](NATURAL-OBSERVATION-PROVENANCE-2026-12-18.md)、[服务启动凭证修复](ONESHOT-PROVENANCE-FIX-2026-12-18.md)及[旧研究检查](RESEARCH-GATE-HARDENING-2026-12-18.md)仅供历史查询。

- [旧版信号评估退役说明](SIGNAL-GO-LIVE-GATE.md)保留早期记录的查阅入口。

- 评审与冻结记录包括[第三轮复评](REVIEW-2026-12-23.md)、[P1 源码冻结](P1-FREEZE-2026-12-11.md)、[PR 166 回归](P1-PR166-2026-12-11.md)、[工程评分](PLATFORM-SCORECARD-2026-11-25.md)、[类型检查基线](TYPE-CHECK-BASELINE.md)和[功能冻结基线](FREEZE-BASELINE-2026-11-24.md)。
- 模块验收按阶段查阅 [M4 信号自检](M4-SHADOW-RUNBOOK.md)、[M5 研究导入](M5-SHADOW-RUNBOOK.md)、[M6 旧报告链](M6-SHADOW-RUNBOOK.md)、[M7 前端](M7-FRONTEND-RUNBOOK.md)和 [M8 旧早报链](M8-SHADOW-RUNBOOK.md)。
- M9 退役材料包括[停服手册](M9-DECOMMISSION-RUNBOOK.md)、[逐单元检查](M9-EXECUTION-CHECKLIST.md)和[退出证据](M9-EXIT-EVIDENCE-2026-11-25.md)。第二阶段另存[准备记录](M9-PHASE2-PREP-2026-11-28.md)、[执行分组草案](M9-PHASE2-EXECUTION-PACKETS-2026-11-28.md)、[指数对账前提](M9-PHASE2-INDEX-COMPARE-PREREQ-2026-11-28.md)和[执行日草案](M9-PHASE2-EXECUTION-RUNBOOK-2026-11-30.md)。

### 事件与演练

| 主题 | 记录 |
|---|---|
| 数据恢复与告警 | [隔离宿主恢复](RESTORE-DRILL-2026-11-25.md) · [告警盲区复盘](ALERTING-GAPS-2026-11-30.md) |
| Qlib | [重叠区间差异](QLIB-OVERLAP-ASSESSMENT-2026-11-26.md) · [完整版本切换](QLIB-FULL-RELEASE-CUTOVER-2026-11-26.md) · [历史修订对账](MARKET-COMPARE-QLIB-REVISION-2026-12-15.md) · [完整 release 代次决策读取](QLIB-RELEASE-DECISION-2027-01-01.md) |
| ETF 510050 | [公司行动恢复](ETF-510050-RECOVERY-2026-12-03.md) · [只读预演](ETF-CORPORATE-ACTION-REHEARSAL-2026-12-06.md) · [价格精度](SHADOW-510050-PRICE-PRECISION-2026-12-14.md) · [影子补算](SHADOW-510050-BACKFILL-2026-12-14.md) |
| 网络出口 | [GitHub 探测](GITHUB-RELEASE-EGRESS-FIX-2026-12-10.md) · [Telegram 探测](TELEGRAM-EGRESS-FIX-2026-12-11.md) · [共用主备切换](TELEGRAM-SHARED-FAILOVER-2026-12-12.md) · [DMIT 中继](DMIT-RELAY-2026-12-18.md) |

### 历次发布说明

[2027 年 1 月 2 日 · 0.3.191 前瞻账户、周归因与历史发布索引](RELEASE-NOTES-2027-01-02-0.3.191-zh-CN.md)

按 2026 年日期倒序，仅列本目录留存的版本说明。另见[12 月 25 日至 31 日的主分支变更](../../docs/history/changes-2026-12-25-to-12-31.md)。

| 日期 | 版本与主题 |
|---|---|
| 12 月 25 日 | [0.3.169 测试发布](RELEASE-NOTES-2026-12-25-0.3.169-zh-CN.md) · [0.3.168 测试发布](RELEASE-NOTES-2026-12-25-0.3.168-zh-CN.md) |
| 12 月 17 日 | [0.3.157 研究与自然对账](RELEASE-NOTES-2026-12-17-0.3.157-zh-CN.md) |
| 12 月 15 日 | [0.3.155 研究 R10](RELEASE-NOTES-2026-12-15-0.3.155-zh-CN.md) · [0.3.154 Qlib 修订](RELEASE-NOTES-2026-12-15-0.3.154-zh-CN.md) |
| 12 月 14 日 | [0.3.153 影子价格](RELEASE-NOTES-2026-12-14-0.3.153-zh-CN.md) |
| 12 月 8 日 | [0.3.146 运维故障确认](RELEASE-NOTES-2026-12-08-0.3.146-zh-CN.md) · [0.3.145 宏观数据告警](RELEASE-NOTES-2026-12-08-0.3.145-zh-CN.md) · [0.3.144 当日故障确认](RELEASE-NOTES-2026-12-08-0.3.144-zh-CN.md) · [0.3.143 行情健康](RELEASE-NOTES-2026-12-08-0.3.143-zh-CN.md) |
| 12 月 7 日 | [0.3.142 研究运行留存](RELEASE-NOTES-2026-12-07-0.3.142-zh-CN.md) · [0.3.141 腾讯价格口径](RELEASE-NOTES-2026-12-07-0.3.141-zh-CN.md) |
| 12 月 6 日 | [0.3.140 收益对账](RELEASE-NOTES-2026-12-06-0.3.140-zh-CN.md) · [0.3.139 首次放行告警](RELEASE-NOTES-2026-12-06-0.3.139-zh-CN.md) · [0.3.138 结算与轮动](RELEASE-NOTES-2026-12-06-0.3.138-zh-CN.md) · [0.3.137 归因显著性](RELEASE-NOTES-2026-12-06-0.3.137-zh-CN.md) |
| 12 月 6 日 | [0.3.136 策略门禁](RELEASE-NOTES-2026-12-06-0.3.136-zh-CN.md) · [0.3.135 任务告警](RELEASE-NOTES-2026-12-06-0.3.135-zh-CN.md) · [0.3.134 旧数据导入](RELEASE-NOTES-2026-12-06-0.3.134-zh-CN.md) · [0.3.133 收益与投递](RELEASE-NOTES-2026-12-06-0.3.133-zh-CN.md) |
| 12 月 6 日 | [0.3.132 归因时效](RELEASE-NOTES-2026-12-06-0.3.132-zh-CN.md) · [0.3.131 退役单元告警](RELEASE-NOTES-2026-12-06-0.3.131-zh-CN.md) · [0.3.130 自然运行](RELEASE-NOTES-2026-12-06-0.3.130-zh-CN.md) · [0.3.129 结算日历](RELEASE-NOTES-2026-12-06-0.3.129-zh-CN.md) |
| 11 月 30 日 | [0.3.128 研究对账](RELEASE-NOTES-2026-11-30-0.3.128-zh-CN.md) |
| 11 月 28 日 | [0.3.123 指数收盘](RELEASE-NOTES-2026-11-28-0.3.123-zh-CN.md) · [0.3.122 回测检索](RELEASE-NOTES-2026-11-28-0.3.122-zh-CN.md) · [0.3.121 最新回测](RELEASE-NOTES-2026-11-28-0.3.121-zh-CN.md) |
| 11 月 26 日 | [0.3.120 行情批次](RELEASE-NOTES-2026-11-26-0.3.120-zh-CN.md) · [0.3.119 日报后验收](RELEASE-NOTES-2026-11-26-zh-CN.md) |
| 11 月 25 日 | [0.3.118 结算窗口](RELEASE-NOTES-2026-11-25-zh-CN.md) |
| 11 月 24 日 | [0.3.108 冻结基线至 0.3.116](RELEASE-NOTES-2026-11-24-zh-CN.md) |
