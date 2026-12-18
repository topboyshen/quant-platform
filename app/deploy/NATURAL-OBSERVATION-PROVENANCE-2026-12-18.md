# 自然观察调度真实性与观察根完整性修复 · 2026-12-18

分支 `fix/natural-observation-provenance-20261218`（基于 `3aaa1a8`，独立 Draft PR；
**未部署生产**）。针对 2026-12-17 生产自然观察真实性问题的确认缺陷与修复。

## 已确认问题（每项先写回归测试并确认失败）

回归测试文件：`app/backend/tests/test_natural_observation_provenance.py`（修复前
5/5 失败）及 `test_dual_engine_job.py` 扩展用例。

1. **手工启动 systemd 服务可冒充自然运行**：`qp-job@.service` 模板对所有调用固定
   `Environment=QP_TRIGGER=timer` 且 `qp job run` 将其传给 `JobContext.trigger`；
   `research.dual_engine` 把 `timer` 映射为 `natural`；`run_observation` 仅按日期/15:00
   后/claim 判定。生产证据：两个 timer 于 2026-12-17 22:50:24 CST 启用，
   `LastTriggerUSec=` 为空；job 49875/49879 是 22:55/22:57 手工 `systemctl start`
   触发（服务 `Environment=QP_TRIGGER=timer`, `InvocationID` 与 timer 无触发关系），
   却记录了 `trigger=natural`。旧 `LastTriggerUSec` 为空复现于 verifier 测试
   `test_systemd_verifier_rejects_manual_service_start_with_timer_env`。
2. **CLI 可绕过调度来源取得自然资格**：`python -m qp.research.dualengine reconcile
   --trigger natural` 在开市日 15:00 后可直接 claim 并被 `evaluate_window` 计为有效自然日。
   旧行为测试 `test_cli_natural_reconcile_is_rejected_without_systemd_scheduler` 复现。
3. **观察根替换可隐藏历史失败**：`evaluate_window(root)` 只读取当前根；把失败根移走并
   在原路径新建根后，旧 claim/失败记录不可见。旧行为测试
   `test_root_swap_cannot_hide_previous_failed_window` 复现。
4. **冻结数据集未绑定冻结任务的调度证据**：双引擎任务只按当日路径存在选择数据集；
   任意手工/CLI 生成的冻结快照只要 `research_window.end` 等于当日即可被当作自然输入。
   缺陷测试 `test_dual_engine_job_rejects_manual_start_and_unverified_freeze_dataset`
   与 `test_freeze_daily_job_requires_schedule_provenance_and_embeds_dataset_evidence`
   覆盖。
5. **观察记录/claim 未携带可验证调度证据**：`parameters` 与 claim 只有
   trigger/executed_at；已验证 provenance 测试确认旧行为没有 provenance 字段。

## 修复内容

- 新增 `qp/research/dualengine/provenance.py`：
  - `verify_systemd_schedule(role)` 读取 systemd 的 timer/service 属性（`Id`、`Unit`、
    `ActiveState`、`Result`、`LastTriggerUSec`、`InvocationID`、
    `ExecMainStartTimestamp`、`Environment`），要求：timer 确实触发（`LastTriggerUSec`
    非空）、触发日与业务日一致且在计划窗口内（freeze 18:15 / dual 18:30，允许
    1 分钟早/15 分钟晚）、服务启动时间与 timer 触发相差 ≤15 秒、服务 `InvocationID`
    与进程 `INVOCATION_ID` 一致、服务环境 `QP_TRIGGER=timer`、`now` 距服务启动在作业
    窗口内（10 分钟）；手工 `systemctl start` 时 `LastTriggerUSec` 为空或服务启动时间
    与上次触发不匹配，必定失败。`require_process_invocation=False` /
    `require_service_active=False` 仅用于双引擎任务核对当日冻结任务的已发生触发。
  - `schedule_provenance_problems` 只接受 `source=systemd`、`verified=true`、角色/单元/
    业务日/时间戳/InvocationID 全部一致且无错误的证据对象，不接受单纯环境变量、
    CLI 参数或时间推断。
  - `verify_natural_dataset_provenance` 校验冻结 manifest `code_version.schedule_provenance`
    的角色 freeze、业务日=dataset window end=当日，并与系统当前 freeze timer 证据的
    `business_day`、`timer_last_trigger`、`service_invocation_id`、`service_exec_start`
    精确一致，绑定同一业务日与同一冻结数据集。
- `run_observation`：natural 必须携带合法 `schedule_provenance`（无则拒绝，不写 claim/
  记录）；claim schema 1.1 内嵌 provenance；observation `parameters.schedule_provenance`
  持久化；`verify_observation` 校验 provenance + claim 一致性，缺失/不匹配/伪造均失败。
- `qp.research.dualengine.cli`：离线 CLI 拒绝 `--trigger natural`（只允许 manual）。
- `qp/jobs/research.py`：
  - `research.freeze_daily` 在生成前验证 freeze timer 调度证据，并把证据写入 frozen
    dataset `code_version.schedule_provenance`；返回前再校验生成/复用的数据集 provenance。
  - `research.dual_engine` 在 timer 触发时验证 dual timer 调度证据，验证 freeze timer
    当日已发生触发且与数据集 provenance 一致，才调用 `run_observation`；任一失败返回
    `schedule_provenance_failed` / `dataset_provenance_failed`，不写 claim/记录。
- **观察根身份与锚点**（`ObservationStore`）：根内写一次 `root_identity.json`（root_id、
  created_at），同父目录 `<root>.anchor.json` 持久锚点；写入/读取/verify 校验二者一致。
  根被替换/移走或原路径新建根时报告 `observation_root_changed` /
  `observation_anchor_missing`；归档根可用 `anchor_path` 参数保留可验证性。允许根条目
  增加 `root_identity.json`。
- 运行模式边界：systemd 模板 `QP_TRIGGER=timer` 仍保留，但不再足以取得 natural 资格；
  timer 证据是必要条件。现有 2026-12-17 旧格式记录（无 provenance/claim 1.0）不被删除或
  改写触发身份：`verify_observations` 将其列入 `warnings` 与
  `legacy_unverified_records`（`legacy_unverified=true`，错误码仍为
  `natural_schedule_provenance_missing` / `natural_claim_provenance_missing`），不阻塞同一
  观察根内新记录的验证；`evaluate_window` 将其排除并在 `legacy_days_ignored` 中展示，
  正式严格窗口从 2026-12-18 开始推断/计数。仅此 2026-12-17 遗留日适用该豁免；
  2026-12-18 及之后任何缺失或不匹配 provenance 的记录仍使 verify 与窗口失败关闭。

## 测试

- 新增 `tests/test_natural_observation_provenance.py`（10 项，含 legacy 兼容与缺失 provenance 回归）与
  `tests/test_dual_engine_job.py` 新用例；更新 `_dual_engine_provenance_support.py`、
  `test_dual_engine_observation.py`、`test_dual_engine_properties.py`、
  `_research_validation_support.py` 以使用合法调度证据夹具。
- 定向套件：`test_natural_observation_provenance.py`、`test_dual_engine_job.py`、
  `test_dual_engine_observation.py`、`test_dual_engine_properties.py` 共 32 项通过；`test_natural_freeze.py` 9 项通过。

## 部署兼容与生产现状

- 合并部署前本修复仅在开发分支；实际发布版本、内容哈希与观察回执由独立发布记录保存。
- 生产 0.3.157 旧代码运行的 2026-12-17 手工验证记录与事故根保留；新版本在现有观察根上
  创建根身份/锚点，不改写旧记录，并按 legacy 警告处理 2026-12-17 遗留日。
- 正式独立自动调度验收从 2026-12-18 开始，由只读独立跟踪器按系统 systemd timer
  `LastTriggerUSec`、journal、数据集哈希、claim/audit 与记录三方一致性独立计数，
  与生产 `evaluate_window` 的严格系统计数分开展示。
