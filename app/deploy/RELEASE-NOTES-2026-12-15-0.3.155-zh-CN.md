# quant-platform 版本说明（2026-12-15：0.3.155）

> **正式发布记录（发布后补记）**。候选为 PR #188，合并提交
> `3ed6509f7bb2c4886b5ecec17a97df678daf2339`；2026-12-15 22:05:05 CST 在
> nnG8 激活，`DB_CHECK_OK` → `ACTIVATE_OK`。本文在发布后写入 `main`，不包含在
> `0.3.155` 的内容哈希内。

## 1. 版本与发布身份

| 项目 | 值 |
|---|---|
| 版本 | `0.3.155-research-r10-0a519fff` |
| 源码基线 | `3ed6509f7bb2c4886b5ecec17a97df678daf2339`（PR #188 合并提交；父提交 `03937203a8c097b4b311decb25b5f24c7395c485`） |
| 修复提交 | `df2b691b33c14ab7a90100064101a7a3ff45c0df` |
| 内容 SHA256 | `0a519fffb7681e2872ce7d3b869fc1eb021cf1083e6bdb6f010b2f8556526567` |
| 内容文件数 | 582（backend 386 / deploy 134 / frontend 62；`CONTENT.sha256.json` 自校验 582/582，0 差异） |
| 构建方式 | 以 `0.3.154` 完整发布包为基座覆盖本次修复文件（保留生产 0.3.154 的 `ops.telegram_egress` R10 放行）；venv 按 `requirements-runtime.lock` 重建 |
| 激活时间 | 2026-12-15 22:05:05 CST；`qp-api` 于同一时间启动 |
| 激活结果 | `DB_CHECK_OK` → `ACTIVATE_OK`；未触发回滚 |
| 生产路径 | `/opt/qp/releases/0.3.155-research-r10-0a519fff`（`/opt/qp/current`） |
| 数据库 | Alembic `0020`，无迁移 |
| 部署前备份 | `/var/lib/qp/backups/qp-pre-0.3.155-20261215T2205.dump`（8,041,528 B；sha256 `173c1fa07d65a4cc3053bf66fad24f2f78650a60295e2469a38dcbb34e758ef1`；0600 `qp:qp`；`pg_restore --list` 653 行） |
| 上一版 / 回滚目标 | `0.3.154-qlib-revision-4f53cae8`（`RELEASE_SHA` `4f53cae870d717217106404421b4122efada37c4040f02a245bf20c7702c0000`） |

`RELEASE_BASE` 记录为：
`0.3.154-qlib-revision-4f53cae8 (4f53cae870d717217106404421b4122efada37c4040f02a245bf20c7702c0000) + research R10 market.compare alert approval overlay content sha256 0a519fffb7681e2872ce7d3b869fc1eb021cf1083e6bdb6f010b2f8556526567`。

## 2. 发布内容

- **PR #188（本版主体）**：修复总览待处理项 `research: research_compare_fail`。
  2026-12-15 18:10 的 `research.compare`（job 44124）作业 succeeded，但报告
  `overall=FAIL`（10 PASS / 1 FAIL），唯一失败项 R10：
  `unexpected_live = alert:market:compare:snapshot.core_vs_qp:20261214T2300 (live/sent, source=market.compare)`。
  R10 已放行 `market.health`、`ops.healthcheck`、`ops.inventory`、`ops.telegram_egress`，
  但缺少 `market.compare`，导致 07:00 `market.compare` 的正常 live 告警被误判。
- `qp/research/compare.py`：R10 `APPROVED_OPS_ALERT_RULES` 新增来源绑定的
  `market.compare` 五个已登记告警族：`market:compare:calendar.legacy_vs_qp`、
  `market:compare:calendar.qlib_vs_qp`、`market:compare:index_close.legacy_vs_qp`、
  `market:compare:snapshot.core_vs_qp`、`market:compare:instruments.qlib_active_vs_names`；
  未知 item、其他来源前缀、冒用前缀仍判 FAIL。
- `tests/test_m5_compare.py`：新增放行五个已登记告警族及拒绝未知 item/其他来源/跨来源前缀的回归用例；`test_m5_compare.py` 44 passed。
- `M5-SHADOW-RUNBOOK.md`：补充 `market.compare` 的 R10 放行说明。
- 发布包基于 `0.3.154` 完整包覆盖，保留其 `ops.telegram_egress` R10 放行代码。
- 无数据库迁移、无依赖锁变更、无前端变更、无定时器变更。

## 3. 构建与验证

- 以 `0.3.154` 发布包的 `backend/`、`deploy/`、`frontend/` 为基座；覆盖 PR #188 的
  3 个文件（`backend/qp/research/compare.py`、`backend/tests/test_m5_compare.py`、
  `deploy/M5-SHADOW-RUNBOOK.md`）。相对基座仅这 3 个文件变化；前端 62 个文件逐字节一致。
- `CONTENT.sha256.json` 582/582 逐文件自校验，0 差异；内容 SHA256 与
  `RELEASE_SHA`、版本名后缀一致。
- venv 按 `backend/requirements-runtime.lock` 重建；发布包与 venv 内
  `qp/research/compare.py` 逐字节一致。
- PR #188 CI：**5/5 success**（backend pytest、repo asset tests、mypy、security and
  lint、dependency audit、frontend build、frontend smoke）。
- 本地验证（nnG8 worktree，修复提交 `df2b691`）：`tests/test_m5_compare.py` 44 passed；
  `ruff check` / `ruff format --check` 通过。
- 发布后全量回归（2026-12-16 00:04 CST）：在 WSL 测试工作树测试合并后的
  `4a4216d5dc622ebefa8482fe449deeed26dadc46`（`origin/main`，含 0.3.155 发布
  记录；代码与 `0.3.155` 一致），`1337 passed, 0 failed, 7 warnings`，1m53s，
  覆盖全量后端与仓库资产测试。入口以 `--ref 4a4216d5dc622ebefa8482fe449deeed26dadc46`
  运行（Windows 检出 `origin` 被网关改写为 relay 地址，`--windows-worktree`
  准入只接受 `github.com/topboyshen/quant-platform`，故在 WSL 测试仓 fetch
  同一提交后运行）。
- 前端检查（2026-12-16 00:14 CST，同一提交 `4a4216d5dc622ebefa8482fe449deeed26dadc46`）：
  `npm ci` 245 packages；`npm run lint` 通过；`npm test`（vitest）14 个文件 /
  125 项全部通过，2.25s；`npm run build`（`vue-tsc --noEmit` + `vite build`）
  通过，4.29s。仅有既有的 chunk 体积提示，无失败。
- 最新 main 全量回归（2026-12-16 00:33 CST）：在 WSL 测试工作树测试最新
  `origin/main` `050fdc0e8dc231fc1f1e77d335ce6a9590afa19e`（含 0.3.155 发布记录、
  测试结果及后续合并 PR），`1388 passed, 0 failed, 7 warnings`，1m58s，覆盖
  全量后端与仓库资产测试。入口以 `--ref 050fdc0e8dc231fc1f1e77d335ce6a9590afa19e`
  运行（同一 WSL 测试仓 fetch 后运行）。

## 4. 激活与健康检查

```bash
sudo /opt/qp/releases/0.3.155-research-r10-0a519fff/deploy/bin/qp-release-activate \
  --release /opt/qp/releases/0.3.155-research-r10-0a519fff \
  --previous /opt/qp/releases/0.3.154-qlib-revision-4f53cae8 \
  --health-url http://127.0.0.1:18800/api/health
```

- 输出：`DB_CHECK_OK` → `ACTIVATE_OK`；`qp-api` 于 22:05:05 CST 启动。
- `/api/health`：`{"status":"ok","db":true,"version":"0.3.155-research-r10-0a519fff","package_version":"0.1.0"}`。
- `qp db check`：current/heads 均为 `0020`；`qp-api` active。

## 5. 生产核对与观察

- 22:05 手动触发 `qp-job@research.compare.service`（job 44549）：succeeded，
  22:05:16 完成；报告 `overall=PASS`（11 PASS / 0 WARN / 0 FAIL / 0 BLOCKED），
  `business_overall=PASS`，`notification_overall=PASS`；R10 PASS，
  `approved_ops_alerts` 包含 `alert:market:compare:snapshot.core_vs_qp:20261214T2300`，
  `unexpected_live=[]`。
- 总览研究模块的 `research_compare_fail` 待处理项清除（最新 `research.compare` 结果已 PASS）。
- `ops.alert` firing 总数为 0；`systemctl list-units --state=failed` 无失败单元。
- 生产版本 `0.3.155-research-r10-0a519fff`；`qp-market-read.timer`、`qp-market-compare.timer`、
  `qp-market-health.timer` 下一次分别为 23:25 / 23:45 / 23:50 CST。
- 23:25 后定时任务复查（2026-12-16 00:23 CST，查询窗口 23:25–00:23）：
  23:25 `qp-market-read.service` 成功（journal 23:25:00–23:25:15，`ok=true,
  issues=[], duration_s=14.1`），OnSuccess 触发 `market.ingest_legacy`
  （job 44687，succeeded，23:25:16–23:25:29，`items=10, stale=false,
  mismatch=[]`）；23:45 `market.compare`（job 44723，succeeded，23:45:02 完成）
  5 项中 `snapshot.core_vs_qp=revised`（其余 4 项 `match`，`diffs=0`，alerts 全 0）；
  23:50 `market.health`（job 44733，succeeded，23:50:02 完成）9 项检查全部 `ok`，
  `compare.latest=ok`（`应比 5，实比 5，缺失 0，差异 0；已解释源数据修订 1 项`）。
  截至 00:23 查询，23:25 后 `ops.job_run` 共 109 条（id 44686–44794）全部
  succeeded，无失败或缺失任务；同期 `notify.send`、`ops.healthcheck`、
  `ops.inventory`、`ops.telegram_egress` 周期任务均 succeeded；`ops.alert`
  firing 总数为 0；`systemctl list-units --state=failed` 无失败单元；
  `/api/health` 返回 `status=ok, db=true, version=0.3.155-research-r10-0a519fff`。
  下一次行情定时任务为 2026-12-16 06:45/07:00/07:05 CST。

## 6. 证据位置

- 生产：`/opt/qp/current/{RELEASE_NAME,RELEASE_SHA,RELEASE_BASE,CONTENT.sha256.json}`
- 备份：`/var/lib/qp/backups/qp-pre-0.3.155-20261215T2205.dump`
- 上一版：`/opt/qp/releases/0.3.154-qlib-revision-4f53cae8`
- 操作回执：`/home/ubuntu/qp-release-0.3.155-20261215/release-receipt.txt`
- 合并提交：`3ed6509f7bb2c4886b5ecec17a97df678daf2339`（PR #188）
- 修复提交：`df2b691b33c14ab7a90100064101a7a3ff45c0df`
