# 通知投递三态可见性（2026-12-06）

> 状态：**只读可见性层，无数据库迁移、无新表/新列、不改发送逻辑**。
> 运维页把 `notify.outbox` 从单一 `failed` 拆成
> **确认未送达 / 回执不明 / 已送达**，并保留每次 `delivery_attempt` 原始记录。
> 12 月 7 日的自然回执出来后再决定是否需要改发送逻辑。

## 1. 目的

Telegram 不可用时，原页面只能看到 `failed` 计数，无法区分：

- 发送请求确定没有到达 Telegram（可以安全重试/补发）；
- 请求可能已经到达，但回执丢失（不能自动重发，否则可能重复）；
- Telegram 已接受并返回 `message_id`（已送达）。

本 PR 只做展示和查询，不修改 `notify.send` 的重试/发送行为。既有的
`failed:delivery_unknown` 不自动重发规则保持不变。

## 2. 三态定义

分类只看现有 `outbox` 和 `delivery_attempt` 证据：

| 状态 | 判定 | 自动重发 |
|---|---|---|
| `delivered` 已送达 | outbox `sent`，或任一 live attempt `ok=true` 且有 `message_id` | 不适用 |
| `receipt_unknown` 回执不明 | `delivery_unknown`、发送进程中断的 `sending`、旧记录的 network/5xx 歧义 | **永不自动重发** |
| `confirmed_not_delivered` 确认未送达 | 请求发出前已确认失败（如连接失败耗尽预算）或永久 4xx；且没有歧义/成功尝试 | 终止，不自动重试 |
| `pending` 待发送 | 仍可发送或等待重试预算 | 按 `notify.send` 现有预算 |
| `shadowed` 影子 | 非 live 行，按设计不发送 | 不适用 |
| `unknown` 未知 | 没有足够尝试/结果证据 | 人工核对 |

`receipt_unknown` 的 `retry_policy` 固定为
`never_auto_resend_unknown_receipt`；`auto_retry_allowed=false`。

旧 attempt 的判定与现有发送保护一致：没有 `send_job_run_id` 且错误为
`network_error` / `bad_response` / 5xx，视为可能已到达（回执不明）；
新 attempt 带 `send_job_run_id` 的请求前失败才是确认未送达。

## 3. 页面与接口

### 3.1 运维页

`app/frontend/src/views/Ops.vue` 新增「通知投递状态」卡片：

- 顶部标签显示三类状态计数（另含待发送/影子）；
- 表格逐行显示通知、去向、尝试次数、最近结果、回执；
- 展开任意行可看到原始 `delivery_attempt`：时间、模式、成功/失败/不明、
  错误码、`message_id`、原始 detail；
- 回执不明行明确提示「恢复后不会自动重发」。

### 3.2 API

- `GET /api/ops/deliveries?limit=50&state=receipt_unknown`
  - 返回 `counts` 和 `rows`；
  - 每行含 `delivery_state`、`state_label`、`state_reason`、
    `retry_policy`、`auto_retry_allowed`、`attempts`（原始尝试）；
  - `state` 可选，非法值返回 422。
- `GET /api/ops/health`
  - `outbox.states` 增加同样的状态计数；
  - 原有 `pending/shadowed/sent/failed` 计数保留，旧客户端不受影响。

计数覆盖最近 500 条 outbox；`window.scanned` 会标明扫描范围。

## 4. 验收

测试位于 `app/backend/tests/test_delivery_state.py`：

1. **Telegram 不可用仍可见**：live 日报行连续两次连接失败（预算 2 次）后
   `confirmed_not_delivered`，2 条原始 attempt 都是 `ok=false`，
   `ops.alert` 为 firing；`/api/ops/deliveries` 和 `/api/ops/health` 仍返回
   该故障状态和尝试次数。
2. **回执不明不自动重发**：模拟 Telegram 已接收但回执丢失
   （`delivery_unknown`），行状态为 `receipt_unknown`，attempt `ok=null`。
   恢复后再次运行 `notify.send` 不会选中该行：attempt 仍为 1 条、状态仍为
   `failed`、页面/API 仍显示 `receipt_unknown`。
3. **三态区分**：同一批数据中 `delivered`、`receipt_unknown`、
   `confirmed_not_delivered` 计数和标签正确，原始 attempt 的 error /
   `message_id` / status_code 均保留。
4. **待重试不误报**：可重试的请求前失败仍为 `pending`，不会提前显示确认未送达。

## 5. 边界

- 不改 `notify.send`、`TelegramSender`、重试预算或发送时点；
- 不写入/清理 outbox、attempt 或 alert；
- 无 Alembic 迁移，无新表/新列；
- 运维页之外的面板不新增依赖；旧 API 字段保持兼容；
- `ALERTING-GAPS-2026-11-30.md` 的 D1/D2（legacy 告警单元/陈旧 failed）
  是独立问题，不在本 PR 内。

## 6. 验证

- `tests/test_delivery_state.py`：6 passed，模块覆盖率 98%；
- 相关后端回归：`test_notify_live.py`、`test_m1.py`、`test_m2.py`、
  `test_m7_overview.py`、`test_m4_acceptance.py` 通过；
- 前端：`npm run lint`、`npm run build`、`npm run test`（99 passed）通过；
- 官方全量后端入口（本 PR 提交快照，2026-12-06）：**727 passed**。

## 7. 后续

- 等 2026-12-07 的自然回执，确认 `receipt_unknown` 与真实到达情况是否一致；
- 若需要补发确认未送达的日报，另行设计幂等键和人工确认流程；
- 若 `receipt_unknown` 频繁出现，再评估发送层是否需要更细的回执证据。
