# quant-platform 版本说明（2026-12-06：0.3.140）

> **正式发布记录**。候选为 PR #144，合并提交
> `16e47039087e481866b2e8dd2fe84acd0a5e5e02`；2026-12-06 21:17:39 CST 在
> nnG8 激活，`DB_CHECK_OK` → `ACTIVATE_OK`。本文以实际部署回执、备份和内容
> 清单记录发布事实。

## 1. 版本与发布身份

| 项目 | 值 |
|---|---|
| 版本 | `0.3.140-outcome-reconcile-basis-07cefac1` |
| 源码基线 | `16e47039087e481866b2e8dd2fe84acd0a5e5e02`（PR #144 合并提交） |
| 源码 tree | `fec81593526ec43da50441fcda3c22836b8da85f` |
| 内容 SHA256 | `07cefac106d1568672794c4b7ea7bc116ac05f7ac6790b092c247b4ae34b359c` |
| 内容文件数 | 527（backend 352 / deploy 113 / frontend 62） |
| 激活时间 | 2026-12-06 21:17:39 CST；`qp-api` 于 21:17:40 启动 |
| 激活结果 | `DB_CHECK_OK` → `ACTIVATE_OK`；未触发回滚 |
| 生产路径 | `/opt/qp/releases/0.3.140-outcome-reconcile-basis-07cefac1` |
| 发布键 | `production/16e47039087e481866b2e8dd2fe84acd0a5e5e02` |
| 数据库 | Alembic head `0017`，无迁移 |
| 部署前备份 | `/var/lib/qp/backups/qp-pre-0.3.140-20261206T211715.dump`（6,445,601 B；sha256 `0e598a01527f4c3c7fbd74cfcb3400a1fa4da2aa792e87d638792b0451f5ad82`；0600 `qp:qp`；`pg_restore --list` 654 行；全量解码 `rc=0`） |
| 上一版 / 回滚目标 | `0.3.139-first-allowed-alert-03f557b6`（source `1b9ae1977ed45500b3e8aa63cf98dd9c355655ef`，content `03f557b651ec64c2d8d80ebbb185643ea857b3a55fae8da56ccbce76de865f90`；2026-12-06 19:31:31 CST 激活） |

`RELEASE_BASE` 记录为：
`16e47039087e481866b2e8dd2fe84acd0a5e5e02 + outcome reconcile basis content sha256 07cefac106d1568672794c4b7ea7bc116ac05f7ac6790b092c247b4ae34b359c`。

## 2. 发布内容

- **PR #144（本版唯一主体）**：修正 outcome_core / outcome_reconcile 在已发布
  价格基准冲突时的处理，保留冲突证据而不以不匹配证据覆盖；补充回归测试。
- 仅后端与测试变更；无前端源码变更，前端产物沿用
  `assets/index-CyJnsUBD.js`（62 个文件）。
- 无迁移、无依赖锁文件变更、无定时器变更。

## 3. 构建与验证

- 从精确合并提交 `16e4703…` 用 `git archive` 导出；`app/frontend` 执行
  `npm ci` + `npm run build`。
- 发布包 527 个文件（backend 352 / deploy 113 / frontend 62）；
  `CONTENT.sha256.json` 逐文件自校验 527/527，0 差异；内容 SHA256 与
  `RELEASE_SHA` 一致。
- main push CI `47653575325`：**5/5 success**。
- WSL 对 PR head `8b11ca2209308a1c74e4a80942f7fc478b6402db` 全量后端及资产
  **743 passed**；合并 tree 与 WSL 实测 tree 均为 `fec81593526ec43da50441fcda3c22836b8da85f`。
- release venv：`qp-release-venv` 返回 `VENV_OK`；`qp db check` 为 `0017`；
  运行时锁 SHA256 与当时 `/opt/qp/current/requirements.lock` 一致：
  `3a22e1b353b9f83bafd0632ac47f09be2c7a77e14d868690064c64b46c234434`。
- 仅此修复：未做行情口径溯源，未触碰 `fix/outcome-price-basis`。

## 4. 激活与健康检查

```bash
sudo /opt/qp/releases/0.3.140-outcome-reconcile-basis-07cefac1/deploy/bin/qp-release-activate \
  --release /opt/qp/releases/0.3.140-outcome-reconcile-basis-07cefac1 \
  --previous /opt/qp/releases/0.3.139-first-allowed-alert-03f557b6 \
  --health-url http://127.0.0.1:18800/api/health \
  --smoke 'bash /tmp/qp-smoke-0.3.140.sh'
```

- 输出：`DB_CHECK_OK` → `ACTIVATE_OK`；切换期间前三次健康轮询因 `qp-api`
  重启未监听而失败，随后恢复，未触发回滚。
- 内层 `/api/health`：`status=ok`、`db=true`、版本
  `0.3.140-outcome-reconcile-basis-07cefac1`。
- 外层 `https://150.158.46.28/next/api/health`：同版本、`ok`、`db=true`。
- `/next/` 200；`/next/login` 200；`/next/api/auth/me` 401；主静态资源
  `assets/index-CyJnsUBD.js` 200；`qp-api` active/running；失败 units 0。
- 激活前 `notify.send`、`signals.acceptance` 均无运行；outbox `sending/pending`
  为 0。激活后首个自然 `notify.send`（21:18:01）`succeeded`，`sent=0`。
- 312/316 仍为 `failed:network_error`，原 processed 时间未变；未补发。
- 当前唯一 firing 告警仍是 `market:health:calendar.qp` warning；未新增 critical。

## 5. 回滚

- 回滚目标：`/opt/qp/releases/0.3.139-first-allowed-alert-03f557b6`
  （source `1b9ae19…`，content `03f557b6…`）。
- 回滚路径已 dry-run 通过；本次无数据库迁移，回滚不降级 DB。
- 实际未触发回滚。

```bash
sudo /opt/qp/current/deploy/bin/qp-release-activate \
  --release /opt/qp/releases/0.3.139-first-allowed-alert-03f557b6 \
  --previous /opt/qp/current \
  --health-url http://127.0.0.1:18800/api/health
```

## 6. 下一次自然验收

- 2026-12-07 16:10 CST：`signals.outcomes` 自然运行，验证 outcome reconcile
  修复在真实链路上的行为。
- 2026-12-07 17:50 CST：`signals.acceptance` 正式自然验收，要求 PASS /
  `natural_pass=true`；不得用手工重跑或补发替代。
- 312/316 保持不补发；11/20 历史 9/10 与 12/03 正式 FAIL 不改写。

## 7. 证据位置

- 生产：`/opt/qp/current/{RELEASE_NAME,RELEASE_SHA,RELEASE_BASE,CONTENT.sha256.json}`
- 激活日志：`/var/lib/qp/audit/activate-0.3.140-20261206T211739.log`
- 发布审计：`/var/lib/qp/audit/production-release-16e470390-20261206.json`
- 备份：`/var/lib/qp/backups/qp-pre-0.3.140-20261206T211715.dump`
- 上一版：`/opt/qp/releases/0.3.139-first-allowed-alert-03f557b6`
- 发布键：`production/16e47039087e481866b2e8dd2fe84acd0a5e5e02`
