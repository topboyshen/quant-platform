# 2026-12-25 开发候选版验收指南

基线为 `4dcfd1fe`，对应测试版 `0.3.168` 的应用代码。范围来自第四轮评审正文及独立补测的 H2+。原评审压缩包未随正文提供，本轮用仓库测试重建反例。以下是开发环境的验收方法。运行进度、现场恢复和策略表现各自复核。

## 一条命令复验关键反例

在 Linux 的仓库根目录启用已按 `app/backend/requirements.lock` 安装的 Python 3.12 环境，执行

```bash
app/deploy/bin/qp-verify-development > /tmp/qp-review.json
```

入口使用临时 PostgreSQL 和固定样例，清除继承的 QP、PG 及 pytest 环境设置。输出包含 Git 提交、工作区状态、用例、独立期望、测试文件摘要和结果。需要署名时加 `--reviewer`。标准错误输出 pytest 差异。检查缺失、失败或跳过均不能得到 PASS。只有 `dirty=false` 的结果可以单独用提交号重建。此命令不会增加自然观察计数。

## 各项怎样验收

表中 Python 文件均位于 `app/backend/tests/`。除含资产标记的测试外，按常规 pytest 方式执行。

| 编号 | 验收依据 | 复验入口 |
|---|---|---|
| H1、M01 | 17:40 消息同时给单日与累计。缺前一开市日时单日待更新，旧净值显示截止日。两个模型各列真实行数、可评数和日期，残缺快照不列排名 | `test_etf_shadow_report.py` |
| H2、H2+ | 仅修订入场最低价，四组封板组合、并发、退出受限、已有冲突和修订均检查。证据矛盾时不写相反结果，任务不能报成功。有效修订按期覆盖，原始记录保留 | `test_entry_consistency.py`、`test_review_impact.py` |
| H3 | 冻结输入重建非空预期键，检查两边身份、计数、类型及差异，重放 Python 计算。同步改摘要、重算哈希、双边改值均不能让无效观察日过关 | `test_dual_engine_evidence.py`、`test_dual_engine_observation.py` |
| H4、M10 | 不明或相同集群在建库前拒绝。核对本机定时日备回执，在独立集群执行真实恢复、迁移、核验和清理。原异地推送已退出验收范围 | `--run-assets tests/test_restore_clusters.py tests/test_restore_drill_acceptance.py` |
| M02、M03、L01 | 按领域筛选故障。插入 501 条无关任务后故障仍可见。核对人工确认和恢复。将历史从 1 天扩大至 10 个开市日，SELECT 增量至多 1 次 | `test_m7_overview.py`，查询计数用 `-s -k query_count_does_not` |
| M04、M05 | 从首页打开精确的运行与快照，验证无权、缺失及后退。真实接口分别延迟两个周期，当前模型、数据日期和行内容一致 | `app/frontend/e2e/overview.mjs`、`Overview.spec.ts`、`EtfScore.spec.ts` |
| M06、M07 | 回放保留原始价格口径及来源，证据缺失待核。逆序补写拒绝且不新增行，顺序分批与整段结果一致 | `test_rule_shadow_replay.py` |
| M08、M09 | 18 条成分来源逐行保真。旧包缺失来源如实披露。跨三个年号但首尾不足整年的滚动窗口仅提供区间与累计值 | `test_research_freeze_provenance.py`、`test_statistical_validation.py` |

完整验收以 [仓库 CI](../../.github/workflows/ci.yml) 为准。真实浏览器使用隔离测试库，重新执行 `tests/e2e_fixture.py --seed --out` 生成预期数据和有效期 30 分钟的测试只读身份。文件仅限当前用户，结束时销毁。前端分别执行 `npm run smoke` 和 `npm run acceptance`。设置 `QP_E2E_FAILURE_SCREENSHOT` 可保留异常时的测试页截图。验收辅助库的 `npm run test:e2e` 另跑。

## 历史影响和回退

在 `app/backend` 运行。只读扫描需显式提供 `QP_REVIEW_DATABASE_URL`，指向隔离副本或获准的只读连接。观察核验另需可读的原始冻结目录和归档根。

```bash
python -m qp.review_impact --start "$START" --end "$AS_OF"
python -m qp.research.freeze verify --dataset "$FROZEN" --json
python -m qp.research.dualengine verify --root "$OBS"
python -m qp.research.dualengine window --root "$OBS" --dataset "$FROZEN" --start "$START" --as-of "$AS_OF"
```

按日报键日期、决策日分别统计可核、受影响和不可核记录，后两项可能重合。已送达载荷不能证明当时客户端的渲染。原表与当前链分别核算，链已有修订时需对照两个结果。保持历史通知和归档原样，纠正数据须另做只读预演。窗口命令的退出码 2 同时覆盖未满期和失败，须读取 JSON 的 status 与逐日原因。

- 无新增数据库迁移。回退应用时一并还原后端环境和前端静态文件。新日报沿用原累计字段，新增 daily 字段。滚动统计方法为 v4，比较结果时保留计算版本。
- 冻结格式 1.1 新增来源字段。先升级所有读取端。回退前保留新包及对应读取环境，用旧版可读的 1.0 输入运行旧版，禁止对新包改标版本。回读接受已知旧写入方的旧摘要时仍重算明细。缺原始冻结目录或脚本时不能证明通过。
- 系统脚本和 systemd 单元独立安装、回退。按[恢复手册](BACKUP-RESTORE-RUNBOOK.md)配置四项 socket 与端口参数，保留只读对照端、目标端和临时库身份记录。无法证明隔离时保持演练停用。回退时不得恢复已退役的推送和回查任务。
- 测试部署后按北京时间分别核对 17:40 日报、17:50 信号验收、18:10 研究与通知、18:15 冻结及 18:30 双引擎。规则影子与双引擎窗口分别记录。原 2/10 仅作既有记录，须先核对调度凭证、研究起点、指纹和可比性。手工回放不计自然日。2027-01-06 为条件性复核点。
- 2027-01-01 季度演练前复核生效单元和两个集群身份。04:30 验证当日 03:50 本机日备，记录恢复点、迁移、耗时和清理。API、登录页及 Unraid 实收分别取证。历史标的池补采与独立留出样本评价另行跟踪，开发验收不授予交易权限。
