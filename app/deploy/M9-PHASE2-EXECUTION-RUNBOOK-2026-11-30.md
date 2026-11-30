# M9 Phase 2 execution-day runbook — 2026-11-30（草案）

> **草案，未授权执行。** 本文档只把执行日的顺序、窗口、命令、验收和回滚写成
> 可操作步骤；Phase 2 仍需观察 10/10、2026-12-09 复核和**逐 unit 的单独授权**。
> 未停止、禁用或删除任何服务或数据。

## 1. 状态与边界

- 观察窗口：2026-11-18 → 2026-12-01；截至 11-30 已完成第 9 日，12-01 为第 10 日。
- 最早 Phase 2 复核：2026-12-09。
- 候选：Packet A（ledger + healthcheck pair）、B（phase2）、D（calendar timer，
  带 compare 监控条件）；Packet E **blocked**（见 §7）；C hold。
- 保留：nng8、QD PG/Redis、research-data/qlib、hermes-fd、mihomo、nginx、
  user timers、cert-renew、notify maintenance。
- 禁止：前缀批量 stop、`docker rm`、数据删除、配置删除、把本文当授权。

## 2. 执行前置门（每次只开一个 packet）

- [ ] 观察窗口已满 10/10，且已过 2026-12-09 复核。
- [ ] 用户对该 unit 给出单独 stop 授权（范围、时间、owner）。
- [ ] 当天重新跑 inventory 与 unit/config archive，核对 sha256 与 member list
      （含 `.d/*.conf`，见 `M9-DECOMMISSION-RUNBOOK.md` §4）。
- [ ] qp health、compare、acceptance、日报、告警均 green；无回滚历史。
- [ ] 记录当前 `/opt/qp/current`、`RELEASE_NAME`、DB head、`systemctl show` 状态。
- [ ] 回滚命令已写在本次记录中；mock 回滚演练记录在案。
- [ ] 任一空白 → 停止，不执行。

## 3. 通用执行顺序

1. 记录 before：unit 状态、enabled、最近一次运行、相关 qp job 最近 3 次。
2. 按 packet 顺序停（A 必须先停 healthcheck timer）。
3. `systemctl is-active` / `is-enabled` 确认目标状态。
4. 等下一个 qp 计划运行，确认成功；检查 health/compare/告警。
5. 记录 after；观察至少 **1 个业务日**再考虑下一个 packet。
6. 任一异常 → 立即按该 packet 的回滚命令恢复，记录并停止后续。

## 4. Packet A — research-ledger（含 healthcheck pair）

- 窗口：业务日 **16:50–17:20**（在 qp ledger 16:40 成功之后、17:40 日报之前）；
  或 **09:45–10:30**（09:40 成功之后）。避开 15:00–16:25、17:40–18:10。
- 顺序：
  ```bash
  sudo systemctl disable --now research-ledger-healthcheck.timer
  systemctl is-active research-ledger-healthcheck.timer   # inactive
  sudo systemctl disable --now research-ledger.service
  systemctl is-active research-ledger.service             # inactive
  ```
- before/after 查询：
  ```bash
  systemctl show research-ledger.service -p ActiveState -p SubState -p UnitFileState -p ActiveEnterTimestamp -p NRestarts
  sudo -u qp psql -X -d qp -Atc "select job_name,status,started_at from ops.job_run where job_name='research.import_ledger' order by started_at desc limit 3"
  ```
- 通过条件：下一轮 `research.import_ledger`（09:40/16:40）`succeeded`；
  ledger 表计数与 §10.1 基线一致；qp health 无新增 warning；无 consumer 报错。
- 回滚：
  ```bash
  sudo systemctl enable --now research-ledger-healthcheck.timer research-ledger.service
  ```
- 监督补偿：停服后每天人工核对最近一次 import 的时间/状态（见 §6）。

## 5. Packet B — research-system-phase2

- 窗口：业务日 **16:50–17:20**（qp phase2 16:45 成功之后）。
- 命令：
  ```bash
  sudo systemctl disable --now research-system-phase2.service
  systemctl is-active research-system-phase2.service   # inactive
  ```
- before/after：`systemctl show ...`；`ops.job_run` 中 `research.import_phase2`
  最近 3 次；phase2 SQLite 表计数与 §10.1 基线一致。
- 通过条件：下一轮 16:45 import `succeeded`；qp health/compare 不变。
- 回滚：`sudo systemctl enable --now research-system-phase2.service`。

## 6. A/B 监督补偿（执行日必须）

qp 只有 `job_consecutive`（连续两次失败）告警，没有“定时器不再运行”告警。
停服后每天人工执行：

```bash
sudo -u qp psql -X -d qp -Atc \
  "select job_name,status,max(started_at) from ops.job_run
   where job_name in ('research.import_ledger','research.import_phase2')
     and started_at > now() - interval '2 days'
   group by 1,2 order by 1,2"
```

预期：两个 job 在各自计划窗口内有 `succeeded`；缺失或失败 → 恢复对应 legacy
unit 并排查。

## 7. Packet D — research-trading-calendar-refresh.timer（带条件）

- 窗口：**06:35–07:30**（legacy 06:20、qp 06:30 成功之后；避开 07:45–08:25）。
- 命令：
  ```bash
  sudo systemctl disable --now research-trading-calendar-refresh.timer
  systemctl is-active research-trading-calendar-refresh.timer   # inactive
  ```
- 通过条件：下一交易日 `market.calendar` 06:30 `succeeded`；
  `market.health` 的 `calendar.qp` ok；`calendar.*` compare 无 mismatch。
- 监控：legacy 日历文件冻结后不再跟随修订；出现 `calendar.*` mismatch →
  立即 `sudo systemctl enable --now research-trading-calendar-refresh.timer`。
- 回滚：同上 enable 命令。

## 8. Packet E — blocked（不执行）

`index_close.legacy_vs_qp` 是 `REQUIRED_COMPARE_ITEMS`，只取 legacy 最近 20 天；
停 E 后约 20 天该项变 `skipped`、`compare.latest` 转 `unknown`。
必须先发版退役/放宽该比较项（方案见
[`M9-PHASE2-INDEX-COMPARE-PREREQ-2026-11-28.md`](M9-PHASE2-INDEX-COMPARE-PREREQ-2026-11-28.md)），
再单独授权停 E。**当前不得执行。**

## 9. 回滚与记录

- 每次执行记录：时间、packet、unit、before/after 状态、qp job 最近运行、
  compare/health、告警、是否回滚、owner。
- 回滚只恢复该 packet 的 unit；不降级数据库；不删除数据。
- 若 qp health/compare 在观察期内回退，先恢复 legacy unit，再排查。

## 10. 明确非授权

本文档不构成 Phase 2 授权；在 2026-12-09 复核和逐 unit 授权之前，只允许
只读核对与文档准备。任何“先停了再补”的请求都应拒绝。
