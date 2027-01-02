# Quant Platform 开发指南

[English](README.md) · [应用](app/README.md) · [研究目录](research/README.md) · [架构和时间表](ARCHITECTURE.md) · [发布与恢复](app/deploy/README.md)

这是个人研究和模拟账户项目。日常开发从 `app/` 开始。信号在收盘任务完成、数据可用时显示，不需要累计观察日。网页不授权或执行交易。

## 日常使用

登录后从 `/next/` 直接进入交易决策。先看当天安排、可用资金和退出提醒，再到模拟账户核对持仓盈亏。研究页的历史组合与当前账户分开计算。打开收藏链接时，登录后回到原页面。

| 想看什么 | 入口 | 路径 |
|---|---|---|
| 当日信号、强势行业首名和 30 万元账户可用资金（ETF 每笔 7 万元、最多 3 笔，个股预留 9 万元） | 交易决策 | `/next/research/decision` |
| 持仓、市值、浮动盈亏、回撤、退出提醒和逐笔账单 | 模拟账户 | `/next/research/ledger` |
| 十三个阶段的结论和原始报告 | 研究 | `/next/research/results` |
| 展开分类查找工具，或直接搜索功能和研究阶段 | 更多 | `/next/more` |

### 常用直达路径

| 要核对的内容 | 路径 |
|---|---|
| 下一交易日的 ETF 新信号、重复提醒和单笔费用 | `/next/research/next` |
| 模拟账户个人开支、已结算和假设清仓两种净盈亏 | `/next/research/ledger#expenses` |
| ETF 上限 21 万、个股预留 9 万与两种纯 ETF 方案的全成本收益、最大回撤、退出受阻和逐日净值 | `/next/research/combined` |
| ETF 大行情覆盖、利润回吐与五种退出方案的逐日对照 | `/next/research/combined?plan=etf` |
| ETF 满仓时的同日排序、等待空位与换仓对照，含费用、回撤和逐日净值 | `/next/research/combined?plan=seats` |
| 旧版 30 万元组合的费用和提款情景 | `/next/research/combined?plan=legacy` |
| ETF 研究评分的截止日和可评分数量。评分仅用于研究 | `/next/research/etf-score?horizon=20` · `/next/research/etf-score?horizon=5` |
| 当天数据质量与投递回执、各任务运行记录 | 系统总览 `/next/overview` · 健康与任务运行 `/next/ops` |

「更多」默认收起行情与数据、信号与归因、研究与实验、历史档案、运行与通知、设置与权限六个分类。可以直接搜旧称「信号账本」或「下一交易日」，也可以用空格组合关键词，如「趋势 择时」。

「更多研究」按账户与成本、趋势研究、研究工具分组。原回测入口仍为 `/next/research`。查看[站点说明](app/deploy/RESEARCH-LIBRARY.md)或[复算指南](research/README.md)了解数据来源、本机文件和核账方法。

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
| `make backend` · `make assets` | 分别在临时 PostgreSQL 运行常规测试和仓库资产测试 |
| `make study STAGE=competition` | 第 13 阶段离线复算、校验和网页导出。请先准备[本机输入](research/README.md#离线复算) |
| `make frontend` | 检查代码、测试页面、构建网页 |
| `make check` | 运行后端、资产和前端检查。其余检查见 [GitHub CI](.github/workflows/ci.yml) |

**联调前先隔离环境。** [后端配置](app/backend/qp/config.py)默认连接本机 `qp` 库，[前端代理](app/frontend/vite.config.ts)默认指向本机 18800 端口。该端口可能已有服务，通知可能真实发送。使用独立测试库、影子通知和[浏览器测试数据](app/deploy/E2E-ACCEPTANCE-2026-12-16.md)。

## 数据与运行

- 北京时间 15:30 计算收盘信号，15:55 生成快照，17:50 独立检查数据质量和投递，18:10 比对研究结果，18:15 冻结输入。[完整时间表](ARCHITECTURE.md#4-production-daily-timeline-scheduled-cst)列出报告、评分和重试时段。
- 归因按 1、3、5、10、20 个交易日计算，使用最新修订。未到期、未成交或缺净收益的记录不计入成熟样本。样本少于 30 只提示统计局限。原始信号缺失时标为未知。
- 检查故障时查看 `ops.job_run` 和实际使用的产物日期。遇到 [ETF 评分未更新](app/deploy/README.md#etf-评分更新)，先核对独立评分器，再查两个周期的导入结果。另见[已知限制](app/deploy/KNOWN-LIMITATIONS.md)、[数据验收](app/deploy/M4-LIVE-RUNBOOK.md)和[备份恢复](app/deploy/BACKUP-RESTORE-RUNBOOK.md)。

## 版本与依据

工作区、GitHub 主分支和运行版本分别核对。运行版本以安装清单和健康接口为准，数据库迁移用 `qp db check` 核对。发布时查[版本锁定](app/deploy/DEPLOY-LOCK.md)和[激活手册](app/deploy/RELEASE-ACTIVATION.md)。代码回退不会恢复数据库、系统单元或冻结包。

[12 月 25 日至 31 日主分支变更](docs/history/changes-2026-12-25-to-12-31.md) · [此前版本与原始依据](docs/history/releases-2026-11-24-to-12-25.md) · [发布记录](app/deploy/README.md#历次发布说明)
