# 实验管理 · 2026-12-16

本记录对应当前阶段分支 `feat/experiment-management-20261216`（起点 `main`
`c9a8bcc567a36319ffa86193aba241b1d1d143dc`）。目标是补齐研究可信度改造中
的「实验管理」缺口：统一实验登记、失败归档与完整可复现流程。不改动冻结研究
证据、生产数据库/定时器、部署或交易边界，不提交真实市场行情数据。

## 1. 现状与问题

原有 `qp/research/freeze/experiments.py` 的 `ExperimentStore` 提供了写一次
（write-once）的实验快照和 `audit.jsonl` 审计，但：

- 没有不可变的实验计划（plan）登记，也没有将计划与快照关联的登记账本；
- 研究重算/统计验证 CLI 各自复制可选的快照记录逻辑；失败信息仅为 `error`
  字符串，缺少退出码、日志、超时、缺失输出等结构化归档；
- 快照校验未拒绝快照目录中的额外文件/目录、未检查 `audit.jsonl` 中的重复记录
  与元数据字段一致性；控制字符等异常 ID 只在部分入口被拒绝；
- 没有统一的实验管理 CLI（列表、展示、失败查询、计划登记、运行、复现、校验）；
- 没有完整复现流程：重新执行、输入/代码版本一致性检查、输出哈希比对、复现
  回执与不一致失败快照归档。

## 2. 实现范围

新增包 `app/backend/qp/research/experiments/`：

- `common.py`：严格标识符/JSON/命令模板/输出路径校验、不可变文件写入、
  追加式登记账本与读取、git 代码版本采集。
- `manager.py`：`ExperimentManager`，计划登记/运行/复现/列表/完整性校验。
- `cli.py`/`__main__.py`：`python -m qp.research.experiments` 统一 CLI。
- `errors.py`：`ExperimentError` 及输入、计划、不可变、复现子类。
- 加固 `qp/research/freeze/experiments.py`：`ExperimentStore.verify_experiment`
  新增控制字符 ID 拒绝、审计记录重复/元数据一致性、快照路径逃逸检查、额外
  文件/目录检查、结果/产物元数据结构检查；既有快照格式不变。

### 2.1 计划登记（不可变）

`plans/<plan_id>.json` 以 0444 写一次创建，格式为
`qp-research-experiment-plan` schema `1.0`，字段：

- `plan_id`（安全标识符，最长 128，仅字母数字开头及 `A-Za-z0-9._:-`）、
  `name`、`hypothesis`、`protocol`、`tags`（非空、唯一、排序存盘）；
- `dataset`：登记时对冻结数据集做完整 `open_frozen_dataset(..., verify=True)`
  校验后记录 `dataset_id`、`content_sha256`、`manifest_sha256` 与规范绝对路径；
- `command`：非空字符串参数列表（不经 shell），仅允许占位符
  `{dataset}`、`{output_dir}`、`{plan_id}`、`{experiment_id}`；拒绝未知
  字段、属性/下标访问、格式说明符和转换符；
- `outputs`：至少一个声明产物，键为安全产物名（不可与保留名
  `plan.json`/`stdout.log`/`stderr.log`/`failure.json`/`reproduction.json`
  冲突），值为不含 `..`、绝对路径、反斜杠、控制字符的相对路径；
- `parameters`：严格 JSON 值（拒绝非有限浮点数/NaN/Inf 与非法对象键）；
- `timeout_seconds`：正有限数且不超过 365 天（31,536,000 秒，避免子进程
  超时转换溢出）；`working_dir`：绝对路径；
- `code_version`：非空映射（默认采集所在 `working_dir` 的 git 提交与
  `dirty` 布尔值，非 git 目录记录 `{"vcs":"none"}`）；
- `registered_at`：UTC 时间。

登记在落盘前用与加载相同的计划校验器复核最终对象（包含 `hypothesis`/
`protocol` 控制字符、超时上限等），任何不合法输入都在写入计划或账本前拒绝。
root、`plans/` 及计划文件路径禁止符号链接，账本使用 `O_NOFOLLOW` 追加。

`root/registry.jsonl` 为追加式登记账本：每个计划登记追加一条
`plan_registered`（含 `plan_sha256` 及计划元数据），每次快照记录追加一条
`experiment_recorded`（含 `experiment_id`、`plan_id`、`plan_sha256`、
`record_sha256`、状态、数据集哈希、复现来源/matched 等）。同一 `plan_id`
不可重复登记；计划文件/账本缺失或篡改由校验器发现。账本每行都必须是带
`format`/`schema_version`/`event`/`created_at` 的合法事件对象，未知事件或
格式直接拒绝。

### 2.2 运行与失败归档

`run_plan(plan_id, experiment_id=..., dataset=..., code_version=...)`：

1. 校验计划文件哈希/登记元数据、代码版本与登记一致、数据集冻结哈希与计划
   一致、目标实验 ID 不存在（写一次）；
2. 在 root 下创建临时工作目录和输出目录，使用 `subprocess.run`（无 shell）
   执行解析后的命令，注入 `QP_EXPERIMENT_ID`、`QP_PLAN_ID`、
   `QP_DATASET_PATH`、`QP_OUTPUT_DIR`；捕获 stdout/stderr 字节、退出码、
   耗时与超时（超时杀死子进程并保留其中已捕获输出）；
3. 收集声明的输出：确认临时输出目录仍是 root 内的真实目录（未缺失、未被
   替换、非符号链接），从输出目录到每个声明输出路径逐段拒绝符号链接，
   拒绝路径逃逸/非普通文件，计算 SHA-256 与字节数；
4. 通过 `ExperimentStore.record` 写入不可变快照（含
   `plan.json`、`stdout.log`、`stderr.log`、全部已产生的输出产物），随后
   在 `registry.jsonl` 追加快照事件；最终清理临时目录。任何执行/归档阶段
   异常都会清理本次临时目录。

以下任一情况均记为 `failed` 快照，并追加结构化 `failure.json`（含
`failure_stage`、`error`、`exit_code`、`timed_out`、解析后命令、工作目录、
耗时、期望/已收集/缺失/非法输出列表与哈希）：

- `command_failed`：退出码非零；
- `timeout`：超过 `timeout_seconds`；
- `output_missing`：退出码为 0 但缺少声明的输出；
- `output_invalid`：输出路径逃逸、不是普通文件、为符号链接，或输出目录
  被命令删除/替换/符号链接化；
- `execute_error`/`working_dir_missing`：命令启动失败或工作目录消失。

失败快照与成功快照一样受 `ExperimentStore` 的写一次/审计保护，部分已产生的
输出也会归档；`list_experiments(status=...)`/CLI `failures` 可查询。
计划参数/发现过程不记录进程环境变量，避免将密钥写入快照；计划与参数中也不
应放置密钥或隐私数据。

### 2.3 完整复现流程

`reproduce(source_experiment_id, new_experiment_id=..., dataset=..., code_version=..., allow_code_version_mismatch=False)`：

1. 先通过统一的 `ExperimentManager.verify_experiment` 校验来源快照（包含
   `ExperimentStore` 审计/产物校验、受管计划文件、登记账本与复现回执），
   再要求来源快照的 `artifacts/plan.json` 存在且哈希与快照
   `parameters.plan_sha256` 一致；缺少计划产物的旧式/手工快照不能宣称
   可完整复现，直接拒绝；
2. 数据集必须与来源快照的 `dataset_id`/`dataset_content_sha256`/
   `dataset_manifest_sha256` 一致（允许传同一冻结数据集的其他已校验路径）；
3. 默认要求当前 `code_version` 与来源快照完全一致，否则拒绝执行；使用
   `allow_code_version_mismatch` 时仍会强制记录
   `code_version_match=false` 并判为不一致失败快照，不会伪报 matched；
4. 在新临时输出目录重新执行同一计划命令；比较：
   - 成功来源：复现也必须成功，且每个声明输出 SHA-256 与来源快照一致；
   - 失败来源：复现也必须失败，且 `failure_stage`、退出码、缺失输出集合一致，
     已归档输出一致（来源缺失的输出在两侧都缺失不算差异）；
   - 代码版本一致性；
5. 写入新的不可变复现快照，含 `reproduction.json` 回执（来源快照 SHA-256、
   `plan_sha256`、原始/当前代码版本、期望/实际输出哈希、差异列表、`matched`）；
   - 一致时快照状态沿用命令结果（来源成功则成功；复现失败来源一致时为 failed
     且 `matched=true`，仍保留该失败运行的 `failure.json` 但不写复现差异）；
   - 不一致时记为 `failed` 并带 `failure.json`（`failure_stage` 为
     `reproduction_mismatch` 时保留差异与底层失败阶段），`registry.jsonl` 中
     `matched=false`；
6. 复现快照同样只写一次，写入后清理临时目录。

### 2.4 统一查询与完整性校验

- `list_experiments(status=, plan_id=, tag=)`、`list_failures(...)`、
  `list_plans()`、`get_experiment(...)`、`get_plan(...)`：统一读取
  `ExperimentStore` 快照与计划；兼容同 root 下由旧 `ExperimentStore.record`
  或现有研究 CLI 直接写入的未管理快照（仅做基础校验/列表/失败查询），它们没有
  计划产物，不能被 `reproduce`，也不会被伪装为可复现实验。
- `verify_plan(plan_id)`：检查计划文件存在/格式/字段、拒绝 root/plans/计划
  文件符号链接、与 `registry.jsonl` `plan_registered` 的哈希、事件结构、
  登记元数据与时间一致、重复登记。
- `verify_experiment(experiment_id)`：在 `ExperimentStore` 校验（快照
  `experiment.json` 严格 JSON 解析、非有限数值拒绝、审计逐行结构与字段校验、
  摘要、产物/结果大小与 SHA-256、额外文件/目录、路径逃逸、root/实验目录/
  元数据符号链接拒绝）基础上，无论是否带计划标记，只要存在该实验的
  `experiment_recorded` 账本事件就按受管快照完整校验；检查 `plan.json`
  产物、计划文件与计划登记、登记账本事件的摘要/计划哈希/状态/错误/时间/
  数据集/类型/复现来源/matched 一致性，以及 `reproduction.json` 回执字段、
  差异列表和输出映射一致性。剥离受管参数伪装旧快照会被账本/计划产物发现。
- `verify_inventory()`：root 不存在/非目录/为符号链接均判失败；拒绝 root
  内 `plans`/`experiments`/文件符号链接；扫描计划、实验目录、审计与登记账本，
  报告缺失/孤立/重复/篡改/意外条目；返回机器可读报告与错误码列表。
- CLI 始终输出严格 JSON；对旧式快照中的 NaN/Infinity 或任意执行/序列化异常
  返回 `{"ok": false, "error": ...}` 与非零退出码，不抛出 traceback。

### 2.5 CLI

```bash
# 登记不可变计划（JSON spec 字段见文档/API）
python -m qp.research.experiments register --root /path/experiments --spec plan.json

# 执行计划（成功返回 0；命令失败已归档仍返回非 0）
python -m qp.research.experiments run --root /path/experiments --plan-id plan-id

# 列表/展示/失败查询/计划列表
python -m qp.research.experiments list --root /path/experiments [--status failed] [--plan-id ...] [--tag ...]
python -m qp.research.experiments show --root /path/experiments --experiment-id exp-id
python -m qp.research.experiments failures --root /path/experiments
python -m qp.research.experiments plans --root /path/experiments

# 复现（匹配返回 0；不一致已归档返回非 0）
python -m qp.research.experiments reproduce --root /path/experiments --experiment-id exp-id

# 校验计划/实验/全部资产
python -m qp.research.experiments verify --root /path/experiments [--plan-id ... | --experiment-id ...]
```

CLI 与 API 均支持 `--dataset`（同一冻结数据集的另一路径）与
`--code-version-json` 显式指定代码版本；`--root` 也可用
`QP_RESEARCH_EXPERIMENTS_ROOT` 环境变量。所有输出为严格 JSON 对象，
异常返回 `{"ok": false, "error": ...}` 且退出码非 0。

## 3. 测试与验证

- 新增 `app/backend/tests/test_experiment_management.py`（8 项）：计划不可变/
  重复与非法 spec、成功运行与产物/过滤、失败归档（退出码/日志/缺失输出/
  超时）、失败来源复现匹配、成功复现与产物不一致/代码版本不一致/数据集不
  匹配/篡改来源拒绝、登记账本篡改/额外计划文件/额外目录检测、旧未管理快照
  兼容、CLI 全流程退出码与输出。
- 新增 `app/backend/tests/test_experiment_management_review.py`（13 项）：
  针对两轮独立对抗审查反例的回归测试——输出目录/输出文件符号链接逃逸、
  快照目录/`experiment.json` 符号链接、剥离受管标记但残留账本事件、畸形
  审计行与伪造重复账本事件、root/plans/registry/父目录边界符号链接、控制
  字符与超大超时登记前拒绝、`dataset=None`、统一来源校验后才能复现、旧快照
  NaN 时 CLI 严格 JSON 错误、缺失 root 校验失败、账本格式篡改拒绝、运行中
  计划文件替换为符号链接、损坏计划登记事件在执行前拒绝、非法 UTF-8 与
  不可哈希 JSON 字段返回结构化错误而非崩溃。
- 新增 `app/backend/tests/test_experiment_management_properties.py`（4 项）：
  Hypothesis 属性测试覆盖命令占位符只从声明值解析、输出相对路径安全校验、
  严格 JSON 有限数值往返（以结构化 `parse_constant` 验证，不依赖文本子串）、
  标识符拒绝路径/控制字符；8 个不同 Hypothesis seed 均通过。
- 既有 `test_research_freeze.py`/`test_research_freeze_review.py` 全部保留
  并通过；上述定向测试 **49 passed**；`ruff check app/backend` 与
  `ruff format --check app/backend` 通过。
- 独立对抗审查（首轮）在提交
  `0a467360f113dfffd8bc12bb13994705e30352dd` 上确认并复现了输出目录符号
  链接逃逸、快照/边界符号链接、剥离受管标记绕过、畸形审计/伪造账本、注册
  与加载校验不一致、超大超时溢出及复现未走完整来源校验等问题并判 REJECT；
  修复提交 `0971beb80eb9c6a58460224545dda715b027a4c9` 新增前述审查回归
  测试并关闭首轮问题。第二轮增量审查在该修复提交上确认首轮 10 项关闭，
  但发现同类残余：计划产物复制未 no-follow（命令运行中把计划文件换成
  符号链接可复制外部内容）、非法 UTF-8/不可哈希 JSON 字段仍导致 API 崩溃、
  损坏的计划登记事件仍可被 `run_plan` 接受，以及硬链接输出、父目录符号
  链接、隐藏孤立目录、非 ISO 时间戳等边界。
- 第二轮修复（随后提交）新增：产物复制使用 `O_NOFOLLOW` + `fstat` 常规
  文件校验并在归档前复核计划产物路径/哈希；registry/audit/metadata 严格
  解码并全量类型检查（拒绝非法 UTF-8、不可哈希 kind/status 等）；`load_plan`
  校验完整计划登记事件（结构、元数据、时间戳）后 `run_plan` 才允许执行；
  拒绝硬链接输出（`st_nlink != 1`）、父目录符号链接、缺失/隐藏孤立目录；
  registry 追加前预检目标并在符号链接/类型错误时不留下未登记快照；计划/账本/
  审计时间戳必须是带时区的 ISO-8601；拒绝 `DEL` 控制字符。
- 第三轮增量复验（提交
  `617496f8e5d52e1e2c57da40bcac4bc5a789134e`）结论 **ACCEPT**：确认第二轮
  三项确认缺陷全部关闭且未发现新的重要回归；49 项定向测试及边界探针通过。
  保留的非阻塞说明：若命令在运行中把 registry.jsonl 改为只读，追加失败仍会
  留下可由 `verify_inventory()` 发现的未登记快照；只读验证入口对经符号链接
  父目录访问的既有 root 不拒绝（写入/执行入口已拒绝）；`DEL` 在最终计划
  校验阶段以 `ExperimentPlanError` 拒绝。
- 全量 WSL 后端/资产回归入口在首轮实现提交
  `0a467360f113dfffd8bc12bb13994705e30352dd` 上为 **1454 passed, 7 warnings**；
  在首轮修复提交 `0971beb80eb9c6a58460224545dda715b027a4c9` 上为
  **1464 passed, 7 warnings**；在第二轮修复提交
  `617496f8e5d52e1e2c57da40bcac4bc5a789134e` 上为 **1467 passed, 7 warnings**，
  退出码 0。
- 最终真实 WSL 研究环境验证（提交
  `617496f8e5d52e1e2c57da40bcac4bc5a789134e`，
  目录 `/home/quant/quant-runs/experiment-management-20261216-v3`，不写回
  仓库/冻结数据）：
  - 计划 `plan-real-stats-v2-repro-20261216`（`plan_sha256`
    `798cede2ca1da2a446951d3a7b4367d38be9bda87162e8a2287cd794a6ade4b2`）运行
    `exp-real-stats-v2-run-20261216` 成功，输出 `stats-report-repro.json`
    SHA-256 `24f94a04c75623fe741b1f4b621bd9022995d485c861c1bae5629bb1423f475a`
    （93,934 字节），与既有已验证 `stats-report-v2.json` 逐字节一致；记录摘要
    `fa809d16d71e0176c1ba5e1bda7e41c401ea434e9c5ca404cdc322de8978d4f2`。
  - 复现 `exp-real-stats-v2-repro-20261216`：`matched=true`、
    `code_version_match=true`、输出哈希同为
    `24f94a04c75623fe741b1f4b621bd9022995d485c861c1bae5629bb1423f475a`，
    记录摘要 `96ca84a490cb3cd66c9a1165caefabd6a0fa4973f8db369ca41c2151e57559ac`；
    `reproduction.json` 回执 SHA-256
    `14179265dd9886833c3285b7d35070f3b6002216fdd6480448934a4ff1c01755`。
  - 真实失败归档 `exp-real-failure-archive-20261216`：命令退出码 3，保留部分输出
    `partial.txt`（SHA-256
    `f6e4db2ea4a5020deccc453336546349aa58a7f9e13f2f90d46a992a57a95dc3`）、
    stdout/stderr 日志与 `failure.json`（SHA-256
    `f450bc33ceae38a1abf4659fcb9ab9751adee98e0e6e688de0c5d5e483878f98`，
    `failure_stage=command_failed`、`exit_code=3`、
    `missing_outputs=["missing.txt"]`）。
  - 三个快照 `code_version` 均为
    `{"vcs":"git","revision":"617496f8e5d52e1e2c57da40bcac4bc5a789134e","dirty":false}`；
    `verify_inventory()` 返回 `ok=true`（2 个不可变计划、3 个快照，其中 1 个失败）；
    `plan-real-failure-archive-20261216` 计划 SHA-256
    `1fad1b80124672635e9d275d1463c76210f82463e0b43337299b240a58503eb4`，
    `registry.jsonl` 文件 SHA-256
    `3eafb545d2f1ef57fee0688eac00fa8fae8be4321514ad646b3c2757797c409c`。
- 旧式研究快照兼容性复验：以加固后的统一校验器只读检查 WSL 中既有
  `research-validation-20261215/experiments`（7 个快照、2 个失败）、
  `research-recompute-20261216/experiments`（3 个快照）、
  `research-statistics-20261216/experiments`（2 个快照）以及两轮真实管理目录
  `experiment-management-20261216`、`experiment-management-20261216-v2`、
  `experiment-management-20261216-v3`（各 2 计划、3 快照），
  `verify_inventory()` 均返回 `ok=true`、无错误。
- CI 结果与最终审查复验结果见交付回执。

## 4. 边界与说明

- 本阶段只新增/加固研究实验管理代码与测试，不部署生产、不修改生产数据库或
  定时器、不回填历史、不修改已冻结研究证据、不改变策略晋级门槛或启用真实交易。
- 测试只使用合成冻结数据集与临时目录；真实运行/复现仅在批准的 WSL 研究环境
  使用已冻结数据集并写入研究目录，不写回冻结数据或仓库。
- 可复现的代码版本默认使用 git 提交 + dirty 布尔值，不包含未提交文件的完整
  内容哈希；建议只在干净提交上登记/运行/复现。子进程环境不写入计划/快照，
  跨环境复现需保证相同依赖和必要环境；输出哈希不一致会被检测并归档，不会
  静默放过。
- 管理器不提供 shell 执行、不自动安装依赖、不隔离网络/系统资源；超时使用
  `subprocess` 超时杀死子进程，不保证清理命令自行派生的后台进程；超时上限
  365 天。root 及其 `plans/`、`experiments/`、账本、计划/快照路径拒绝符号
  链接，写入使用 `O_NOFOLLOW` 与文件描述符 `fchmod` 缩小竞态窗口。
- 现有研究重算/统计验证 CLI 直接调用 `ExperimentStore` 写入的快照仍按旧式
  兼容处理；推荐后续通过 `ExperimentManager` 登记计划并运行/复现，旧快照缺
  计划产物时不视为完整可复现。
