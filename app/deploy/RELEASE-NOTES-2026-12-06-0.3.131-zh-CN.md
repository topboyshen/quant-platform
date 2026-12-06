# quant-platform 版本说明（2026-12-06：0.3.131）

> **依据**：`main` 提交 `4df1cdb40fa1f5f8217bc92c296b71b8024c0243`（PR #122 合并提交）。
> 本次有直接生产部署；生产主机 `VM-0-3-ubuntu`，入口 `/next/`。

## 1. 版本与发布身份

| 项目 | 值 |
|---|---|
| 版本 | `0.3.131-retired-unit-alerts-da89860b` |
| 源码基线 | `4df1cdb40fa1f5f8217bc92c296b71b8024c0243` |
| 内容 SHA256 | `da89860bdc6bea10ef320a8e13324dd8d7c4d2852cfccd10e75edcffd49dc160` |
| 内容文件数 | 495（`CONTENT.sha256.json` 自校验通过） |
| 激活时间 | 2026-12-06 13:07:14 CST |
| 激活结果 | `DB_CHECK_OK` → `ACTIVATE_OK` |
| 生产路径 | `/opt/qp/releases/0.3.131-retired-unit-alerts-da89860b`（`/opt/qp/current`） |
| 发布键 | `production/4df1cdb40fa1f5f8217bc92c296b71b8024c0243` |
| 数据库 | Alembic head `0017`，无迁移 |
| 部署前备份 | `/var/lib/qp/backups/qp-20261206T130643.dump`（6,417,916 B；sha256 `1c5b3b5a177834a272243c04ac4df6c45572565206605679ca900fef812a00be`；0600 `qp:qp`；`pg_restore --list` 654 行） |
| 上一版 / 回滚目标 | `0.3.130-t21-eod-natural-e5cbf999` / `4e7b7a2558011eadda76a03fc4052e61583bb663` |

`RELEASE_BASE` 记录为：
`4df1cdb40fa1f5f8217bc92c296b71b8024c0243 + retired unit alerts content sha256 da89860bdc6bea10ef320a8e13324dd8d7c4d2852cfccd10e75edcffd49dc160`。

## 2. 发布内容

- **PR #122**：新增 `RETIRED_UNITS` 机制，已退役 legacy unit 不再产生新告警；
  已有告警在 unit 从 collector 快照消失后也会自动 resolve；`legacy.units_failed`
  和 `/api/dash/services` 的 attention 均排除退役 unit；`/api/ops/units` 增加
  `retired` 标记。首条为 `system:research-trading-calendar-refresh.service`。
- **PR #121**：新增 `.github/dependabot.yml`，忽略已退役的 `web/qd-frontend`
  依赖更新；Dependabot alert 仍由依赖图独立产生。
- **PR #120**：legacy `web/qd-frontend` 的 terser 5.48.0 → 5.51.4（仅 pnpm-lock）。
- **PR #119**：frontend 开发工具链安全升级：glob 14.0.6、minimatch 11.0.10、
  cross-spawn 7.1.2；`npm audit` 与生产依赖审计均为 0。
- **PR #118**：当前状态文档刷新到 0.3.130（随本 release bundle 部署）。
- 无迁移、无依赖锁文件变更、无定时器变更。

## 3. 构建与验证

- 在 WSL 独立检出精确 SHA `4df1cdb40fa1f5f8217bc92c296b71b8024c0243`，
  用 `git archive` 构建；`app/frontend` 执行 `npm ci` + `npm run build`。
- 发布包 495 个文件（backend 335 / deploy 98 / frontend 62）；
  `CONTENT.sha256.json` 逐文件自校验 495/495，0 差异；内容 SHA256 与
  `RELEASE_SHA` 一致。
- PR #122 CI：**5/5 success**（backend pytest、frontend build、frontend smoke、
  security and lint、dependency audit）。
- release venv：`qp-release-venv` 返回 `VENV_OK`；`qp db check` 为 `0017`。
- `RETIRED_UNITS` 在 release venv 中可导入，
  `is_retired_unit("system", "research-trading-calendar-refresh.service")` 为 `True`。

## 4. 激活与健康检查

```bash
sudo /opt/qp/releases/0.3.131-retired-unit-alerts-da89860b/deploy/bin/qp-release-activate \
  --release /opt/qp/releases/0.3.131-retired-unit-alerts-da89860b \
  --previous /opt/qp/releases/0.3.130-t21-eod-natural-e5cbf999 \
  --health-url http://127.0.0.1:18800/api/health \
  --smoke 'curl -fsS http://127.0.0.1/next/api/health >/dev/null'
```

- 输出：`DB_CHECK_OK` → `ACTIVATE_OK`。
- `/api/health`：`status=ok`、`db=true`、`version=0.3.131-...`。
- `https://150.158.46.28/next/api/health`：同一版本。
- `/next/`：200；主 JS asset：200。
- `qp db check`：`0017`。
- 服务页不再显示 `research-trading-calendar-refresh.service`。
- `unit:system:research-trading-calendar-refresh.service` 保持 `resolved`。

## 5. 部署后观察

- `market:health:calendar.qp` 仍为 `warning`：日历覆盖到 2026-12-31，
  距离 30 天阈值还差 2027 年数据；这是预期告警，退役 legacy timer 不会消除。
- legacy `trading_calendar.json` 已冻结：`generated_at=2026-12-01T06:20:00+08:00`，
  `max_date=2026-12-31`；若出现 `calendar.*` compare mismatch，按 M9 Packet D
  重新启用 `research-trading-calendar-refresh.timer`。
- 下一个自然验收样本：2026-12-07 17:50 CST。

## 6. 证据位置

- 生产：`/opt/qp/current/{RELEASE_NAME,RELEASE_SHA,RELEASE_BASE,CONTENT.sha256.json}`
- 备份：`/var/lib/qp/backups/qp-20261206T130643.dump`
- 上一版：`/opt/qp/releases/0.3.130-t21-eod-natural-e5cbf999`
- 发布键：`production/4df1cdb40fa1f5f8217bc92c296b71b8024c0243`
