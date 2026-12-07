# quant-platform 版本说明（2026-12-07：0.3.141）

> **正式发布记录**。候选为 PR #145，合并提交
> `82f4051dddb51fe17602cf3021a97ca6820097ad`；2026-12-07 09:07:26 CST 在
> nnG8 激活，`DB_CHECK_OK` → `ACTIVATE_OK`。本文以实际部署回执、备份、
> 迁移验收和内容清单记录发布事实。

## 1. 版本与发布身份

| 项目 | 值 |
|---|---|
| 版本 | `0.3.141-tencent-price-basis-provenance-1870e3f9` |
| 源码基线 | `82f4051dddb51fe17602cf3021a97ca6820097ad`（PR #145 合并提交） |
| 源码 tree | `87617d76e4de531ffa792575ca0d19b4e7e21ce8` |
| 内容 SHA256 | `1870e3f99a7a679899e446ae6ae7645e530ed964b9bae52778f237a6150b4831` |
| 内容文件数 | 528（backend 353 / deploy 113 / frontend 62） |
| 激活时间 | 2026-12-07 09:07:26 CST；`qp-api` 于 09:07:27 启动 |
| 激活结果 | `DB_CHECK_OK` → `ACTIVATE_OK`；未触发回滚 |
| 生产路径 | `/opt/qp/releases/0.3.141-tencent-price-basis-provenance-1870e3f9` |
| 发布键 | `production/82f4051dddb51fe17602cf3021a97ca6820097ad` |
| 数据库 | Alembic `0018`，已应用 `0017 → 0018` |
| 部署前备份 | `/var/lib/qp/backups/qp-pre-0.3.141-20261207T090649.dump`（6,483,221 B；sha256 `fe2b02ba11e7477a26e1e8ecdcb2827522fb570a766342220a5b5e6b7a077cc2`；0600 `qp:qp`；`pg_restore --list` 654 行；全量逻辑解码 `rc=0`） |
| 上一版 / 回滚目标 | `0.3.140-outcome-reconcile-basis-07cefac1`（source `16e47039087e481866b2e8dd2fe84acd0a5e5e02`，content `07cefac106d1568672794c4b7ea7bc116ac05f7ac6790b092c247b4ae34b359c`） |

`RELEASE_BASE` 记录为：
`82f4051dddb51fe17602cf3021a97ca6820097ad + tencent price basis provenance content sha256 1870e3f99a7a679899e446ae6ae7645e530ed964b9bae52778f237a6150b4831`。

## 2. 发布内容

- **PR #145（本版唯一主体）**：把 EOD 决策参考收盘的已观测价格来源（Tencent
  等）随结算链路传递，避免参考价口径在 outcome/settlement 中丢失或被错误替换；
  新增回归测试。
- 新增 migration `0018_target_decision_reference_price_basis`：
  `signals.target_decision.reference_price_basis`，`String(16)`，**nullable、无默认值**。
- 无其他业务、定时器或代理变更；未触碰黄色 `fix/outcome-price-basis` 工作树。

## 3. 构建与验证

- 从精确合并提交 `82f4051…` 用 `git archive` 导出；`app/frontend` 执行
  `npm ci` + `npm run build`。
- 发布包 528 个文件（backend 353 / deploy 113 / frontend 62）；
  `CONTENT.sha256.json` 逐文件自校验 528/528，0 差异；内容 SHA256 与
  `RELEASE_SHA` 一致。
- main push CI `47656953493`：**5/5 success**。
- release venv：`qp-release-venv` 返回 `VENV_OK`；候选 `qp db check` 在迁移前
  为 `current=0017, heads=[0018]`（预期不一致）；迁移后为
  `current=0018, heads=[0018]`。
- 运行时锁 SHA256 与当时 `/opt/qp/current/requirements.lock` 一致：
  `3a22e1b353b9f83bafd0632ac47f09be2c7a77e14d868690064c64b46c234434`。

## 4. 迁移与行数验收

隔离 scratch 先用既有 `.140` 部署前备份验证，再在生产执行：

- 迁移前：Alembic `0017`；`signals.target_decision` `count=2090`，
  `max(id)=2090`，`id<=2090` 为 `2090`；`reference_price_basis` 列不存在。
- 生产 `qp db upgrade`：`0017 → 0018` 成功。
- 迁移后：
  - Alembic `0018`。
  - `count=2090`，`max(id)=2090`，`id<=2090` 仍为 `2090`（旧记录边界不变）。
  - `reference_price_basis` 非空计数 **0**。
  - 列 `nullable=YES`、`column_default=NULL`。

## 5. 激活与健康检查

```bash
sudo /opt/qp/releases/0.3.141-tencent-price-basis-provenance-1870e3f9/deploy/bin/qp-release-activate \
  --release /opt/qp/releases/0.3.141-tencent-price-basis-provenance-1870e3f9 \
  --previous /opt/qp/releases/0.3.140-outcome-reconcile-basis-07cefac1 \
  --health-url http://127.0.0.1:18800/api/health \
  --smoke 'bash /tmp/qp-smoke-0.3.141.sh'
```

- 输出：`DB_CHECK_OK` → `ACTIVATE_OK`；切换期间健康轮询短暂连接失败，
  随后恢复，未触发回滚。
- 内层 `/api/health`：`status=ok`、`db=true`、版本
  `0.3.141-tencent-price-basis-provenance-1870e3f9`。
- 外层 `https://150.158.46.28/next/api/health`：同版本、`ok`、`db=true`。
- `/next/` 200；`/next/login` 200；`/next/api/auth/me` 401；主静态资源
  `index-CyJnsUBD.js` 200；`qp-api` active/running；失败 units 0。
- 激活前 `notify.send`、`signals.acceptance` 均无运行；outbox `sending/pending`
  为 0。激活后首个自然 `notify.send`（09:08:02）`succeeded`，`sent=0`。
- 312/316 仍为 `failed:network_error`，原 processed 时间未变；未补发。
- 当前唯一 firing 告警仍是 `market:health:calendar.qp` warning；未新增 critical。

## 6. 回滚

- 回滚目标：`/opt/qp/releases/0.3.140-outcome-reconcile-basis-07cefac1`。
- 回滚 dry-run：通过；本次已应用 `0018`，回滚只切换 venv/code，不降级 DB，
  实际 DB 会保持 `0018`。
- 实际未触发回滚。

```bash
sudo /opt/qp/current/deploy/bin/qp-release-activate \
  --release /opt/qp/releases/0.3.140-outcome-reconcile-basis-07cefac1 \
  --previous /opt/qp/current \
  --health-url http://127.0.0.1:18800/api/health
```

## 7. 下一次自然验收

- 2026-12-07 16:10 CST：`signals.outcomes` 自然运行，验证参考价口径在真实
  settlement 链路中的传递。
- 2026-12-07 17:50 CST：`signals.acceptance` 正式自然验收，要求 PASS /
  `natural_pass=true`；不得用手工重跑或补发替代。
- 312/316 保持不补发；11/20 历史 9/10 与 12/03 正式 FAIL 不改写。

## 8. 证据位置

- 生产：`/opt/qp/current/{RELEASE_NAME,RELEASE_SHA,RELEASE_BASE,CONTENT.sha256.json}`
- 激活日志：`/var/lib/qp/audit/activate-0.3.141-20261207T090726.log`
- 发布审计：`/var/lib/qp/audit/production-release-82f4051-20261207.json`
- 备份：`/var/lib/qp/backups/qp-pre-0.3.141-20261207T090649.dump`
- 上一版：`/opt/qp/releases/0.3.140-outcome-reconcile-basis-07cefac1`
- 发布键：`production/82f4051dddb51fe17602cf3021a97ca6820097ad`
