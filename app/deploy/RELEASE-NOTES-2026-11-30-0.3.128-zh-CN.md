# quant-platform 版本说明（2026-11-30：0.3.128）

> **依据**：`main` 提交 `b4675542136199162d837538638d53dabed8f479`（PR #109 合并提交）。
> 本次有直接生产部署；生产主机 `VM-0-3-ubuntu`，入口 `/next/`。

## 1. 版本与发布身份

| 项目 | 值 |
|---|---|
| 版本 | `0.3.128-research-compare-report-5b69089f` |
| 源码基线 | `b4675542136199162d837538638d53dabed8f479` |
| 源码 tree | `a2234de7bd98c3464b10c7619a53f3d6c2f2b644` |
| 内容 SHA256 | `5b69089fd98d5a46d74d9614ed9560ae3376bce95df43f683c6428698a471f3c` |
| 内容文件数 | 490（`CONTENT.sha256.json` 自校验通过） |
| 激活时间 | 2026-11-30 11:52:55 CST（第二次激活） |
| 激活结果 | `DB_CHECK_OK` → `ACTIVATE_OK` |
| 生产路径 | `/opt/qp/releases/0.3.128-research-compare-report-5b69089f`（`/opt/qp/current`） |
| 发布键 | `production/b4675542136199162d837538638d53dabed8f479` |
| 数据库 | Alembic head `0017`，无迁移 |
| 部署前备份 | `/var/lib/qp/backups/qp-pre-0.3.128-20261130T1152.dump`（5,876,437 B；sha256 `af9d383230e1a2daaa8a7b4bb9699f44314ef35784a477c727df6bee8464420b`；0600 `qp:qp`；完整解码通过） |
| 上一版 / 回滚目标 | `0.3.127-outcome-backup-joint-4d8ba9e8` / `0a259f2a5c2f26712dcea6d9ce3f16c0bf64bf33` |

`RELEASE_BASE` 记录为：
`b4675542136199162d837538638d53dabed8f479 + research compare report content sha256 5b69089fd98d5a46d74d9614ed9560ae3376bce95df43f683c6428698a471f3c`。

## 2. 发布内容

- **PR #109**：研究对账在源表读取失败时仍生成报告。
  - 修正六处计数分支、八处聚合/明细分支对不支持参数的传递；
  - 保证报告入口在整套检查返回后仍写出 JSON/Markdown，并保持 FAIL 优先级；
  - 新增对账测试 24/24、真实 reader 隔离探针 15/15，覆盖 CLI 与定时任务 JSON 合约；
  - 修复前新增 16 项全部复现，修复后全部通过。
- 仅后端与测试变更；无迁移、依赖、历史回填或定时器变更。
- 发布后 `main` 无新增提交；生产为该 SHA 构建。

## 3. 构建与验证

- 专用 WSL 独立检出精确合并 SHA，`npm ci` + `npm run build`；490 文件内容清单自校验 0 差异。
- WSL 全量（#421）：**638 passed / 0 failed / 0 skipped**；合并树与实测树同为
  `a2234de7bd98c3464b10c7619a53f3d6c2f2b644`。
- CI：PR run `46348786957` 与 main run `46349150310` 各 5/5。
- `/api/health` 与 `/next/api/health`：`status=ok`、`db=true`、版本一致；`qp-api` active。

## 4. Smoke 与只读验收

- 页面：`/next/`、`/next/login`、`/next/api/health` 均 200；`/next/api/auth/me` 未登录 401。
- `research.compare` 定时器：`18:10 Asia/Shanghai` → `qp-job@research.compare.service`；
  ExecStart = `/opt/qp/current/venv/bin/qp job run research.compare`。
- 最近三次自然运行（2026-11-27/28/29 18:10）全部 `succeeded`。
- 报告：17 份 JSON + 17 份 MD，零字节 0；最新 `2026-11-29.research-compare.json`
  7,730 B 可解析，`overall=PASS`、`gate_ok=true`，计数 11 PASS / 0 WARN /
  0 BLOCKED / 0 FAIL。
- 未在生产做人工故障演练，未触发 EOD，未改业务数据。

## 5. 冻结、激活事件与回滚

- `.128` 是冻结期内的 correctness/证据修复，不改变冻结起点（2026-11-25 11:03 CST）
  与最早 Phase 2 复核日（2026-12-09）。
- 首次激活（11:52:12）的 smoke 脚本误检了不存在的 `/next/api/research/compare`
  （实际 404），`qp-release-activate` 判失败并**自动回滚**到 `.127`，
  `ROLLBACK_OK` 且内外健康复核为 `ok`；该失败属 smoke 脚本误报，不是发布内容缺陷。
  修正 smoke（页面 200 + `auth/me` 401）后，11:52:55 第二次激活 `ACTIVATE_OK`。
- 最终未触发手工回滚。回滚目标 `.127` 的 release、前端与 venv 保留；回滚不降级数据库：

  ```bash
  sudo /opt/qp/current/deploy/bin/qp-release-activate \
    --release /opt/qp/releases/0.3.127-outcome-backup-joint-4d8ba9e8 \
    --previous /opt/qp/releases/0.3.128-research-compare-report-5b69089f \
    --health-url http://127.0.0.1:18800/api/health
  ```

## 6. 证据位置

- 生产：`/opt/qp/current/{RELEASE_NAME,RELEASE_SHA,RELEASE_BASE,CONTENT.sha256.json}`
- 发布审计：`/var/lib/qp/audit/production-release-b4675542-20261130.json`
- 激活日志：`/var/lib/qp/audit/activate-0.3.128.log`（首次失败）、
  `activate-0.3.128b.log`（成功）
- 备份：`/var/lib/qp/backups/qp-pre-0.3.128-20261130T1152.dump`
- 发布回执：本空间私信 thread=417 #437
- 上次发布 `.127` 未单独立卷；见下方附录

## 7. 附录：0.3.124–0.3.127 中间发布

以下版本已部署并各有审计与回执，但未单独生成发布记录文件；此处补录统一口径。

| 版本 | 源码 SHA | PR | 激活时间 | 说明 | 审计 |
|---|---|---|---|---|---|
| `0.3.124-signals-run-detail-ac7dcc6f` | `5943d4965a7ea1eb608c60d19418420d16e2ed6c` | #103 | 2026-11-29 11:19:07 | 信号运行明细串号修复 | `production-release-5943d496-20261129.json` |
| `0.3.125-monitor-running-count-f9176acc` | `62059bc8817cea4c94889b79042e07e6cafb9163` | #104 | 2026-11-29 12:03:24 | 监控容器运行计数只计 `state=running` | `production-release-62059bc8-20261129.json` |
| `0.3.126-calendar-explicit-closed-90bc6832` | `855b55c1777f56af7f14c5a952ea4ac04314e5f2` | #105 | 2026-11-29 16:31:49 | 交易日历显式休市冲突漏报修复 | `production-release-855b55c1-20261129.json` |
| `0.3.127-outcome-backup-joint-4d8ba9e8` | `0a259f2a5c2f26712dcea6d9ce3f16c0bf64bf33` | #107/#108 | 2026-11-30 11:00:14 | A 收益修订精度 + B 可恢复备份 | `production-release-0a259f2a-20261130.json` |

对应回执：thread=242 #267（.124）、thread=272 #289（.125）、thread=295 #314（.126）、
thread=317 #404（.127）。
