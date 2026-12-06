# quant-platform 版本说明（2026-12-06：0.3.138）

> **正式发布记录**。候选为 PR #140，合并提交
> `506cb5ff9ff75864d7c3d4884ba344778c7261e7`；2026-12-06 18:36:55 CST 在
> nnG8 激活，`DB_CHECK_OK` → `ACTIVATE_OK`。

## 1. 版本与发布身份

| 项目 | 值 |
|---|---|
| 版本 | `0.3.138-outcome-rotation-split-605160fa` |
| 源码基线 | `506cb5ff9ff75864d7c3d4884ba344778c7261e7`（PR #140 合并提交） |
| 源码 tree | `628e363d34491de8a8a77ff86ff4e889bde40291` |
| 内容 SHA256 | `605160fabef4588cc6dcb2c0ff040c4462691e10cf8c7f46aab795df7683707b` |
| 内容文件数 | 525（backend 352 / deploy 111 / frontend 62；`CONTENT.sha256.json` 自校验 525/525，0 差异） |
| 激活时间 | 2026-12-06 18:36:55 CST；`qp-api` 于同一秒启动 |
| 激活结果 | `DB_CHECK_OK` → `ACTIVATE_OK`；未触发回滚 |
| 生产路径 | `/opt/qp/releases/0.3.138-outcome-rotation-split-605160fa`（`/opt/qp/current`） |
| 发布键 | `production/506cb5ff9ff75864d7c3d4884ba344778c7261e7` |
| 数据库 | Alembic head `0017`，无迁移 |
| 部署前备份 | `/var/lib/qp/backups/qp-pre-0.3.138-20261206T183644.dump`（6,437,395 B；sha256 `87d02c779368e9ba5b5dc09fc1752006f2a6dd1854afcb78c5eb86a04da373ab`；0600 `qp:qp`；`pg_restore --list` 654 行） |
| 上一版 / 回滚目标 | `0.3.137-attribution-significance-50ee93c6`（source `289f96e`，content `50ee93c6`；2026-12-06 18:13:32 CST 激活） |

`RELEASE_BASE` 记录为：
`506cb5ff9ff75864d7c3d4884ba344778c7261e7 + outcome and rotation shadow split content sha256 605160fabef4588cc6dcb2c0ff040c4462691e10cf8c7f46aab795df7683707b`。

## 2. 发布内容

- **PR #140（本版主体）**：E4 技术债拆分，纯移动代码，行为不变：
  - `outcomes.py` 1336 行 → 99 行门面 + `outcome_core.py` 714 +
    `outcome_pending.py` 408 + `outcome_reconcile.py` 255。
  - `rotation_shadow.py` 1291 行 → 173 行门面 + `rotation_shadow_data.py` 361 +
    `rotation_shadow_plan.py` 445 + `rotation_shadow_replay.py` 593。
  - 原模块保留兼容门面，`__all__` 覆盖历史导入面；测试使用的
    `_filter_due`、`_cap_increases`、`RotationShadow*` 模型名仍可访问。
  - `now_cst` 仍经门面调用，`patch.object(rot, "now_cst")` 语义不变。
- 无迁移、无依赖锁文件变更、无定时器变更；前端产物不变
  （`assets/index-CyJnsUBD.js`）。

## 3. 构建与验证

- 在 Windows 检出用 `git archive` 导出精确源码提交 `506cb5f...`；
  `app/frontend` 执行 `npm ci` + `npm run build`，产物 62 个文件。
- 发布包 525 个文件（backend 352 / deploy 111 / frontend 62）；
  `CONTENT.sha256.json` 逐文件自校验 525/525，0 差异；内容 SHA256 与
  `RELEASE_SHA` 一致。
- PR #140 CI：**5/5 success**；合并提交 `506cb5f` 的 main CI：**5/5 success**。
- release venv：`qp-release-venv` 返回 `VENV_OK`；`qp db check` 为 `0017`；
  `qp db upgrade` 为 no-op，head 保持 `0017`。
- 后端全量：698 passed, 44 skipped；定向 143 passed, 2 skipped；
  `ruff check` / `ruff format --check` 通过。

## 4. 激活与健康检查

```bash
sudo /opt/qp/releases/0.3.138-outcome-rotation-split-605160fa/deploy/bin/qp-release-activate \
  --release /opt/qp/releases/0.3.138-outcome-rotation-split-605160fa \
  --previous /opt/qp/releases/0.3.137-attribution-significance-50ee93c6 \
  --health-url http://127.0.0.1:18800/api/health \
  --smoke 'curl -fsS http://127.0.0.1/next/api/health >/dev/null'
```

- 输出：`DB_CHECK_OK` → `ACTIVATE_OK`；切换期间前三次健康轮询因 `qp-api`
  重启未监听而失败，随后恢复，未触发回滚。
- `/api/health`：`status=ok`、`db=true`、`version=0.3.138-outcome-rotation-split-605160fa`。
- `https://150.158.46.28/next/api/health`：同一版本。
- `/next/`：200；主 JS asset `assets/index-CyJnsUBD.js`：200。
- `qp db check`：`0017`；`qp-api` active，MainPID `419859`；
  `systemctl list-units --state=failed`：空。

## 5. 拆分后生产导入验证

在 release venv 中直接导入两个兼容门面：

```text
outcomes_all 40  rotation_all 77
rotation_model True True
outcome_decision True True True
```

- `qp.signals.outcomes` 的 `evaluate_decision` / `evaluate_pending` /
  `reconcile_recorded` 均可访问。
- `qp.signals.rotation_shadow` 的 `RotationShadowAccount` /
  `RotationShadowBar` 模型名均可访问，兼容既有测试和调用方。

## 6. 部署后观察

- 纯重构，无业务逻辑或数据变化；上线门禁仍为 FAIL（0 live allowed）。
- `signal_no_allowed` / `signal_outcomes_stale` 周级告警继续有效。
- 0.3.138 的上一版为 0.3.137；0.3.132 / 0.3.134 / 0.3.135 / 0.3.136 / 0.3.137
  的发布记录均保留。

## 7. 证据位置

- 生产：`/opt/qp/current/{RELEASE_NAME,RELEASE_SHA,RELEASE_BASE,CONTENT.sha256.json}`
- 备份：`/var/lib/qp/backups/qp-pre-0.3.138-20261206T183644.dump`
- 上一版：`/opt/qp/releases/0.3.137-attribution-significance-50ee93c6`
- 发布键：`production/506cb5ff9ff75864d7c3d4884ba344778c7261e7`
- 合并提交：`506cb5ff9ff75864d7c3d4884ba344778c7261e7`（PR #140）
