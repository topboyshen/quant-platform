# quant-platform 版本说明（2026-12-08：0.3.146）

> **正式发布记录**。候选为 PR #157，合并提交
> `7268361bbb9e93b8477f08150679a418eb85442d`；2026-12-08 21:02:48 CST 在
> nnG8 激活，`DB_CHECK_OK` → `ACTIVATE_OK`。本文以实际部署回执、备份、
> 数据库检查和内容清单记录发布事实。

## 1. 版本与发布身份

| 项目 | 值 |
|---|---|
| 版本 | `0.3.146-ops-failure-ack-d4f5e68a` |
| 源码基线 | `7268361bbb9e93b8477f08150679a418eb85442d`（PR #157 合并提交） |
| 源码 tree | `d6c84c54a97e7d6de6e656baac54d39c06273585` |
| 内容 SHA256 | `d4f5e68ae4d29cffbca14c3667dad2c2c103d1b3aebf9c7bd1f2fc787daab6e1` |
| 内容文件数 | 535（backend 354 / deploy 119 / frontend 62；`CONTENT.sha256.json` 自校验 535/535，0 差异） |
| 激活时间 | 2026-12-08 21:02:48 CST；`qp-api` 于同一秒启动 |
| 激活结果 | `DB_CHECK_OK` → `ACTIVATE_OK`；未触发回滚 |
| 生产路径 | `/opt/qp/releases/0.3.146-ops-failure-ack-d4f5e68a` |
| 发布键 | `production/7268361bbb9e93b8477f08150679a418eb85442d` |
| 数据库 | Alembic head `0018`，无迁移 |
| 部署前备份 | `/var/lib/qp/backups/qp-20261208T210239.dump`（6,746,186 B；sha256 `b60e500bfe943f704269c3e877349dc94573e519ee9ba2cb03cbcd2e30ec2828`；0600 `qp:qp`；job run 30493） |
| 上一版 / 回滚目标 | `0.3.145-macro-data-alert-73bd845e`（source `051d2695fe53b57832fb3eae9a7b847482105def`，content `73bd845e1730e25cbabdab07c1eb41d50846dd89b0185fceeb9d3c9ab06147c2`；2026-12-08 20:36:37 CST 激活） |

`RELEASE_BASE` 记录为：
`7268361bbb9e93b8477f08150679a418eb85442d + exclude acknowledged runs from ops failures content sha256 d4f5e68ae4d29cffbca14c3667dad2c2c103d1b3aebf9c7bd1f2fc787daab6e1`。

## 2. 发布内容

- **PR #157（本版唯一主体）**：运维摘要不再把已确认的失败当作未处理故障。
  - 复用 `ops.job_run_review` 追加行 + `fields.same_day_failure=acknowledged`：
    被确认的 failed/blocked 运行不再计入 `今日失败`/`今日阻断`，也不出现在
    `failed_jobs`；总览的“当前待处理”不再因它产生告警。
  - 原 `ops.job_run` 行、status、error 和运行文件保持不变；自由文本 review
    或其他字段值不会隐藏失败。
  - 本次为 `market.ingest_legacy` 29769 写入 review 30494：该 run 是 06:45
    的 pre-fix 失败（`market.trading_day.source` 超过 `varchar(64)`），07:56
    修正来源长度后 29830、30283 均成功；29769 保持 `failed`，只是不再计入
    当天的“今日失败”。
  - 无迁移、无依赖锁文件变更、无定时器或代理变更。

## 3. 构建与验证

- 从精确合并提交 `7268361…` 用 `git archive` 导出；`app/frontend` 执行
  `npm ci` + `npm run build`，产物 62 个文件。
- 发布包 535 个文件（backend 354 / deploy 119 / frontend 62）；
  `CONTENT.sha256.json` 逐文件自校验 535/535，0 差异；内容 SHA256 与
  `RELEASE_BASE` 记录一致。
- 上传归档 sha256
  `c47ade918cd7dc8a75c6dfc60f166d961448d3a40f11ceb60810669ea0347459`。
- PR #157 CI `48065182475`：**5/5 success**；合并提交 main CI
  `48065728027`：**5/5 success**。
- `tests/test_m7_overview.py` + `tests/test_job_reviews.py`：**14 passed**
  （新增 1 个运维摘要确认用例）。
- 全量后端测试：**771 passed**；Ruff check/format 通过。
- release venv：`VENV_OK`；`qp db check` 为 `current=0018, heads=[0018]`；
  激活 dry-run 通过。

## 4. 迁移与数据库

- 本版无迁移；生产 Alembic 保持 `0018`。
- 部署前备份 job 30493：`qp-20261208T210239.dump`，6,746,186 B，sha256
  `b60e500bfe943f704269c3e877349dc94573e519ee9ba2cb03cbcd2e30ec2828`，
  `pg_dump -Fc --no-owner` 校验通过。

## 5. 激活与健康检查

```bash
sudo /opt/qp/releases/0.3.146-ops-failure-ack-d4f5e68a/deploy/bin/qp-release-activate \
  --release /opt/qp/releases/0.3.146-ops-failure-ack-d4f5e68a \
  --previous /opt/qp/releases/0.3.145-macro-data-alert-73bd845e \
  --health-url http://127.0.0.1:18800/api/health \
  --smoke 'curl -fsS http://127.0.0.1/next/api/health >/dev/null'
```

- 输出：`DB_CHECK_OK` → `ACTIVATE_OK`；切换期间健康轮询短暂连接失败，
  随后恢复，未触发回滚。
- 内层 `/api/health`：`status=ok`、`db=true`、版本
  `0.3.146-ops-failure-ack-d4f5e68a`；外层 `/next/api/health` 200；
  `/next/` 200、`/next/login` 200；`qp-api` active；系统/用户 failed units
  均为 0；firing 告警 0。

## 6. 生产验证：运维摘要恢复正常

- 写入 `ops.job_run_review` 30494：`review_of_run_id=29769`、
  `reviewer=Administrator`、`fields.same_day_failure=acknowledged`。
- 29769 原行保持 `failed` 和原始错误；29830、30283 的 success 未改写。
- 生产 `/api/overview` 实测：版本 `0.3.146-ops-failure-ack-d4f5e68a`，
  `modules.ops.status=ok`，`summary="firing 告警 0；今日失败 0；阻断 0"`，
  `failed_jobs=[]`、`pending=[]`、`same_day_failures=[]`。

## 7. 回滚

- 回滚目标：`/opt/qp/releases/0.3.145-macro-data-alert-73bd845e`。
- 回滚 dry-run：通过；本版无迁移，回滚只切换 venv/code，DB 保持 `0018`。
- 实际未触发回滚。

## 8. 下一次自然验收

- 2026-12-09 08:00 CST：AStock 晨报自然运行；08:15 的一次性只读核对
  `astock-morning-check-20261209` 已安排。
- 2026-12-09 18:10 CST：`research.compare` 定时自然运行；18:15 的只读
  核对任务保持启用。本版确认逻辑不影响 R10 和自然验收。

## 9. 证据位置

- 生产：`/opt/qp/current/{RELEASE_NAME,RELEASE_SHA,RELEASE_BASE,CONTENT.sha256.json}`
- 备份：`/var/lib/qp/backups/qp-20261208T210239.dump`
- 上一版：`/opt/qp/releases/0.3.145-macro-data-alert-73bd845e`
- 发布键：`production/7268361bbb9e93b8477f08150679a418eb85442d`
- 29769 与 30494：`ops.job_run`
