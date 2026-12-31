# M7 前端部署与逐页验收 Runbook

前端使用静态产物。交易决策和模拟账户需要主 API、[研究只读服务与报告目录](RESEARCH-LIBRARY.md)。验收时保留原定时任务和账本，使用隔离测试库验证登录、跳转与事件明细。

## 1. 构建（本地或 CI，不在 nnG8 上构建）

```bash
cd app/frontend
npm ci
npm run build          # vue-tsc --noEmit && vite build
ls dist                # index.html + assets/
```

产物只包含 `index.html` 与 `assets/*`；不生成 sourcemap，不包含任何密钥。

## 2. 发布布局

nginx 的 `/next/` 与 `/next/assets/` 都指向 `/opt/qp/current/frontend/`
（见 `app/deploy/nginx/qp-next-locations.conf`）。因此前端随 release 一起切换：

```bash
REL=/opt/qp/releases/<新版本>
# 1) 后端 release 按既有流程准备（backend/venv/deploy 等）
# 2) 用新构建替换 frontend（保留旧目录做回滚）
sudo mv "$REL/frontend" "$REL/frontend.prev.$(date +%Y%m%dT%H%M%S)"
sudo install -d -o root -g root -m 0755 "$REL/frontend"
sudo rsync -a --delete dist/ "$REL/frontend/"
# 3) 原子切换
sudo ln -sfn "$REL" /opt/qp/current.tmp && sudo mv -T /opt/qp/current.tmp /opt/qp/current
```

nginx 无需 reload（alias 跟随 `current`）；`index.html` 为 `no-cache`，`assets/*` 为
`immutable`，新构建的文件名带 hash，不会命中旧缓存。

## 3. 上线自检

```bash
curl -fsS -o /dev/null -w '%{http_code}\n' https://<host>/next/            # 200
curl -fsS -o /dev/null -w '%{http_code}\n' https://<host>/next/api/health # 200
```

未登录时跳转 `/next/login`，登录后恢复原路径和查询参数。从 `/next/` 进入交易决策。在 320、390 像素宽度下检查四个主入口都能直接点击。刷新任意子路由应正常加载。

## 4. 逐页验收清单

| # | 页面 | 路径 | 验收点 |
|---|---|---|---|
| A | 交易决策 | `/next/research/decision` | 资金、信号、退出提醒和异常可见，展开历史研究后才读取目录 |
| B | 模拟账户 | `/next/research/ledger` | 持仓、净盈亏、回撤和逐笔记录，`#expenses` 定位试算并列两种扣费结果 |
| C | 研究 | `/next/research/results` | 13 个阶段的报告、历史组合和本机文件 |
| D | 更多 | `/next/more` | 默认 6 个分类，键盘与触屏可展开 35 个入口。旧称与报告标题可搜，清空搜索后分类收起 |
| 1 | 系统总览 | `/next/overview` | 业务日、交易时段、版本、待处理事项、数据质量和投递回执 |
| 2 | 行情 · 健康 | `/next/market` | 与既有 M3 页面一致 |
| 3 | 行情 · 证券 | `/next/market/instruments` | 搜索/筛选 |
| 4 | 行情 · 日历 | `/next/market/calendar` | 三来源日历 |
| 5 | 行情 · 指数收盘 | `/next/market/index-close` | 曲线/表格 |
| 6 | 行情 · 覆盖 | `/next/market/coverage` | 覆盖率 |
| 7 | 行情 · 导入 | `/next/market/imports` | 导入对账 |
| 8 | 研究 · 回测 | `/next/research` | 列表 + 详情抽屉 |
| 9 | 研究 · ETF 评分 | `/next/research/etf-score` | 20 日与 5 日评分快照切换 |
| 10 | 研究 · AI | `/next/research/ai` | 任务/对话 + 消息 |
| 11 | 研究 · 项目 | `/next/research/projects` | 项目/分支 |
| 12 | 信号 · 运行 | `/next/signals` | 运行 + 决策 |
| 13 | 信号 · 趋势 | `/next/signals/trends` | 日期查询 |
| 14 | 信号 · 结果 | `/next/signals/outcomes` | 收益/超额 |
| 15 | 信号 · 策略对比 | `/next/signals/strategy` | 20 日归因分组、样本门槛与基线筛选 |
| 16 | 历史档案 · 报告中心 | `/next/reports` | 筛选历史报告，查看正文和来源 |
| 17 | 历史档案 · 投递与回执 | `/next/reports/deliveries` | 历史发送与回执分列，当日回执见 `/next/overview` |
| 18 | 运维 | `/next/ops` 等 8 页 | 既有 M2 页面 |
| 19 | 设置 | `/next/settings` | 账号/平台 |

每页检查：真实数据、空态、错误态（可临时断网或改 API 路径验证）、无敏感值。

## 5. 回滚

1. `/opt/qp/current` 切回上一版本（前端随 release 一起回滚）。
2. 或仅恢复 `frontend.prev.*` 目录后重指 `current`。
3. 前端无状态，无需数据回滚；nginx 配置未变。

## 6. 安全

- 只上传 `dist/` 静态文件；不部署 `node_modules`、源码、sourcemap。
- 前端不存 token；会话 cookie 为 HttpOnly/Secure/SameSite=Lax，路径 `/next/`。
- 不展示 Telegram token、chat_id、HMAC/DSN 等敏感值。

## 7. 变更控制

- 前端发布与后端 release 同批授权；避开 07:45–08:25、15:00–16:25、21:40–23:15。
- 页面逐页验收；任何一页不通过只回滚该页所属批次，不阻塞其他页。
