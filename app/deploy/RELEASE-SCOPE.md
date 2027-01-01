# 主分支与运行包核对

完整发布从同一 Git 提交提取后端、部署目录和四个随包研究目录，并按该提交锁文件构建前端和安装 Python 包。核对合并提交的代码树与受测提交相同。运行以下命令，保留候选与切换后两份私有回执。

```bash
python3 tools/release_scope.py "$CANDIDATE" --exact --revision "$MERGED" --dist "$DIST" --units /etc/systemd/system
python3 tools/release_scope.py /opt/qp/current --exact --revision "$MERGED" --dist "$DIST" --units /etc/systemd/system
```

`--exact` 要求源码与包双向差异为空、安装模块内容一致、运行锁与随包研究目录齐全。另对照切换前后的主机单元摘要、健康版本、研究读取服务和已认证的网页路径。模板和主机覆盖配置分开记录。私有报告只在受保护目录发布。服务切换和回退都应重启 `qp-research-read.service`，让它加载同一版本的读取器。

## 历史限定范围发布

2026-12-31 的精简工作以 Git 主分支 `1ee48cce` 和运行包 `0.3.180-dev-nav-59f8c77c6ed8` 为起点。下表记录这一次的差异和处置。后续发布需要重新核对基线，不能只凭文件名沿用例外。

## 对照步骤

在仓库根目录保存私有回执。先确认当前版本对应的前端构建，再构建新前端。第一条命令中的 `BASE` 是当前站点对应的提交，`BEFORE` 和 `AFTER` 是不同的回执路径，`CANDIDATE` 是离线安装完毕的候选目录。

```bash
umask 077
python3 tools/release_scope.py /opt/qp/current --revision "$BASE" --units /etc/systemd/system > "$BEFORE"
# 逐项审阅差异，在新目录构建、封包并安装。保持原目录只读。
app/deploy/bin/qp-verify-release "$CANDIDATE" --candidate
python3 tools/release_scope.py "$CANDIDATE" --revision HEAD --units /etc/systemd/system --baseline "$BEFORE" > "$AFTER"
```

- 回执记录提交、代码树、清单摘要、Python 安装数量，以及 Git 与包两侧不一致的路径和摘要。左侧是 Git 中的后端、部署目录、随包研究目录和指定的前端构建，右侧是封包文件。空值表示该侧没有这个文件。可通过 `--dist` 选择留存的构建。
- 逐一对照虚拟环境中的 qp Python 文件与发布包。前端必须与同一次构建完全一致。新增差异、原差异任一端被改动、原先分叉的业务代码被直接覆盖都会中止比较。要统一这些历史版本，另行审查对应任务和测试。
- 主机 qp 单元及覆盖配置按摘要对照，禁止本次切换顺带安装或重载。运行时间另从 systemd 管理器读取。无权限或读不到时页面只提供参考提示。查询不会同步任务定义。
- 新包排除旧异机发送脚本及其服务、定时器，采用当前[恢复手册](BACKUP-RESTORE-RUNBOOK.md)。旧版本仍可用默认模式复核。保留原有本机备份与 Unraid 拉取路径。不得通过补跑任务验证发布。
- 切换后再对 `/opt/qp/current` 执行候选比较，同时核对实际健康响应、已加载计划、前端静态资源和账户。详见[激活说明](RELEASE-ACTIVATION.md)。

## 29 个同名不同内容的文件

路径相对 `app/backend/qp/`。全部保留原安装版，下面按职责列出，逐个文件的两侧摘要见回执。

| 文件 | 用途 |
|---|---|
| `collect/telegram_egress.py` | Telegram 代理出口测量 |
| `jobs/market_compare.py` | 行情源比对及判定 |
| `jobs/market_fetch.py` | 行情采集、日历和来源探测 |
| `jobs/registry.py` | 任务注册、执行与去重 |
| `jobs/signals.py` | 信号任务编排 |
| `morning/artifacts.py` | 读取旧晨间产物 |
| `morning/classify.py` | 晨间分类及旧记录对照 |
| `notify/egress_dispatch.py` | 出口事件的提交后通知 |
| `notify/render.py` | 发件箱消息排版 |
| `research/dualengine/runner.py` | Python 与 DuckDB 复算核对 |
| `research/experiments/manager.py` | 实验登记与快照管理 |
| `research/freeze/experiments.py` | 实验快照和失败记录 |
| `research/freeze/reader.py` | 冻结数据只读校验 |
| `research/freeze/source.py` | 冻结源文件转换 |
| `research/importer.py` | 研究数据幂等导入 |
| `research/natural/builder.py` | 单交易日快照构建 |
| `research/validation/common.py` | 复算公共函数 |
| `research/validation/compare.py` | 逐事件及字段核对 |
| `research/validation/python_engine.py` | Python 引擎数据适配 |
| `research/validation/sql_c13.py` | C13 轮动复算 |
| `research/validation/sql_c3.py` | C3 持有期事件复算 |
| `research/validation/sql_phase3.py` | 周线 MACD 多周期复算 |
| `research/validation/sql_phase4.py` | C1 至 C4 候选复算 |
| `signals/approved.py` | 已选信号接收和执行摘要 |
| `signals/eod.py` | 收盘信号编排 |
| `signals/indicators.py` | 技术指标计算 |
| `signals/repair.py` | 当日缺失成交额修复 |
| `signals/rotation_shadow_plan.py` | 轮动选取及风险关联 |
| `signals/rotation_shadow_replay.py` | 轮动模拟及指标汇总 |

## 11 个仅在主分支的文件

本轮全部保留在源码中，不加入运行包。下表最后两项涉及数据库或调度，不能当成纯离线工具删除。

| 文件 | 仅离线 | 用途 |
|---|---|---|
| `research/full_cost/__main__.py` | 是 | 本地全成本报告入口 |
| `research/full_cost/observer.py` | 是 | 读取存量记录生成副本报告 |
| `research/full_cost/replica.py` | 是 | 个人账户副本复算 |
| `research/full_cost/study.py` | 是 | 同期全成本对照 |
| `research/return_sources/__main__.py` | 是 | 收益归因报告入口 |
| `research/return_sources/forward.py` | 是 | 既有归因记录审计 |
| `research/return_sources/study.py` | 是 | 同期六组合比较 |
| `research/rotation_study.py` | 是 | 冻结轮动快照归因 |
| `research/weekly_risk_pairs.py` | 是 | 周线风险配对 |
| `research/rotation_snapshot.py` | 否 | 从数据库只读提取轮动快照 |
| `signals/weekly_risk_review.py` | 否 | 主分支信号任务调用的周线决策复核 |
