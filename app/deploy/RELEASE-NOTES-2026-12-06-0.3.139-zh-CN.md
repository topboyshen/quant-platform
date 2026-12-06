# quant-platform 版本说明（2026-12-06：0.3.139）

> **正式发布记录**。候选为 PR #142，合并提交
> `1b9ae1977ed45500b3e8aa63cf98dd9c355655ef`；2026-12-06 19:31:31 CST 在
> nnG8 激活，`DB_CHECK_OK` → `ACTIVATE_OK`。

## 1. 版本与发布身份

| 项目 | 值 |
|---|---|
| 版本 | `0.3.139-first-allowed-alert-03f557b6` |
| 源码基线 | `1b9ae1977ed45500b3e8aa63cf98dd9c355655ef`（PR #142 合并提交） |
| 源码 tree | `c0235efd06cab35e0825b5f101e0ffb8e6f4209f` |
| 内容 SHA256 | `03f557b651ec64c2d8d80ebbb185643ea857b3a55fae8da56ccbce76de865f90` |
| 内容文件数 | 526（backend 352 / deploy 112 / frontend 62；`CONTENT.sha256.json` 自校验 526/526，0 差异） |
| 激活时间 | 2026-12-06 19:31:31 CST；`qp-api` 于同一秒启动 |
| 激活结果 | `DB_CHECK_OK` → `ACTIVATE_OK`；未触发回滚 |
| 生产路径 | `/opt/qp/releases/0.3.139-first-allowed-alert-03f557b6`（`/opt/qp/current`） |
| 发布键 | `production/1b9ae1977ed45500b3e8aa63cf98dd9c355655ef` |
| 数据库 | Alembic head `0017`，无迁移 |
| 部署前备份 | `/var/lib/qp/backups/qp-pre-0.3.139-20261206T193120.dump`（6,440,443 B；sha256 `8ab581c9935120c7d86395dea556545bb251313b3a20f683681ac42dbc17c83b`；0600 `qp:qp`；`pg_restore --list` 654 行） |
| 上一版 / 回滚目标 | `0.3.138-outcome-rotation-split-605160fa`（source `506cb5f`，content `605160fa`；2026-12-06 18:36:55 CST 激活） |

`RELEASE_BASE` 记录为：
`1b9ae1977ed45500b3e8aa63cf98dd9c355655ef + first live allowed alert content sha256 03f557b651ec64c2d8d80ebbb185643ea857b3a55fae8da56ccbce76de865f90`。

## 2. 发布内容

- **PR #142（本版主体）**：新增一次性正向告警 `signal_first_allowed`。
  - 触发：出现第一条 live EOD 的 `allowed` 决策（`legacy_run_id IS NULL`、
    运行成功、`raw_trigger_count>0`）。
  - 去重键 `ops.rule:signal_first_allowed:once`，只发一次。
  - 内容：首个 allowed 的日期/代码、累计 allowed 条数，并提示可以开始 E3
    负贡献信号样本观察。
  - 现有周级 `signal_no_allowed` 会在 allowed 恢复后停止；本告警负责提示
    “样本开始了”。
- 无迁移、无依赖锁文件变更、无定时器变更；前端产物不变
  （`assets/index-CyJnsUBD.js`）。

## 3. 构建与验证

- 在 Windows 检出用 `git archive` 导出精确源码提交 `1b9ae19...`；
  `app/frontend` 执行 `npm ci` + `npm run build`，产物 62 个文件。
- 发布包 526 个文件（backend 352 / deploy 112 / frontend 62）；
  `CONTENT.sha256.json` 逐文件自校验 526/526，0 差异；内容 SHA256 与
  `RELEASE_SHA` 一致。
- PR #142 CI：**5/5 success**。
- release venv：`qp-release-venv` 返回 `VENV_OK`；`qp db check` 为 `0017`；
  `qp db upgrade` 为 no-op，head 保持 `0017`。
- 后端全量：698 passed, 44 skipped；定向 6 passed；
  `ruff check` / `ruff format --check` 通过。

## 4. 激活与健康检查

```bash
sudo /opt/qp/releases/0.3.139-first-allowed-alert-03f557b6/deploy/bin/qp-release-activate \
  --release /opt/qp/releases/0.3.139-first-allowed-alert-03f557b6 \
  --previous /opt/qp/releases/0.3.138-outcome-rotation-split-605160fa \
  --health-url http://127.0.0.1:18800/api/health \
  --smoke 'curl -fsS http://127.0.0.1/next/api/health >/dev/null'
```

- 输出：`DB_CHECK_OK` → `ACTIVATE_OK`；切换期间前三次健康轮询因 `qp-api`
  重启未监听而失败，随后恢复，未触发回滚。
- `/api/health`：`status=ok`、`db=true`、版本 `0.3.139-first-allowed-alert-03f557b6`。
- `https://150.158.46.28/next/api/health`：同一版本。
- `/next/`：200；主 JS asset `assets/index-CyJnsUBD.js`：200。
- `qp db check`：`0017`；`qp-api` active，MainPID `449909`；
  `systemctl list-units --state=failed`：空。

## 5. 正向告警验证

当前生产 live allowed=0，执行 `ops.healthcheck`（job `28051`）：

- `alerts.enqueued=[]`；`ops.rule:signal_first_allowed:%` outbox 计数为 **0**。
- 周级 `signal_no_allowed` / `signal_outcomes_stale` 已在 W49 发送，本周不再重复。
- 第一条 live allowed 出现时，`ops.healthcheck` 会以 live 模式入队
  `ops.rule:signal_first_allowed:once`，由 `notify.send` 投递一次。

## 6. 部署后观察

- 本版不改变交易、采集或结果统计；E3 仍等 live allowed 样本。
- 正向告警只发一次（`:once`）；若未来需要每轮恢复都提醒，需另加规则。
- 0.3.139 的上一版为 0.3.138；0.3.132–0.3.138 的发布记录均保留。

## 7. 证据位置

- 生产：`/opt/qp/current/{RELEASE_NAME,RELEASE_SHA,RELEASE_BASE,CONTENT.sha256.json}`
- 备份：`/var/lib/qp/backups/qp-pre-0.3.139-20261206T193120.dump`
- 上一版：`/opt/qp/releases/0.3.138-outcome-rotation-split-605160fa`
- 发布键：`production/1b9ae1977ed45500b3e8aa63cf98dd9c355655ef`
- 合并提交：`1b9ae1977ed45500b3e8aa63cf98dd9c355655ef`（PR #142）
