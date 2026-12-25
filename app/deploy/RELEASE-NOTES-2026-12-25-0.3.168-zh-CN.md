# nnG8 测试发布 0.3.168

2026-12-25 10:53（北京时间）完成切换。此页记录发布时点。查询机器上正在运行的版本时，核对 `/opt/qp/current` 指向、发布清单和健康接口。

| 项目 | 激活结果 |
|---|---|
| 发布目录名 | `0.3.168-test-completion-c53128881faf` |
| 源码 | [PR #219](https://github.com/topboyshen/quant-platform/pull/219) 合并到 [41d33ec9](https://github.com/topboyshen/quant-platform/commit/41d33ec94045af769b07a7d5c6c0ba78c76f0c8b) |
| 内容核对 | 634 个清单文件全部匹配，内容 SHA-256 为 `c53128881faf9cf8d7ca998b2cf3e4dd838ea7e65754cff881c92bbc139d5edb` |
| 运行状态 | API 健康，数据库连接正常，Alembic 当前版本和目标均为 `0022` |
| 保留版本 | `0.3.167-review-remediation-24d462ab5502`，另保留原系统恢复脚本与切换前数据库备份 |

## 变更和验证

[12 月 23 日复评](REVIEW-2026-12-23.md)记录了当时的 0.3.166 基线。[PR #218](https://github.com/topboyshen/quant-platform/pull/218) 合入前一轮修复。此次发布涵盖规则影子回放隔离、结算入场一致性、研究首页首跑判定、统计证据与恢复脚本检查。

[PR 检查](https://github.com/topboyshen/quant-platform/actions/runs/51711332301)五项通过。首次切换后的附加检查缺少 `QP_APP_DIR`，触发回退。补齐环境变量后重新激活并核验通过。

## 只读复核

在 nnG8 上核对发布路径、来源、内容摘要和 API 返回的版本。

```bash
readlink -f /opt/qp/current
cat /opt/qp/current/RELEASE_NAME /opt/qp/current/RELEASE_BASE /opt/qp/current/RELEASE_SHA
curl -fsS http://127.0.0.1:18800/api/health
```

[发布切换](RELEASE-ACTIVATION.md)会回退应用代码和虚拟环境。系统恢复脚本要单独核对，数据库恢复按[备份与恢复手册](BACKUP-RESTORE-RUNBOOK.md)处理。

## 后续观察

发布时规则影子和双引擎各覆盖 2/10 个交易日，规则影子没有新增样本。按[自然观察规则](NATURAL-OBSERVATION-PROVENANCE-2026-12-18.md)继续累计。季度恢复演练保留独立的运行记录。工程验收不授予实盘权限。
