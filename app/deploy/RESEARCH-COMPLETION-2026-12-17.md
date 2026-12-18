# 研究闭环补全 · 2026-12-17

本记录对应分支 `research-completion-20261217`（起点 `main` `7f7c080a`，即 PR #207 合并提交）。
范围是把上一轮交付中尚未完成的工程项补齐并给出真实数据验证，不修改冻结研究证据
`research/phase2..phase5`、旧报告、生产数据库或既有实盘开关：

1. 自然交易日冻结快照管线（使 `research.dual_engine` 能在每个自然交易日真实运行）；
2. 阶段三与阶段四 C1/C2/C4 的独立 DuckDB SQL 对账引擎，并纳入重算前置门禁；
3. 独立统计验证的逐年剔除、带标签隔离的滚动样本外诊断、Bootstrap 稳健性与幸存者偏差审计；
4. `equity_net_same_cost_v1` 的显式六项指标输出契约。

## 1. 自然日冻结快照管线

新增 `app/backend/qp/research/natural/`（`builder.py`、`service.py`、`cli.py`）与任务
`research.freeze_daily`（`qp/jobs/research.py`）、定时器模板
`app/deploy/systemd/qp-research-freeze-daily.timer`（Mon-Fri 18:15 CST，在 18:30 双引擎
观察之前）：

- **数据来源（只读、可追溯）**：
  - 40 只 ETF 原始日线：腾讯 `kline/kline`（`tencent_day`），前复权日线：腾讯
    `fqkline/get`（`tencent_qfq`），写入 `adjust_factor`（`method=tencent_qfq`）；
  - 交易日历：生产 `market.trading_day`（`origin=qp, is_open=true`），输出完整日行
    （休市日 `is_open=0`）；
  - 风险门控宏观日序列：FRED 官方日线 `VIXCLS`、`DGS10`、`DCOILWTICO`（按阶段二
    `prior_close` 对齐并使用冻结的 `qp.signals.macro.evaluate_risk` 与
    `qp.signals.risk.gate_action`；FRED CSV 哈希写入快照 `meta`）；
  - 周线 MACD 事件：按冻结的 `qp.signals.indicators.weekly_golden_cross` 规则从同一份
    冻结有效价格重算，生成 `weekly_macd_events.csv`；
  - 有效价格遵循冻结价格口径：有 `adjust_factor` 记录用 `adj_*`。2026-12-18 起自然
    管线对腾讯 qfq 缺失/滞后失败关闭（raw/qfq 日期集合必须完全一致，不再在自然快照中
    拼接原始价与复权价；见 `NATURAL-QFQ-STRICT-2026-12-18.md`）。
- **固定窗口**：研究窗口起点固定为 `2025-07-01`，日历起点 `2024-04-30`（可通过
  `QP_NATURAL_WINDOW_START` / `QP_NATURAL_CALENDAR_START` 调整；`QP_DUAL_ENGINE_WINDOW_START`
  只控制连续观察窗口起点，缺省时由最早自然记录推断）；终点等于观察自然日，
  从而连续观察窗口的 `dataset_window_changed` 基线保持一致。快照源目录写一次只读，
  冻结数据集写一次不可变（分别位于 `<QP_NATURAL_FREEZE_ROOT>/sources/<date>/`、
  `<QP_NATURAL_FREEZE_ROOT>/datasets/<date>/`，默认 `/var/lib/qp/natural-freeze`）。
  该数据根与观察根 `QP_DUAL_ENGINE_ROOT` 必须分离：观察根只允许
  `experiments/`、`natural_claims/`、`audit.jsonl`，否则 `verify_observations` 会以
  `observation_root_unexpected` 失败关闭。
- **失败关闭**：任一标的腾讯原始/前复权数据未更新到观察日（`publication_lag`）、原始/
  前复权内部日期缺口、非开市日、缺失四源数据或日历未覆盖均抛 `NaturalFreezeError`，
  任务返回 `ok=false`，不生成快照、不写自然 claim、不伪造自然观察日。
- **窗口参数化**：`qp.research.validation` 的 C3 Python 适配器、C3 SQL 引擎与 C13
  Python 适配器改为读取冻结 manifest 的 `research_window`（临时调整冻结脚本的模块级
  `END`/`BAR_END` 常量并在结束时恢复，不修改冻结源码）；`research.dual_engine` 在
  `QP_DUAL_ENGINE_DATASET` 为空时默认使用 `<root>/datasets/<today>/`。
- **nnG8 真实源试运行（2026-12-17，输出目录 `/tmp/natural-test`，未写生产）**：
  - 数据集 `natural-4ee363ce6bb1`，`content_sha256=4ee363ce6bb15343085a997a318c689e73cc02a0d8edf31bd9513eedfc36659d`，
    `manifest_sha256=680c63fea3dd177956e017a5ce96138624e60fe9da090a2a5f2f0427d0a66931`；
  - 表行数：`bars_raw=25468`、`adjust_factors=25467`、`bars_adjusted=25468`、
    `calendar=962`、`events=106`、`decisions=315`、`instruments=40`、`universe=40`、
    `quality=40`；当时试运行警告 `missing_adjust_record`（1 行，159920@2026-12-17；
    该原始价回退行为已于 2026-12-18 改为失败关闭，历史试运行记录保留）；
  - C3 对账：212 键全部匹配、0 差异、`accepted=true`；
  - C13 对账：59 键、112 项已登记 `c13_floating_accumulation` 精度差异、0 未解释差异、
    `accepted=true`。

## 2. 独立 DuckDB SQL 验证扩展（阶段四 C1–C4 与阶段三）

新增 `qp/research/validation/sql_phase4.py`、`python_phase4.py`、`runner_phase4.py` 与
`sql_phase3.py`、`python_phase3.py`、`runner_phase3.py`，并扩展
`python -m qp.research.validation reconcile --case {phase4,phase3}`：

- **C1–C4**：SQL CTE 独立完成候选筛选（C1 `allowed_any`、C2 `allowed_any + first_level=critical`、
  C3 `allowed_first=false`、C4 日线 `allowed_any`）、交易日索引、整手资金约束、佣金/滑点、
  现金、毛/净收益、基准净收益、超额、MDD；逐事件与冻结 Python 引擎对账，共 8 组
  （4 候选 × primary/double）。
- **阶段三 T+5/T+10/T+20**：Python 适配器按重算协议以统一账本替换冻结 `simulate`
  （不改冻结源码），SQL CTE 独立实现 `horizon_result` 语义（含 `pending`、`missing_price`、
  `unfillable`、`missing_benchmark`、跳过缺失 bar 的 MDD），共 1,686 键（281 事件 × 3 期限 × 2 成本）。
- **重算门禁**：`qp.research.recompute` 现在先验证 C3、C13、phase4、phase3 四份独立对账报告，
  全部 `accepted=true` 且 `n_unexplained=0` 才继续；结果 `verification` 增加 `phase4`/`phase3`
  条目，验证目录写出 `phase4-reconciliation.json`、`phase3-reconciliation.json`；phase4
  重算明细与独立候选对账逐字段交叉核对。
- **真实 WSL 冻结数据集验证（`wsl-phase2-5-20261215`，只读）**：
  - `phase4_c1_c4`：3,400 键全部匹配、0 差异、`accepted=true`；
  - `phase3_t5_t10_t20`：1,686 键全部匹配、0 差异、`accepted=true`。

## 3. 独立统计验证 v2

`qp/research/statistics` 方法版本升级为 `independent-statistical-validation.v2`：

- **逐年剔除（leave-one-year-out）**：C1–C4 主成本与双倍成本按周聚类逐年剔除的均值、
  中位数、样本门槛；四个组合按 2020–2025 完整年度逐年剔除后的复合与年化收益。
- **带标签隔离的滚动样本外诊断**：2021–2025 每个测试年使用扩展训练集；训练事件必须满足
  `exit_date < 测试年 1 月 1 日`（T+20 标签完全实现于测试期之前），跨边界训练标签被剔除并计数
  （`n_purged_training_label_overlap`）；输出逐折训练/测试统计、测试样本门槛、符号一致性、
  合并 OOS 指标与 `label_leakage_check_ok`（真实数据全部通过）；2026 部分年不进入折。
  仍是同一冻结样本上的时间稳定性诊断，不是未见样本留出验证，`promotion_allowed=false`。
- **Bootstrap 稳健性**：主成本均值在 3 个随机种子（20261210/11/12，每种子最多 2,000 次重采样）
  下复算 CI 与 p 值的范围及符号/显著性一致性。
- **幸存者偏差审计**：读取冻结 `universe`/`instruments`，检查 as-of 日期、是否单一时点快照、
  是否有已退市/窗口末缺 bar 标的、窗口前后上市数量；真实数据集审计结果
  `risk_detected_static_current_pool`（`passed=false`：单一 `as_of=2026-11-13` 的 40 只当前池，
  10 只在窗口开始后上市，历史资格与退市缺失），在 `results.dataset_audits.survivorship_bias`
  与 `summary.survivorship_bias_check` 中显式披露并追加警告。
- **真实 WSL 运行**：基于已验证重算报告生成
  `/home/quant/quant-runs/research-statistics-20261216/stats-report-v3.json`
  （204,691 B，SHA-256 `374fc016f58213d0f58f2d685ef3f60340a45aa345e9881ce230fc36d0a9290b`）；
  `phase4_full_replication_ok=true`、`phase3_t20_cross_check_ok=true`、
  `phase5_yearly_consistency_ok=true`、`rolling_oos_label_leakage_checks_ok=true`、
  `promotion_allowed=false`。四候选合并 OOS 置换 p 分别为 C1 0.151、C2 0.270、C3 0.381、
  C4 0.647，均不显著；逐年剔除 C1/C3/C4 均有负均值年份，仅 C2 各折均正，但其中 1 折聚类数
  为 11，低于 12 的样本门槛（其余四折为 18/17/15/15）。

## 4. 六项收益指标契约

`qp.signals.return_convention.return_metrics()` 固定输出：

- `gross_return`、`net_return`、`benchmark_gross_return`、`benchmark_net_return`；
- `excess_vs_gross_benchmark = net_return - benchmark_gross_return`；
- `excess_vs_net_benchmark = net_return - benchmark_net_return`。

已成交 `outcome_core._filled` 将六项写入 `details`（`benchmark_return` / `excess_return`
保持旧别名）；`outcome_explain` 的 `returns` 投影输出六项，并对
`legacy_deployed_gross_benchmark_v0` 存量行将旧 `benchmark_return` 解释为毛基准、不误标为净基准。
结果行顶层字段保持与数据库列完全一致，避免破坏 `DecisionOutcome(**row)` 等既有写入路径。

### 运行时依赖

自然冻结任务与独立验证引擎在运行时需要 `duckdb==2.0.1` 与 `pyarrow==26.0.1`；两者此前只在
测试锁中，本次同步加入 `pyproject.toml` 依赖与 `requirements-runtime.lock`（28 pins，
SHA-256 `7256f1c59f74746f225c739679d8dfffdefeecb5fa4b5fa8a290891ec8796da5`），
发布 venv 才能导入冻结读取器与 DuckDB 对账引擎；`tests/test_lockfiles.py` 保持通过。

## 5. 测试

- 新增/扩展：`tests/test_natural_freeze.py`、`tests/test_research_validation_phase4_phase3.py`、
  `tests/test_statistical_validation.py`、`tests/test_return_convention.py`。
- 定向：`test_natural_freeze.py`、`test_research_validation_*`、`test_historical_recompute.py`、
  `test_statistical_validation*`、`test_return_convention.py`、`test_m4_outcomes.py`、
  `test_go_live_gate.py`、`test_report_evidence.py`、`test_dual_engine_*` 通过。
- `ruff check` / `ruff format --check` 全部改动文件通过。
- 全量 WSL 后端与资产回归（`/home/quant/quant-dev/test-backend`）：
  `ebf29e10ab4cf12d919cadcc265be41cc27e9b4f` **1625 passed, 7 warnings**，退出码 0
  （发布包同代码提交；最终文档提交另见回执）。
- 前端（nnG8 构建副本）：`npm ci` 245 包；`npm run lint` 通过；`npm test` 14 文件 / 125 项通过；
  `npm run build` 通过（仅既有 chunk 体积提示）。

## 6. 生产部署与真实自然观察

- 2026-12-17 已部署 `0.3.157-research-complete-d9990b703b66` 并升级数据库到 `0021`
  （备份 `/var/lib/qp/backups/qp-pre-0.3.156-20261217T2249.dump`，653 行，SHA-256
  `6917ccc8...51829`）；存量 outcome 行标记为 legacy，数值未改。
- 首次 `0.3.156` 自然运行因冻结数据目录与观察根共用被
  `observation_root_unexpected` 拒绝，证据归档于
  `/var/lib/qp/dual-engine-deploy-incident-20261217`；修复后 `0.3.157` 使用独立
  `QP_NATURAL_FREEZE_ROOT=/var/lib/qp/natural-freeze` 与干净观察根
  `/var/lib/qp/dual-engine`。
- 2026-12-17 自然观察日 1/10：`research.freeze_daily` job 49875（106.3 s）生成
  `natural-ed48bffd7746`（`content_sha256=ed48bffd...0758d`），
  `research.dual_engine` job 49879（trigger=natural）记录
  `dual-20261217-natural-33ebd0cd` accepted（C3 212 键 0 差异；C13 59 键、112 项
  已登记精度差异、0 未解释）；`verify_observations` 返回 `ok=true, count=1`；
  窗口 `pending, observed_days=1, required_days=10`。定时器
  `qp-research-freeze-daily.timer`（18:15）与 `qp-research-dual-engine.timer`（18:30）
  已启用，首次自动运行 2026-12-18。详见
  `RELEASE-NOTES-2026-12-17-0.3.157-zh-CN.md`。

## 7. 仍保留的边界

- 2026-12-17 之后恰需累计 10 个真实自然交易日；自然窗口在未跑满前保持 `pending`，任何缺失/
  失败/人工替代都会使窗口 `failed`，不会伪造完成状态。
- 2015–2019 历史区间仍缺少点内交易日历/标的资格与完整 40 只 ETF 数据（10 只 2020 年后上市），
  本阶段不伪造该区间；历史重算与统计口径仍为 2020-01-02..2026-11-13 冻结主窗口。
- 统计验证仍为同一全样本上的独立复算与时间稳定性诊断，没有 2027 live / 未见留出样本；
  幸存者偏差审计为披露性检查（`passed=false`），不改变原冻结池。
- 独立 SQL 引擎覆盖 C3、C13、阶段四 C1–C4、阶段三 T+5/T+10/T+20；阶段三组合/板块派生统计
  与阶段五组合指标由 Python 统计模块独立复算，未另建 SQL 实现。
