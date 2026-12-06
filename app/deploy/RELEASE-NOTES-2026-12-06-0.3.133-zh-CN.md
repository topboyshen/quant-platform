# quant-platform 版本说明（2026-12-06：0.3.133）

> **正式发布记录**。源码基线 `main` 提交
> `4ba5e392bd23a044eae0aad0021ca99e57f91685`（PR #130 合并提交，含 PR #128）；
> 2026-12-06 16:16:55 CST 在 `VM-0-3-ubuntu` 激活（qp-api
> `ActiveEnterTimestamp`），`DB_CHECK_OK` → `ACTIVATE_OK`，未触发回滚。
> 本文以实际部署输出、备份和内容清单记录。
>
> **后续状态**：2026-12-06 16:23:53 CST 生产已由
> `0.3.134-legacy-import-fidelity-61ea5c3a`（源 `86d9d0f`，包含 PR #128/#130
> 与 PR #131）接替。本记录保留 `0.3.133` 的发布证据；当前生产版本以
> `0.3.134` 发布记录为准。

## 1. 版本与发布身份

| 项目 | 值 |
|---|---|
| 版本 | `0.3.133-outcome-explain-notify-states-e33c7f3a` |
| 源码基线 | `4ba5e392bd23a044eae0aad0021ca99e57f91685`（PR #130 合并提交） |
| 内容 SHA256 | `e33c7f3a8d158a806d8454e8fcde82158352b0f97aaf61913f205d013af08b36` |
| 内容文件数 | 508（backend 342 / deploy 104 / frontend 62；`CONTENT.sha256.json` 自校验 508/508，0 差异） |
| 激活时间 | 2026-12-06 16:16:55 CST（qp-api `ActiveEnterTimestamp`） |
| 激活结果 | `DB_CHECK_OK` → `ACTIVATE_OK`；未触发回滚 |
| 生产路径 | `/opt/qp/releases/0.3.133-outcome-explain-notify-states-e33c7f3a`（`/opt/qp/current`） |
| 发布键 | `production/4ba5e392bd23a044eae0aad0021ca99e57f91685` |
| 数据库 | Alembic head `0017`，无迁移 |
| 部署前备份 | `/var/lib/qp/backups/qp-pre-0.3.133-20261206T161641.dump`（6,425,922 B；sha256 `99ad46759bcd59a27ab27e550ed11780211f3fdf9d041a9fdea3a545c075c154`；0600 `qp:qp`；`pg_restore --list` 654 行） |
| 上一版 / 回滚目标 | `0.3.132-attribution-freshness-ed5c76f3` / `3842b30523a32649211af56aba14ae613963c46d` |

`RELEASE_BASE` 记录为：
`4ba5e392bd23a044eae0aad0021ca99e57f91685 + outcome explain and notify delivery states content sha256 e33c7f3a8d158a806d8454e8fcde82158352b0f97aaf61913f205d013af08b36`。

## 2. 发布内容

- **PR #128**：收益结果可解释。正式结算 `decision_outcome` 与两条影子结算
  `shadow_outcome` / `rule_shadow_outcome` 新增只读 `explanation`，覆盖价格
  口径、入场/出场日期与价格、未计算原因、持有期窗口；现有三个只读 signals
  API 返回该字段，新增 `qp signals outcomes-explain` CLI；影子写入增加
  savepoint 隔离，单条不可持久化样本不中止同批其他样本。
- **PR #130**：通知投递三态可见性。`notify.outbox` 在运维页区分
  **确认未送达 / 回执不明 / 已送达**，保留原始 `delivery_attempt`；
  新增 `GET /api/ops/deliveries`，`/api/ops/health` 增加
  `outbox.states`；`receipt_unknown` 保持既有不自动重发策略。
- 无 Alembic 迁移、无依赖锁文件变更、无定时器或通知发送逻辑变更。

## 3. 构建与验证

- 在 Windows 检出用 `git archive` 导出精确源码提交 `4ba5e39...`；
  `app/frontend` 执行 `npm ci` + `npm run build`，产物 62 个文件。
- 发布包 508 个文件（backend 342 / deploy 104 / frontend 62）；
  `CONTENT.sha256.json` 逐文件自校验 508/508，0 差异；内容 SHA256 与
  `RELEASE_SHA` 一致。
- PR #130 CI：**5/5 success**（backend pytest、frontend build、
  frontend smoke、security and lint、dependency audit）。
- 发布前 `main` 全量后端入口：**727 passed**。
- release venv：`qp-release-venv` 返回 `VENV_OK`；`qp db check` 为 `0017`；
  `qp db upgrade` 为 no-op，head 保持 `0017`。
- 备份 `pg_restore --list` 654 行；`sha256` 与文件大小已记录。

## 4. 激活与健康检查

```bash
sudo /opt/qp/releases/0.3.133-outcome-explain-notify-states-e33c7f3a/deploy/bin/qp-release-activate \
  --release /opt/qp/releases/0.3.133-outcome-explain-notify-states-e33c7f3a \
  --previous /opt/qp/releases/0.3.132-attribution-freshness-ed5c76f3 \
  --health-url http://127.0.0.1:18800/api/health \
  --smoke 'curl -fsS http://127.0.0.1/next/api/health >/dev/null'
```

- 输出：`DB_CHECK_OK` → `ACTIVATE_OK`；切换期间前三次健康轮询因 `qp-api`
  重启未监听而失败，随后恢复，未触发回滚。
- `/api/health`（本机与 `https://150.158.46.28/next/api/health`）：
  `status=ok`、`db=true`、`version=0.3.133-outcome-explain-notify-states-e33c7f3a`。
- `/next/`：200；主 JS asset `assets/index-CyJnsUBD.js`：200。
- `qp db check`：`0017`；`qp-api` active，MainPID `341105`，
  `ActiveEnterTimestamp=2026-12-06 16:16:55 CST`。
- `systemctl --failed`：空。

## 5. 新功能生产核对（只读）

以 release venv 对生产库执行只读查询：

- 通知投递状态：`delivered=31`、`receipt_unknown=2`、
  `confirmed_not_delivered=0`、`pending=0`、`shadowed=379`、`unknown=0`。
  2 条 `receipt_unknown` 是既有 `failed:network_error` 行（`watchdog:2026-12-03:daily`
  与 `etf-shadow:2026-12-03`，各 5 次旧 attempt 无 `send_job_run_id`），按旧记录
  歧义规则保守归为回执不明；页面/API 显示回执不明，`auto_retry_allowed=false`，
  不会被 `notify.send` 自动重发。
- 收益结果解释：最近 15 条正式/影子结果全部 `computed=true`；正式旧行
  `price_basis=not_provided`、`window_basis=unknown`，影子行
  `window_basis=calendar`；三个来源的 outcome job 诊断均可用。
- `GET /api/ops/deliveries` 与 `GET /api/signals/outcomes` 未认证返回 401，
  路由已加载；认证后的页面行为由 PR #130 frontend smoke 覆盖。

## 6. 部署后观察

- 本版于 2026-12-06 16:23:53 CST 由 `0.3.134-legacy-import-fidelity-61ea5c3a`
  接替；`0.3.134` 源提交 `86d9d0f` 已包含本版的 PR #128/#130，因此第 2、3 单
  仍在当前生产代码中。
- 下一次自然验收样本仍为 **2026-12-07 17:50 CST**；本版不改发送逻辑，
  12-07 自然回执用于判断是否需要进一步调整。
- `qp-notify.timer` 仍按 2 分钟节奏运行；`receipt_unknown` 行保持 `failed`，
  不会在恢复后自动补发。
- 运维页「通知投递状态」卡片和 `outbox.states` 可用于观察后续失败。
- 未改动历史行情、ETF master/评分、记录链、通知内容或定时器。

## 7. 回滚与证据

- 回滚目标：`/opt/qp/releases/0.3.132-attribution-freshness-ed5c76f3`。
- 数据库无迁移；如需回滚，激活脚本会恢复上一版代码/venv 并重启 `qp-api`。
- 发布前数据库备份：`/var/lib/qp/backups/qp-pre-0.3.133-20261206T161641.dump`
  （6,425,922 B；sha256 `99ad46759bcd59a27ab27e550ed11780211f3fdf9d041a9fdea3a545c075c154`）。
- 生产：`/opt/qp/current/{RELEASE_NAME,RELEASE_SHA,RELEASE_BASE,CONTENT.sha256.json}`
- 上一版：`/opt/qp/releases/0.3.132-attribution-freshness-ed5c76f3`
- 源码合并提交：`4ba5e392bd23a044eae0aad0021ca99e57f91685`（PR #130）
