# quant-platform 版本说明（2026-12-08：0.3.145）

> **正式发布记录**。候选为 PR #155，合并提交
> `051d2695fe53b57832fb3eae9a7b847482105def`；2026-12-08 20:36:37 CST 在
> nnG8 激活，`DB_CHECK_OK` → `ACTIVATE_OK`。本文以实际部署回执、备份、
> 数据库检查和内容清单记录发布事实。

## 1. 版本与发布身份

| 项目 | 值 |
|---|---|
| 版本 | `0.3.145-macro-data-alert-73bd845e` |
| 源码基线 | `051d2695fe53b57832fb3eae9a7b847482105def`（PR #155 合并提交） |
| 源码 tree | `3b597504d03bd348f9b63282134c517b46a60a0f` |
| 内容 SHA256 | `73bd845e1730e25cbabdab07c1eb41d50846dd89b0185fceeb9d3c9ab06147c2` |
| 内容文件数 | 534（backend 354 / deploy 118 / frontend 62；`CONTENT.sha256.json` 自校验 534/534，0 差异） |
| 激活时间 | 2026-12-08 20:36:37 CST；`qp-api` 于同一秒启动 |
| 激活结果 | `DB_CHECK_OK` → `ACTIVATE_OK`；未触发回滚 |
| 生产路径 | `/opt/qp/releases/0.3.145-macro-data-alert-73bd845e` |
| 发布键 | `production/051d2695fe53b57832fb3eae9a7b847482105def` |
| 数据库 | Alembic head `0018`，无迁移 |
| 部署前备份 | `/var/lib/qp/backups/qp-pre-0.3.145-20261208T203555.dump`（6,744,897 B；sha256 `15dcfd439eb3fd6e32a9ac42cc6d43c64df92cced5df40a5d63ed45745467381`；0600 `qp:qp`；`pg_restore --list` 654 行；全量解码 `rc=0`） |
| 上一版 / 回滚目标 | `0.3.144-same-day-failure-ack-677aa0fd`（source `577e82aee312ed3509b1f8fa2574d049b3e3282b`，content `677aa0fdc08548ea5ac2d8076724dd79094a2464b2bc4ec304ee0ed89a704cdb`；2026-12-08 19:41:08 CST 激活） |

`RELEASE_BASE` 记录为：
`051d2695fe53b57832fb3eae9a7b847482105def + macro data availability alert content sha256 73bd845e1730e25cbabdab07c1eb41d50846dd89b0185fceeb9d3c9ab06147c2`。

## 2. 发布内容

- **PR #155（本版唯一主体）**：把宏观输入缺失做成可观测告警，区分「市场风险档」与「输入采不到」。
  - `market.health` 新增 `macro.data` 检查，告警键 `market:health:macro.data`，写入 `ops.alert` 并在总览告警卡展示：
    - VIX / US10Y / 原油全缺 → warning「宏观输入全缺（非市场风险）」；
    - 部分缺失 → warning「宏观输入部分缺失（非市场风险）」；
    - `level=warning` / `unavailable` 且无缺失字段 → warning「宏观风控状态异常/不可用（非市场风险）」；
    - 输入完整时保持 `ok`；若 `level=critical` / `growth_blocked`，摘要明确标注为市场风险档，不是输入缺失。
  - R10 的 `APPROVED_OPS_ALERT_RULES["market.health"]` 增加 `market:health:macro.data`，未知来源或键族仍 FAIL。
  - 现有 `signal_macro_unavailable` 通知措辞补充「这是输入缺失，不是市场 warning」。
  - 无迁移、无依赖锁文件变更、无定时器或代理变更。

## 3. 构建与验证

- 从精确合并提交 `051d269…` 用 `git archive` 导出；`app/frontend` 执行
  `npm ci` + `npm run build`，产物 62 个文件。
- 发布包 534 个文件（backend 354 / deploy 118 / frontend 62）；
  `CONTENT.sha256.json` 逐文件自校验 534/534，0 差异；内容 SHA256 与
  `RELEASE_SHA` 一致。上传归档 sha256
  `9f3d26e73d5def50c07739687c3633c69876ffe1c0639637fb88150c7df69eec`，远端一致。
- 合并提交 main CI `48060713016`：**5/5 success**。
- 官方 WSL 后端入口：**770 passed、0 failed、0 skipped**（含 44 仓库资产）；
  Ruff check/format 与阻断式 mypy 通过。
- release venv：`qp-release-venv` 返回 `VENV_OK`；`qp db check` 为
  `current=0018, heads=[0018]`；激活 dry-run 通过。

## 4. 迁移与数据库

- 本版无迁移；生产 Alembic 保持 `0018`。
- 部署前备份完整解码 `rc=0`，`pg_restore --list` 654 行；激活脚本 DB 检查
  `{"ok": true, "current": "0018", "heads": ["0018"]}`。

## 5. 激活与健康检查

```bash
sudo /opt/qp/releases/0.3.145-macro-data-alert-73bd845e/deploy/bin/qp-release-activate \
  --release /opt/qp/releases/0.3.145-macro-data-alert-73bd845e \
  --previous /opt/qp/releases/0.3.144-same-day-failure-ack-677aa0fd \
  --health-url http://127.0.0.1:18800/api/health \
  --smoke 'curl -fsS http://127.0.0.1/next/api/health >/dev/null'
```

- 输出：`DB_CHECK_OK` → `ACTIVATE_OK`；qp-api 重启期间健康轮询短暂连接失败，
  随后恢复，未触发回滚。
- 内层/外层 `/api/health`：`status=ok`、`db=true`、版本
  `0.3.145-macro-data-alert-73bd845e`。
- `/next/` 200；`/next/login` 200；`/next/api/auth/me` 401；主静态资源
  `index-DCU6LOHt.js` 200；`qp-api` active；失败 units 0；firing alerts 0。

## 6. 生产验证：宏观输入缺失告警

- 以只读方式调用新检查（当前最新快照为 2026-12-08 EOD run 91）：
  `('macro.data', 'ok', '宏观输入完整；risk level=critical 属市场风险档，不是输入缺失', {...})`。
  这验证了「市场 critical」不会被误报成输入缺失；数据缺口日会转为 warning。
- 下一次自然 `market.health`（2026-12-08 23:50 CST）会把 `macro.data=ok`
  写入 `market.health_result`；若后续出现全缺/部分缺失，将以
  `market:health:macro.data` 进入 `ops.alert` 并发送运维通知。
- 既有 `signal_macro_unavailable` 仍由 `ops.healthcheck` 每 5 分钟评估，
  作为全缺当日的快速 outbox 通知。

## 7. 回滚

- 回滚目标：`/opt/qp/releases/0.3.144-same-day-failure-ack-677aa0fd`。
- 本版无迁移，回滚只切换 venv/code，DB 保持 `0018`。
- 实际未触发回滚。

## 8. 下一次自然验收

- **2026-12-08 23:50 CST**：`market.health` 自然运行，确认 `macro.data` 写入。
- **2026-12-09 16:00 CST**：只读 EOD 任务核对风险档与是否首次 live allowed。
- **2026-12-09 18:10 CST**：`research.compare` 自然运行；18:15 自动核对
  R10（含已批准的 `market:health:macro.data` 族）。

## 9. 证据位置

- 生产：`/opt/qp/current/{RELEASE_NAME,RELEASE_SHA,RELEASE_BASE,CONTENT.sha256.json}`
- 激活日志：`/var/lib/qp/audit/activate-0.3.145-20261208T203637.log`
- 发布审计：`/var/lib/qp/audit/production-release-051d269-20261208.json`
- 备份：`/var/lib/qp/backups/qp-pre-0.3.145-20261208T203555.dump`
- 上一版：`/opt/qp/releases/0.3.144-same-day-failure-ack-677aa0fd`
- 发布键：`production/051d2695fe53b57832fb3eae9a7b847482105def`
