# quant-platform 版本说明（2026-12-06：0.3.137）

> **正式发布记录**。候选为 PR #138，合并提交
> `289f96ed3d37ebf979549b07f3361e986cff69fe`；2026-12-06 18:13:32 CST 在
> nnG8 激活，`DB_CHECK_OK` → `ACTIVATE_OK`。

## 1. 版本与发布身份

| 项目 | 值 |
|---|---|
| 版本 | `0.3.137-attribution-significance-50ee93c6` |
| 源码基线 | `289f96ed3d37ebf979549b07f3361e986cff69fe`（PR #138 合并提交） |
| 源码 tree | `5f39dbe128423a74f2b528a1a938e88b0e4669bc` |
| 内容 SHA256 | `50ee93c6ae2cdb591c54012d02b77ce34eb6406d85bc1a26bc4c76085ab9a8d9` |
| 内容文件数 | 518（backend 346 / deploy 110 / frontend 62；`CONTENT.sha256.json` 自校验 518/518，0 差异） |
| 激活时间 | 2026-12-06 18:13:32 CST；`qp-api` 于同一秒启动 |
| 激活结果 | `DB_CHECK_OK` → `ACTIVATE_OK`；未触发回滚 |
| 生产路径 | `/opt/qp/releases/0.3.137-attribution-significance-50ee93c6`（`/opt/qp/current`） |
| 发布键 | `production/289f96ed3d37ebf979549b07f3361e986cff69fe` |
| 数据库 | Alembic head `0017`，无迁移 |
| 部署前备份 | `/var/lib/qp/backups/qp-pre-0.3.137-20261206T181322.dump`（6,436,348 B；sha256 `72b31cb75ca9d08b5bc0018df85622b46c6c7b2436e9fd5fe0151a041c6b9004`；0600 `qp:qp`；`pg_restore --list` 654 行） |
| 上一版 / 回滚目标 | `0.3.136-go-live-gate-5b74baeb`（source `a55a56d`，content `5b74baeb`；2026-12-06 17:33:37 CST 激活） |

`RELEASE_BASE` 记录为：
`289f96ed3d37ebf979549b07f3361e986cff69fe + attribution significance content sha256 50ee93c6ae2cdb591c54012d02b77ce34eb6406d85bc1a26bc4c76085ab9a8d9`。

## 2. 发布内容

- **PR #138（本版主体）**：归因报告新增按 `entry_date` 聚类的稳健 95%
  Student-t 置信区间：
  - 净收益和超额分别给 `n`、`clusters`、`standard_error`、`ci_low`、`ci_high`。
  - 同一入场日的多只 ETF 视为一个簇，有效样本量看入场日数而不是行数。
  - `n<30` 或 `clusters<5` 标记 `insufficient`；可执行/合格样本 CI 跨 0 告警。
  - 周报文本、JSON payload、CLI markdown 和 API 同步输出。
  - 文档：`app/deploy/ATTRIBUTION-SIGNIFICANCE.md`。
- **PR #136**（已随 `.136` 发布）：正式上线门禁。
- 无迁移、无依赖锁文件变更、无定时器变更；前端产物不变
  （`assets/index-CyJnsUBD.js` 同上一版）。

## 3. 构建与验证

- 在 Windows 检出用 `git archive` 导出精确源码提交 `289f96e...`；
  `app/frontend` 执行 `npm ci` + `npm run build`，产物 62 个文件。
- 发布包 518 个文件（backend 346 / deploy 110 / frontend 62）；
  `CONTENT.sha256.json` 逐文件自校验 518/518，0 差异；内容 SHA256 与
  `RELEASE_SHA` 一致。
- PR #138 CI：**5/5 success**。
- release venv：`qp-release-venv` 返回 `VENV_OK`；`qp db check` 为 `0017`；
  `qp db upgrade` 为 no-op，head 保持 `0017`。

## 4. 激活与健康检查

```bash
sudo /opt/qp/releases/0.3.137-attribution-significance-50ee93c6/deploy/bin/qp-release-activate \
  --release /opt/qp/releases/0.3.137-attribution-significance-50ee93c6 \
  --previous /opt/qp/releases/0.3.136-go-live-gate-5b74baeb \
  --health-url http://127.0.0.1:18800/api/health \
  --smoke 'curl -fsS http://127.0.0.1/next/api/health >/dev/null'
```

- 输出：`DB_CHECK_OK` → `ACTIVATE_OK`；切换期间前三次健康轮询因 `qp-api`
  重启未监听而失败，随后恢复，未触发回滚。
- `/api/health`：`status=ok`、`db=true`、`version=0.3.137-attribution-significance-50ee93c6`。
- `https://150.158.46.28/next/api/health`：同一版本。
- `/next/`：200；主 JS asset `assets/index-CyJnsUBD.js`：200。
- `qp db check`：`0017`；`qp-api` active，MainPID `406634`；
  `systemctl list-units --state=failed`：空。

## 5. 显著性生产验证

`chain attribution --horizon 20`：

| 分组 | n | 入场日 G | 平均超额 | 95% CI | 判定 |
|---|---:|---:|---:|---|---|
| 总体（基线混合，不可执行） | 360 | 36 | -1.13% | [-1.56%, -0.69%] | 不跨 0 |
| 可执行 | 1 | 1 | -3.15% | 不可计算 | 样本/聚类不足 |
| 合格 | 1 | 1 | -3.15% | 不可计算 | 样本/聚类不足 |

- 警告包含 `executable_significance_insufficient`。
- 唯一可执行样本只有 1 笔，不能判断策略显著性；这与上线门禁 FAIL、
  `live_allowed_decisions=0` 的状态一致。

## 6. 部署后观察

- 周报（下周一 08:30）会显示可执行/合格显著性行；样本不足时显示
  “置信区间不可计算（样本/聚类不足）”。
- 置信区间不是多重比较校正；分组越多，单组“显著”越需要谨慎。
- 上线决策仍以 `qp signals go-live-gate` 为准。

## 7. 证据位置

- 生产：`/opt/qp/current/{RELEASE_NAME,RELEASE_SHA,RELEASE_BASE,CONTENT.sha256.json}`
- 备份：`/var/lib/qp/backups/qp-pre-0.3.137-20261206T181322.dump`
- 上一版：`/opt/qp/releases/0.3.136-go-live-gate-5b74baeb`
- 发布键：`production/289f96ed3d37ebf979549b07f3361e986cff69fe`
- 合并提交：`289f96ed3d37ebf979549b07f3361e986cff69fe`（PR #138）
- 方法文档：`app/deploy/ATTRIBUTION-SIGNIFICANCE.md`
