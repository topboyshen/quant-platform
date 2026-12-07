# quant-platform 版本说明（2026-12-07：0.3.142）

> **正式发布记录**。候选为 PR #148，合并提交
> `f4ce4db400da3284e18399e353c9af89443923d0`；2026-12-07 20:57:41 CST 在
> nnG8 激活，`DB_CHECK_OK` → `ACTIVATE_OK`。本文以实际部署回执、备份、
> 数据库检查和内容清单记录发布事实。

## 1. 版本与发布身份

| 项目 | 值 |
|---|---|
| 版本 | `0.3.142-research-run-retention-b3ac60de` |
| 源码基线 | `f4ce4db400da3284e18399e353c9af89443923d0`（PR #148 合并提交） |
| 源码 tree | `a9940bd5a4e62d8127c70e2916cc4e0df555500d` |
| 内容 SHA256 | `b3ac60defe1c1cd1501834f17326c1dfb24b285d07e2f33abffe831b776040d5` |
| 内容文件数 | 530（backend 353 / deploy 115 / frontend 62；`CONTENT.sha256.json` 自校验 530/530，0 差异） |
| 激活时间 | 2026-12-07 20:57:41 CST；`qp-api` 于同一秒启动 |
| 激活结果 | `DB_CHECK_OK` → `ACTIVATE_OK`；未触发回滚 |
| 生产路径 | `/opt/qp/releases/0.3.142-research-run-retention-b3ac60de` |
| 发布键 | `production/f4ce4db400da3284e18399e353c9af89443923d0` |
| 数据库 | Alembic head `0018`，无迁移 |
| 部署前备份 | `/var/lib/qp/backups/qp-pre-0.3.142-20261207T205716.dump`（6,544,435 B；sha256 `fdbc683b72222bfa990d7ca729497fb0954b8acb1f9b3047043f671f3a258ce1`；0600 `qp:qp`；`pg_restore --list` 654 行；全量逻辑解码 `rc=0`） |
| 上一版 / 回滚目标 | `0.3.141-tencent-price-basis-provenance-1870e3f9`（source `82f4051dddb51fe17602cf3021a97ca6820097ad`，content `1870e3f99a7a679899e446ae6ae7645e530ed964b9bae52778f237a6150b4831`；2026-12-07 09:07:26 CST 激活） |

`RELEASE_BASE` 记录为：
`f4ce4db400da3284e18399e353c9af89443923d0 + research run retention and ops alert approval content sha256 b3ac60defe1c1cd1501834f17326c1dfb24b285d07e2f33abffe831b776040d5`。

## 2. 发布内容

- **PR #148（本版唯一主体）**：
  - `research.compare` 每次运行按“日期 + 作业 ID”保留独立 JSON/Markdown，并维护
    当日 `first_run` / `first_scheduled` / `latest_run` 索引；同日重跑不再覆盖首跑。
    写入使用原子替换与跨进程锁，索引缺失/损坏可由归档重建。
  - R10 对 `ops.healthcheck` / `ops.inventory` 的已登记告警族按“来源作业 + 键族”
    窄范围放行；冒用前缀、未知键族、未知来源和研究任务 live 推送仍判 FAIL。
    报告新增 `business_overall` / `notification_overall`，分离业务与通知策略结论。
  - 报告中心改为服务端分页，筛选/页大小变更回第一页。
  - README、ARCHITECTURE、冻结基线对齐 `.141` 与 DB `0018`；加入 `.139`–`.141`
    回放表。
  - `qp/jobs/market_health.py` 纳入阻断式 mypy（27 → 0 错）；广域报告
    141 错/26 文件 → 114 错/25 文件。
- 无迁移、无依赖锁文件变更、无定时器或代理变更。

## 3. 构建与验证

- 从精确合并提交 `f4ce4db…` 用 `git archive` 导出；`app/frontend` 执行
  `npm ci` + `npm run build`，产物 62 个文件。
- 发布包 530 个文件（backend 353 / deploy 115 / frontend 62）；
  `CONTENT.sha256.json` 逐文件自校验 530/530，0 差异；内容 SHA256 与
  `RELEASE_SHA` 一致。上传归档 sha256 为
  `da07b005360b5729cc956f3dc43a4894de9761e9ccf01f7839d2bf69d45f2b9b`，远端一致。
- 合并提交 main CI `47820187392`：**5/5 success**。
- 提交 `ee1175a` 的官方 WSL 后端入口：**761 passed、0 failed、0 skipped**
  （717 常规 + 44 仓库资产）；WSL 前端 **103 passed**；前端 lint、`vue-tsc`、
  build 通过；Ruff check/format 通过。
- release venv：`qp-release-venv` 返回 `VENV_OK`；候选 `qp db check` 为
  `current=0018, heads=[0018]`，与生产一致；激活 dry-run 通过。

## 4. 迁移与数据库

- 本版无迁移；生产 Alembic 保持 `0018`。
- 部署前备份完整解码 `rc=0`，`pg_restore --list` 654 行；激活脚本 DB 检查
  `{"ok": true, "current": "0018", "heads": ["0018"]}`。

## 5. 激活与健康检查

```bash
sudo /opt/qp/releases/0.3.142-research-run-retention-b3ac60de/deploy/bin/qp-release-activate \
  --release /opt/qp/releases/0.3.142-research-run-retention-b3ac60de \
  --previous /opt/qp/releases/0.3.141-tencent-price-basis-provenance-1870e3f9 \
  --health-url http://127.0.0.1:18800/api/health \
  --smoke 'curl -fsS http://127.0.0.1/next/api/health >/dev/null'
```

- 输出：`DB_CHECK_OK` → `ACTIVATE_OK`；切换期间健康轮询短暂连接失败，
  随后恢复，未触发回滚。
- 内层 `/api/health`：`status=ok`、`db=true`、版本
  `0.3.142-research-run-retention-b3ac60de`。
- 外层 `https://150.158.46.28/next/api/health`：同版本、`ok`、`db=true`。
- `/next/` 200；`/next/login` 200；`/next/api/auth/me` 401；主静态资源
  `index-DCU6LOHt.js` 200；`qp-api` active/running；失败 units 0。
- 激活后自然 `notify.send`（29302，21:00:02）与 `ops.healthcheck`
  （29303，21:00:07）均 `succeeded`。
- 当前唯一 firing 告警仍是 `market:health:calendar.qp` warning；未新增 critical。

## 6. 生产验证：对账留存与 R10

- 部署前先把 2026-12-07 18:10 的首跑（作业 29164，R10 FAIL，8 条运维通知）
  原样归档为 `2026-12-07.research-compare.run-29164.json/.md`，归档与部署前
  文件逐字节一致（json sha256 `d99dfa52…`、md sha256 `ae471547…`），并建立
  当日索引。
- 激活后手工运行 `research.compare`（作业 29301，trigger=manual）：**PASS
  11/11**，`business_overall=PASS`、`notification_overall=PASS`；R10 的
  `approved_ops_alerts` 为 **8**，`unexpected_live` 为 **0**。
- 当日索引：`first_run`/`first_scheduled` = 29164（FAIL，timer），
  `latest_run` = 29301（PASS，manual）；两份运行文件分别可读，首跑仍为 FAIL。
- 入口副本 `2026-12-07.research-compare.json` 指向 29301；29164 归档未被覆盖。

## 7. 回滚

- 回滚目标：`/opt/qp/releases/0.3.141-tencent-price-basis-provenance-1870e3f9`。
- 回滚 dry-run：通过；本版无迁移，回滚只切换 venv/code，DB 保持 `0018`。
- 实际未触发回滚。

## 8. 下一次自然验收

- 2026-12-08 18:10 CST：`research.compare` 定时自然运行，要求 R10 PASS 且
  8 条已批准运维告警继续通过；当日索引应出现 `first_scheduled` 自然首跑。
- 同时观察 `2026-12-08.research-compare.json` 与 `.run-<id>.json` 是否成对
  写入，索引缺失/损坏时可由归档重建。

## 9. 证据位置

- 生产：`/opt/qp/current/{RELEASE_NAME,RELEASE_SHA,RELEASE_BASE,CONTENT.sha256.json}`
- 激活日志：`/var/lib/qp/audit/activate-0.3.142-20261207T205741.log`
- 发布审计：`/var/lib/qp/audit/production-release-f4ce4db-20261207.json`
- 备份：`/var/lib/qp/backups/qp-pre-0.3.142-20261207T205716.dump`
- 上一版：`/opt/qp/releases/0.3.141-tencent-price-basis-provenance-1870e3f9`
- 发布键：`production/f4ce4db400da3284e18399e353c9af89443923d0`
- 对账留存：`/var/lib/qp/research-reports/2026-12-07.research-compare.index.json`
  及 `run-29164`、`run-29301` 两对文件
