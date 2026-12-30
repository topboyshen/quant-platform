# 持续双引擎自然对账 · 2026-12-16

本记录对应分支 `feat/continuous-dual-engine-reconciliation-20261216`，起点为最新
`main` 合并提交 `8fba0e1b76c937794da565502d61bdb0511965ec`（PR #202 实验管理阶段）。
范围是把已有的 **Python 研究引擎 vs DuckDB SQL 独立引擎** 的 C3 T+20 / C13 对账，
落实为可持续记录、可验证、失败关闭的 10 个交易日自然观察机制；不改冻结研究证据、
旧结果、生产数据库、生产定时器、部署或实盘开关，不补算/不伪造自然交易日。

## 2026-12-30 原观察窗口的引擎版本

原窗口覆盖上海时间 2026-12-23 至 2027-01-06，仍需 10 个不同的自然交易日。
12 月 26 日的类型修复改了 7 个模块，因而主分支开发版的文件摘要已经变化。
保留开发版的类型修复和 C13 空结果检查。对原窗口，随包提供
`qp/research/dualengine/validation_20261223/`，内容逐文件取自
`0c52205e187e2c70b840db209716c4d2ab05318f:app/backend/qp/research/validation/`。
这 19 个文件按原始字节保存，勿对其自动改写或格式化。

- 原窗口的自然任务使用该版本运行 C3 和 C13 的 Python 与 DuckDB 两套实现。
  写入和读取报告均使用对应版本核对证据。单独核对一天时也要检查原指纹。
- 按 v1 协议以 `qp/research/validation/<文件名>` 为逻辑键，逐一计算实际文件的 SHA-256，
  加上 `qp/signals/return_convention.py`、收益口径版本和 `research/` 的四个脚本摘要。
  对原 JSON 规范化结果计算 SHA-256，必须等于
  `16192f48780c9b8a25e4ec11fdcee4ac43959e5f0ec97a1e1260c4b8a52809e8`。
  这个常量只用于比对。缺文件、摘要不符或执行模块来源异常时，在登记当日尝试前停止。
- 每日检查器无参数调用 `engine_fingerprint()` 时始终核对原窗口。
  任务写入方显式提供数据截止日和触发方式。手动研究和窗口以外的自然任务使用
  `qp.research.validation`。窗口不会自动延长，手动记录不会计入自然天数。
- 在仓库的 `app/backend` 目录运行
  `python -m pytest -q --run-assets tests/test_observation_engine_binding.py`
  可用合成数据检查日期边界、实际执行来源、异常中止和档案一致性。
  线上仍按既定时间运行，保留原记录和身份锚，不补跑、不改写旧指纹。

以下为 12 月 16 日的初始设计记录。

## 1. 目标与边界

原改造缺口为「尚缺方案要求的至少 10 个交易日双引擎自然对账」。本阶段提供：

- 每日在**真实自然交易日**对同一份已验证冻结数据同时运行 Python 与 DuckDB 两套
  独立引擎（C3 T+20、C13 同池/宽池/基准），各自生成逐事件/逐调仓差异报告；
- 每次观察作为写一次不可变快照归档，绑定冻结数据集哈希、报告哈希、引擎源码指纹、
  执行时间、触发方式（natural/manual）与状态；
- 按统一三态交易日历跟踪从起始日开始的**前 10 个显式开市交易日**：
  仅当每个交易日都存在且仅存在一条“自然触发 + 收盘后执行 + 两引擎均 accepted +
  零未解释差异 + 引擎指纹与数据集窗口一致”的观察时，窗口才算 `complete`；
- 任何缺失、失败、人工替代、重复、篡改、日历未知、引擎版本漂移或数据窗口漂移
  都会使窗口 `failed` 或保持 `pending`，绝不伪报完成。

本阶段**没有**安装/启用生产定时器，没有创建或回填任何“自然”证据；真实 10 个自然
交易日的完成仍需要部署后由上游每个交易日产出截至当日收盘的冻结数据集并由定时任务
逐日自然运行。CLI/API 中用于测试的 `now` 注入仅用于合成验证，不代表真实自然观察。

## 2. 观测记录与不可变存储

新增 `app/backend/qp/research/dualengine/`：

- `errors.py`：`DualEngineError`、`DualEngineInputError`、`ObservationConflictError`、
  `ObservationIntegrityError`。
- `common.py`：严格 JSON（拒绝 NaN/Infinity）、带时区时间/日期校验、三态显式日历
  `ExplicitCalendar`/生产 `SessionCalendar`、冻结日历适配 `calendar_from_dataset`、
  以及 `engine_fingerprint()`：对 `qp/research/validation/*.py`、
  `qp/signals/return_convention.py` 与 `engine_version_hashes()`（旧研究脚本）逐文件
  SHA-256，并生成 `fingerprint_sha256`。
- `store.py`：`ObservationStore` 以 `ExperimentStore` 为底层写一次快照（目录权限
  0444/0555、`audit.jsonl` 追加审计、文件哈希校验），并解析/校验观察参数、报告、
  自然日 claim 与完整清单。
- `runner.py`：`run_observation(dataset, root=..., trigger="natural"|"manual",
  observed_on=..., calendar=..., now=...)`。
- `window.py`：`evaluate_window(root, calendar=..., start=..., as_of=...)`。
- `cli.py`/`__main__.py`：`python -m qp.research.dualengine`。

### 2.1 单次观察流程

1. 重新 `open_frozen_dataset(...)` 完整校验冻结数据集；要求 manifest
   `parameters.research_window.end == observed_on`（默认取 research_window.end），
   且 start<=end；禁止用过期或包含更晚数据的数据集冒充当日快照。
2. `calendar.status(observed_on)` 必须为显式 `open`（`CalendarDayStatus.state`，
   使用统一三态契约；未知/缺失工作日或休市日一律拒绝）。
3. `trigger="natural"` 还要求执行时间在上海时区与 `observed_on` 同日且不早于
   15:00:00（收盘后）；`trigger="manual"` 也须是显式开市日，但只归档、不计入自然窗口。
4. natural 在运行引擎前以 `O_EXCL` 写一次 `natural_claims/<date>.json`（0444），
   同一交易日第二次 natural 触发直接 `ObservationConflictError`，不能覆盖或补跑；
   有效观察失败时 claim 与失败快照保留，后续 manual 或补算不能转为自然证据。
5. 同时运行 `run_c3_reconciliation` 与 `run_c13_reconciliation`（任一抛异常也捕获
   并继续另一引擎），把报告以严格 JSON 写入临时目录，再通过 `ExperimentStore.record`
   写入含 `c3_report.json`/`c13_report.json` 的快照。两级引擎任一报告未 accepted、
   `n_unexplained!=0`、存在 integrity_errors、报告数据集与输入不一致或异常，整体
   归档为 `failed` 快照，并在 `parameters.errors` 与快照 `error` 中保留原因。
6. 观察参数（`parameters`，格式 `qp-research-dual-engine-observation` schema `1.0`）
   记录：`observed_on`、`trigger`/`natural`、`executed_at`（带时区 ISO-8601）、
   数据集 id/content/manifest 哈希/路径/research_window、引擎指纹、快照状态
   (`accepted`/`failed`)、错误列表，以及 c3/c13 报告的 artifact 名、SHA-256、字节数、
   case、accepted 与完整 summary 字段；`code_version` 同为引擎指纹对象。

### 2.2 完整性校验

`verify_observations(root)`（及 `verify --root`）逐项检查：

- 审计文件严格解析、每条审计记录结构与重复 ID；快照目录无符号链接、路径逃逸或
  未登记孤儿目录；报告文件存在、非符号链接、字节哈希与快照/参数/报告文件内容
  三方一致；
- 报告 case（`c3_t20`/`c13_same_pool`）、数据集字段与观察数据集一致；summary
  必填字段类型正确；`accepted=true` 必须 `n_unexplained=0` 且 integrity_errors 为空；
  失败快照必须有错误；
- natural 记录的日历日与收盘时间规则；引擎指纹自洽（重新按字段计算摘要）；
- 自然 claim 文件格式/日期/时间，以及 claim 是否存在对应 natural 记录（只有 claim
  没有终态快照判 `natural_claim_without_record`）；root 下意外条目/符号链接等。

任一结构错误返回 `ok=false` 与错误码列表，不崩溃、不隐藏。

## 3. 10 交易日自然观察窗口

`evaluate_window` 从 `start`（未给出时取最早 natural 记录日期并标记 `inferred_start=true`）
起按日历逐日扫描，直到 `as_of`（默认上海今日）或收集满 10 个显式开市日：

- 显式开市日进入窗口序列；显式休市日/已有日历行的周末跳过；工作日缺行、日历未覆盖、
  完全没有日历行等 `unknown` 直接记录 `calendar_unknown` 并使结果 `failed`；日历查询
  异常同样 `failed`。开始日晚于 as_of、无窗口记录等也有明确状态。
- 对每个开市日：
  - 恰好一条 natural 记录，且校验通过、参数 `status=accepted`，才计入有效日；
  - 无记录且存在自然 claim → `failed` 日（`natural_claim_without_record`）；
  - 无记录也无 claim → 列入 `missing_days`；
  - 多条 natural → `failed` 日（`duplicate_natural_record`）；
  - natural 记录校验失败/报告被篡改/未 accepted → `failed` 日
    （`invalid_observation`/`observation_failed`/`natural_after_close_required` 等）；
  - manual 记录从不替代自然日，只计入 `manual_records_ignored`；
  - 首个有效日的引擎指纹/数据集窗口起始日作为基准，后续有效日不一致分别报
    `engine_version_changed` / `dataset_window_changed` 并计入 `failed_days`。
- 窗口结果：
  - `pending`：已扫描开市日不足 10 个，已到期每一天都有效 natural，`complete=false`；
  - `complete`：前 10 个开市交易日全部有效 natural，`observed_days=10`、
    `window_end=第 10 个开市日`，`complete=true`、`ok=true`；
  - `failed`：任何缺失/失败/重复/无效/日历未知/加载或 claim 错误/非开市日 natural
    记录/配置错误，`complete=false`。窗口一旦出现缺失或失败不会自动跳过或顺延。

## 4. 定时任务、环境与部署边界

- 注册任务 `research.dual_engine`（`qp/jobs/research.py`），
  `schedule_hint="daily 18:30 CST (qp-research-dual-engine.timer)"`。
  定时器模板 `app/deploy/systemd/qp-research-dual-engine.timer`：
  `OnCalendar=Mon..Fri *-*-* 18:30:00 Asia/Shanghai`、`Persistent=false`、
  `Unit=qp-job@research.dual_engine.service`，**仅提供模板，未安装、未启用、未部署**。
- 环境配置（`qp.env.example` 已列出）：
  - `QP_DUAL_ENGINE_ROOT`（默认 `/var/lib/qp/dual-engine`）：观察快照与 claim 根目录；
  - `QP_DUAL_ENGINE_DATASET`：上游为当日自然交易日生成的已校验冻结数据集目录；
  - `QP_DUAL_ENGINE_WINDOW_START`（可选）：窗口起始日期；缺省由最早 natural 记录与
    自然 claim 日期并集推断。
- 任务行为：
  - 读取数据库统一日历 `day_status(origin="qp")`：明确休市返回
    `skipped=market_closed`；日历未知返回 `ok=false,error=calendar_unknown`（失败关闭）；
    未配置 `QP_DUAL_ENGINE_DATASET` 返回 `ok=false,error=dataset_not_configured`，
    不再静默跳过；窗口起始日期格式非法同样失败；
  - `ctx.trigger=="timer"` 记为 natural，其余（manual/api）记为 manual（不计数）；
  - 所有触发都要求冻结数据集 research_window.end 恰为当日，否则输入错误使任务失败
    且不写 claim；
  - 完成后以同一数据库日历重新计算并返回窗口摘要（status/complete/observed_days/
    required_days/missing_days/failed_days/errors）；仅当两引擎 accepted 且窗口
    `status != "failed"` 时 `ok=true`，否则任务失败。
- **前置条件**：本任务不负责从旧源构建冻结数据集；上游自然研究数据管线必须每交易日
  产出通过 `open_frozen_dataset` 校验、window.end 等于当日的冻结快照并配置到
  `QP_DUAL_ENGINE_DATASET`。当前仓库不启用该定时器、不创建生产目录、不改生产数据。

## 5. CLI

```bash
cd app/backend
python -m qp.research.dualengine reconcile \
  --dataset <frozen-dataset-dir> --root <observation-root> \
  [--observed-on YYYY-MM-DD] [--trigger manual|natural]

python -m qp.research.dualengine window \
  --root <observation-root> --dataset <frozen-dataset-dir> \
  [--start YYYY-MM-DD] [--as-of YYYY-MM-DD]

python -m qp.research.dualengine verify --root <observation-root>
```

- `reconcile` 成功 accepted 返回 0，未 accepted 已归档返回 2，输入/冲突/执行错误返回 1；
- `window` 仅 `complete` 返回 0，`pending`/`failed` 返回 2，错误返回 1；
- `verify` 通过返回 0，失败返回 1；所有命令输出严格 JSON，异常转为
  `{"ok": false, "error": ...}`，不输出 traceback。
- offline CLI 的日历来源为 `--dataset` 对应冻结数据集的 calendar 表（显式行 + 三态规则）。

## 6. 测试与验证

- 新增 `tests/test_dual_engine_observation.py`（14 项）：真实合成 C3+C13 两引擎自然
  通过路径与不可变报告权限；收盘前/跨日/未知日历/错误观察日/非法 trigger/重复 natural；
  真实引擎异常失败归档；报告篡改检测；10 个自然日完整窗口与 3 日 pending；缺失/manual
  替代/失败日；重复 natural/引擎漂移/数据集窗口漂移/收盘前时间戳/日历空洞；claim
  无记录、缺失 natural claim、畸形/不可哈希字段与非法 UTF-8 审计等结构校验；独立
  审查反例——推断起点前孤立 claim 不能伪报 complete、manual 快照篡改使窗口失败、
  报告 accepted 标志与 n_unexplained/integrity_errors 矛盾或 summary 类型错误时 runner
  拒绝 accepted、regular-file root 与未规范化日期/claim 文件名被拒绝。
- 新增 `tests/test_dual_engine_job.py`（5 项）：数据库日历自然任务记录与窗口进度；
  休市跳过/未知失败/未配置失败关闭；manual 不计入 + CLI reconcile/verify/window/
  natural 历史日期拒绝；窗口失败时 job `ok=false`；timer 模板、任务注册与 env 示例。
- 新增 `tests/test_dual_engine_properties.py`（2 项 Hypothesis）：任意 10 日
  natural/manual/missing 组合下 complete 当且仅当全部 natural 且 observed/missing/
  manual 计数精确；ExplicitCalendar 三态契约属性。
- 上述新增测试 **21 passed**；`ruff check app/backend` 与
  `ruff format --check app/backend` 通过。
- 独立审查（提交 `00e7ccb`）判 REJECT 后修复并复验的确认问题：
  1. 推断窗口起点只看 natural 记录而不含孤立 claim，可在丢失自然的 claim 前 10 日
     之后伪报 complete；现在起点取 `natural_records ∪ claims`，窗口范围内的孤立/
     非开市日 claim 一律使窗口失败。
  2. runner 仅信任报告 `summary.accepted`；现在强制完整 summary 字段存在且类型正确、
     `n_unexplained==0`、`integrity_errors==[]`、differences 为列表后才可 accepted。
  3. 窗口忽略 manual 快照篡改；现在范围内任何 manual 记录校验失败都会使窗口失败。
  4. job 即使窗口 `failed` 仍返回成功；现在 `ok = observation_accepted and
     window.status != "failed"`，且所有触发都要求 `observed_on=today`。
  5. `verify_observations` 对普通文件 root 返回干净；现在要求 root 为真实存在目录，
     缺失/非目录/符号链接均结构化失败。
  6. 非规范日期（如 `20200316`）、非规范/重复 claim 文件名被接受；现在 `parse_date_text`
     强制 canonical `YYYY-MM-DD`，claim 文件名必须与日期规范一致并拒绝重复。
  7. summary 其他整数字段/计数字典类型与 `False == 0` 比较漏洞；现在完整类型校验并用
     规范 JSON 字节比较快照 summary 与报告文件 summary。
  另修复审查指出的 non-blocking 项：`experiments/` 与 root 隐藏条目不再静默忽略，
  manifest.parameters 非映射转结构化输入错误，job 对历史数据集 manual 也要求当日绑定。
- 增量复验（提交 `b9eda062203a5e8b12f3f74cf1a57e920a3e21e8`）结论 **ACCEPT**：
  上述 7 项确认缺陷全部关闭、复现脚本复验通过且无新的重要回归；相关定向测试
  54 passed（21 项双引擎新增 + 既有验证/冻结/实验/日历），另 21 项资产标记测试
  按默认跳过。保留非阻塞 nit：`natural_claims/` 内点号开头文件仍未视为异常；
  job 读取 `QP_DUAL_ENGINE_WINDOW_START` 仍用标准库宽松日期解析但最终日期正确。
- 全量 WSL 后端/资产回归入口在提交
  `00e7ccbc065bd86c271a59b7d0c7cdf8fbe77432` 上：**1483 passed, 7 warnings**；审查修复提交 `b9eda062203a5e8b12f3f74cf1a57e920a3e21e8` 上：**1488 passed, 7 warnings**，
  退出码 0。
- 真实 WSL 研究环境手动复核（同一已验证冻结包
  `research-freeze-20261215/wsl-phase2-5-20261215`，提交 `b9eda06`，输出目录
  `/home/quant/quant-runs/dual-engine-natural-20261216-v2`，未写回冻结数据或仓库）：
  - 归档 `dual-20261113-manual-a9806171`，`status=accepted`，`trigger=manual`，
    `record_sha256=b449b8ca3edc2de60887d2edc77760a0d8cc737a8baf8c7c963978dd1ce8f77a`；
    `verify_observations(root)` 返回 `ok=true,count=1`。
  - 真实 C3 报告（`c3_report.json`）SHA-256
    `4a6538b0c7ea2dad3438d723441c7b6914cf48f82b722cd417d6a2ab2b638fbe`，2,265,229 B，
    1,082 keys、0 未解释差异；真实 C13 报告（`c13_report.json`）SHA-256
    `e1f58169a9981c73e0441913a00539d633b20bc50d28dd08f012da9114bb3e0e`，5,006,116 B，
    257 keys、476 项已登记精度差异、0 未解释差异；与既有已验证 double-engine 报告哈希一致。
  - 引擎指纹 `be900b2537eb10abd85fb4d744794480856f57d02a85376610208974c4e9a910`
    （含 validation 模块、return_convention 与旧研究引擎脚本哈希）。
  - 该 root 仅人工记录，`evaluate_window` 诚实返回 `status=failed,complete=false,
    observed_days=0,required_days=10,manual_records_ignored=1,missing_days=["2026-11-13"]`；
    未据此宣称任何自然完成日。
- 独立审查与 GitHub Actions CI 结果见交付回执与 PR #203 检查。

## 7. 未完成项与真实证据诚实声明

- 本阶段交付的是持续观察机制、任务/CLI 与完整性门禁，**未产生也无法离线伪造真实
  10 个交易日生产自然对账完成状态**。当前真实状态为未部署、自然观察 0/10 或仅人工
  复核快照；只有生产启用定时器并由上游逐日提供自然冻结数据集后连续 10 个开市日通过
  才可记为 `complete`。
- 真实 WSL 仅使用既有已验证冻结数据集做手动/复核运行以证明真实两引擎与归档路径可用；
  任何手动记录不会计入自然窗口。
