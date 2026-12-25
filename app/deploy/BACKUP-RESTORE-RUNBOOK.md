# 备份与恢复 Runbook

状态：**已执行恢复演练（2026-11-23 10:52/10:53 CST，本地 + 异地副本，DB/API；2026-11-25 22:21 CST 隔离宿主 MS02u 从 Quant-Server 异地副本恢复到登录页，分段合计约 19s，PASS）**；异地副本已启用（Quant-Server 推送 + Mac 每日拉取）。

## 1. 备份

| 项 | 值 |
|---|---|
| 任务 | `qp-job@ops.backup.service`（`qp-backup.timer`，每天 03:50 CST） |
| 位置 | `/var/lib/qp/backups/qp-YYYYMMDDTHHMMSS.dump`（`qp:qp 0600`） |
| 格式 | `pg_dump -Fc --no-owner`（custom format） |
| 保留 | `QP_BACKUP_KEEP_DAYS`，默认 14 天 |
| 记录 | job 结果含 `file/bytes/sha256`，可在任务中心查看 |

`ops.backup` 在同目录写入权限为 0600 的临时文件，完整解码归档并计算 SHA-256 后原子改名。健康检查按修改时间从新到旧完整解码每日及发布前的 `qp-*.dump`。最近可读归档超过 24 小时或无可读归档时触发现有健康告警。可用 `QP_BACKUP_MAX_AGE_HOURS` 配置更短阈值。

手工补一份（当天 dedup 已存在时）：

```bash
sudo -u qp bash -c 'set -a; . /etc/qp/qp.env; set +a; \
  /opt/qp/current/venv/bin/qp job run ops.backup --dedup-key manual-'"$(date +%Y%m%dT%H%M)"''
```

## 2. 恢复演练

脚本：`app/deploy/bin/qp-restore-drill`（生产实际执行路径 `/usr/local/sbin/qp-restore-drill`，由 `qp-restore-drill.service` 以 root 调用；发布目录副本为 `/opt/qp/current/deploy/bin/qp-restore-drill`）。

```bash
# 正式日备演练（默认）：从对照库只读查询最近一次定时备份回执并核验
sudo /usr/local/sbin/qp-restore-drill \
  --out /home/ubuntu/qp-restore-drill-$(date +%F)/report.txt
# 用可信系统单独导出的回执（可作为替代回执来源；配合 --dump 校验指定副本）
sudo /usr/local/sbin/qp-restore-drill --backup-receipt /path/backup-job.json --out ...
# 手工、历史或发布前副本：只做结构 + 恢复点演练，不冒充正式日备
sudo /usr/local/sbin/qp-restore-drill --dump /path/to/copy.dump --out ...
# 仅结构验收（不运行验收门）：结构通过时 verdict=STRUCTURE_ONLY、退出码 0
sudo /usr/local/sbin/qp-restore-drill --dump /path/to/copy.dump --skip-acceptance --out ...
# 其他：--db <scratch>  --live qp  --release /opt/qp/current  --keep
```

脚本执行以下步骤，全程不写生产库（只在 scratch 库恢复；结束时删除 scratch，`--keep` 除外，异常退出也会清理）：

1. **选档、恢复前核验与暂存**：默认读取对照库 `ops.job_run` 中最近一次 `ops.backup`/`timer`（按 `started_at desc, id desc`，不筛选状态；旧的成功记录仍存在也不会回退启用），只用回执 `file` 在 `QP_BACKUP_DIR` 定位日备；不再按文件 mtime 选取最新文件。最近任务失败、缺失、回执字段不全或被改动、文件缺失均明确报错。要求 `job=ops.backup`、`trigger=timer`、`status=succeeded`、正整数 `id`；`started_at`/`finished_at` 为带时区 ISO 时间且顺序正确、不晚于当前时间；按北京时间在 03:50 开始且同日结束；备份开始时间严格小于 24 小时（达到或超过 24 小时拒绝）；`file` 必须严格匹配生产者 `builtin.py:196–197` 的规范名 `qp-YYYYMMDDTHHMMSS.dump`（北京时间），且文件名秒级时间落在回执 `started_at`（截断到秒）与 `finished_at` 区间内；手工名、`qp-pre-*`、隐藏/临时名、跨周末错位日期文件均拒绝。脚本把选中的文件复制到私有临时目录的暂存副本，先对该副本计算字节数和 SHA-256 并在恢复前由验收门预检核对（文件名、时段、24h、字节数、摘要）；随后 `pg_restore` 只恢复该暂存副本，保证核验与实际恢复是同一份内容。`--backup-receipt FILE` 是显式回执入口；显式 `--dump` 不带回执时保留手工、历史及发布前副本演练：不要求匹配最新 03:50 回执，`freshness` 按源文件 mtime 计算，`backup_receipt=not_supplied`，`daily_backup_acceptance=NOT_APPLICABLE`；带 `--backup-receipt` 时仍按正式日备回执在恢复前校验。
2. **保护已有数据库与临时库**：拒绝 `--db` 指向已存在的数据库（不终止连接、不删除，明确报错）；仅当本次运行新建了 scratch 库时才在退出处理器中终止其连接并 `drop database`（`--keep` 保留）。`createdb ... owner qp` 后以 qp 身份 `pg_restore --no-owner --exit-on-error` 暂存副本；恢复失败记为 `restore_status=failed`，不继续伪装成功。
3. 在恢复副本上重放 `qp db upgrade`（当前 release 的迁移），记录升级前 `dump_alembic` 与 `upgrade_status`；随后比对 alembic head、schema/表集合、signals 触发器数；检查 `decision_outcome`/`chain_decision` 孤儿 = 0 及 40 只 run 决策数；输出决策/结果/链/报告/用户数恢复点计数。任一项失败都会使 `structure=failed`，且 `formal_daily_backup/daily_backup_acceptance` 整体为 FAIL（不会出现结构失败但正式结论为 PASS/WARN）。
4. **验收门（只读可重复读事务，规则与 `signals acceptance` 相同）**分列两个时钟：`diagnostic` 以当前北京日期计算到期数（仅允许 A7 因备份后自然到期出现差异，其他失败仍阻塞）；`recovery` 以恢复点交易日为 `--today`。恢复点必须等于备份时刻（北京时间）前最后一个完整开市日，并用 30 个交易日回看、`weekday_gaps` 连续性、EOD 调度运行完整状态（含完成时间不晚于验证时刻/备份时刻）、链最新交易日核对；跨周末、假期、跨年按交易日历推进，日历缺失或只有 29 日都失败。**正式验收回执**要求同一交易日恰有一条 17:50 时段的 `signals.acceptance`/`timer` 记录且通过 `accepted_timer_run`：无记录=`missing`，任务状态失败=`failed`，多条=`duplicate`，时段不符/结果损坏/A7 非法/未绑定 EOD=`invalid`，完成晚于备份快照=`late`，完成晚于验证时刻=`future`；这些情形全部阻塞，只有确实不存在历史回执（或当日 17:50 前的 `not_due` 手工快照）才允许手工恢复点检查并明确标为 `recorded_acceptance=missing|not_due`、不声称已核验，且不获得正式日备结论。未来 EOD/未来完成时间的恢复点拒绝。A7 严格校验字段类型、重复检查项、状态与 `actual/expected/ratio` 一致性、非零样本必需 `short_days` 且明细与总量一致；恢复点要求 A7 与正式回执一致、`actual==expected`、`short_days` 为空；0/0 成熟样本不冒充通过（`coverage=no_matured_A7_samples`，验收 WARN）；真实历史欠账与其他失败继续阻塞。已知限制：现有正式回执只保存聚合 A7，无法证明逐决策/逐期限明细完全一致，本次只能证明聚合计数与比例自洽。
5. **A8 投递证据（只读，绝不发送）**：不论演练环境是否 shadow，都核对恢复库真实证据与正式回执：同日通知 outbox 为 `live` 且 `sent`、正文载荷对应同一 EOD 运行（`attempts.latest.run_id`/交易日）、来源与发送任务均为 scheduled、成功尝试次数 >0、`message_id` 存在、送达日期为当日且不晚于 17:50 正式验收截止/备份快照/当前时间；正式回执须有唯一 `A8_notify=PASS`，其去重键、模式、成功次数、消息 ID、来源与送达时间与实际记录逐项一致（带时区时间按瞬间比较，等价 UTC/CST 不误拒）。A8 载荷强制具备现代关联：`attempts.latest.run_id` 必须等于调度 EOD 且 `trade_date` 等于恢复日；空体、错日、缺关联的旧格式兜底一律拒绝（历史 pre-v2 通知不再按“当日仅一次 EOD”猜测通过，若未来确需兼容须另行单列可证实历史范围）。缺正式回执的历史手工路径也执行 17:50 送达截止，确定迟到的投递不得标为已验证。正式回执本身在采信前核对顶层 `verdict/ok/date/failed/warned` 与 `checks` 列表状态一致（PASS 不得含失败/警告项或矛盾列表），并核对顶层 `delivery` 与 A8 内嵌投递摘要的关键字段一致。`max_auto_attempts` 属恢复机当前配置，不列为跨环境历史投递事实的一致性比较项（回执内部两处投递仍相互核对；配置差异不误拒）；正式回执的 `run_quality`/`natural_pass` 质量标签必须与投递恢复类型一致：`natural` ↔ `natural`/`true`，`retry` ↔ `retry_recovered`/`false`，正确标注的自动重试继续允许，重试伪标为自然成功则拒绝。只有以上原始证据有效、且恢复侧仅因隔离环境使用影子通知模式产生 A8 WARN 时才接受该 WARN（`a8_evidence=verified`）；投递记录缺失、晚于截止、错误 EOD、正式回执缺 A8 或非 PASS 均阻塞。
6. **报告、退出码与失败原子性**：解析出 `--out` 后、检查 root/release/临时目录之前，立即原子写入 `$OUT` 的 `verdict=FAIL` 未完成记录（使旧 PASS 立即失效）；缺少 venv、临时目录不可创建等早期环境失败也会用明确 `error` 原因替换为 FAIL 报告（报告路径本身不可写时非零退出，由外部监控核对报告时效/状态）。所有后续退出路径（包括 `set -e` 异常、恢复/迁移/结构/验收门子进程失败、清理失败）统一经 EXIT trap 原子替换为本轮最终报告，记录 `error=<首个错误>`。验收门必须同时满足退出码与 JSON verdict 一致（0↔PASS/WARN，非 0↔FAIL），否则按失败处理。字段：保留 `verdict/acceptance/failures/...`，新增 `dump_mode`、`structure=recoverable|failed|not_run`、`restore_status`、`upgrade_status`、`cleanup=ok|failed|kept|not_run`、`freshness=fresh|stale|future|unknown`、`backup_receipt=verified|missing|failed|invalid|mismatch|stale|not_scheduled|not_supplied|not_checked`、`recorded_acceptance=verified|missing|not_due|failed|invalid|duplicate|late|future|not_supplied`、`acceptance_detail=<JSON>`；`daily_backup_acceptance` 与 `formal_daily_backup` 是**整体正式日备结论**（同时受结构、回执、验收门与清理约束；显式无回执手工演练为 `NOT_APPLICABLE`，`--skip-acceptance` 为 `SKIPPED`，结构失败时强制 `FAIL`，清理 `failed` 时 PASS/WARN 强制降为 `FAIL`；`acceptance` 仍是验收门单项结果，监控不得只读 `acceptance` WARN 忽略总体）。验收 WARN 按既有口径记 `verdict=PASS`、`acceptance=WARN`、退出码 0；任一失败或清理失败退出码 1，用法/运行环境（非 root、非法库名、缺 release）退出码 2。
7. `--skip-acceptance` 只跑结构检查：结构通过退出码 0，`verdict=STRUCTURE_ONLY`、`acceptance=skipped`、`daily_backup_acceptance=SKIPPED`、`backup_receipt=not_checked`，不调用验收门；默认自动模式此时保留按 mtime 选择最新 dump 便于手工排查。systemd 单元（`ExecStart=/usr/local/sbin/qp-restore-drill --out /var/lib/qp/restore-drills/latest.txt`）不带该选项；原有 key=value 字段保留，新增字段为追加，仓库和系统当前没有其他解析报告字段的监控调用方。

### 实际执行路径同步与回退

- 仓库源文件为 `app/deploy/bin/qp-restore-drill`，随 release 位于 `/opt/qp/current/deploy/bin/qp-restore-drill`；生产 systemd 实际执行 `/usr/local/sbin/qp-restore-drill`。发布或手工更新时先 `systemctl cat qp-restore-drill.service` 核对路径，再比较仓库、release 副本与 `/usr/local/sbin` 的 `sha256sum` 和 `bash -n`，备份旧脚本（如 `/usr/local/sbin/qp-restore-drill.pre-<date>`）后用临时文件 + `mv` 原子替换并核对摘要；回退时恢复旧脚本并核对摘要。只改脚本不需要修改 timer/service。
- 脚本拒绝覆盖任何已存在的 `--db` 数据库，只删除本次新建的 scratch 库；演练和验证必须使用独立隔离 PostgreSQL 集群，禁止在生产或对照集群上运行。

### 2026-11-14 演练记录

| 时间 | dump | 结果 | 说明 |
|---|---|---|---|
| 22:37 | `qp-20261114T035002.dump`（03:50 夜间） | 结构 PASS / 发现差异 | 该 dump 在 `0011` 迁移之前：`db upgrade` 可正常补到 0011；链数据为空（当日导入发生在其后） |
| 22:40 | `qp-20261114T223756.dump`（22:37 手工） | **PASS** | 0011 + 1,160 决策 / 3,700 结果 / 1,160 链；恢复 4s、升级 1s；acceptance 11-13 = WARN（仅 A8 历史 shadow） |
| 2026-11-18 07:06 | `qp-20261118T035002.dump`（4.8MB，sha256 `358dbefc…`） | **PASS** | 0017；恢复 4s、升级 1s、总 **7s**；100 表/10 触发器/0 孤儿；恢复点 11-17，1,240 决策 / 3,700 结果 / 1,240 链；acceptance WARN（A8 历史通知） |
| 2026-11-23 10:52 | `qp-pre-0.3.95-20261123T1046.dump`（5.1MB，sha256 `c95a1cd3…`） | **PASS** | 0017；恢复 7s、升级 1s；100 表/10 触发器/0 孤儿；恢复点 11-20，1,360 决策 / 3,700 结果 / 1,360 链；acceptance WARN（演练环境默认 shadow） |
| 2026-11-23 10:53 | 异地 `qp-20261123T035002.dump`（5.1MB，sha256 `fae24593…`） | **PASS** | 0017；恢复 4s、升级 1s；异地副本可恢复；同一恢复点 11-20 |
| 2026-11-23 10:54 | 同上 dump，`qp_restore_appdrill` | **PASS** | 恢复 4s + 升级 1s；用恢复副本启动临时 `qp-api`，`/api/health` 冷启动 **1.65s**，返回 `db:true` |
| 2026-11-23 13:02 | 0.3.97 release bundle + `qp-pre-0.3.97-20261123T1252.dump` | **PASS** | 独立 `/opt/qp-stage` release/venv（venv **19s**）+ scratch DB 恢复 5s/升级 1s；stage API health **1.63s**；db check 0017；清理 stage |
| 2026-11-25 22:21 | 异地 `qp-20261125T035003.dump`（5,434,600 B，sha256 `cac6a1fd…`） | **PASS** | 隔离宿主 MS02u（WSL，独立 test 集群）；恢复 **1.95s**、升级 **0.54s**；104 relations / 20 signals triggers / 0 孤儿；恢复点 11-24，1,440 决策 / 3,700 结果 / 1,440 链；API **0.68s**、静态页 **0.11s**、Playwright 登录页 **0.64s**；acceptance WARN（仅 notifications shadow）；分段合计 **约 19s**，详见 [`RESTORE-DRILL-2026-11-25.md`](RESTORE-DRILL-2026-11-25.md) |

报告：`/home/ubuntu/qp-restore-drill-20261123/report.txt`、
`/home/ubuntu/qp-restore-drill-offsite-20261123/report.txt`（2026-11-23）；
本地副本在 `qp-p0-restore-20261123/`。

RTO 口径：这里是 scratch 库的**数据库恢复 + API 冷启动**（dump→restore→migrate→API health）；2026-11-25 的隔离宿主演练进一步覆盖静态页与浏览器登录页，分段合计约 19s。这仍不是整机重建 RTO；整机还需 OS/release venv、env/secrets、TLS、timers 与前端/外部 smoke。演练口径：异地副本 → 登录页 **≤ 15 分钟**；数据损失窗口 **≤ 1 个自然日**（每日 03:50 备份）。2026-11-23 的 DB 恢复 4–7s、升级 1s、API 1.65s 和 2026-11-25 的约 19s，都不能单独称为平台 RTO。

结论：夜间 dump 在迁移之后需要先 `qp db upgrade` 再切流量；这是恢复流程的固定一步，已写入 §4。

## 3. 异地副本

`qp-offsite-push.service` 执行 `/usr/local/sbin/qp-offsite-push`。发布前用 `systemctl cat qp-offsite-push.service qp-backup.timer qp-job@ops.backup.service` 核对生效路径，留存当前脚本及摘要。安装本版 `app/deploy/bin/qp-offsite-push` 到实际执行路径并比对摘要。回滚时同时恢复旧脚本和切换前的 release，再核对两个入口。异地脚本先校验本地暂存副本，遇到损坏归档会跳过该文件并保留远端已有备份。

- Quant-Server（`111.229.252.186`）`/home/ubuntu/qp-offsite-backups/`：生产 `qp-offsite-push.timer`
  推送。2026-11-25 演练使用该副本，dump 的 sha256 与生产一致。
- Mac `~/Library/Application Support/qp-offsite-backups/`（不放在 `~/Documents`：launchd 进程受 macOS TCC 限制）
- Mac 调度：LaunchAgent `com.mirasim.qp-offsite-backup`，每天 09:20 拉取最新 dump，保留 14 份
- Mac 脚本：`~/.local/bin/qp-offsite-backup.sh`；拉取后本地/远端 sha256 必须一致，否则失败退出
- Mac 日志：`~/Library/Logs/qp-offsite-backup.log`
- 手工验证（Mac）：

```bash
launchctl kickstart -k gui/$(id -u)/com.mirasim.qp-offsite-backup
tail -5 ~/Library/Logs/qp-offsite-backup.log
```

2026-11-14 22:42 实测：`up to date: qp-20261114T223756.dump`，exit 0，本地文件 4.0 MB。

## 4. 灾难恢复（新主机或原主机重建）

```bash
# 1) 安装 release（与生产同版本）并准备 venv/依赖，见部署脚本
# 2) 建库与角色
sudo -u postgres psql -c "create role qp login"          # 若不存在
sudo -u postgres psql -c "create database qp owner qp"
# 3) 恢复
sudo -u qp pg_restore --no-owner --exit-on-error -d qp /path/qp-YYYYMMDDTHHMMSS.dump
# 4) 迁移到当前 head（备份可能早于最新 migration）
cd /opt/qp/current/backend && sudo -u qp env QP_DATABASE_URL=postgresql+psycopg:///qp \
  /opt/qp/current/venv/bin/qp db upgrade
# 5) 写入 /etc/qp/qp.env，启动 qp-api 与 timers
# 6) 验收
sudo -u qp bash -c 'set -a; . /etc/qp/qp.env; set +a; \
  /opt/qp/current/venv/bin/qp signals acceptance --date <最后交易日>'
```

验收后再开 timer；恢复副本上的 `qp signals acceptance` 不允许 FAIL。

## 5. 边界

- 演练只读生产、只写 scratch 库，结束即 `drop database`（`--keep` 可保留排查）。
- dump 含用户密码哈希与通知正文，按机密对待：不入 git、不发聊天、不放到 `~/Documents`。
- 异地副本至少有 Quant-Server 推送和 Mac 拉取两份；2026-11-25 演练只验证了
  Quant-Server。任一份长期离线时，应确认另一份仍在更新。
