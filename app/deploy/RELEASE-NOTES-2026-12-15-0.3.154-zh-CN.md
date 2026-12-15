# quant-platform 版本说明（2026-12-15：0.3.154）

> **正式发布记录（发布后补记）**。候选为 PR #173，合并提交
> `608c5c961571316157e953e96604e32b7ec1b395`；2026-12-15 09:56:56 CST 在
> nnG8 激活，`DB_CHECK_OK` → `ACTIVATE_OK`。本文在发布后写入 `main`，不包含在
> `0.3.154` 的内容哈希内。

## 1. 版本与发布身份

| 项目 | 值 |
|---|---|
| 版本 | `0.3.154-qlib-revision-4f53cae8` |
| 源码基线 | `608c5c961571316157e953e96604e32b7ec1b395`（PR #173 合并提交；父提交 `a298d8b898a45e9a4c257f85c65f4e6d077d53d2`） |
| 修复提交 | `8875e4a659bb928df26abc1976c3cdbdb7da9e0b` |
| 内容 SHA256 | `4f53cae870d717217106404421b4122efada37c4040f02a245bf20c7702c0000` |
| 内容文件数 | 582（backend 386 / deploy 134 / frontend 62；`CONTENT.sha256.json` 自校验 582/582，0 差异） |
| 构建方式 | 以 `0.3.153` 完整发布包为基座，覆盖本次修复的 7 个源码/测试/文档文件 + 同提交前端构建；venv 按 `requirements-runtime.lock` 重建 |
| 激活时间 | 2026-12-15 09:56:56 CST；`qp-api` 于 09:56:56 CST 启动 |
| 激活结果 | `DB_CHECK_OK` → `ACTIVATE_OK`；未触发回滚 |
| 生产路径 | `/opt/qp/releases/0.3.154-qlib-revision-4f53cae8`（`/opt/qp/current`） |
| 数据库 | Alembic `0020`，无迁移 |
| 部署前备份 | `/var/lib/qp/backups/qp-pre-0.3.154-20261215T0952.dump`（7,932,823 B；sha256 `5e631c150d6c7a44e0db7b9b211454ae1c8795269ee68ee681a7510b817b7b68`；0600 `qp:qp`；`pg_restore --list` 653 行） |
| 上一版 / 回滚目标 | `0.3.153-shadow-price-ac601cc1`（`RELEASE_SHA` `ac601cc1d680b52959ddebfcfda97ee39fc86977760020468b37a4d24f5ef50f`） |

`RELEASE_BASE` 记录为：
`0.3.153-shadow-price-ac601cc1 (ac601cc1d680b52959ddebfcfda97ee39fc86977760020468b37a4d24f5ef50f) + Qlib historical revision compare overlay content sha256 4f53cae870d717217106404421b4122efada37c4040f02a245bf20c7702c0000`。

## 2. 发布内容

- **PR #173（本版主体）**：修复 `snapshot.core_vs_qp` 在 Qlib 历史数据修订后的误报。
  2026-12-15 04:48–05:07 CST 对 Qlib 树 `2026-12-11` 做了手工历史修订
  （2108 个标的、10 个字段；`manualRepair.completedAt=2026-12-15T04:51:20.769509+08:00`，
  `sourceCommit=o65cl8m810l7p8g05e7vb9gal2mqvcku`），而 legacy 封存行生成于
  `2026-12-11T22:30:02+08:00`，仍为修订前旧值；06:45 重算的 qp 影子摘要与
  legacy `qlib_summary.qlib_market("2026-12-11")` 在修订后树上的结果逐字段一致。
- `qp/collect/market.py`：从增量 manifest 的 `manualRepair`（含
  `laterDateRepairs`、`carriedFactorSlots`）提取带时区的修订日期，将
  `source_revision` 写入对应日期的 qlib 摘要。
- `qp/jobs/market_compare.py`：同一代次摘要存在差异且 `source_revision.completed_at`
  晚于 legacy 行 `generated_at` 时，`snapshot.core_vs_qp` 判 `revised`（保留
  `diff_fields`、修订时间与 legacy 封存时间作为证据，不计为差异）；无修订记录、
  时间非法/无时区或修订早于封存仍判 `mismatch`。`compare.latest` 将 `revised`
  计入实比、恢复 `ok` 并注明“已解释源数据修订 1 项”；`market.compare` 可解析既有
  告警。
- `qp/jobs/market_ingest.py`：后续 manifest 重写省略 `manualRepair`、且重算摘要
  事实与已存行一致时保留修订来源；事实变化则丢弃旧标记，保持 fail-closed。
- 前端 `Compare.vue`：增加“源数据修订”状态、判定与计数。
- 文档：`MARKET-COMPARE-QLIB-REVISION-2026-12-15.md`；测试：
  `test_m3_verdict.py`、`test_m3.py`、`test_market_publish_p1.py`。
- 无数据库迁移、无依赖锁变更、无定时器变更。

## 3. 构建与验证

- 以 `0.3.153` 发布包的 `backend/`、`deploy/`、`frontend/` 为基座；覆盖 PR #173
  的 7 个文件（`backend/qp/collect/market.py`、`backend/qp/jobs/market_compare.py`、
  `backend/qp/jobs/market_ingest.py`、`backend/tests/test_m3.py`、
  `backend/tests/test_m3_verdict.py`、`backend/tests/test_market_publish_p1.py`、
  `deploy/MARKET-COMPARE-QLIB-REVISION-2026-12-15.md`），以及同提交的
  `npm run build` 前端产物（62 个文件）。
- `CONTENT.sha256.json` 582/582 逐文件自校验，0 差异；内容 SHA256 与
  `RELEASE_SHA`、版本名后缀一致。
- venv 按 `backend/requirements-runtime.lock` 重建；发布包与 venv 内
  `qp/collect/market.py`、`qp/jobs/market_compare.py`、`qp/jobs/market_ingest.py`
  逐字节一致；`requirements.lock` 保持
  `3a22e1b353b9f83bafd0632ac47f09be2c7a77e14d868690064c64b46c234434`。
- PR #173 CI：**5/5 success**（backend pytest 含 repo asset tests 与 blocking /
  report-only mypy；另有 security and lint、dependency audit、frontend build、
  frontend smoke）。
- 发布后全量回归（2026-12-15 10:09 CST）：在 WSL 测试工作树测试合并后的
  `fa9dae66a70375ddb126b8cabfd63448cb48287b`（`origin/main`，含 PR #173 修复与
  PR #174 发布记录），`1333 passed, 0 failed, 7 warnings`，1m55s，覆盖全量后端
  与仓库资产测试。入口以 `--ref fa9dae66a70375ddb126b8cabfd63448cb48287b` 运行；
  Windows 检出的 `origin` 被网关改写为 relay 地址，`--windows-worktree` 准入只
  接受 `github.com/topboyshen/quant-platform`，故改在 WSL 测试仓 fetch 同一提交
  后运行。
- 前端检查（2026-12-15 10:24 CST，同一提交 `fa9dae66a70375ddb126b8cabfd63448cb48287b`）：
  `npm ci` 245 packages；`npm run lint` 通过；`npm test`（vitest）14 个文件 /
  125 项全部通过，2.66s；`npm run build`（`vue-tsc --noEmit` + `vite build`）
  通过，4.47s。仅有既有的 chunk 体积提示，无失败。
- 发布后全量回归重跑（2026-12-15 11:09 CST）：在 WSL 测试工作树对更新后的
  `fe85fc6060e6ffc71ddc074c00fd5c6253a6a963`（`origin/main`，含发布记录与
  PR #175 / #176 测试结果文档更新；代码与 `0.3.154` 一致）重跑，
  `1333 passed, 0 failed, 7 warnings`，1m54s，覆盖全量后端与仓库资产测试；
  入口以 `--ref fe85fc6060e6ffc71ddc074c00fd5c6253a6a963` 运行。
- 本地验证（nnG8 worktree，修复提交 `8875e4a`）：后端全量 `1179 passed, 154 skipped`；
  仓库资产测试 `154 passed`；前端 `npm run lint`、`npm test`（14 文件 / 125 项）、
  `npm run build` 通过；`ruff check` / `ruff format --check` 通过。
- 真实只读采集（nnG8）：`qp.collect.market` 在修订后树上 `issues=[]`，
  `2026-12-11` 与 `2026-12-14` 摘要均带 `source_revision`。

## 4. 激活与健康检查

```bash
sudo /opt/qp/releases/0.3.154-qlib-revision-4f53cae8/deploy/bin/qp-release-activate \
  --release /opt/qp/releases/0.3.154-qlib-revision-4f53cae8 \
  --previous /opt/qp/releases/0.3.153-shadow-price-ac601cc1 \
  --health-url http://127.0.0.1:18800/api/health
```

- 输出：`DB_CHECK_OK` → `ACTIVATE_OK`；`qp-api` 于 09:56:56 CST 启动。
- `/api/health`：`{"status":"ok","db":true,"version":"0.3.154-qlib-revision-4f53cae8","package_version":"0.1.0"}`。
- `qp db check`：current/heads 均为 `0020`；`qp-api` active。

## 5. 生产核对与观察

- 09:57–09:58 CST 手动触发 `qp-market-read.service`（OnSuccess 触发
  `market.ingest_legacy`）、`market.compare`、`market.health`：
  - `market.ingest_legacy` 成功：`items=10, stale=false, mismatch=[]`；
    `market_summary(origin=qp, 2026-12-11)` 写入 `source_revision`
    （`completed_at=2026-12-15T04:51:20.769509+08:00`）。
  - `market.compare` 成功（run 43214）：`snapshot.core_vs_qp=revised`，
    detail 保留 `diff_fields` 与 `source_revision`，`diffs=0`；
    `calendar.legacy_vs_qp` 等其余 4 项 `match`。
  - `market.health` 成功（run 43215）：`compare.latest=ok`，
    `应比 5，实比 5，缺失 0，差异 0；已解释源数据修订 1 项`。
- 两条既有 firing 告警均已 resolved：
  `market:compare:snapshot.core_vs_qp`（09:58:08）、`market:health:compare.latest`
  （09:58:10）；当前 `ops.alert` firing 总数为 0，总览三条同源待处理项清除。
- `market_summary(origin=legacy, 2026-12-11)` 封存行保持原值未改写；后续定时
  compare 若 legacy 追加新日期则按新日期比对，若仍停在 12-11 则继续判 `revised`
  并保留修订证据。
- 告警复查（2026-12-15 12:07 CST）：`ops.alert` firing 总数仍为 0；
  `market:compare:snapshot.core_vs_qp` 与 `market:health:compare.latest` 均为
  `resolved`；最近一次 `market.compare` 的 `snapshot.core_vs_qp=revised`（其余 4 项
  `match`），`market.health` 的 `compare.latest=ok`（`应比 5，实比 5，缺失 0，
  差异 0；已解释源数据修订 1 项`），其余健康检查全部 `ok`；生产版本仍为
  `0.3.154-qlib-revision-4f53cae8`，`/api/health` 正常。新一轮定时采集/对比将在
  17:00/17:15/17:20 CST 自动运行。
- 17:00 后定时任务复查（2026-12-15 18:03 CST，查询窗口 17:56–18:03）：
  17:00 `qp-market-read.service` 成功（Result=success、exit 0，
  17:00:01–17:00:23 完成），OnSuccess 触发 `market.ingest_legacy`
  （job 43991，succeeded，17:00:24–17:00:36，`items=10, stale=false,
  mismatch=[]`）；17:10 `market.instruments`（job 44006，succeeded，
  17:10:02–17:10:39，`names=6178, source=tencent`）；17:15 `market.compare`
  （job 44017，succeeded，17:15:02 完成）5 项中 `snapshot.core_vs_qp=revised`
  （其余 4 项 `match`，`diffs=0`）；17:20 `market.health`（job 44026，
  succeeded，17:20:02 完成）9 项检查全部 `ok`，`compare.latest=ok`（`应比 5，
  实比 5，缺失 0，差异 0；已解释源数据修订 1 项`）。同期
  `research.etf_score_import`（17:25，job 44037）、
  `research.import_backtests`（17:30，job 44047）、
  `research.etf_shadow_report`（17:40，job 44066）、
  `research.import_ai`（17:40，job 44067）、
  `research.import_profit`（17:45，job 44077）、
  `research.import_projects`（17:50，job 44086）、
  `signals.acceptance`（17:50，job 44089）及周期任务 `ops.healthcheck`（13 次）、
  `ops.inventory`（7 次）、`ops.telegram_egress`（63 次）、`notify.send`
  （32 次）全部 succeeded；17:00 后 `ops.job_run` 共 126 条记录（id 43987–44112）
  全部 succeeded，无失败或缺失任务（`qp-market-read.timer`、
  `qp-market-compare.timer`、`qp-market-health.timer` 均已触发并排好下一轮）。
  `ops.alert` firing 总数为 0（278 条全部 `resolved`，16:00 后无新增或状态变化）；
  17:42 `notify.send` 发送 1 条为 ETF 研究观察日报（outbox 515，非告警）。
  `systemctl list-units --state=failed`（system 与 user）无失败单元；
  `/api/health` 返回 `status=ok, db=true`，版本
  `0.3.154-qlib-revision-4f53cae8`。`ops.telegram_egress` 当日均为
  `degraded=true, reachable=true`（既有状态，未触发告警）。本轮复查无异常。
- 17:00 后定时任务复查（2026-12-15 20:28–20:30 CST，查询窗口 17:00–20:30）：
  17:00 `qp-market-read.service` 成功（journal：17:00:01–17:00:23，`ok=true, issues=[],
  duration_s=21.4`），OnSuccess 触发 `market.ingest_legacy`（job 43991，succeeded，
  17:00:24–17:00:36，`items=10, stale=false, mismatch=[]`）；17:10 `market.instruments`
  （job 44006，succeeded，17:10:02–17:10:39，`names=6178, source=tencent`）；
  17:15 `market.compare`（job 44017，succeeded，17:15:02 完成）5 项中
  `snapshot.core_vs_qp=revised`（其余 4 项 `match`，`diffs=0`）；17:20 `market.health`
  （job 44026，succeeded，17:20:02 完成）9 项检查全部 `ok`，`compare.latest=ok`
  （`应比 5，实比 5，缺失 0，差异 0；已解释源数据修订 1 项`）。同期
  `research.etf_score_import`（17:25，job 44037）、`research.import_backtests`
  （17:30，job 44047）、`research.etf_shadow_report`（17:40，job 44066）、
  `research.import_ai`（17:40，job 44067）、`research.import_profit`（17:45，job 44077）、
  `research.import_projects`（17:50，job 44086）、`signals.acceptance`（17:50，job 44089）
  均 succeeded。截至 20:30 查询，17:00 后 `ops.job_run` 共 395 条记录（id 43987–44381），
  394 条 succeeded、1 条 failed：`notify.send` job 44215 于 19:00:02–19:00:15 失败
  （`ok=false, sent=0, failed=3`，Telegram 出口 `SSLEOFError`/`TimeoutError`，
  `telegram_egress_backup channel=none outcome=local_only`）；该失败及 19:00 出口网络异常
  留下 3 条 `critical` firing 告警（id 283–285：`notify:outbox:516`
  `unit:user:hermes-telegram-watchdog.service`、`notify:outbox:517` `egress:gstatic_204`、
  `notify:outbox:518` `egress:dolthub`，均 `network_error`、attempt 5、
  `backup_delivery=local_only`），截至 20:28 仍为 firing（`ops.alert` firing 总数 3、
  resolved 282）；对应上游告警 id 279–282 已于 19:09–19:20 resolved。另
  `research.compare` 18:10（job 44124）作业 succeeded 但报告结论 `FAIL`（PASS 10 /
  WARN 0 / BLOCKED 0 / FAIL 1；R10 通知策略：
  `alert:market:compare:snapshot.core_vs_qp:20261214T2300 (live/sent, source=market.compare)`），
  `market.sources` 19:05（job 44225）作业 succeeded 但 8 个数据源中 `dolt` 失败
  （`ok_count=7, failed=["dolt"]`）。`systemctl list-units --state=failed`（system 与 user）
  无失败单元；`/api/health` 返回
  `{"status":"ok","db":true,"version":"0.3.154-qlib-revision-4f53cae8","package_version":"0.1.0"}`。
  生产版本仍为 `0.3.154-qlib-revision-4f53cae8`；`qp-market-read.timer`、
  `qp-market-compare.timer`、`qp-market-health.timer` 已触发并排好下一轮
  （23:25/23:45/23:50）。本轮复查发现上述 19:00 通知失败与 3 条 firing 告警、
  18:10 研究对比 R10 FAIL、19:05 dolt 数据源失败，需后续跟进。
- 通知投递异常跟进复查（2026-12-15 20:35 CST）：3 条 `notify:outbox:*`
  critical 告警仍为 firing（`ops.alert` firing 总数 3，对应底层 egress/unit
  告警已 resolved）；失败 outbox 516/517/518 为终态不会自动重试，故告警不会
  自动恢复。20:30 采集显示代理路径 `telegram_api`、`gstatic_204`、`dolthub`
  均 `ok=true`，随后 `notify.send`（20:30/20:32/20:34）均 succeeded，outbox
  519/520/521 已 sent；17:00 后 `market.*` 任务均 succeeded，`market.compare`
  的 `snapshot.core_vs_qp=revised` / `market.health` 的 `compare.latest=ok`
  不变；`systemctl list-units --state=failed` 无失败单元，`/api/health` 返回
  `status=ok, db=true`，版本 `0.3.154-qlib-revision-4f53cae8`。
- 告警处理结果（2026-12-15 20:44:30 CST）：对 19:00 通知投递失败遗留的 3 条
  `critical` firing 告警 id 283–285（`notify:outbox:516/517/518`）执行方案 A：
  认定其对应的 18:50 warning 通知已过期（上游告警 id 279–282 已于 19:09–19:20
  resolved），不补发 Telegram，在单事务内将 `ops.alert` 中 id 283–285 由 `firing`
  置为 `resolved`（`resolved_at=2026-12-15 20:44:30+08`）；`notify.outbox`
  516–518 保持原 `failed` / `failed:network_error` 记录未改写，作为审计证据。
  复查：20:44:48 与 21:07:53 CST `ops.alert` firing 总数为 0（285 条全部
  resolved）；`ops.inventory` 20:50（job 44417）与 21:00（job 44435）均为
  `succeeded` 且 `alerts.firing=0, new=0, resolved=0, kept_open=0`（20:40
  job 44398 在处理前为 `kept_open=3`）；`/api/health` 返回
  `{"status":"ok","db":true,"version":"0.3.154-qlib-revision-4f53cae8","package_version":"0.1.0"}`，
  `systemctl list-units --state=failed` 无失败单元；未修改生产配置、未重发通知。
- 告警清零与当前告警状态复查（2026-12-15 20:56 CST）：3 条 `notify:outbox:*`
  critical 告警 `notify:outbox:516/517/518` 已于 20:44:30 CST 清零为
  `resolved`（outbox 行仍为 `failed:network_error`，未重发），`ops.alert`
  firing 总数为 0；市场告警 `market:compare:snapshot.core_vs_qp`、
  `market:health:compare.latest` 保持 `resolved`。`notify.send` 自 20:30 起
  均 succeeded（最新 20:56，`sent=0, failed=0`），`ops.healthcheck` 20:55
  成功（`enqueued=[]`），`ops.inventory` 20:50 成功（`kept_open=0`）；无失败
  systemd 单元，`/api/health` 正常（`status=ok, db=true, version=0.3.154-qlib-revision-4f53cae8`）。
  下一次定时任务：`qp-notify` 20:58、行情 `qp-market-read` 23:25、
  `qp-market-compare` 23:45、`qp-market-health` 23:50 CST。
- 23:25 后定时任务复查（2026-12-15 23:55–23:56 CST，查询窗口 23:25–23:56）：
  23:25 `qp-market-read.service` 成功（journal：23:25:00–23:25:15，`Result=success`、
  exit 0，输出 `ok=true, issues=[], duration_s=14.1, bytes=6380583`），
  OnSuccess 触发 `market.ingest_legacy`（job 44687，succeeded，
  23:25:16–23:25:29，`items=10, stale=false, mismatch=[]`）；23:45
  `market.compare`（job 44723，succeeded，23:45:02 完成）5 项中
  `snapshot.core_vs_qp=revised`（`diffs=0`，legacy 封存
  2026-12-11T22:30:02+08 早于 Qlib 修订 2026-12-15T04:51:20+08），其余 4 项
  `match`；23:50 `market.health`（job 44733，succeeded，23:50:02 完成）
  9 项检查全部 `ok`，`compare.latest=ok`（`应比 5，实比 5，缺失 0，差异 0；
  已解释源数据修订 1 项`）。同期周期任务 `notify.send`（16 次）、
  `ops.telegram_egress`（32 次，均 `degraded=true, reachable=true`，既有状态）、
  `ops.healthcheck`（7 次，最新 23:55:20，`enqueued=[]`）、`ops.inventory`
  （3 次，最新 23:50:15，`firing=0`）全部 succeeded；23:25 后 `ops.job_run`
  共 61 条记录（id 44686–44746）全部 succeeded，无失败或缺失任务。
  `ops.alert` firing 总数为 0（285 条全部 `resolved`）；
  `systemctl list-units --state=failed`（system 与 user）无失败单元；`/api/health`
  返回 `{"status":"ok","db":true,"version":"0.3.155-research-r10-0a519fff","package_version":"0.1.0"}`。
  注意：生产实际版本已由 `0.3.154-qlib-revision-4f53cae8` 变更为
  `0.3.155-research-r10-0a519fff`（`/opt/qp/current` 指向
  `/opt/qp/releases/0.3.155-research-r10-0a519fff`，`qp-api.service` 于
  22:05:05 CST 启动）。升级原因：PR #188（合并提交
  `3ed6509f7bb2c4886b5ecec17a97df678daf2339`，修复提交
  `df2b691b33c14ab7a90100064101a7a3ff45c0df`）修复 R10 研究对比告警审批，
  `APPROVED_OPS_ALERT_RULES` 补充来源绑定的 `market.compare` 五个已登记
  告警族；此前 18:10 `research.compare`（job 44124）虽有 10 PASS，但因遗漏
  `market.compare` 而将 `alert:market:compare:snapshot.core_vs_qp:20261214T2300`
  （`live/sent, source=market.compare`）误判为 `unexpected_live`，报告整体 FAIL。
  0.3.155 以 0.3.154 完整包为基座覆盖 3 个修复文件，2026-12-15 22:05:05 CST
  在 nnG8 激活（`DB_CHECK_OK` → `ACTIVATE_OK`，Alembic 0020 无迁移，回执
  `/home/ubuntu/qp-release-0.3.155-20261215/release-receipt.txt`）；升级后
  22:05:16 `research.compare`（job 44549）`overall=PASS`（11 PASS / 0 FAIL，
  `unexpected_live=[]`）。详见 `RELEASE-NOTES-2026-12-15-0.3.155-zh-CN.md`。
  本轮复查无失败任务、无新增告警。

## 6. 证据位置

- 生产：`/opt/qp/current/{RELEASE_NAME,RELEASE_SHA,RELEASE_BASE,CONTENT.sha256.json}`
- 备份：`/var/lib/qp/backups/qp-pre-0.3.154-20261215T0952.dump`
- 上一版：`/opt/qp/releases/0.3.153-shadow-price-ac601cc1`
- 操作回执：`/home/ubuntu/qp-release-0.3.154-20261215/release-receipt.txt`
- 合并提交：`608c5c961571316157e953e96604e32b7ec1b395`（PR #173）
- 修复提交：`8875e4a659bb928df26abc1976c3cdbdb7da9e0b`
- 23:25 后定时任务复查补充记录（升级原因）合并提交：`7ea2cd4e9fbc85180a64b0207b885994d84d0478`（PR #195）
