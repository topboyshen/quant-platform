# quant-platform 版本说明（2026-12-06：0.3.132）

> **正式发布记录**。候选为 PR #127，合并提交
> `3842b30523a32649211af56aba14ae613963c46d`；2026-12-06 15:27:03 CST 在
> nnG8 激活，`DB_CHECK_OK` → `ACTIVATE_OK`。本文以实际部署回执、备份和内容
> 清单记录。

## 1. 版本与发布身份

| 项目 | 值 |
|---|---|
| 版本 | `0.3.132-attribution-freshness-ed5c76f3` |
| 源码基线 | `3842b30523a32649211af56aba14ae613963c46d`（PR #127 合并提交） |
| 源码 tree | `0e5217dcd28233f84657a83935e0535375cc4dc7` |
| 内容 SHA256 | `ed5c76f379cbcff7a2b06cfa0096d342f61c976db24bc379709cb2f9e9b41012` |
| 内容文件数 | 501（backend 338 / deploy 101 / frontend 62；`CONTENT.sha256.json` 自校验 501/501，0 差异） |
| 激活时间 | 2026-12-06 15:27:03 CST；`qp-api` 于同一秒启动 |
| 激活结果 | `DB_CHECK_OK` → `ACTIVATE_OK`；未触发回滚 |
| 生产路径 | `/opt/qp/releases/0.3.132-attribution-freshness-ed5c76f3`（`/opt/qp/current`） |
| 发布键 | `production/3842b30523a32649211af56aba14ae613963c46d` |
| 数据库 | Alembic head `0017`，无迁移 |
| 部署前备份 | `/var/lib/qp/backups/qp-pre-0.3.132-20261206T152644.dump`（6,424,223 B；sha256 `17d108842cf9ad446ad031bda2c4cd852d99ed23d9cfc9d7be295fb209417953`；0600 `qp:qp`；`pg_restore --list` 654 行） |
| 上一版 / 回滚目标 | `0.3.131-retired-unit-alerts-da89860b`（source `4df1cdb40fa1f5f8217bc92c296b71b8024c0243`，content `da89860bdc6bea10ef320a8e13324dd8d7c4d2852cfccd10e75edcffd49dc160`） |

`RELEASE_BASE` 记录为：
`3842b30523a32649211af56aba14ae613963c46d + weekly attribution baseline and freshness content sha256 ed5c76f379cbcff7a2b06cfa0096d342f61c976db24bc379709cb2f9e9b41012`。

## 2. 发布内容

- **PR #127（本版主体）**：周报归因按收益角色拆分。`signals.attribution` 新增
  `baseline`（未触发/数据失败）、`counterfactual`（风控拦截）、`executable`
  （获准）、`unclassified`（状态不完整）收益块，与 `eligible` / `confirmed`
  分开；新增 `freshness`（数据截至、`stale_days`、14 天阈值、最新决策/结果日期、
  其后新增决策数）和 `outcome_stale` 警告；周报文本、JSON payload、CLI markdown
  同步展示。
- **PR #126**：新增只读 ETF 公司行为主数据演练（`qp research
  etf-master-rehearsal`、研究模块、回归测试与 fixture、部署说明）。该功能只读，
  不写主数据或评分运行。
- **PR #123–#125**：补齐 0.3.131 / 0.3.130 / 0.3.129 发布记录，更新退役路线图
  与冻结基线文档（随 bundle 部署）。
- 无迁移、无依赖锁文件变更、无定时器变更。

## 3. 构建与验证

- 在 Windows 检出用 `git archive` 导出精确源码提交 `3842b305...`；
  `app/frontend` 执行 `npm ci` + `npm run build`，产物 62 个文件。
- 发布包 501 个文件（backend 338 / deploy 101 / frontend 62）；
  `CONTENT.sha256.json` 逐文件自校验 501/501，0 差异；内容 SHA256 与
  `RELEASE_SHA` 一致。
- PR #127 CI：**5/5 success**（backend pytest、frontend build、frontend smoke、
  security and lint、dependency audit）；合并后 main CI 同为 **5/5 success**。
- release venv：`qp-release-venv` 返回 `VENV_OK`；`qp db check` 为 `0017`；
  `qp db upgrade` 为 no-op，head 保持 `0017`。

## 4. 激活与健康检查

```bash
sudo /opt/qp/releases/0.3.132-attribution-freshness-ed5c76f3/deploy/bin/qp-release-activate \
  --release /opt/qp/releases/0.3.132-attribution-freshness-ed5c76f3 \
  --previous /opt/qp/releases/0.3.131-retired-unit-alerts-da89860b \
  --health-url http://127.0.0.1:18800/api/health \
  --smoke 'curl -fsS http://127.0.0.1/next/api/health >/dev/null'
```

- 输出：`DB_CHECK_OK` → `ACTIVATE_OK`；切换期间前三次健康轮询因 `qp-api`
  重启未监听而失败，随后恢复，未触发回滚。
- `/api/health`：`status=ok`、`db=true`、`version=0.3.132-attribution-freshness-ed5c76f3`。
- `https://150.158.46.28/next/api/health`：同一版本。
- `/next/`：200；主 JS asset `assets/index-Dx14oVdR.js`：200。
- `qp db check`：`0017`；`qp-api` active，MainPID `312117`，
  启动时间 2026-12-06 15:27:03 CST。
- `systemctl list-units --state=failed`：空。

## 5. 新功能生产核对

以 release venv 只读执行 `qp chain attribution --horizon 20`：

- `freshness.status=stale`，`data_through=2026-11-13`，`stale_days=23`，
  `decisions_after_last_outcome=1400`；警告含 `outcome_stale`。
- 角色拆分：`overall=360`、`baseline=355`、`counterfactual=0`、
  `executable=1`、`eligible=1`、`unclassified=4`。
- 这与预期一致：记录链模式下 outcome 只采集 allowed 决策，8 月以来没有新的
  allowed 信号，因此结果表停在 11 月；周报从下周一 08:30 起会显式提示数据
  滞后，不再把研究基线平均值当成策略收益。

## 6. 部署后观察

- `qp-signals-attribution.timer` 下次运行：2026-12-07 08:30 CST；将按新拆分
  输出周报。
- `qp-signals-outcomes.timer` 仍为每个交易日 16:10 CST；在出现 allowed 信号前
  `checked` 预计保持 0。
- 本次发布未改动交易日历、行情采集或相关定时器；日历覆盖告警沿用既有观察项。

## 7. 证据位置

- 生产：`/opt/qp/current/{RELEASE_NAME,RELEASE_SHA,RELEASE_BASE,CONTENT.sha256.json}`
- 备份：`/var/lib/qp/backups/qp-pre-0.3.132-20261206T152644.dump`
- 上一版：`/opt/qp/releases/0.3.131-retired-unit-alerts-da89860b`
- 发布键：`production/3842b30523a32649211af56aba14ae613963c46d`
- 合并提交：`3842b30523a32649211af56aba14ae613963c46d`（PR #127）
