# quant-platform 版本说明（2026-12-14：0.3.153）

> **正式发布记录（发布后补记）**。候选为 PR #168，合并提交
> `1f910eb9c43e623f4fc96db2920148cb266b74b4`；2026-12-14 19:10:34 CST 在
> nnG8 激活，`DB_CHECK_OK` → `ACTIVATE_OK`。本文在发布后写入 `main`，不包含在
> `0.3.153` 的内容哈希内。

## 1. 版本与发布身份

| 项目 | 值 |
|---|---|
| 版本 | `0.3.153-shadow-price-ac601cc1` |
| 源码基线 | `1f910eb9c43e623f4fc96db2920148cb266b74b4`（PR #168 合并提交） |
| 修复提交 | `b07e684f359959f41c0802e88e68af776c4d946e` |
| 内容 SHA256 | `ac601cc1d680b52959ddebfcfda97ee39fc86977760020468b37a4d24f5ef50f` |
| 内容文件数 | 581（backend 386 / deploy 133 / frontend 62；`CONTENT.sha256.json` 自校验 581/581，0 差异） |
| 构建方式 | 以 `0.3.152` 完整发布包为基座，覆盖本次修复的 4 个文件；venv 按 `requirements-runtime.lock` 重建 |
| 激活时间 | 2026-12-14 19:10:34–35 CST；`qp-api` 于 19:10:35 启动 |
| 激活结果 | `DB_CHECK_OK` → `ACTIVATE_OK`；未触发回滚 |
| 生产路径 | `/opt/qp/releases/0.3.153-shadow-price-ac601cc1`（`/opt/qp/current`） |
| 数据库 | Alembic `0020`，无迁移 |
| 部署前备份 | `/var/lib/qp/backups/qp-20261214T190751.dump`（7,593,953 B；sha256 `091841d6d3449b3d0721c5089239917ed75fd4979a2b7c39098aebe30f386fe0`；0600 `qp:qp`；`pg_restore --list` 653 行） |
| 上一版 / 回滚目标 | `0.3.152-shadow-dedup-28fce69a`（RELEASE_SHA `28fce69ab201086ff47383d569644e3d58737bcb4237ed32c92693a5d3b8999f`） |

`RELEASE_BASE` 记录为：
`0.3.152-shadow-dedup-28fce69a (28fce69ab201086ff47383d569644e3d58737bcb4237ed32c92693a5d3b8999f) + 510050 shadow price precision overlay content sha256 ac601cc1d680b52959ddebfcfda97ee39fc86977760020468b37a4d24f5ef50f`。

## 2. 发布内容

- **PR #168（本版主体）**：修正影子结算对决策日收盘的比较精度。腾讯 qfq 日线
  会把最新交易日的复权价按 0.01 元取整，等下一交易日出现后再以 0.001 元重发
  同一根日线；旧规则把两边都量化到 0.0001，0.001–0.003 的重发差异被误判为
  `price_basis_conflict`（`510050` 共 8 条）。
- 新规则：参考价正好是 0.01 整数倍时按 0.01 半入比较；带非零厘位的参考价
  仍按 0.0001 比较。冲突证据新增 `reference_close_effective_q`、
  `compared_close_effective_q`，`quantum` / `tolerance_rule` 反映实际精度。
- `reconcile_recorded()` 使用同一比较函数，正式 `decision_outcome` 的冲突
  解除同样生效。
- 文档：`CHAIN-SHADOW-RUNBOOK.md` 补充规则；新增
  `SHADOW-510050-PRICE-PRECISION-2026-12-14.md`。
- 无数据库迁移、无依赖锁变更、无前端变更、无定时器变更。

发布边界：`0.3.153` 是 `0.3.152` 的 overlay。`main` 仍不包含
`codex/telegram-egress-ha-20261211` 分支；下一版若直接从 `main` 构建，需先
合并该分支或继续使用 overlay，避免回退 Telegram 出口修复。

## 3. 构建与验证

- 以 `0.3.152` 发布包的 `backend/`、`deploy/`、`frontend/` 为基座，覆盖
  PR #168 的 4 个文件（`backend/qp/signals/outcome_core.py`、
  `backend/tests/test_correctness_contract_20261125.py`、
  `deploy/CHAIN-SHADOW-RUNBOOK.md`、
  `deploy/SHADOW-510050-PRICE-PRECISION-2026-12-14.md`）。
- `CONTENT.sha256.json` 581/581 逐文件自校验，0 差异；内容 SHA256 与
  `RELEASE_SHA`、版本名后缀一致。
- venv 按 `backend/requirements-runtime.lock` 重建；发布包与 venv 内
  `qp/signals/outcome_core.py` 均为 `58c7fbcc899892280002e9f90a65606f3e9df5731e36a9cbc21a13d8e591ed2f`，
  全部 `qp/*.py` 0 差异。
- `requirements.lock` 保持 `3a22e1b353b9f83bafd0632ac47f09be2c7a77e14d868690064c64b46c234434`；
  frontend 62/62 与上一版逐字节一致。
- PR #168 CI：**5/5 success**；合并后 main CI：**5/5 success**。
- 发布后全量回归（2026-12-14 20:50 CST）：在 WSL 测试工作树测试合并后的
  `38b5096b470b435f8b80f42b31390fd75ae52642`（`origin/main`，含本记录与补算
  记录；代码与 `0.3.153` 一致），`1322 passed, 0 failed, 7 warnings`，1m56s，
  覆盖全量后端与仓库资产测试。入口以 `--ref origin/main` 运行；Windows 检出的
  `origin` 被网关改写为 relay 地址，`--windows-worktree` 准入只接受
  `github.com/topboyshen/quant-platform`，故改在 WSL 测试仓 fetch 同一提交后
  运行。
- 前端检查（2026-12-14 21:09 CST，同一提交 `38b5096`）：`npm ci` 245 packages /
  0 vulnerabilities；`npm run lint` 通过；`npm test`（vitest）14 个文件 / 125 个
  测试全部通过，2.50s；`npm run build`（`vue-tsc --noEmit` + `vite build`）
  通过，3368 modules，6.47s。仅有既有的 chunk 体积提示，无失败。

## 4. 激活与健康检查

```bash
sudo /opt/qp/releases/0.3.153-shadow-price-ac601cc1/deploy/bin/qp-release-activate \
  --release /opt/qp/releases/0.3.153-shadow-price-ac601cc1 \
  --previous /opt/qp/releases/0.3.152-shadow-dedup-28fce69a \
  --health-url http://127.0.0.1:18800/api/health
```

- 输出：`DB_CHECK_OK` → `ACTIVATE_OK`；`qp-api` 于 19:10:34 停止、19:10:35 启动。
- `/api/health`：`{"status":"ok","db":true,"version":"0.3.153-shadow-price-ac601cc1"}`。
- `https://150.158.46.28/next/api/health`：同一版本；`/next/` 200。
- `qp db check`：current/heads 均为 `0020`；`systemctl list-units --state=failed` 为空。

## 5. 生产核对与观察

- 用 release venv 只读重放 8 条历史期限：全部可结算为 `filled`，净收益分别为
  -0.003672 / -0.001253 / -0.008508 / +0.001172 / -0.006101 / -0.001253 /
  -0.010923 / -0.005065。
- 8 条历史 `uncertain` 记录未改写（仍 8 条，首条 `2026-12-12 10:45:59.71068+08`）；
  补算需要单独的数据修正授权，建议保留原记录作为审计证据。
- 19:00 以后 `ops.job_run` 全部 `succeeded`；今日 outbox 7 条全部 `sent`，
  无待发或失败。
- `qp-signals-shadow-outcomes.timer` 下次运行：2026-12-15 16:15 CST。

## 6. 证据位置

- 生产：`/opt/qp/current/{RELEASE_NAME,RELEASE_SHA,RELEASE_BASE,CONTENT.sha256.json}`
- 备份：`/var/lib/qp/backups/qp-20261214T190751.dump`
- 上一版：`/opt/qp/releases/0.3.152-shadow-dedup-28fce69a`
- 操作回执：`/home/ubuntu/qp-release-0.3.153-20261214/release-receipt.txt`
- 合并提交：`1f910eb9c43e623f4fc96db2920148cb266b74b4`（PR #168）
- 修复提交：`b07e684f359959f41c0802e88e68af776c4d946e`
