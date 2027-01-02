# Quant Platform 开发指南

[English](README.md) · [应用](app/README.md) · [研究目录](research/README.md) · [架构和时间表](ARCHITECTURE.md) · [发布与恢复](app/deploy/README.md)

这是个人研究和模拟账户项目。日常开发从 `app/` 开始。信号在收盘任务完成、数据可用时显示，不需要累计观察日。网页不授权或执行交易。

## 日常使用

登录后从 `/next/` 进入交易决策。先看信号日期和可用现金，再看持仓与退出提醒。收藏下表中的路径，登录后会回到原页面。

| 想看什么 | 入口 | 路径 |
|---|---|---|
| 当日信号、强势行业首名、可用资金与下个交易日的安排 | 交易决策 | `/next/research/decision` |
| 持仓、市值、浮动盈亏、回撤、退出提醒和逐笔账单 | 模拟账户 | `/next/research/ledger` |
| 30 万元历史组合、ETF 对照、十三个阶段的结论和原始报告 | 研究 | `/next/research/results` |
| 展开分类查找工具，或直接搜索功能和研究阶段 | 更多 | `/next/more` |

**模拟账户共用 30 万元现金。** 新 ETF 每笔最多 7 万元，最多 3 笔，总上限 21 万元。个股预留 9 万元，每笔预算 3 万元。预留额度不等于可用现金。旧仓按原计划退出，超限期间暂停新增 ETF。详见[共用账户的资金和费用](app/deploy/RESEARCH-LIBRARY.md#30-万元共用账户)。

### 常用直达路径

| 要核对的内容 | 路径 |
|---|---|
| 下一交易日的 ETF 新信号、重复提醒和单笔费用 | `/next/research/next` |
| 模拟账户个人开支、已结算和假设清仓两种净盈亏 | `/next/research/ledger#expenses` |
| 对比三种资金分配的净盈亏、最大回撤和退出受阻 | `/next/research/combined` |
| ETF 大行情、利润回吐与五种退出方法 | `/next/research/combined?plan=etf` |
| ETF 满仓后，排序、等待和换仓各有什么代价 | `/next/research/combined?plan=seats` |
| ETF 等突破、强者优先、保护利润和等空位各贡献多少 | `/next/research/combined?plan=drivers` |
| 去掉贡献最大的月份和交易，ETF 等空位＋保护利润还能多赚、少回撤吗 | `/next/research/combined?plan=durability` |
| ETF 研究评分的截止日和可评分数量。评分仅用于研究 | `/next/research/etf-score?horizon=20` · `/next/research/etf-score?horizon=5` |
| 当天数据质量与投递回执、各任务运行记录 | 系统总览 `/next/overview` · 健康与任务运行 `/next/ops` |

「更多」默认收起行情与数据、信号与归因、研究与实验、历史档案、运行与通知、设置与权限六个分类。可以直接搜旧称「信号账本」或「下一交易日」，也可以用空格组合关键词，如「趋势 择时」。

**历史测算和当前账本分开。** 在[组合与 ETF 研究目录](research/README.md#30-万元组合与-etf-研究)查费用、逐日净值、等待对照和旧版提款情景。切换方案只改变历史对照。原回测入口仍为 `/next/research`。

## 代码在哪里

使用 VS Code 时可打开[精简工作区](quant-platform.code-workspace)。它从资源管理器和默认搜索中隐藏旧系统、依赖和构建缓存。直接打开仓库文件夹即可查看完整目录，命令行和测试始终使用完整文件树。

| 要做的事 | 入口 |
|---|---|
| 改页面、路由或接口 | [页面](app/frontend/src/views/) · [路由](app/frontend/src/router.ts) · [研究报告目录](app/frontend/src/views/research/reportPages.json) · [API](app/backend/qp/api/) |
| 追溯一笔信号 | [信号逻辑](app/backend/qp/signals/) · [记录链和归因](app/deploy/CHAIN-SHADOW-RUNBOOK.md) · [产物证据](app/deploy/EVIDENCE-MANIFEST.md) |
| 排查缺数、失败或漏发 | [任务注册](app/backend/qp/jobs/registry.py) · [定时器](app/deploy/systemd/) · [上游依赖](app/deploy/JOB-GATES.md) · [投递记录](app/deploy/NOTIFY-DELIVERY-STATES-2026-12-06.md) |
| 查数据和研究方法 | [模型](app/backend/qp/models/) · [迁移](app/backend/migrations/versions/) · [研究实现](app/backend/qp/research/) · [研究协议](research/README.md) |
| 查历史组件 | [导入清单及来源](docs/imports.md) · [归档说明](archive/README.md) · [退役记录](app/deploy/DECOMMISSION-ROADMAP.md) |

根目录的 `signals/`、`execution/`、`reports/` 和 `web/` 含历史导入代码。两套 QuantDinger 存在差异，各有来源与许可。部分跨仓测试和研究复算依赖原目录，修改前请核对[仓库结构](ARCHITECTURE.md#1-repository-map)。

## 本地开发

按[安装说明](app/README.md#tests-and-ci)准备 Linux、Python 3.12、PostgreSQL 和 Node.js 22.x（至少 22.22.2）。在仓库根执行命令。

| 命令 | 用途 |
|---|---|
| `make help` · `make docs` | 查看入口或检查文档、链接和忽略规则 |
| `make verify` | 用合成数据检查关键场景，输出 JSON |
| `make reports` | 用合成数据检查决策页读取、模拟账本和研究报告核账，无需私人复算包 |
| `make backend` · `make assets` | 分别在临时 PostgreSQL 运行常规测试和仓库资产测试 |
| `make study STAGE=competition` | 第 13 阶段离线复算、校验和网页导出。请先准备[本机输入](research/README.md#离线复算) |
| `make frontend` | 检查代码、测试页面、构建网页 |
| `make check` | 依次运行后端、仓库资产、研究报告和前端检查。其余检查见 [GitHub CI](.github/workflows/ci.yml) |

**联调前先隔离环境。** [后端配置](app/backend/qp/config.py)默认连接本机 `qp` 库，[前端代理](app/frontend/vite.config.ts)默认指向本机 18800 端口。该端口可能已有服务，通知可能真实发送。使用独立测试库、影子通知和[浏览器测试数据](app/deploy/E2E-ACCEPTANCE-2026-12-16.md)。

## 数据与运行

- 行情落盘后，平台还要定时读取、入库和核对。若个股候选还没更新，分别看 [Qlib 数据日、平台快照与档案](ARCHITECTURE.md#35-qlib-and-stock-candidates)。发布标签可以晚于数据日。隔日到达的数据只刷新展示，不补写旧信号。
- 北京时间 15:30 计算收盘信号，15:55 生成快照，17:50 独立检查数据质量和投递，18:10 比对研究结果，18:15 冻结输入。[完整时间表](ARCHITECTURE.md#4-production-daily-timeline-scheduled-cst)列出报告、评分和重试时段。
- 归因按 1、3、5、10、20 个交易日计算，使用最新修订。未到期、未成交或缺净收益的记录不计入成熟样本。样本少于 30 只提示统计局限。原始信号缺失时标为未知。
- 检查故障时查看 `ops.job_run` 和实际使用的产物日期。遇到 [ETF 评分未更新](app/deploy/README.md#etf-评分更新)，先核对独立评分器，再查两个周期的导入结果。另见[已知限制](app/deploy/KNOWN-LIMITATIONS.md)、[数据验收](app/deploy/M4-LIVE-RUNBOOK.md)和[备份恢复](app/deploy/BACKUP-RESTORE-RUNBOOK.md)。

## 版本与依据

工作区、GitHub 主分支和运行版本分别核对。运行版本以安装清单和健康接口为准，数据库迁移用 `qp db check` 核对。发布时查[版本锁定](app/deploy/DEPLOY-LOCK.md)和[激活手册](app/deploy/RELEASE-ACTIVATION.md)。代码回退不会恢复数据库、系统单元或冻结包。

[2027 年 1 月 1 至 2 日](docs/history/changes-2027-01-01-to-01-02.md) · [2026 年 12 月 25 至 31 日](docs/history/changes-2026-12-25-to-12-31.md) · [此前版本与原始依据](docs/history/releases-2026-11-24-to-12-25.md) · [发布记录](app/deploy/README.md#历次发布说明)
