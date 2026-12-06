# quant-platform 版本说明（2026-12-06：0.3.135）

> **正式发布记录**。候选为 PR #134，合并提交
> `2f6e30b7ee9ab394385870933ecd3bb17858f8e1`；2026-12-06 16:49:11 CST 在
> nnG8 激活，`DB_CHECK_OK` → `ACTIVATE_OK`。

## 1. 版本与发布身份

| 项目 | 值 |
|---|---|
| 版本 | `0.3.135-pipeline-alerts-14b4876f` |
| 源码基线 | `2f6e30b7ee9ab394385870933ecd3bb17858f8e1`（PR #134 合并提交） |
| 源码 tree | `4b57c7afafe07d2e5b8830f3ab758b1c6b591ba7` |
| 内容 SHA256 | `14b4876f0d8b9b2a37b3261f8be57ab11ff3af0158744b18bbeafa17f2a8b033` |
| 内容文件数 | 512（backend 344 / deploy 106 / frontend 62；`CONTENT.sha256.json` 自校验 512/512，0 差异） |
| 激活时间 | 2026-12-06 16:49:11 CST；`qp-api` 于同一秒启动 |
| 激活结果 | `DB_CHECK_OK` → `ACTIVATE_OK`；未触发回滚 |
| 生产路径 | `/opt/qp/releases/0.3.135-pipeline-alerts-14b4876f`（`/opt/qp/current`） |
| 发布键 | `production/2f6e30b7ee9ab394385870933ecd3bb17858f8e1` |
| 数据库 | Alembic head `0017`，无迁移 |
| 部署前备份 | `/var/lib/qp/backups/qp-pre-0.3.135-20261206T164900.dump`（6,431,456 B；sha256 `5268393bc9126cdf8603023775043ff25ac436d773307e7019738b081a215002`；0600 `qp:qp`；`pg_restore --list` 654 行） |
| 上一版 / 回滚目标 | `0.3.134-legacy-import-fidelity-61ea5c3a`（source `86d9d0f`，content `61ea5c3a`；2026-12-06 16:23:53 CST 激活） |

`RELEASE_BASE` 记录为：
`2f6e30b7ee9ab394385870933ecd3bb17858f8e1 + signal pipeline alerts content sha256 14b4876f0d8b9b2a37b3261f8be57ab11ff3af0158744b18bbeafa17f2a8b033`。

## 2. 发布内容

- **PR #134（本版主体）**：新增 `qp/signals/pipeline_alerts.py`，由
  `ops.healthcheck` 每 5 分钟评估以下只读规则，并通过现有 `notify.outbox` 入队：
  - `signal_macro_unavailable`：最新风控快照 VIX/US10Y/原油全缺（每天去重）。
  - `signal_acceptance_failed`：最新 `signals.acceptance` 失败（每天去重）。
  - `signal_no_allowed`：最近 allowed 决策 ≥30 天（每 ISO 周去重）。
  - `signal_no_trigger`：最近触发决策 ≥30 天（每 ISO 周去重）。
  - `signal_outcomes_stale`：最近 `decision_outcome.entry_date` ≥14 天（每 ISO 周去重）。
- **PR #133 / #132**（已合入）：0.3.134 / 0.3.133 发布记录。
- 无迁移、无依赖锁文件变更、无定时器变更；前端产物与 0.3.134 相同
  （`assets/index-CyJnsUBD.js`）。

## 3. 构建与验证

- 在 Windows 检出用 `git archive` 导出精确源码提交 `2f6e30b...`；
  `app/frontend` 执行 `npm ci` + `npm run build`，产物 62 个文件。
- 发布包 512 个文件（backend 344 / deploy 106 / frontend 62）；
  `CONTENT.sha256.json` 逐文件自校验 512/512，0 差异；内容 SHA256 与
  `RELEASE_SHA` 一致。
- PR #134 CI：**5/5 success**。
- release venv：`qp-release-venv` 返回 `VENV_OK`；`qp db check` 为 `0017`；
  `qp db upgrade` 为 no-op，head 保持 `0017`。

## 4. 激活与健康检查

```bash
sudo /opt/qp/releases/0.3.135-pipeline-alerts-14b4876f/deploy/bin/qp-release-activate \
  --release /opt/qp/releases/0.3.135-pipeline-alerts-14b4876f \
  --previous /opt/qp/releases/0.3.134-legacy-import-fidelity-61ea5c3a \
  --health-url http://127.0.0.1:18800/api/health \
  --smoke 'curl -fsS http://127.0.0.1/next/api/health >/dev/null'
```

- 输出：`DB_CHECK_OK` → `ACTIVATE_OK`；切换期间前三次健康轮询因 `qp-api`
  重启未监听而失败，随后恢复，未触发回滚。
- `/api/health`：`status=ok`、`db=true`、`version=0.3.135-pipeline-alerts-14b4876f`。
- `https://150.158.46.28/next/api/health`：同一版本。
- `/next/`：200；主 JS asset `assets/index-CyJnsUBD.js`：200。
- `qp db check`：`0017`；`qp-api` active，MainPID `360868`；
  `systemctl list-units --state=failed`：空。

## 5. 告警验证

手动执行 `ops.healthcheck`（job `27908` / `27909`）：

- 第一次入队 2 条，符合当前状态：
  - `ops.rule:signal_no_allowed:2026-W49`：最近 allowed 2026-08-27（101 天）。
  - `ops.rule:signal_outcomes_stale:2026-W49`：最近 outcome 入场 2026-11-05（31 天前）。
- 第二次运行 `enqueued=[]`，outbox 仍为 2 条，周级去重生效。
- 未触发：`signal_no_trigger`（最近触发 2026-12-04）、
  `signal_macro_unavailable`（最新快照 2026-12-04 完整）、
  `signal_acceptance_failed`（最新验收 2026-12-04 通过）。
- **投递模式**：生产 `QP_NOTIFY_MODE=shadow`，两条告警写入
  `notify.outbox`（recipient `ops`，status `pending`），未发 Telegram。
  如需实际 Telegram 告警，需将 `QP_NOTIFY_MODE` 切为 `live`（会影响所有 ops
  告警规则，需单独授权）。

## 6. 部署后观察

- `qp-healthcheck.timer` 每 5 分钟评估；同一 ISO 周不会重复入队。
- `signal_no_allowed` 与 `signal_outcomes_stale` 反映当前“无 allowed 信号”的
  真实状态，属于预期的持续告警；出现 allowed 或新 outcome 后会自动停止。
- 0.3.135 的上一版为 0.3.134；0.3.133 / 0.3.134 的发布记录均保留。

## 7. 证据位置

- 生产：`/opt/qp/current/{RELEASE_NAME,RELEASE_SHA,RELEASE_BASE,CONTENT.sha256.json}`
- 备份：`/var/lib/qp/backups/qp-pre-0.3.135-20261206T164900.dump`
- 上一版：`/opt/qp/releases/0.3.134-legacy-import-fidelity-61ea5c3a`
- 发布键：`production/2f6e30b7ee9ab394385870933ecd3bb17858f8e1`
- 合并提交：`2f6e30b7ee9ab394385870933ecd3bb17858f8e1`（PR #134）
- 告警 job：`ops.job_run` id `27908`（首次）、`27909`（去重验证）
