# Type=oneshot 调度证据修复与新观察窗口 · 2026-12-18

## 1. 生产失败回执（保留原样）

2026-12-18 部署 `0.3.158-research-trust-f4b790e3ad6f` 后，首次自动观察在 18:15/18:30 失败：

- `research.freeze_daily` job 51996（18:15:01–18:15:02，timer 触发）：
  `error=schedule_provenance_failed`，调度证据仅一条错误
  `service_not_active`：`service ActiveState is 'activating'`；timer
  `LastTriggerUSec=2026-12-18T18:15:01+08:00`、服务启动时间 `18:15:01`、
  `service_invocation_id=d32649aa44ea45ce8afe725d67770893`、`QP_TRIGGER=timer`
  均匹配。
- `research.dual_engine` job 52024（18:30:02，timer 触发）：
  `error=dataset_not_configured`（冻结任务失败导致 2026-12-18 数据集缺失的连带结果）。
- 严格独立跟踪器记录 `2026-12-18` 失败、0/10：见
  `.mirasim/observation-tracker/ledger.jsonl`（原失败记录保留）；告警 295/296 为
  这两个失败服务的 firing 记录。未生成 2026-12-18 数据集、claim 或观察记录，
  观察根 `/var/lib/qp/dual-engine` 与 legacy 2026-12-17 证据未改写。

## 2. 根因与修复

`qp-job@.service` 为 `Type=oneshot`。systemd 在 `ExecStart` 正在执行期间将服务
`ActiveState` 报告为 `activating`（成功完成后才转为 `inactive/dead`），而
`verify_systemd_schedule` 此前严格要求 `ActiveState == "active"`，真实自动运行
因此必然失败。

修复 `qp/research/dualengine/provenance.py`：

- 服务运行态校验接受 `ActiveState in {"active", "activating"}`（仅对执行中的
  service 状态）；`inactive`、`failed`、`deactivating`、`dead` 等仍拒绝。
- timer 仍要求 `ActiveState == "active"`；timer 触发时间、服务启动对时（≤15 秒）、
  `InvocationID`/`INVOCATION_ID`、`QP_TRIGGER=timer`、业务日、计划窗口与新鲜度校验
  均保持不变。
- 回归测试：先新增
  `test_systemd_verifier_accepts_oneshot_activating_service_state`（修复前失败确认
  复现），修复后 `test_natural_observation_provenance.py` +
  `test_dual_engine_job.py` + `test_dual_engine_observation.py` +
  `test_dual_engine_properties.py` 共 **33 passed**；ruff check/format 通过。
- 使用生产实际 systemd 属性只读验证：将服务状态设为真实运行态 `activating` 时，
  freeze（18:15:02）、dual（18:30:02）以及 dual 对 freeze 的跨作业证据检查均
  `verified=true, errors=[]`（实际 timer 触发时间、服务启动时间、InvocationID、
  Environment 均匹配）。

## 3. 新观察窗口

- 原 2026-12-18 起的窗口已按失败关闭处理，失败 ledger/day 记录与告警作为历史证据
  保留，不补采、不回填、不手工触发、不改写历史。
- 新正式观察窗口自下一个交易日 **2026-12-21（周一）** 开始；生产环境
  `QP_DUAL_ENGINE_WINDOW_START=2026-12-21`，独立只读跟踪器窗口起点同步为
  `2026-12-21` 并保留原 2026-12-18 失败 ledger 行。
- 观察根继续使用 `/var/lib/qp/dual-engine`，旧 2026-12-17 legacy 记录作为 warning
  保留且不计入严格窗口；首次自然运行（2026-12-21 18:15/18:30）将创建根身份/锚点。
- 预期第 10 个交易日为 2027-01-04（以 `market.trading_day` 实际开市日为准）。
