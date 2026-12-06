# quant-platform 版本说明（2026-12-06：0.3.134）

> **正式发布记录**。候选为 PR #131，合并提交
> `86d9d0f671718c04d6f383a1c2bd684ab0954c67`；2026-12-06 16:23:53 CST 在
> nnG8 激活，`DB_CHECK_OK` → `ACTIVATE_OK`。
>
> **版本号说明**：同日 16:16:55 CST，另一个并行发布已占用
> `0.3.133-outcome-explain-notify-states-e33c7f3a`（source `4ba5e39`，含 PR #128/#130）。
> 本版在该 release 之上增加 PR #131，因此升为 `0.3.134`，并以 `.133` 作为回滚前版。

## 1. 版本与发布身份

| 项目 | 值 |
|---|---|
| 版本 | `0.3.134-legacy-import-fidelity-61ea5c3a` |
| 源码基线 | `86d9d0f671718c04d6f383a1c2bd684ab0954c67`（PR #131 合并提交） |
| 源码 tree | `1b2653ecf8641e63940e901bf55557f95a16b12e` |
| 内容 SHA256 | `61ea5c3a5fdedc525ecd171285a73e0126975b1fb10b804102fd2c6391132181` |
| 内容文件数 | 508（backend 342 / deploy 104 / frontend 62；`CONTENT.sha256.json` 自校验 508/508，0 差异） |
| 激活时间 | 2026-12-06 16:23:53 CST；`qp-api` 于同一秒启动 |
| 激活结果 | `DB_CHECK_OK` → `ACTIVATE_OK`；未触发回滚 |
| 生产路径 | `/opt/qp/releases/0.3.134-legacy-import-fidelity-61ea5c3a`（`/opt/qp/current`） |
| 发布键 | `production/86d9d0f671718c04d6f383a1c2bd684ab0954c67` |
| 数据库 | Alembic head `0017`，无迁移 |
| 部署前备份 | `/var/lib/qp/backups/qp-pre-0.3.134-20261206T162343.dump`（6,426,082 B；sha256 `5b3cb7989cfc1695c96ba6b042f212be106cacf1594e946d429a9dc8482710d7`；0600 `qp:qp`；`pg_restore --list` 654 行） |
| 上一版 / 回滚目标 | `0.3.133-outcome-explain-notify-states-e33c7f3a`（source `4ba5e392bd23a044eae0aad0021ca99e57f91685`，content `e33c7f3a8d158a806d8454e8fcde82158352b0f97aaf61913f205d013af08b36`；2026-12-06 16:16:55 CST 激活） |

`RELEASE_BASE` 记录为：
`86d9d0f671718c04d6f383a1c2bd684ab0954c67 + legacy import fidelity content sha256 61ea5c3a5fdedc525ecd171285a73e0126975b1fb10b804102fd2c6391132181`。

## 2. 发布内容

- **PR #131（本版主体）**：历史导入保真修复。导入保留每个 legacy 日期的全部
  attempt（按 legacy 顺序编号 `attempt_no`）；复制 `raw_signals_json` 到
  `target_decision.raw_signals`；新增幂等 `reconcile_legacy_history`，只修复
  已导入日期、跳过 live run，并支持 `dry_run`。
- **PR #128**（已随 `.133` 发布）：`decision_outcome` / `shadow_outcome` /
  `rule_shadow_outcome` 的只读可解释性投影与 `qp signals outcomes-explain`。
- **PR #130**（已随 `.133` 发布）：运维页展示 delivered / unknown / not-delivered
  通知状态，并新增 `qp/signals` 通知状态 API。
- **PR #129**（已合入）：0.3.132 生产发布记录。
- 无迁移、无依赖锁文件变更、无定时器变更。

## 3. 构建与验证

- 在 Windows 检出用 `git archive` 导出精确源码提交 `86d9d0f...`；
  `app/frontend` 执行 `npm ci` + `npm run build`，产物 62 个文件。
- 发布包 508 个文件（backend 342 / deploy 104 / frontend 62）；
  `CONTENT.sha256.json` 逐文件自校验 508/508，0 差异；内容 SHA256 与
  `RELEASE_SHA` 一致。
- PR #131 CI：**5/5 success**；合并提交 `86d9d0f` 的 main CI：**5/5 success**。
- release venv：`qp-release-venv` 返回 `VENV_OK`；`qp db check` 为 `0017`；
  `qp db upgrade` 为 no-op，head 保持 `0017`。

## 4. 激活与健康检查

```bash
sudo /opt/qp/releases/0.3.134-legacy-import-fidelity-61ea5c3a/deploy/bin/qp-release-activate \
  --release /opt/qp/releases/0.3.134-legacy-import-fidelity-61ea5c3a \
  --previous /opt/qp/releases/0.3.133-outcome-explain-notify-states-e33c7f3a \
  --health-url http://127.0.0.1:18800/api/health \
  --smoke 'curl -fsS http://127.0.0.1/next/api/health >/dev/null'
```

- 输出：`DB_CHECK_OK` → `ACTIVATE_OK`；切换期间前三次健康轮询因 `qp-api`
  重启未监听而失败，随后恢复，未触发回滚。
- `/api/health`：`status=ok`、`db=true`、`version=0.3.134-legacy-import-fidelity-61ea5c3a`。
- `https://150.158.46.28/next/api/health`：同一版本。
- `/next/`：200；主 JS asset `assets/index-CyJnsUBD.js`：200。
- `qp db check`：`0017`；`qp-api` active，MainPID `345846`；
  `systemctl list-units --state=failed`：空。

## 5. 历史回填

部署后先以 `QP_HISTORY_BEFORE=2026-11-13 QP_HISTORY_DRY_RUN=1` 预演，再执行真实回填
（job run `27887` / `27888`），结果一致：

| 指标 | 回填前 | 回填后 |
|---|---:|---:|
| imported `eod_run` | 55 | 73 |
| imported `target_decision` | 1120 | 1450 |
| imported trigger 行 | 15 | 15 |
| imported trigger 有 `raw_signals` | 0 | 15 |
| live `eod_run` | 16 | 16（未改动） |

- 多 attempt 已恢复：`2026-09-10` 为 failed → success 两次；`2026-10-27`
  为 failed → failed → success 三次。
- 15 条历史 trigger 已恢复信号明细：518880 周线 MACD、512000 日线放量、
  159869 / 513050 周线 MACD。
- `chain attribution --horizon 20` 的 `signal_type_known` 从 0 变为 5
  （4 条 518880 周线 + 1 条 512000 日线）；355 条 no-trigger 基线仍为 unknown，
  因此 `signal_type_partial` 警告保留，属预期。
- live 11/13–12/4 的 16 次 run、6 条 trigger 及其 `raw_signals` 未改动。

## 6. 部署后观察

- 0.3.133 的发布记录 PR #132 保留为历史记录；生产已由本版接替。
- `qp-signals-attribution.timer` 下次运行 2026-12-07 08:30 CST，将使用恢复后的
  `raw_signals` 生成周报；基线行仍为 unknown。
- 结果表仍停在 2026-11-13（无 allowed 信号），周报 freshness 警告会继续显示；
  这是记录链 allowed-only 采集的预期行为。
- `qp-backup.timer`、`qp-signals-outcomes.timer` 等定时器保持原有状态。

## 7. 证据位置

- 生产：`/opt/qp/current/{RELEASE_NAME,RELEASE_SHA,RELEASE_BASE,CONTENT.sha256.json}`
- 备份：`/var/lib/qp/backups/qp-pre-0.3.134-20261206T162343.dump`
- 上一版：`/opt/qp/releases/0.3.133-outcome-explain-notify-states-e33c7f3a`
- 发布键：`production/86d9d0f671718c04d6f383a1c2bd684ab0954c67`
- 合并提交：`86d9d0f671718c04d6f383a1c2bd684ab0954c67`（PR #131）
- 回填 job：`ops.job_run` id `27887`（dry-run）、`27888`（真实）
