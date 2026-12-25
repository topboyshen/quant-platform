# quant-platform 中文指南

[English](README.md) · [架构与任务时间表](ARCHITECTURE.md#4-production-daily-timeline-scheduled-cst) · [开发与测试](app/README.md#tests-and-ci) · [文档索引](#7-文档索引)

| 要做的事 | 从这里开始 |
|---|---|
| 开发应用 | [后端](app/backend/qp/) · [前端](app/frontend/src/) · [测试](app/backend/tests/) |
| 追查日常任务 | [任务入口](app/backend/qp/jobs/) · [定时器](app/deploy/systemd/) · [上游检查](app/deploy/JOB-GATES.md) |
| 核验研究与信号 | [研究校验](app/deploy/RESEARCH-VALIDATION-2026-12-15.md) · [自然观察](app/deploy/NATURAL-OBSERVATION-PROVENANCE-2026-12-18.md) · [记录链与归因](app/deploy/CHAIN-SHADOW-RUNBOOK.md) |
| 发布与恢复 | [切换与回退](app/deploy/RELEASE-ACTIVATION.md) · [备份与恢复](app/deploy/BACKUP-RESTORE-RUNBOOK.md) · [已知限制](app/deploy/KNOWN-LIMITATIONS.md) |

**nnG8 测试发布**　[2026-12-25 的 0.3.168 记录](app/deploy/RELEASE-NOTES-2026-12-25-0.3.168-zh-CN.md)包含源码版本、清单核对、回退版本和只读检查命令。运行版本以主机发布清单和健康接口为准。历史收据见[第 8 节](#8-版本与依据)。

## 1. 这是什么

quant-platform 是 nnG8 量化研究与信号平台的统一仓库。它把原先分散的 trading-radar、QuantDinger、research 等栈作为**只读历史快照**导入，同时在 `app/` 下提供一个新内核：

- `app/backend`：FastAPI + SQLAlchemy 2 + Alembic，Python 包 `qp`，命令行 `qp`；
- `app/frontend`：Vue 3 + TypeScript + Vite + Naive UI，挂在 `/next/`；
- PostgreSQL 16：单库多 schema；
- `app/deploy`：systemd 单元、nginx 配置、发布/回滚脚本与运维 runbook。

它解决的问题不是「再做一个交易策略」，而是把**采集、研究、信号、报告、通知、运维**收进一个可审计、可回滚、边界清楚的内核。旧服务在 nnG8 上的运行路径不变；本仓库不向旧运行时写入。

一句话：**一个把量化研究与信号流程工程化的内核，研究结果只读，影子运行，不产生订单。**

## 2. 仓库结构

| 路径 | 角色 | 状态 |
|---|---|---|
| `app/backend` | FastAPI + SQLAlchemy 2 + Alembic，包 `qp`，CLI `qp` | 活跃内核 |
| `app/frontend` | Vue 3 + TypeScript + Naive UI，`/next/` | 活跃内核 |
| `app/deploy` | systemd、runbook、环境变量示例、发布脚本 | 活跃文档 |
| `market-data/research-data` | 研究/qlib 数据采集 | 活跃旧数据源 |
| `market-data/qlib-scripts` | 夜间 qlib 更新 | 活跃旧组件 |
| `research/astock` | AStock 早盘链 | 退役清单记录早盘生产任务已停用 |
| [`research/quant-ai-daily`](research/quant-ai-daily/README.md) | 2026-08-17 候选池、行情摘要及弃选回执 | 只读研究快照 |
| `research/research-ledger` | 研究台账 | 冻结的只读导入源 |
| `research/research-system-phase2` | phase2 运行状态 | 冻结的只读导入源 |
| `signals/trading-radar` | QuantDinger/radar 旧栈 | 运行时已退役，数据保留 |
| `signals/signal-bus` | 旧信号总线 | 2026-11-25 清查时无活跃单元 |
| `execution/quantdinger` | QuantDinger 供应商快照 | 运行时已退役 |
| `reports/daily-report-tracking` | 旧日报 | 冻结的只读源 |
| `ops/*`、`web/*` | 旧运维/面板/前端资产 | 混合状态，见退役路线图 |
| `archive/` | 只读归档区 | 暂空 |

来源与导入模式见[模块表](README.md#imported-legacy-modules)。旧系统的清查时间和退役阶段见[退役路线图](app/deploy/DECOMMISSION-ROADMAP.md)。

## 3. 主要模块

### 3.1 后端与数据模型

单个 PostgreSQL 16 数据库，按 schema 划分：

| schema | 用途 |
|---|---|
| `core` | 用户、会话、服务令牌 |
| `market` | 标的、交易日历、指数收盘、数据源健康 |
| `signals` | EOD 运行、目标决策、记录链、影子 |
| `research` | 导入的研究数据、C13/ETF 评分影子 |
| `reports` | 报告快照 |
| `notify` | outbox 与投递状态 |
| `ops` | 作业定义/运行、备份、健康、告警、清单 |
| `execution` | 预留的执行镜像 |
| `archive` | 预留 |

迁移由 Alembic 管理（`qp db upgrade`）。当前迁移 head 为 [`0022_retire_profit_radar`](app/backend/migrations/versions/0022_retire_profit_radar.py)，请用 `qp db check` 核对实际数据库。鉴权为单管理员账户加服务令牌（`qpst_…`，仅存 sha256）；会话 Cookie 为 HttpOnly、Secure、SameSite=Lax、Path=`/next/`。

### 3.2 作业与调度

- 作业注册表 `qp.jobs.registry` 为每次调用写一条 `ops.job_run`。
- 每个作业用 PostgreSQL advisory lock 防止重叠运行；可选 dedup key 让重试幂等。
- `QP_JOB_GATES=1` 启用同日上游门禁：上游缺失、失败或产物日期不符时，下游作业记为 `blocked`。默认关闭。
- systemd 定时器位于 `app/deploy/systemd`；生产完整列表以主机上的 `systemctl list-timers --all` 为准。

### 3.3 信号链（record chain）

ETF 记录链是 `target_decision` 的受控后继：

- **双写**：`signals.eod` 先写 `target_decision`，再由 `signals.chain.register_run` 追加不可变的 `chain_*` 行。
- **实现**：`signals/chain.py` 是对 `chain_base`（身份/原语）、`chain_writer`（双写/结果）、`chain_snapshot`（快照组装）的兼容 facade；历史 `qp.signals.chain` 导入面不变。
- **身份**：确定性 `decision_uid`、输入证据摘要、universe 与批次版本。
- **快照**：`chain_snapshot` 是读取信封，`chain_snapshot_item` 承载漏斗/样本/进度/损失分桶。
- **证据链接**：`chain_evidence_link` 记录 `sidecar_kind=db_row`、期望/实际摘要，以及 `present/verified`、`present/failed`、`missing/pending`。
- **读取开关**：`QP_CHAIN_READS=1` 读快照；缺快照时回退 `target_decision` 并标 `source=legacy_fallback`、`fallback=true`；`QP_CHAIN_READS_FALLBACK=0` 恢复严格空响应。
- **只读归因**：`GET /api/signals/chain/attribution` 与 `qp chain attribution` 使用最新结果修订、当前资格/状态，按六个维度分组；合格样本不足 30 条时明确不给出绩效结论；`migrated_v1` 且无 `raw_signals` 的行记为 `unknown`，不做推断。

外部产物（模型文件、冻结输入、导出的评分载荷）不当作决策，使用单独的**产物证据清单**绑定主机、属主、权限、字节数、版本与 SHA-256；只有身份与期望一致才标 `verified`，没有期望时标 `unknown`。

### 3.4 研究影子

- C13 轮动影子（`signals.rotation_shadow`）：250 日 top-8，每日运行；`forward` 与 `replay` 账户隔离。
- 规则影子 v2（`signals.rule_shadow`）：每日放量突破，只做影子。
- ETF 评分影子（`research.etf_score_run` / `etf_score`）：离线冻结模型产出 `latest.json` 与 `latest-5d.json`，`qp` 严格校验产物与内容后导入；20 日与 5 日是两个独立的观察版本。
- 研究导入（台账、phase2、QuantDinger 历史）都是只读镜像。

以上都不会写订单、发通知或生成正式决策。

### 3.5 报告与通知

- 15:50 EOD 报告：市场背景、风控门、信号漏斗、研究资格。
- 17:40 ETF 研究观察：20 日/5 日评分名单、C13 账户与持仓、数据质量；明确为研究观察，与 EOD 运营报告分开。
- 投递走 `notify.outbox`；`QP_SIGNALS_NOTIFY_MODE=shadow|live` 控制是否真实发送；`QP_NOTIFY_KILL_SWITCH` 与禁用文件是硬停。
- 失败的 live 投递不会被静默改写：outbox 与 attempt 历史保留失败，恢复需显式人工操作。

### 3.6 前端

`/next/` 下的只读/运营页面按域分组：

- 总览：市场、信号、研究、报告、运维五个业务模块的截止时间、完成状态、缺口与证据；
- 行情：健康、标的、日历、指数收盘、覆盖、导入；
- 研究：回测、AI 分析、研究项目、ETF 评分；
- 信号：运行、ETF 池、趋势、结果、影子、规则影子、轮动影子、链对比、策略横向对比；
- 报告：报告中心、投递记录；
- 运维：任务、监控、告警、对比、服务、覆盖、令牌；
- 设置。

### 3.7 运维

`ops.job_run` 记录每次运行；健康检查、告警、备份（`pg_dump -Fc`，14 天）、异地副本、恢复演练、`qp decommission inventory` 清单工具都在 `app/deploy` 与 `ops` 相关模块中。恢复演练只恢复到 scratch 数据库，不写生产数据。

## 4. 数据与口径

### 4.1 数据来源

- 行情主源与备用源由 `market` 模块采集；名称解析以腾讯为主源，东方财富备用源在 nnG8 出口 IP 上不可达，属于已记录的已知限制（`app/deploy/KNOWN-LIMITATIONS.md` KL-001）。
- 影子结果评估在原行情源失败时可回退新浪 K 线（PR #42）。
- 研究台账、phase2、QuantDinger 历史均为只读导入，不反向写入。

### 4.2 时间口径

生产日时间表按中国标准时间（CST）编排，完整表见 `ARCHITECTURE.md` §4。主链路：

```
15:30 EOD → 15:55 链快照 → 16:12 5 日窗口
16:45 仓外生成 ETF 评分 → 16:55 / 17:25 导入 → 17:40 研究观察报告
18:10 研究比对 → 18:15 自动冻结 → 18:30 双引擎自然对账
```

只有配置了重试时段的任务会在下一时段重试。失败记录保留在 `ops.job_run`，并计入观察分母。

### 4.3 结果口径

- 持有期 `HORIZONS = (1, 3, 5, 10, 20)` 个交易日（`app/backend/qp/signals/chain_base.py`）。
- 资格策略 `eligibility.v1`；归因样本门槛 30 条合格样本（`SAMPLE_THRESHOLD = 30`）。
- 结果取最新 revision；未成熟、未成交或缺少净收益的记录不进入成熟样本。
- 历史 `migrated_v1` 行缺少 `raw_signals` 时，信号类型记 `unknown`，不推断。
- 归因是分组观察排序，不是加仓/停止建议；低于门槛只能作描述性参考。

### 4.4 证据口径

- **失败关闭**：严格导入契约、产物哈希、交易日历覆盖、缺快照处理，都不静默推进状态。
- **不可变历史**：链行与证据链接只追加；重跑增加 attempt/revision，不改写。
- **证据诚实**：文件存在但没有期望哈希时是 `unknown`，不是 `verified`；失败/跳过的运行仍留在观察分母。
- **影子优先**：新策略只读运行并给出明确指标；没有预注册评估不晋级。

## 5. 运行方式

> 本地开发使用独立环境。发布前请核对目标数据库和[发布手册](app/deploy/RELEASE-ACTIVATION.md)。

### 5.1 前置条件

- Python 3.12；
- PostgreSQL 16（后端测试通过 `pgserver` 内嵌启动）；
- Node.js 22 与 npm（前端构建/测试）；
- 生产环境为 systemd + nginx，`qp-api` 监听 `127.0.0.1:18800`。

### 5.2 后端测试

按[安装和测试步骤](app/README.md#tests-and-ci)创建虚拟环境，安装 `requirements.lock` 和当前包。为嵌入式 PostgreSQL 单独指定可写的 `QP_TEST_PGDATA`，测试结束后关闭测试实例。

常规测试与仓库资源测试分开执行。后者通过 `--run-assets -m assets` 检查文档、锁文件、部署单元和前端源码。覆盖率门槛和完整检查项见 [CI 配置](.github/workflows/ci.yml)。

### 5.3 数据库与命令行

```bash
qp db upgrade     # 迁移到 head
qp db check       # 检查数据库是否在发布期望的 Alembic head
qp job list       # 列出注册作业
qp job run <name> # 手动运行一个作业
```

### 5.4 API 与前端

API 启动方式以 `app/deploy/systemd/qp-api.service` 为准：

```bash
uvicorn qp.api.main:app --host 127.0.0.1 --port 18800 --workers 1 --proxy-headers
```

前端：

```bash
cd app/frontend
npm ci
npm run dev      # 本地开发
npm run build    # vue-tsc + vite build
npm test         # Vitest
npm run smoke    # Playwright 冒烟（需要可登录的真实数据库）
```

### 5.5 发布

1. 先做数据库备份并执行 `qp db upgrade`；
2. 用 `app/deploy/bin/qp-release-venv` 按 `requirements-runtime.lock` 构建发布 venv；
3. 用 `app/deploy/bin/qp-release-activate` 切换 `current`：校验发布与数据库 head、原子切换、重启 `qp-api`、轮询健康、可选冒烟；任一步失败自动切回上一版代码与 venv；
4. 自动回滚**不降级数据库**；若已执行迁移，需按备份/恢复 runbook 单独处理。

## 6. 边界与免责

- 本项目是研究与信号工程平台，**不构成投资建议，也不承诺任何收益**。仓库与本文档不发布任何业绩、资金或实盘运营数据。
- ETF 评分、C13 轮动、规则影子、绩效归因都是**只读研究/观察**；不产生订单，不生成正式交易决策。
- **测试通过不等于策略有效**；CI 绿色只证明代码与测试，不证明自然样本、策略有效性或未来表现。
- **验收 PASS（含 `natural_pass=true`）不等于可实盘**：它只说明验收作业按自然时序完成、检查项与通知链路通过，不评价策略盈亏，也不产生 `live allowed` 决策或实盘授权。
- **legacy / live / shadow 口径不同**：门禁只统计 live EOD（`legacy_run_id IS NULL`）中 `decision_state='allowed'`、`raw_trigger_count>0` 且已有成熟 T+20 结果的样本；legacy 导入样本、shadow/counterfactual 与 no-trigger 基线均不计入，shadow 结果也不可执行。判定规则详见 [`SIGNAL-GO-LIVE-GATE.md`](app/deploy/SIGNAL-GO-LIVE-GATE.md)。
- 发布内容需核对[发布清单和部署回执](app/deploy/RELEASE-NOTES-2026-12-25-0.3.168-zh-CN.md)。合并提交、测试结果和策略实盘授权分别记录。
- 旧模块是历史快照，按 `DECOMMISSION-ROADMAP.md` 冻结；第三方组件（QuantDinger、qlib 等）遵循其各自许可证与商标声明。仓库根目录未发现 LICENSE 文件，本仓库自身的授权方式需由维护者确认。
- 数据源可用性、交易日历与第三方接口都可能变化；已知限制见 `app/deploy/KNOWN-LIMITATIONS.md`。

## 7. 文档索引

| 主题 | 文档 |
|---|---|
| 应用与质量 | [架构](ARCHITECTURE.md) · [开发说明](app/README.md) · [类型检查](app/deploy/TYPE-CHECK-BASELINE.md) · [工程评分历史](app/deploy/PLATFORM-SCORECARD-2026-11-25.md) |
| 行情与研究 | [Qlib 数据镜像](app/deploy/MARKET-COMPARE-QLIB-REVISION-2026-12-15.md) · [研究导入与对账](app/deploy/M5-SHADOW-RUNBOOK.md) · [数据冻结](app/deploy/RESEARCH-FREEZE-LAYER-2026-12-15.md) · [外部证据](app/deploy/EVIDENCE-MANIFEST.md) |
| 历史研究 | [长周期](research/phase2-longhistory-20261209/README.md) · [质量](research/phase3-quality-20261210/PROTOCOL.md) · [盈利候选](research/phase4-profit-candidates-20261210/COMPARISON.md) · [轮动](research/phase5-rotation-20261210/COMPARISON.md) |
| 信号与报告 | [链快照与归因](app/deploy/CHAIN-SHADOW-RUNBOOK.md) · [通知切换](app/deploy/M4-LIVE-RUNBOOK.md) · [上游门禁](app/deploy/JOB-GATES.md) · [信号准入](app/deploy/SIGNAL-GO-LIVE-GATE.md) |
| 发布与运维 | [发布激活](app/deploy/RELEASE-ACTIVATION.md) · [已知限制](app/deploy/KNOWN-LIMITATIONS.md) · [恢复演练记录](app/deploy/RESTORE-DRILL-2026-11-25.md) · [第三轮复评](app/deploy/REVIEW-2026-12-23.md) |
| 历史系统 | [冻结基线](app/deploy/FREEZE-BASELINE-2026-11-24.md) · [退役路线图](app/deploy/DECOMMISSION-ROADMAP.md) · [M9 证据](app/deploy/M9-EXIT-EVIDENCE-2026-11-25.md) · [归档政策](archive/README.md) |

## 8. 版本与依据

### 8.1 版本口径

- [2026-12-25 测试发布](app/deploy/RELEASE-NOTES-2026-12-25-0.3.168-zh-CN.md)对应 `41d33ec9`，数据库版本为 `0022`。Git 标签只覆盖部分历史版本，部署状态以激活回执为准。
- 版本映射：`#59`→`.112`；`#61` 同版；`#62`→`.113`；`#63`→`.114`；`#64`→`.115`；`#65`/`#66`→`.116`；`#72`→`.117`；`#74`→`.118`（`#73` 文档随版）；`#67`/`#69`/`#75` 为文档或测试改动，未单独发版；`#116`→`.129`；`#117`→`.130`；`#118`–`#122`→`.131`；`#127`→`.132`；`#130`→`.133`；`#131`→`.134`；`#134`→`.135`；`#136`→`.136`；`#138`→`.137`；`#140`→`.138`；`#142`→`.139`；`#144`→`.140`；`#145`→`.141`；`#148`→`.142`；`#150`→`.143`。
- 2026-12-23 核对的发布基线见[发布清单](app/deploy/REVIEW-2026-12-23.md)。冻结起点和历史混合版本日见[冻结记录](app/deploy/FREEZE-BASELINE-2026-11-24.md)。[^freeze]
- `0.3.143`、`0.3.142`、`0.3.141`、`0.3.140`、`0.3.139` 均有完整发布记录（版本、完整源码 SHA、内容 SHA256、数据库 head、部署前备份、激活回执、上一版/回滚目标）；`.139` 与 `.140` 无迁移（DB `0017`），`.141` 应用 `0017 → 0018`，`.142` 与 `.143` 无迁移（DB `0018`）。
- `0.3.108` 是历史冻结基线；`.109` 仅有间接记录，`.110`–`.116` 均有直接部署收据；`.117` 有 release 目录与部署前备份、未找到自身激活收据；`.118` 有直接部署记录。`.112` 包含 #59 C13 账户口径修正与 #61 README；`.113`–`.115` 为同日“曾失败”标记修正；`.116` 包含 #65 health/基准口径与 #66 容器告警修复；`.117` 包含 #72 correctness batch 1；`.118` 包含 #74 日历收益窗口/OHLC 校验与 #73 评分文档。
- 更早的同日版本链见 [`app/deploy/RELEASE-NOTES-2026-11-24-zh-CN.md`](app/deploy/RELEASE-NOTES-2026-11-24-zh-CN.md)；历史版本 `.143` 见 [`app/deploy/RELEASE-NOTES-2026-12-08-0.3.143-zh-CN.md`](app/deploy/RELEASE-NOTES-2026-12-08-0.3.143-zh-CN.md)；相邻版本见 [`RELEASE-NOTES-2026-12-07-0.3.142-zh-CN.md`](app/deploy/RELEASE-NOTES-2026-12-07-0.3.142-zh-CN.md) 与 [`RELEASE-NOTES-2026-12-07-0.3.141-zh-CN.md`](app/deploy/RELEASE-NOTES-2026-12-07-0.3.141-zh-CN.md)。

[^freeze]: 冻结起点保持 2026-11-25 11:03 CST；2026-11-24 记录为 `.105`–`.111` 混合版本日，2026-11-25 为 `.112`–`.118` 混合版本日；`.121`–`.123` 于 2026-11-28、`.124`–`.126` 于 2026-11-29、`.127`–`.128` 于 2026-11-30 激活；`.129`–`.140` 于 2026-12-06 激活；`.141` 与 `.142` 于 2026-12-07 激活；`.143` 于 2026-12-08 激活。

### 8.2 #56–#66 逐项状态

> 「验收结果」只摘录对应部署收据原文；没有收据的项目标「待核实」，不自行推断。

| PR | 合并提交 | 部署版本 | 验收结果（收据摘录） | 依据收据 / 证据强度 |
|---|---|---|---|---|
| #56 | `b4754b3`[^sha56] | `0.3.109-entry-basis-dd8df677`（间接记录） | **待核实**（未找到 `0.3.109` 自身收据） | `0.3.110` 收据「上一版」；证据强度：间接 |
| #57 | `ed99f93`[^sha57] | `0.3.110-r10-attribution-27f18306` | `test_m5_compare.py` 8 passed；ruff 通过；`DB_CHECK_OK`→`ACTIVATE_OK`；health 200；`.110` active、firing 0；部署后手工重跑 research.compare：**PASS 11/11**；当日 EOD daily `live/sent`、ETF shadow `live/sent`、acceptance `PASS/natural`、chain window PASS 5/5 | `qp-r10-fix-deploy-20261124/DEPLOY-RECEIPT.md`；证据强度：直接 |
| #58 | `d103bc5`[^sha58] | `0.3.111-overview-chain-window-2c515008` | 后端 501 passed / 45 skipped；覆盖 88.29%；ruff 通过；`DB_CHECK_OK`→`ACTIVATE_OK`；health 200；生产只读 `_signals_module(2026-11-24)`：`status=ok`、`gaps=[]`；chain_window PASS 5/5；EOD success/blocked | `qp-overview-chain-window-deploy-20261124/DEPLOY-RECEIPT.md`；证据强度：直接 |
| #59 | `6f8d2a2` | `0.3.112-c13-readme-9c96e997` | C13 账户口径修正；后端 501 passed / 45 skipped；覆盖 88.29%；`DB_CHECK_OK`→`ACTIVATE_OK`；health 200；`_rotation_block` 返回 forward 账户 | `qp-c13-readme-deploy-20261125/DEPLOY-RECEIPT.md`；直接 |
| #60 | `3f585b5` | 未部署（纯文档） | 中文 README / 11-24 版本说明 | 仓库记录；无部署 |
| #61 | `4dc3de7` | `0.3.112-c13-readme-9c96e997` | README/CI 口径修正，随 #59 同版部署 | `qp-c13-readme-deploy-20261125/DEPLOY-RECEIPT.md`；直接 |
| #62 | `1db3128` | `0.3.113-same-day-failure-74e40fd0` | 同日曾失败标记；后端 503 passed / 45 skipped；覆盖 88.39%；CI 全绿 | `qp-day-window-deploy-20261125/DEPLOY-RECEIPT.md`；直接 |
| #63 | `e01936f` | `0.3.114-result-fail-e786abc1` | 识别 succeeded/result FAIL；CI 全绿 | `qp-day-window-deploy-20261125/DEPLOY-RECEIPT.md`；直接 |
| #64 | `ee310c9` | `0.3.115-day-window-e66f231f` | SQL 限定同日窗口；生产验证 11-24 research.compare run 13934 result FAIL → 13971 恢复；health 200 | `qp-day-window-deploy-20261125/DEPLOY-RECEIPT.md`；直接 |
| #65 | `ddba42c` | `0.3.116-health-inventory-8375f5c8` | health 返回 RELEASE_NAME；基准降级 warning；README/冻结基线更新 | `qp-health-benchmark-deploy-20261125/DEPLOY-RECEIPT.md`；直接 |
| #66 | `0a48377` | `0.3.116-health-inventory-8375f5c8` | 无 name 容器行不再告警；container:None resolved；health version=`0.3.116-health-inventory-8375f5c8`、package_version=0.1.0 | 同上；直接 |

- #56 的部署版本只能从 `0.3.110` 收据的「上一版」间接得到。`0.3.110` 发布内容清单包含 `backend/qp/signals/entry_basis.py`（#56 新增文件），可佐证 #56 代码已进入 `0.3.110`，但不能替代 `0.3.109` 自身的部署验收。[^56]
- #57–#64 的验收结果按对应收据摘录；#56 仍只有间接记录，#60 为纯文档未部署。
- 表中收据目录为本地部署证据，未随仓库发布；保留目录名以便追溯。

[^sha56]: 全 SHA `b4754b343ea01e8ea70f237ad4233d801207d317`，合并时间 2026-11-24 17:51:06 +0800。
[^sha57]: 全 SHA `ed99f93c30671fe245205d04b72d0431d7099c4a`，合并时间 2026-11-24 18:49:16 +0800。
[^sha58]: 全 SHA `d103bc55d5b0e555e2b2b9898b7ccbb795da3226`，合并时间 2026-11-24 19:12:17 +0800。
[^sha59]: 全 SHA `6f8d2a288589ef564a73a21118459f7c8e81ade7`，合并时间 2026-11-24 20:43:59 +0800。
[^56]: `0.3.110` 收据原文：「上一版：`0.3.109-entry-basis-dd8df677`」。未找到 `0.3.109` 的发布包、发布目录或自身收据；`0.3.110` 的回滚目标也写为 `.109`。`0.3.110` 的部署前备份为 `qp-pre-0.3.110-20261124T1851.dump`，据此可推断 `.109` 在 18:51 前已激活，但收据未记录其部署时间与验收结果。

### 8.3 2026-11-25 后续 PR 与发布

| PR | 合并提交 | 版本 / 部署 | 说明 | 证据 |
|---|---|---|---|---|
| #67 | `62002a6` | 未单独发版（文档） | 冻结基线更新至 `.116` | 仓库提交 |
| #69 | `2181f03` | 未发版（测试） | M4 fixture JSON 保持 LF | 仓库提交 |
| #72 | `b58a834` | `0.3.117-correctness-batch1-f531e552` | correctness batch 1；2026-11-25 15:18 激活 | release 目录 + `qp-pre-0.3.117-20261125T1518.dump`；未找到自身激活收据 |
| #73 | `cf6e19d` | `0.3.118`（文档随版） | 工程评分与优化方案；随 `.118` 进入 `deploy/` | §8.1 发布记录 |
| #74 | `9a108cc` | `0.3.118-outcome-window-6f60f5a8` | 日历收益窗口、共享 OHLC 校验、`--reconcile` | [`RELEASE-NOTES-2026-11-25-zh-CN.md`](app/deploy/RELEASE-NOTES-2026-11-25-zh-CN.md)；直接 |
| #75 | `23333cb` | 未发版（文档） | 补 0.3.118 发布记录 | 仓库提交 |
| #84 | `aa4755a` | `0.3.119-acceptance-after-daily-report-6e5e111d` | acceptance 移到 17:50，晚于 17:40 日报；2026-11-26 10:12 激活 | [`RELEASE-NOTES-2026-11-26-zh-CN.md`](app/deploy/RELEASE-NOTES-2026-11-26-zh-CN.md)；直接 |
| #86 | `4f7047c` | `0.3.120-market-generation-bce0f98e` | 跨 Qlib 代次只比较 coverage.valid；2026-11-26 19:17 激活 | [`RELEASE-NOTES-2026-11-26-0.3.120-zh-CN.md`](app/deploy/RELEASE-NOTES-2026-11-26-0.3.120-zh-CN.md)；直接 |
| #93 | `68902b4` | `0.3.121-backtest-latest-7dfcb452` | 回测明细新增最新成交视图，默认仍为最早；2026-11-28 14:22 激活 | [`RELEASE-NOTES-2026-11-28-0.3.121-zh-CN.md`](app/deploy/RELEASE-NOTES-2026-11-28-0.3.121-zh-CN.md)；直接 |
| #94 | `bf45bc2` | `0.3.122-backtest-search-recovery-ad12fb37` | 回测列表在空结果/错误后可继续查询；2026-11-28 16:30 激活 | [`RELEASE-NOTES-2026-11-28-0.3.122-zh-CN.md`](app/deploy/RELEASE-NOTES-2026-11-28-0.3.122-zh-CN.md)；直接 |
| #100 | `f0c51f12` | `0.3.123-index-close-union-5f698f20` | 指数收盘明细按（指数，交易日）取新平台与旧缓存并集；2026-11-28 18:31 激活 | [`RELEASE-NOTES-2026-11-28-0.3.123-zh-CN.md`](app/deploy/RELEASE-NOTES-2026-11-28-0.3.123-zh-CN.md)；直接 |
| #103 | `5943d496` | `0.3.124-signals-run-detail-ac7dcc6f` | 信号运行明细串号修复；2026-11-29 11:19 激活 | `.128` 记录附录；审计 `production-release-5943d496`；回执 thread=242 #267 |
| #104 | `62059bc8` | `0.3.125-monitor-running-count-f9176acc` | 监控容器运行计数只计 `state=running`；2026-11-29 12:03 激活 | `.128` 记录附录；审计 `production-release-62059bc8`；回执 thread=272 #289 |
| #105 | `855b55c1` | `0.3.126-calendar-explicit-closed-90bc6832` | 交易日历显式休市冲突漏报修复；2026-11-29 16:31 激活 | `.128` 记录附录；审计 `production-release-855b55c1`；回执 thread=295 #314 |
| #107/#108 | `0a259f2a` | `0.3.127-outcome-backup-joint-4d8ba9e8` | A 收益修订精度 + B 可恢复备份联合发布；2026-11-30 11:00 激活 | `.128` 记录附录；审计 `production-release-0a259f2a`；回执 thread=317 #404 |
| #109 | `b4675542` | `0.3.128-research-compare-report-5b69089f` | 研究对账源表读取失败仍生成报告；2026-11-30 11:52 激活 | [`RELEASE-NOTES-2026-11-30-0.3.128-zh-CN.md`](app/deploy/RELEASE-NOTES-2026-11-30-0.3.128-zh-CN.md)；直接 |
| #116 | `721fd04` | `0.3.129-outcomes-calendar-95a6d6b4` | 收益 price basis 冲突与日历 maturity 门禁；2026-12-06 09:17 激活 | [`RELEASE-NOTES-2026-12-06-0.3.129-zh-CN.md`](app/deploy/RELEASE-NOTES-2026-12-06-0.3.129-zh-CN.md)；事后补录，激活 stdout 未保留 |
| #117 | `4e7b7a2` | `0.3.130-t21-eod-natural-e5cbf999` | A8 出站重试范围与回执窗口修复、自然验收守卫；`.130` 主体 | [`.130` 核查记录](app/deploy/RELEASE-NOTES-2026-12-06-0.3.130-zh-CN.md)；main CI 5/5 success |
| #118 | `79523c7` | `0.3.131`（文档随版） | 当前状态文档刷新到 `.130`：README、ARCHITECTURE、冻结基线、M9 runbook/checklist | [`RELEASE-NOTES-2026-12-06-0.3.131-zh-CN.md`](app/deploy/RELEASE-NOTES-2026-12-06-0.3.131-zh-CN.md)；直接 |
| #119 | `2b39709` | `0.3.131-retired-unit-alerts-da89860b` | frontend 开发工具链安全升级：glob 14.0.6、minimatch 11.0.10、cross-spawn 7.1.2 | 同上；`npm audit` 0 |
| #120 | `1df0782` | `0.3.131-retired-unit-alerts-da89860b` | legacy `web/qd-frontend` terser 5.48.0 → 5.51.4（仅 pnpm-lock） | 同上；Dependabot PR |
| #121 | `b1a77e1` | `0.3.131-retired-unit-alerts-da89860b` | `.github/dependabot.yml` 忽略退役 `web/qd-frontend` 依赖更新 | 同上；配置校验 success |
| #122 | `4df1cdb` | `0.3.131-retired-unit-alerts-da89860b` | `RETIRED_UNITS`：退役 unit 不再告警，旧告警自动 resolve；首条为 calendar refresh | 同上；main CI 5/5 |

### 8.4 2026-11-25 生产运行状态核对

核对时间 2026-11-25 22:44 CST：

- **通知模式**：`QP_NOTIFY_MODE=shadow`、`QP_SIGNALS_NOTIFY_MODE=live`、
  `QP_NOTIFY_KILL_SWITCH=0`，`/etc/qp/notify.disabled` 不存在。
- **outbox**：18 条 `live/sent`、219 条 `shadow/shadowed`，无 pending/failed；
  最近 live 包括 `watchdog:2026-11-25:daily`、`etf-shadow:2026-11-25`、
  `attribution-weekly:2026-W48`。`delivery_attempt` 记录 outbox 237 为
  `live`、`ok=true`、`latency_ms=930`、`message_id=4744`。
- **定时器**：42/42 个 qp timer active，关键 timer 均 enabled；`qp-notify.timer`
  每 2 分钟运行，最近 `notify.send` 均为 `succeeded`；`systemctl --failed` 为 0。
- **口径修正**：`M4-LIVE-RUNBOOK.md` 原写“live 只让 watchdog 的 failure/daily 变为
  live”，与实际不符；ETF 研究观察与每周绩效归因也使用
  `QP_SIGNALS_NOTIFY_MODE`（代码与 `CHAIN-SHADOW-RUNBOOK.md` 一致）。runbook 已改为
  列出这三类；运维/健康通知仍由 `QP_NOTIFY_MODE=shadow` 保持 shadow。

## 9. 记录范围

- #56 的 `0.3.109` 版本仅见于后续收据，尚未找到该版本自己的激活记录。
- PR #20–#52 中，已有直接收据的包括 #44、#46、#47 和 #48。其余版本归属尚未逐条核实。
- 测试数与覆盖率对应各发布时点。复查具体提交时请查看对应的 CI 运行记录。
- 仓库根目录没有 LICENSE 文件，使用第三方快照前请查看各自的许可证。
