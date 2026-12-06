# 告警链路设计盲区（2026-11-30 复盘）

> 状态：**已定位、已由用户清除残留；以下 D1/D2 为优化建议，尚未实现。**
> 本次未改 qp 代码或 legacy 脚本；记录供后续优化排期。
>
> 2026-12-06 补充：`notify.outbox` 的三态可见性（确认未送达/回执不明/已送达）
> 已实现，见 [`NOTIFY-DELIVERY-STATES-2026-12-06.md`](NOTIFY-DELIVERY-STATES-2026-12-06.md)。
> 这与 D1/D2 的 legacy 告警单元和陈旧 failed 问题是不同范围。

## 1. 事件与现场

- 2026-11-29 13:11 Telegram 网络故障（`httpx.ConnectError`，polling 重连 attempt 5/10），
  `hermes-telegram-watchdog.service` 失败。
- 其 `OnFailure` 告警单元 `nng8-infra-alert@hermes-telegram-watchdog.service`
  尝试发 Telegram 通知；Telegram 本身不通，脚本 `exit=1`。
- watchdog 随后恢复；自 2026-11-29 13:11 起 journal 记录 **1,576 次成功完成**，
  仅保留最初两条失败行，无新增失败。
- 告警单元再未被触发，`failed` 状态残留；qp `ops.inventory` 持续报
  `unit:user:nng8-infra-alert@hermes-telegram-watchdog.service`
  （alert id 167，2026-11-29 13:20 创建）。
- 2026-11-30 用户执行 `systemctl --user reset-failed ...` 后：
  - qp alert 167 于 **18:00:11** 转为 `resolved`；
  - 系统级与 user 级 `--failed` 均为 **0**；
  - `ops.alert` firing = **0**。

## 2. D1 — 告警与被监控对象共用故障域

**问题**：Telegram 不通时 watchdog 报警，告警单元也通过 Telegram 发送，必然同时失败；
最需要告警时告警发不出去。

**建议**：
- 告警脚本发送失败时落盘暂存（如
  `/home/ubuntu/.local/state/nng8-alerts/pending/<timestamp>-<unit>.json`），
  记录 unit、exit、时间、消息；连通恢复后的下一次运行补发并删除。
- 队列需有上限与去重键（同一 unit + 时间窗只保留一条），文件 0600，不含 token。
- 或者把 legacy 告警接入 qp `notify.outbox`（已有重试/状态），但跨系统耦合需单独评估。

**验收**：断网注入时 pending 文件生成；恢复后补发成功、pending 清空；
不产生重复消息；失败不阻塞 watchdog 主流程。

## 3. D2 — 陈旧 failed 残留无自愈

**问题**：qp 的 `ops.inventory` 把 `nng8-infra-alert@<target>` 当作普通 service 检查；
只要它自身 `failed` 就报 `unit:<scope>:<name>`，即使被告警的 `<target>` 已连续成功。
一次瞬时故障会在仪表盘留下永不消失的假告警。

**代码位置**：
- `app/backend/qp/jobs/inventory.py` `evaluate()`：对 `active_state == "failed"`
  或 `result not in (None, "success")` 的 service 直接生成告警。
- `recovery_evidence()`：只有该 unit 自身恢复才 resolve。

**建议**（按优先级）：
1. 识别 `nng8-infra-alert@<target>.service` 这类告警单元，读取其 `<target>` 的
   当前状态与成功连击；若 `<target>` 已连续成功 ≥N 次（建议 N=10）且最近一次成功
   在 T 分钟内，则将告警单元判定为 **stale/self-healed**：
   - 优先：不生成/自动 resolve `unit:` 告警，detail 标 `reason=stale_alert_unit`；
   - 或：降级为信息项显示"已自愈"，不进入 firing。
2. 成功连击需要数据来源：当前 collector 快照只有 last_start/last_exit；
   可在 `qp-collect` 中增加 `success_streak`（从 journal 统计或轻量状态文件），
   或在 qp 侧按 `legacy_unit` 历史连续 success 计算。
3. **不建议 qp 自动执行 `reset-failed`**：qp 对 legacy 是只读的，自动改状态会破坏
   该边界；只做展示/告警层判定，复位仍由 owner 执行或单独授权。

**验收**：
- 构造"target 连续成功、alert unit failed"的样本，qp 不再报 firing；
- target 仍失败时照常告警；
- 真实 reset-failed 后下一轮扫描 resolve（本次已自然验证）。

## 4. 约束与优先级

- 两项都不改变"qp 不停止/不修改 legacy"的边界；D2 仅改 qp 告警判定。
- 当前处于冻结期，D1/D2 均需单独排期与授权，不在本次发布范围。
- 优先级：**D1 高**（告警可靠性），**D2 中**（降噪/避免假告警）。

## 5. 证据

- qp alert：`ops.alert` id 167（created 2026-11-29 13:20:13，resolved 2026-11-30 18:00:11）。
- 现场：系统/user `systemctl --failed` 均为 0；`ops.alert` firing = 0。
- watchdog journal：2026-11-29 13:11 起 1,576 次成功完成，仅最初两条失败行。
- 代码：`app/backend/qp/jobs/inventory.py`（`evaluate` / `recovery_evidence`）。
