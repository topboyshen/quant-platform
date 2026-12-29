# quant-platform 中文指南

[English](README.md) · [架构与时间表](ARCHITECTURE.md#4-production-daily-timeline-scheduled-cst) · [研究目录](research/README.md) · [部署与恢复](app/deploy/README.md) · [版本依据](#8-版本与依据)

项目处于**开发和测试观察阶段**。日常开发在 `app/`，研究脚本和实验记录在 `research/`。调整旧组件前先查它的来源和运行边界。

| 我要做什么 | 从哪里开始 |
|---|---|
| 第一次运行或提交前检查 | [安装依赖](app/README.md#tests-and-ci) → 在仓库根运行 `make help`、`make check` |
| 修改页面或接口 | [路由](app/frontend/src/router.ts) → [页面](app/frontend/src/views/) → [API](app/backend/qp/api/) → [测试](app/backend/tests/) |
| 排查缺数、任务失败或通知 | [定时器](app/deploy/systemd/) → [任务注册](app/backend/qp/jobs/registry.py) → [上游条件](app/deploy/JOB-GATES.md) → [投递状态](app/deploy/NOTIFY-DELIVERY-STATES-2026-12-06.md) |
| 核对研究和影子结果 | [阶段协议与报告](research/README.md) · [观察凭证](app/deploy/NATURAL-OBSERVATION-PROVENANCE-2026-12-18.md) · [记录链与归因](app/deploy/CHAIN-SHADOW-RUNBOOK.md) |
| 复核模拟账户 | [个人月结、提款压力测试与本地交割单核对](research/PERSONAL-ACCOUNT.md) |
| 验证收益来源 | [同风险对照、费用与回撤归因、前向证据](research/RETURN-SOURCES-GUIDE.md) |
| 核对个人账户全成本 | [独立现金副本、低换手对照、逐笔开支与月度复核](research/FULL-COST-GUIDE.md) |
| 核对市场择时 | [ETF 趋势与宽度、减仓回补、四账户及成本对照](research/TREND-GUIDE.md) |
| 复验、部署或恢复 | [开发验收](app/deploy/DEVELOPMENT-REVIEW-2026-12-25.md) · [发布记录与操作手册](app/deploy/README.md) · [已知限制](app/deploy/KNOWN-LIMITATIONS.md) |

## 1. 这是什么

平台在 nnG8 上采集行情、计算信号、验证研究结果，再通过报告和通知展示当日状态。后端使用 Python 3.12、FastAPI、SQLAlchemy 和 PostgreSQL 16，前端使用 Vue 3 和 TypeScript，入口为 `/next/`。研究与影子流程不下单。

## 2. 仓库结构

| 区域 | 内容与使用方式 |
|---|---|
| [app/backend](app/backend/) · [app/frontend](app/frontend/) | 当前应用、迁移、接口、界面和测试。维护日常信号逻辑从 [qp/signals](app/backend/qp/signals/) 开始。 |
| [app/deploy](app/deploy/README.md) | 系统单元、脚本、常用操作和按日期留存的发布记录。 |
| [research](research/README.md) | 阶段二至五的目录随应用发布。其余目录包括外部导入源、离线检查和历史样例。 |
| [market-data](market-data/) · [ops](ops/) | 旧行情采集、运维组件和配置模板。应用侧的行情读取逻辑见 [qp/market](app/backend/qp/market/)。 |
| [signals](signals/) · [execution](execution/) · [reports](reports/) · [web](web/) | 导入的旧系统和供应商快照。两套 QuantDinger 源码有差异，各自保留来源与许可证。 |
| [docs](docs/imports.md) · [archive](archive/README.md) | 前者存放导入清单及历史版本依据，后者按退役政策预留。 |
| [tools](tools/) · [Makefile](Makefile) · [CI](.github/workflows/ci.yml) | 本地验证入口与持续集成。 |

仓库路径和主机运行路径分开管理。查看[导入对应关系](docs/imports.md)及[退役路线图](app/deploy/DECOMMISSION-ROADMAP.md)时请核对清查日期。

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
- `QP_JOB_GATES=1` 启用同日上游门禁：上游缺失或执行失败时，下游作业记为 `blocked`。仍需另查实际消费的产物和日期。默认关闭。
- systemd 定时器位于 `app/deploy/systemd`；生产完整列表以主机上的 `systemctl list-timers --all` 为准。

### 3.3 信号链（record chain）

ETF 记录链是 `target_decision` 的受控后继：

- **双写**：`signals.eod` 先写 `target_decision`，再由 `signals.chain.register_run` 追加不可变的 `chain_*` 行。
- **实现**：`signals/chain.py` 是对 `chain_base`（身份/原语）、`chain_writer`（双写/结果）、`chain_snapshot`（快照组装）的兼容 facade；历史 `qp.signals.chain` 导入面不变。
- **身份**：确定性 `decision_uid`、输入证据摘要、universe 与批次版本。
- **快照**由 `chain_snapshot` 记录读取范围，`chain_snapshot_item` 保存漏斗、样本和损失分桶。
- **证据链接**：`chain_evidence_link` 记录 `sidecar_kind=db_row`、期望/实际摘要，以及 `present/verified`、`present/failed`、`missing/pending`。
- **读取开关**：`QP_CHAIN_READS=1` 读快照；缺快照时回退 `target_decision` 并标 `source=legacy_fallback`、`fallback=true`；`QP_CHAIN_READS_FALLBACK=0` 恢复严格空响应。
- **只读归因**可通过 `GET /api/signals/chain/attribution` 和 `qp chain attribution` 查询。两者按最新结果修订和当前资格，分六个维度统计。`migrated_v1` 且无 `raw_signals` 的行记为 `unknown`，不做推断。

外部产物（模型文件、冻结输入、导出的评分载荷）不当作决策，使用单独的**产物证据清单**绑定主机、属主、权限、字节数、版本与 SHA-256；只有身份与期望一致才标 `verified`，没有期望时标 `unknown`。

### 3.4 研究影子

- C13 轮动影子（`signals.rotation_shadow`）：250 日 top-8，每日运行；`forward` 与 `replay` 账户隔离。
- 规则影子 v2（`signals.rule_shadow`）：每日放量突破，只做影子。
- ETF 评分影子（`research.etf_score_run` / `etf_score`）：离线冻结模型产出 `latest.json` 与 `latest-5d.json`，`qp` 严格校验产物与内容后导入；20 日与 5 日是两个独立的观察版本。
- 研究导入（台账、phase2、QuantDinger 历史）都是只读镜像。

影子计算与日报投递分开执行，研究结果不生成订单或正式决策。

### 3.5 报告与通知

- 15:50 EOD 报告：市场背景、风控门、信号漏斗、研究资格。
- 17:40 ETF 研究观察分别显示 20 日和 5 日的可评数、总行数与截止日。账户、基准和等权收益分单日与累计。缺少前一开市日净值时，单日值待更新。
- 上面是分开发送的时间表。若启用 `QP_SIGNALS_COMBINED_REPORT`，两份内容在 17:40 合并。
- 投递走 `notify.outbox`；`QP_SIGNALS_NOTIFY_MODE=shadow|live` 控制是否真实发送；`QP_NOTIFY_KILL_SWITCH` 与禁用文件是硬停。
- 失败的 live 投递不会被静默改写：outbox 与 attempt 历史保留失败，恢复需显式人工操作。

### 3.6 前端

`/next/` 下的只读/运营页面按域分组：

- 总览：市场、信号、研究、报告、运维五个业务模块的截止时间、完成状态、缺口与证据；
- 行情：健康、标的、日历、指数收盘、覆盖、导入；
- 研究首页显示[下一交易日信号](app/deploy/RESEARCH-LIBRARY.md)，另有成果总览、组合测算、回测、AI 分析、研究项目和 ETF 评分。
- 信号：运行、ETF 池、趋势、结果、影子、规则影子、轮动影子、链对比、策略横向对比；
- 报告：报告中心、投递记录；
- 运维：任务、监控、告警、对比、服务、覆盖、令牌；
- 设置。

### 3.7 运维

`ops.job_run` 记录每次运行。健康检查、告警、备份、恢复演练及 `qp decommission inventory` 清单工具见 `app/deploy` 与 `ops` 相关模块。每天 03:50 执行本机日备（`pg_dump -Fc`，默认保留 14 天），04:15 在本机导出供 Unraid 拉取。确认异机实收需要接收端证据。季度[恢复演练](app/deploy/BACKUP-RESTORE-RUNBOOK.md)在独立 PostgreSQL 集群建立临时库，使用本机日备。对照端只读，集群身份相同或无法确认时拒绝建库。

## 4. 数据与口径

### 4.1 数据来源

- 行情主源与备用源由 `market` 模块采集；名称解析以腾讯为主源，东方财富备用源在 nnG8 出口 IP 上不可达，属于已记录的已知限制（`app/deploy/KNOWN-LIMITATIONS.md` KL-001）。
- 影子结果评估在原行情源失败时可回退新浪 K 线（PR #42）。
- 研究台账、phase2、QuantDinger 历史均为只读导入，不反向写入。

### 4.2 时间口径

以下是主要任务的北京时间。其他任务及重试时段见[调度表](ARCHITECTURE.md#4-production-daily-timeline-scheduled-cst)。

```
15:30 EOD → 15:55 链快照 → 16:12 5 日窗口
16:45 仓外生成 ETF 评分 → 16:55 / 17:25 导入 → 17:40 研究观察报告
17:50 独立数据质量与投递验收 → 18:10 研究比对 → 18:15 自动冻结 → 18:30 双引擎自然对账
```

只有配置了重试时段的任务会在下一时段重试。失败记录保留在 `ops.job_run`，并计入观察分母。

### 4.3 结果口径

- 持有期 `HORIZONS = (1, 3, 5, 10, 20)` 个交易日（`app/backend/qp/signals/chain_base.py`）。
- 归因分析使用 `eligibility.v1` 筛选样本。`SAMPLE_THRESHOLD = 30` 仅用于说明统计样本量是否充足，不影响收盘信号显示。
- 结果取最新 revision；未成熟、未成交或缺少净收益的记录不进入成熟样本。
- 历史 `migrated_v1` 行缺少 `raw_signals` 时，信号类型记 `unknown`，不推断。
- 归因结果用于比较各组的历史表现。样本不足时仅作描述性参考。

### 4.4 证据口径

- **失败关闭**：严格导入契约、产物哈希、交易日历覆盖、缺快照处理，都不静默推进状态。
- **不可变历史**：链行与证据链接只追加；重跑增加 attempt/revision，不改写。
- **证据诚实**：文件存在但没有期望哈希时是 `unknown`，不是 `verified`；失败/跳过的运行仍留在观察分母。
- **影子优先**：新策略只读运行并给出明确指标；没有预注册评估不晋级。

## 5. 运行方式

### 5.1 本地开发与测试

在 Linux 上按[应用开发说明](app/README.md#tests-and-ci)准备 Python 3.12 虚拟环境、锁定依赖及 Node.js 22。以下命令都在仓库根执行。

| 命令 | 检查范围 |
|---|---|
| `make help` | 列出入口，默认不执行任务 |
| `make docs` | 检查指南、相对链接、索引覆盖和忽略规则 |
| `make verify` | 用合成数据复验关键反例，标准输出为 JSON |
| `make backend` · `make assets` | 分别跑常规后端和仓库资产测试，每次使用独立临时 PostgreSQL |
| `make frontend` | ESLint、Vitest、验收辅助测试和前端构建 |
| `make check` | 依次执行 backend、assets 和 frontend。完整发布检查范围见 [CI](.github/workflows/ci.yml)。 |

只改一个模块时，可以在已激活虚拟环境的仓库根运行 `python tools/test_backend.py backend tests/test_entry_consistency.py`，将末尾路径替换为相对 `app/backend` 的测试文件。

### 5.2 数据库与页面

[配置](app/backend/qp/config.py)默认使用本机 `qp` 数据库，[Vite](app/frontend/vite.config.ts) 的开发与预览代理默认访问本机 18800 端口。nnG8 的测试服务使用该端口，通知可能真实发送。手工联调应在独立开发环境显式指定测试数据库和影子通知，并核对代理目标。浏览器验收使用[隔离夹具](app/backend/tests/e2e_fixture.py)，详见[端到端验收](app/deploy/E2E-ACCEPTANCE-2026-12-16.md)。

### 5.3 发布

先准备锁定版本的[发布环境](app/deploy/DEPLOY-LOCK.md)，核对发布内容与目标库，备份后按需执行迁移。确认数据库版本达到目标后再按[激活手册](app/deploy/RELEASE-ACTIVATION.md)切换。应用自动回退仅恢复代码和虚拟环境，数据库备份、系统脚本、单元及新格式冻结包另行核对。

## 6. 边界与免责

- 本项目用于研究与信号工程，不构成投资建议，不承诺收益。
- CI、定时任务验收、策略有效性和交易授权各自判断。手工回放不增加自然观察日。零触发只能说明扫描情况。
- 当日定时收盘批次完成且数据可用后，[下一交易日](app/deploy/RESEARCH-LIBRARY.md)直接显示本次信号，区分新增与重复。无需等历史收益或样本数达到某个水平。17:50 的[独立验收](app/deploy/M4-LIVE-RUNBOOK.md)检查数据与投递质量。显示信号不会授权交易或下单。
- 仓库根目录未声明统一许可证。使用第三方快照前请查原组件的许可和商标要求。

## 7. 文档索引

- [应用模块、测试和依赖](app/README.md) · [数据流与调度](ARCHITECTURE.md)
- [研究协议、输入与复算](research/README.md) · [外部证据](app/deploy/EVIDENCE-MANIFEST.md)
- [发布、排障与恢复](app/deploy/README.md) · [导入来源](docs/imports.md) · [归档政策](archive/README.md)

## 8. 版本与依据

[2026-12-25 下午的 0.3.169 测试发布](app/deploy/RELEASE-NOTES-2026-12-25-0.3.169-zh-CN.md)使用本地候选提交 `076621ea`。上午的 [0.3.168](app/deploy/RELEASE-NOTES-2026-12-25-0.3.168-zh-CN.md) 使用 `41d33ec9`。两次数据库版本均为 `0022`。运行版本请核对安装清单与健康接口。

[历史版本映射、PR 对照、脚注及核验范围](docs/history/releases-2026-11-24-to-12-25.md)保留原指南第 8、9 节。后续每次发布在[部署索引](app/deploy/README.md)登记对应回执。
