# quant-platform 版本说明（2026-12-06：0.3.129）

> **依据**：生产 release `/opt/qp/releases/0.3.129-outcomes-calendar-95a6d6b4`
> 与 `main` 提交 `721fd0436725c52815658480bc00eb7e952e3f23`（PR #116）。
> 本记录为事后补录；激活脚本 stdout 未保留，时间线来自 release 目录、
> `qp-api` journal 与部署前备份。

## 1. 版本与发布身份

| 项目 | 值 |
|---|---|
| 版本 | `0.3.129-outcomes-calendar-95a6d6b4` |
| 源码基线 | `721fd0436725c52815658480bc00eb7e952e3f23` |
| 内容 SHA256 | `95a6d6b4b7356adf72be2fe7dd35c87997e50a23239b7e4d96ba1e614674872d` |
| 内容文件数 | 494（`CONTENT.sha256.json` 自校验通过） |
| 激活时间 | 2026-12-06 09:17:51 CST（qp-api 停止/重启完成；间接证据） |
| 激活结果 | 间接：`qp-api` 09:17:51 停止，09:17:52 `Uvicorn running`；未保留 `ACTIVATE_OK` stdout |
| 生产路径 | `/opt/qp/releases/0.3.129-outcomes-calendar-95a6d6b4` |
| 发布键 | `production/721fd0436725c52815658480bc00eb7e952e3f23` |
| 数据库 | Alembic head `0017`，无迁移 |
| 部署前备份 | `/var/lib/qp/backups/qp-pre-0.3.129-20261206T091749.dump`（6,407,166 B；sha256 `ad831a4a92b8be9abecc9127e14d6bc092086cd9fbea9c2701bd203eee540822`；0600 `qp:qp`；`pg_restore --list` 654 行） |
| 上一版 / 回滚目标 | `0.3.128-research-compare-report-5b69089f` / `b4675542136199162d837538638d53dabed8f479` |

`RELEASE_BASE` 记录为：
`721fd0436725c52815658480bc00eb7e952e3f23 + outcomes calendar content sha256 95a6d6b4b7356adf72be2fe7dd35c87997e50a23239b7e4d96ba1e614674872d`。

## 2. 发布内容

- **PR #116**：保护收益结果的 price basis 一致性，并把交易日历覆盖状态
  `missing` / `incomplete` / `not_mature` / `ready` 写入 outcomes；
  `rule_shadow` / `shadow` 同步使用该判定。
- 涉及 `qp/signals/outcomes.py`、`rule_shadow.py`、`shadow.py` 与对应测试；
  无迁移、无依赖或定时器变更。
- PR #116 合并时间：2026-12-06 09:14:51 CST。

## 3. 验证

- PR #116 CI：**5/5 success**（backend pytest、frontend build、frontend smoke、
  security and lint、dependency audit）。
- release `CONTENT.sha256.json`：494/494 逐文件自校验，0 差异；内容 SHA256
  与 `RELEASE_SHA` 一致。
- release venv 存在；`qp-api` 在激活窗口内完成停止/启动，服务继续提供
  `127.0.0.1:18800`。

## 4. 时间线与后续

- 2026-12-06 09:15 CST：release 目录与 `CONTENT.sha256.json` 写入完成。
- 2026-12-06 09:17:49 CST：部署前备份完成。
- 2026-12-06 09:17:51 CST：`qp-api` 停止并按新 release 重启。
- 同日 10:34 CST 由 `0.3.130-t21-eod-natural-e5cbf999`（PR #117）接替；
  `.129` 与 `.130` 都是冻结期内 correctness 修复，不改变冻结起点。

## 5. 证据位置

- 生产 release：`/opt/qp/releases/0.3.129-outcomes-calendar-95a6d6b4`
  （`RELEASE_NAME`、`RELEASE_SHA`、`RELEASE_BASE`、`CONTENT.sha256.json`）
- 备份：`/var/lib/qp/backups/qp-pre-0.3.129-20261206T091749.dump`
- 合并提交：`721fd0436725c52815658480bc00eb7e952e3f23`（PR #116）
