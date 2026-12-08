# quant-platform 版本说明（2026-12-08：0.3.144）

> **正式发布记录**。候选为 PR #152，合并提交
> `577e82aee312ed3509b1f8fa2574d049b3e3282b`；2026-12-08 19:41:08 CST 在
> nnG8 激活，`DB_CHECK_OK` → `ACTIVATE_OK`。本文以实际部署回执、备份、
> 数据库检查和内容清单记录发布事实。

## 1. 版本与发布身份

| 项目 | 值 |
|---|---|
| 版本 | `0.3.144-same-day-failure-ack-677aa0fd` |
| 源码基线 | `577e82aee312ed3509b1f8fa2574d049b3e3282b`（PR #152 合并提交） |
| 源码 tree | `7784ec86fa373dd25f63c021c5d500b625d428ec` |
| 内容 SHA256 | `677aa0fdc08548ea5ac2d8076724dd79094a2464b2bc4ec304ee0ed89a704cdb` |
| 内容文件数 | 532（backend 353 / deploy 117 / frontend 62；`CONTENT.sha256.json` 自校验 532/532，0 差异） |
| 激活时间 | 2026-12-08 19:41:08 CST；`qp-api` 于同一秒启动 |
| 激活结果 | `DB_CHECK_OK` → `ACTIVATE_OK`；未触发回滚 |
| 生产路径 | `/opt/qp/releases/0.3.144-same-day-failure-ack-677aa0fd` |
| 发布键 | `production/577e82aee312ed3509b1f8fa2574d049b3e3282b` |
| 数据库 | Alembic head `0018`，无迁移 |
| 部署前备份 | `/var/lib/qp/backups/qp-20261208T193907.dump`（6,741,696 B；sha256 `c999048521c445489ba4561613cf16983205a08c93db41f3e8eed8296c9c2804`；job run 30423，`pg_dump -Fc --no-owner` 校验通过） |
| 上一版 / 回滚目标 | `0.3.143-r10-market-health-f402429a`（source `38bb3694e1216a50db755f8c24f4e9d425bdbcc1`，content `f402429a283abb9c5795cefc209f31f53ab7db262e229da325625e4424b6a09e`；2026-12-08 18:19:11 CST 激活） |

`RELEASE_BASE` 记录为：
`577e82aee312ed3509b1f8fa2574d049b3e3282b + hide acknowledged same-day job failures content sha256 677aa0fdc08548ea5ac2d8076724dd79094a2464b2bc4ec304ee0ed89a704cdb`。

## 2. 发布内容

- **PR #152（本版唯一主体）**：总览“同日曾失败”卡片支持显式确认。
  - `ops.job_run_review` 追加行中 `fields.same_day_failure=acknowledged` 时，
    `_same_day_failures` 不再显示该失败；自由文本 review 或其他字段值不会隐藏失败。
  - 原 `ops.job_run` 行、FAIL verdict 和运行文件保持不变；确认是追加的、可追溯的，
    不是改写历史。
  - 本次为 `research.compare` 30347 写入 review 30427：30347 保持
    `succeeded/FAIL`，只是从当日卡片移除；手工 30356 仍为 PASS。
  - 无迁移、无依赖锁文件变更、无定时器或代理变更。

## 3. 构建与验证

- 从精确合并提交 `577e82a…` 用 `git archive` 导出；`app/frontend` 执行
  `npm ci` + `npm run build`，产物 62 个文件。
- 发布包 532 个文件（backend 353 / deploy 117 / frontend 62）；
  `CONTENT.sha256.json` 逐文件自校验 532/532，0 差异；内容 SHA256 与
  `RELEASE_BASE` 记录一致。
- 上传归档 sha256
  `bc1dc2934a92751743bc25ed527aee7f99f183fd32f1534ee7c5b440cae1aef1`。
- PR #152 CI `48051086042`：**5/5 success**；合并提交 main CI
  `48051610644`：**5/5 success**。
- `tests/test_m7_overview.py` + `tests/test_job_reviews.py`：**13 passed**
  （新增 1 个正向/负向合一用例）。
- 全量后端测试：**765 passed**；Ruff check/format 通过。
- release venv：`VENV_OK`；`qp db check` 为 `current=0018, heads=[0018]`；
  激活 dry-run 通过。

## 4. 迁移与数据库

- 本版无迁移；生产 Alembic 保持 `0018`。
- 部署前备份 job 30423：`qp-20261208T193907.dump`，6,741,696 B，sha256
  `c999048521c445489ba4561613cf16983205a08c93db41f3e8eed8296c9c2804`，
  `pg_dump -Fc --no-owner` 校验通过。

## 5. 激活与健康检查

```bash
sudo /opt/qp/releases/0.3.144-same-day-failure-ack-677aa0fd/deploy/bin/qp-release-activate \
  --release /opt/qp/releases/0.3.144-same-day-failure-ack-677aa0fd \
  --previous /opt/qp/releases/0.3.143-r10-market-health-f402429a \
  --health-url http://127.0.0.1:18800/api/health \
  --smoke 'curl -fsS http://127.0.0.1/next/api/health >/dev/null'
```

- 输出：`DB_CHECK_OK` → `ACTIVATE_OK`；切换期间健康轮询短暂连接失败，
  随后恢复，未触发回滚。
- 内层 `/api/health`：`status=ok`、`db=true`、版本
  `0.3.144-same-day-failure-ack-677aa0fd`；外层 `/next/api/health` 200；
  `/next/` 200、`/next/login` 200；`qp-api` active；系统/用户 failed units
  均为 0；firing 告警 0。

## 6. 生产验证：30347 从卡片移除

- 写入 `ops.job_run_review` 30427：`review_of_run_id=30347`、
  `reviewer=Administrator`、`fields.same_day_failure=acknowledged`。
- 30347 原行保持 `succeeded`、`result.overall=FAIL`；30356 保持 PASS。
- 以 0.3.144 代码读取 2026-12-08 `_same_day_failures` 返回 `[]`；
  总览“同日曾失败”卡片消失，“当前待处理”为 0。

## 7. 回滚

- 回滚目标：`/opt/qp/releases/0.3.143-r10-market-health-f402429a`。
- 回滚 dry-run：通过；本版无迁移，回滚只切换 venv/code，DB 保持 `0018`。
- 实际未触发回滚。

## 8. 下一次自然验收

- 2026-12-09 18:10 CST：`research.compare` 定时自然运行；本版的确认逻辑
  不影响 R10。18:15 CST 的只读核对任务保持启用。

## 9. 证据位置

- 生产：`/opt/qp/current/{RELEASE_NAME,RELEASE_SHA,RELEASE_BASE,CONTENT.sha256.json}`
- 备份：`/var/lib/qp/backups/qp-20261208T193907.dump`
- 上一版：`/opt/qp/releases/0.3.143-r10-market-health-f402429a`
- 发布键：`production/577e82aee312ed3509b1f8fa2574d049b3e3282b`
- 30347 与 30427：`ops.job_run`
