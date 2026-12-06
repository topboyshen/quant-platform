# quant-platform 版本说明（2026-12-06：0.3.130）

> **正式发布记录**。候选为 PR #117，合并提交
> `4e7b7a2558011eadda76a03fc4052e61583bb663`；2026-12-06 10:34:26 CST 在
> nnG8 激活，`DB_CHECK_OK` → `ACTIVATE_OK`。本文以实际部署回执、备份和内容
> 清单补齐原核查版中的待核实字段。
>
> 当前生产已由 `0.3.131-retired-unit-alerts-da89860b` 接替；本记录保留 `.130`
> 的时点事实，并作为 `.131` 的回滚前版记录。

## 1. 版本与发布身份

| 项目 | 值 |
|---|---|
| 版本 | `0.3.130-t21-eod-natural-e5cbf999` |
| 源码基线 | `4e7b7a2558011eadda76a03fc4052e61583bb663`（PR #117） |
| 源码 tree | `dfc75d78e10e0fc1cf55e81dd96a2f3e3bc6695c` |
| 内容 SHA256 | `e5cbf9991e1a74acd44493e9212827d2a04766ca3d268d21d46d542a80a3a158` |
| 内容文件数 | 494（backend 335 / deploy 97 / frontend 62） |
| 激活时间 | 2026-12-06 10:34:26 CST；`qp-api` 于 10:34:27 启动 |
| 激活结果 | `DB_CHECK_OK` → `ACTIVATE_OK`；未触发回滚 |
| 生产路径 | `/opt/qp/releases/0.3.130-t21-eod-natural-e5cbf999` |
| 发布键 | `production/4e7b7a2558011eadda76a03fc4052e61583bb663` |
| 数据库 | Alembic head `0017`，无迁移 |
| 部署前备份 | `/var/lib/qp/backups/qp-pre-0.3.130-20261206T103202.dump`（6,410,742 B；sha256 `f7876bf9ef3717b41012d8512f2ff4688565a2a1809114e3d08f1f0a2b42b9cb`；0600 `qp:qp`；`pg_restore` 全量解码 `rc=0`，654 list lines） |
| 上一版 / 回滚目标 | `0.3.129-outcomes-calendar-95a6d6b4`（source `721fd0436725c52815658480bc00eb7e952e3f23`，content `95a6d6b4b7356adf72be2fe7dd35c87997e50a23239b7e4d96ba1e614674872d`） |

`RELEASE_BASE` 记录为：
`4e7b7a2558011eadda76a03fc4052e61583bb663 + t21 eod natural delivery content sha256 e5cbf9991e1a74acd44493e9212827d2a04766ca3d268d21d46d542a80a3a158`。

## 2. 发布内容

- **PR #116 不在本版本首次发布**：它由同日 `0.3.129-outcomes-calendar-95a6d6b4`
  （2026-12-06 09:17 激活）发布，见
  [`RELEASE-NOTES-2026-12-06-0.3.129-zh-CN.md`](RELEASE-NOTES-2026-12-06-0.3.129-zh-CN.md)；
  `.130` 的主体是 PR #117。
- **PR #117**（合并提交 `4e7b7a2558011eadda76a03fc4052e61583bb663`，
  2026-12-06 10:20:09 CST）：收紧出站重试范围、隔离正式截止后的回执，
  验证自然 EOD 验收，并验证竞争发送者不能取得持久的 in-flight 认领。
- 涉及后端、测试、一处前端概览改动与 `M4-LIVE-RUNBOOK.md`；无迁移、依赖或
  定时器变更。

## 3. 构建与验证

- 从精确 SHA 用 `git archive` 构建；`app/frontend` 执行 `npm ci` + `npm run build`。
- 发布包 494 个文件（backend 335 / deploy 97 / frontend 62）；
  `CONTENT.sha256.json` 逐文件自校验 494/494，0 差异；内容 SHA256 与
  `RELEASE_SHA` 一致。
- PR CI：`47597034274`（head `e24d0fe25c23e7553ee38e08815d67d54adcf1bb`）
  5/5 success；main CI：`47597685125`（合并提交 `4e7b7a2558…`）5/5 success。
- WSL 全量：PR #117 交接实测 **676 passed**；本次发布复核 CI 与构建树一致。
- release venv：`qp-release-venv` 返回 `VENV_OK`；`qp db check` 为 `0017`；
  运行时锁 SHA256 与当时 `/opt/qp/current/requirements.lock` 一致：
  `3a22e1b353b9f83bafd0632ac47f09be2c7a77e14d868690064c64b46c234434`。
- 冻结：冻结期内 correctness 修复，不改变冻结起点（2026-11-25 11:03 CST）
  与最早 Phase 2 复核日（2026-12-09）。

## 4. 激活、健康与 smoke

- 激活命令使用仓库标准 `qp-release-activate`，以
  `0.3.129-outcomes-calendar-95a6d6b4` 为 previous，原子切换 `current`。
- 内层 `http://127.0.0.1:18800/api/health`：`status=ok`、`db=true`、
  `version=0.3.130-t21-eod-natural-e5cbf999`。
- 外层 `https://150.158.46.28/next/api/health`：同版本、`ok`、`db=true`。
- `/next/` 200、`/next/login` 200、`/next/api/auth/me` 401；首页静态资源 200；
  部署后 `/api/overview` 在 10:35–10:38 均 200，`qp-api` 日志无 error/traceback。
- 激活前 `notify.send`、`signals.acceptance` 均无运行；outbox `sending/pending`
  为 0。激活后首个自然 `notify.send`（10:36:02）`succeeded`，`sent=0`，无
  `sending` 行；未补发 312/316。
- 历史记录保持：11/20 outbox 185 仍为 sent（11/21 11:19），12/03 acceptance
  仍为 FAIL（`A8_notify`），EOD run 70 仍为 `success/no_signal`、40/40；
  312/316 仍为 `failed:network_error`。
- 告警：`calendar.qp` warning 与 calendar refresh unit warning 在 `.130` 时点
  仍在；`.131` 随后退役该 legacy unit，但 `calendar.qp` 的 30 天覆盖 warning
  仍保留。
- **部署后自然验收**：尚未发生；下一个样本为 **2026-12-07 17:50 CST**。
  不得把 12-04 PASS 当作 `.130` 部署后的验收结果。

## 5. 回滚

- 回滚目标：`/opt/qp/releases/0.3.129-outcomes-calendar-95a6d6b4`
  （source `721fd043…`，content `95a6d6b4…`）。
- 回滚路径已 dry-run 通过；本次无数据库迁移，回滚不降级 DB。
- 实际未触发回滚。

```bash
sudo /opt/qp/current/deploy/bin/qp-release-activate \
  --release /opt/qp/releases/0.3.129-outcomes-calendar-95a6d6b4 \
  --previous /opt/qp/current \
  --health-url http://127.0.0.1:18800/api/health
```

## 6. 证据位置

- 生产发布元数据：
  `/opt/qp/releases/0.3.130-t21-eod-natural-e5cbf999/{RELEASE_NAME,RELEASE_SHA,RELEASE_BASE,CONTENT.sha256.json}`
- 发布审计：
  `/var/lib/qp/audit/production-release-4e7b7a-20261206.json`
- 激活日志：
  `/var/lib/qp/audit/activate-0.3.130-20261206T103426.log`
- 部署前备份：
  `/var/lib/qp/backups/qp-pre-0.3.130-20261206T103202.dump`
- 上一版：
  `/opt/qp/releases/0.3.129-outcomes-calendar-95a6d6b4`
- `.129` 记录：
  [`RELEASE-NOTES-2026-12-06-0.3.129-zh-CN.md`](RELEASE-NOTES-2026-12-06-0.3.129-zh-CN.md)
