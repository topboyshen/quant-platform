# quant-platform 版本说明（2026-12-08：0.3.143）

> **正式发布记录**。候选为 PR #150，合并提交
> `38bb3694e1216a50db755f8c24f4e9d425bdbcc1`；2026-12-08 18:19:11 CST 在
> nnG8 激活，`DB_CHECK_OK` → `ACTIVATE_OK`。本文以实际部署回执、备份、
> 数据库检查和内容清单记录发布事实。

## 1. 版本与发布身份

| 项目 | 值 |
|---|---|
| 版本 | `0.3.143-r10-market-health-f402429a` |
| 源码基线 | `38bb3694e1216a50db755f8c24f4e9d425bdbcc1`（PR #150 合并提交） |
| 源码 tree | `2f46d1614ec693a14cf05bb13b2fd793820884e3` |
| 内容 SHA256 | `f402429a283abb9c5795cefc209f31f53ab7db262e229da325625e4424b6a09e` |
| 内容文件数 | 531（backend 353 / deploy 116 / frontend 62；`CONTENT.sha256.json` 自校验 531/531，0 差异） |
| 激活时间 | 2026-12-08 18:19:11 CST；`qp-api` 于同一秒启动 |
| 激活结果 | `DB_CHECK_OK` → `ACTIVATE_OK`；未触发回滚 |
| 生产路径 | `/opt/qp/releases/0.3.143-r10-market-health-f402429a` |
| 发布键 | `production/38bb3694e1216a50db755f8c24f4e9d425bdbcc1` |
| 数据库 | Alembic head `0018`，无迁移 |
| 部署前备份 | `/var/lib/qp/backups/qp-pre-0.3.143-20261208T181902.dump`（6,737,407 B；sha256 `2d09326f2e9fd4fb79d5dd95b137a8d2561644d1f5457b8f52ad1be9dc4841ba`；0600 `qp:qp`；`pg_restore --list` 654 行；全量逻辑解码 `rc=0`） |
| 上一版 / 回滚目标 | `0.3.142-research-run-retention-b3ac60de`（source `f4ce4db400da3284e18399e353c9af89443923d0`，content `b3ac60defe1c1cd1501834f17326c1dfb24b285d07e2f33abffe831b776040d5`；2026-12-07 20:57:41 CST 激活） |

`RELEASE_BASE` 记录为：
`38bb3694e1216a50db755f8c24f4e9d425bdbcc1 + R10 market health alert approval content sha256 f402429a283abb9c5795cefc209f31f53ab7db262e229da325625e4424b6a09e`。

## 2. 发布内容

- **PR #150（本版唯一主体）**：修复 R10 对 `market.health` 运维告警的漏放行。
  - 2026-12-08 18:10 自然对账作业 `30347` 为 FAIL 10/11：R10 把
    `alert:market:health:qlib.current:20261207T1550` 和
    `alert:market:health:snapshot.qp_current:20261207T1550` 判为未获准；业务检查 10 项全 PASS。
  - R10 的 `APPROVED_OPS_ALERT_RULES` 增加 `market.health`，仅放行已登记 check 族
    （calendar.qp、index_close.qp_current、qlib.current、qlib.source_dolt、
    snapshot.qp_current、collector.market_reader、sources.reachable、compare.latest
    及两个 retired check）。
  - 未知 check、其他来源、冒用前缀和研究任务 live 推送仍 FAIL。
  - 无迁移、无依赖锁文件变更、无定时器或代理变更。

## 3. 构建与验证

- 从精确合并提交 `38bb369…` 用 `git archive` 导出；`app/frontend` 执行
  `npm ci` + `npm run build`，产物 62 个文件。
- 发布包 531 个文件（backend 353 / deploy 116 / frontend 62）；
  `CONTENT.sha256.json` 逐文件自校验 531/531，0 差异；内容 SHA256 与
  `RELEASE_SHA` 一致。上传归档 sha256
  `3183651ec200520c359aee8df18071984d652f70d83b4d4ad1502c04c506a451`，远端一致。
- 合并提交 main CI `48037442167`：**5/5 success**。
- `tests/test_m5_compare.py`：**40 passed**（新增 1 个正向 + 2 个负向用例）；
  Ruff check/format 通过。
- release venv：`qp-release-venv` 返回 `VENV_OK`；`qp db check` 为
  `current=0018, heads=[0018]`；激活 dry-run 通过。

## 4. 迁移与数据库

- 本版无迁移；生产 Alembic 保持 `0018`。
- 部署前备份完整解码 `rc=0`，`pg_restore --list` 654 行；激活脚本 DB 检查
  `{"ok": true, "current": "0018", "heads": ["0018"]}`。

## 5. 激活与健康检查

```bash
sudo /opt/qp/releases/0.3.143-r10-market-health-f402429a/deploy/bin/qp-release-activate \
  --release /opt/qp/releases/0.3.143-r10-market-health-f402429a \
  --previous /opt/qp/releases/0.3.142-research-run-retention-b3ac60de \
  --health-url http://127.0.0.1:18800/api/health \
  --smoke 'curl -fsS http://127.0.0.1/next/api/health >/dev/null'
```

- 输出：`DB_CHECK_OK` → `ACTIVATE_OK`；切换期间健康轮询短暂连接失败，
  随后恢复，未触发回滚。
- 内层/外层 `/api/health`：`status=ok`、`db=true`、版本
  `0.3.143-r10-market-health-f402429a`。
- `/next/` 200；`/next/login` 200；`/next/api/auth/me` 401；主静态资源
  `index-DCU6LOHt.js` 200；`qp-api` active；失败 units 0。
- 唯一 firing 告警是既有的 `unit:user:astock-signal-gate-source.service`
  （2026-12-08 08:30 创建，与 qp 无关）；`calendar.qp` 保持 resolved。

## 6. 生产验证：R10 修复与留存

- 12-08 18:10 自然首跑 `30347` 保持 **FAIL**，文件完整保留：
  `2026-12-08.research-compare.run-30347.json/.md`；`business_overall=PASS`、
  `notification_overall=FAIL`，R10 `approved=13`、`unexpected=2`。
- 激活后手工运行 `research.compare`（作业 `30356`，trigger=manual）：
  **PASS 11/11**；`business_overall=PASS`、`notification_overall=PASS`；
  R10 `approved_ops_alerts=15`、`unexpected_live=0`。
- 当日索引：`first_scheduled=30347`（FAIL，timer），`latest_run=30356`
  （PASS，manual）；两份运行文件分别可读，首跑未被覆盖。
- 2027 日历保持：QP `365/243/122`，`max(open)=2027-12-31`；
  research 文件 `count 9040`、`max 2027-12-31`、sha `4a004e44…`。

## 7. 回滚

- 回滚目标：`/opt/qp/releases/0.3.142-research-run-retention-b3ac60de`。
- 回滚 dry-run：通过；本版无迁移，回滚只切换 venv/code，DB 保持 `0018`。
- 实际未触发回滚。

## 8. 下一次自然验收

- **2026-12-09 18:10 CST**：`research.compare` 定时自然运行，要求 R10 PASS
  且 15 条已批准运维告警（含 2 条 `market.health`）通过；当日索引应出现
  `first_scheduled` 自然首跑。
- 已安排 2026-12-09 18:15 CST 的自动核对。

## 9. 证据位置

- 生产：`/opt/qp/current/{RELEASE_NAME,RELEASE_SHA,RELEASE_BASE,CONTENT.sha256.json}`
- 激活日志：`/var/lib/qp/audit/activate-0.3.143-20261208T181911.log`（发布会话记录）
- 发布审计：`/var/lib/qp/audit/production-release-38bb369-20261208.json`
- 备份：`/var/lib/qp/backups/qp-pre-0.3.143-20261208T181902.dump`
- 上一版：`/opt/qp/releases/0.3.142-research-run-retention-b3ac60de`
- 发布键：`production/38bb3694e1216a50db755f8c24f4e9d425bdbcc1`
- 对账留存：`/var/lib/qp/research-reports/2026-12-08.research-compare.index.json`
  及 `run-30347`、`run-30356` 两对文件
