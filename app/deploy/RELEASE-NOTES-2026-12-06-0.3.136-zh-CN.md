# quant-platform 版本说明（2026-12-06：0.3.136）

> **正式发布记录**。候选为 PR #136，合并提交
> `a55a56d8a9fb4dd01fbac743c7ea35158d327413`；2026-12-06 17:33:37 CST 在
> nnG8 激活，`DB_CHECK_OK` → `ACTIVATE_OK`。

## 1. 版本与发布身份

| 项目 | 值 |
|---|---|
| 版本 | `0.3.136-go-live-gate-5b74baeb` |
| 源码基线 | `a55a56d8a9fb4dd01fbac743c7ea35158d327413`（PR #136 合并提交） |
| 源码 tree | `e14d52005047086200b9f295e54508627499f27b` |
| 内容 SHA256 | `5b74baeb6a3220a7152dc7dcf631615496a6d5a56c334c90c0768933d35e1938` |
| 内容文件数 | 516（backend 346 / deploy 108 / frontend 62；`CONTENT.sha256.json` 自校验 516/516，0 差异） |
| 激活时间 | 2026-12-06 17:33:37 CST；`qp-api` 于同一秒启动 |
| 激活结果 | `DB_CHECK_OK` → `ACTIVATE_OK`；未触发回滚 |
| 生产路径 | `/opt/qp/releases/0.3.136-go-live-gate-5b74baeb`（`/opt/qp/current`） |
| 发布键 | `production/a55a56d8a9fb4dd01fbac743c7ea35158d327413` |
| 数据库 | Alembic head `0017`，无迁移 |
| 部署前备份 | `/var/lib/qp/backups/qp-pre-0.3.136-20261206T173326.dump`（6,433,868 B；sha256 `a570b06b4dbed1a9921affea4fe34591751fa05e01625880927caed675363a1a`；0600 `qp:qp`；`pg_restore --list` 654 行） |
| 上一版 / 回滚目标 | `0.3.135-pipeline-alerts-14b4876f`（source `2f6e30b`，content `14b4876f`；2026-12-06 16:49:11 CST 激活） |

`RELEASE_BASE` 记录为：
`a55a56d8a9fb4dd01fbac743c7ea35158d327413 + formal go-live gate content sha256 5b74baeb6a3220a7152dc7dcf631615496a6d5a56c334c90c0768933d35e1938`。

## 2. 发布内容

- **PR #136（本版主体）**：新增正式、只读的信号策略上线门禁
  `qp signals go-live-gate`，以及 `app/deploy/SIGNAL-GO-LIVE-GATE.md`。
  - 只统计 live EOD 的 `allowed` 决策和成熟 T+20 filled 结果；legacy 导入样本不计入。
  - 事件按 `(code, signal_type, detail.data_date)` 去重，周线 MACD 连续 5 天
    触发只算 1 个事件。
  - 检查 EOD 健康、验收、宏观数据、结果 ≤14 天、成熟 T+20 事件 ≥30、
    T+20 平均/中位超额 >0、胜率 ≥50%。
  - PASS 不自动开启实盘；执行接线仍是独立手动决策。
- **PR #135**（已随 `.135` 发布）：管道监控告警。
- 无迁移、无依赖锁文件变更、无定时器变更；前端产物不变
  （`assets/index-CyJnsUBD.js`）。

## 3. 构建与验证

- 在 Windows 检出用 `git archive` 导出精确源码提交 `a55a56d...`；
  `app/frontend` 执行 `npm ci` + `npm run build`，产物 62 个文件。
- 发布包 516 个文件（backend 346 / deploy 108 / frontend 62）；
  `CONTENT.sha256.json` 逐文件自校验 516/516，0 差异；内容 SHA256 与
  `RELEASE_SHA` 一致。
- PR #136 CI：**5/5 success**。
- release venv：`qp-release-venv` 返回 `VENV_OK`；`qp db check` 为 `0017`；
  `qp db upgrade` 为 no-op，head 保持 `0017`。

## 4. 激活与健康检查

```bash
sudo /opt/qp/releases/0.3.136-go-live-gate-5b74baeb/deploy/bin/qp-release-activate \
  --release /opt/qp/releases/0.3.136-go-live-gate-5b74baeb \
  --previous /opt/qp/releases/0.3.135-pipeline-alerts-14b4876f \
  --health-url http://127.0.0.1:18800/api/health \
  --smoke 'curl -fsS http://127.0.0.1/next/api/health >/dev/null'
```

- 输出：`DB_CHECK_OK` → `ACTIVATE_OK`；切换期间前三次健康轮询因 `qp-api`
  重启未监听而失败，随后恢复，未触发回滚。
- `/api/health`：`status=ok`、`db=true`、`version=0.3.136-go-live-gate-5b74baeb`。
- `https://150.158.46.28/next/api/health`：同一版本。
- `/next/`：200；主 JS asset `assets/index-CyJnsUBD.js`：200。
- `qp db check`：`0017`；`qp-api` active，MainPID `385210`；
  `systemctl list-units --state=failed`：空。

## 5. 上线门禁生产验证

以生产环境执行：

```bash
sudo -u qp bash -c 'set -a; . /etc/qp/qp.env; set +a; \
  /opt/qp/current/venv/bin/qp signals go-live-gate --markdown'
```

结果：**FAIL**，退出码 `1`。

| 检查 | 状态 |
|---|---|
| G1_eod_healthy | PASS（最新 live EOD 2026-12-04 success，failed=0） |
| G2_acceptance | PASS（最新验收成功） |
| G3_macro_data | PASS（最新风控快照完整） |
| G4_outcome_freshness | FAIL（没有 live allowed 决策） |
| G5_matured_t20_events | FAIL（0 / 30） |
| G6_t20_avg_excess | FAIL（— / 0） |
| G7_t20_median_excess | FAIL（— / 0） |
| G8_t20_win_rate | FAIL（— / 50%） |

`live_allowed_decisions=0`、成熟 T+20=0。这是当前真实状态：没有 live
allowed 样本，门禁正确阻止上线。

## 6. 部署后观察

- 门禁在出现 live allowed 决策并积累 30 个成熟 T+20 唯一事件前会保持 FAIL。
- `signal_no_allowed` 周级告警会继续提示；出现 allowed 后自动停止。
- 0.3.136 的上一版为 0.3.135；0.3.132 / 0.3.134 / 0.3.135 的发布记录均保留。

## 7. 证据位置

- 生产：`/opt/qp/current/{RELEASE_NAME,RELEASE_SHA,RELEASE_BASE,CONTENT.sha256.json}`
- 备份：`/var/lib/qp/backups/qp-pre-0.3.136-20261206T173326.dump`
- 上一版：`/opt/qp/releases/0.3.135-pipeline-alerts-14b4876f`
- 发布键：`production/a55a56d8a9fb4dd01fbac743c7ea35158d327413`
- 合并提交：`a55a56d8a9fb4dd01fbac743c7ea35158d327413`（PR #136）
- 门禁文档：`app/deploy/SIGNAL-GO-LIVE-GATE.md`
