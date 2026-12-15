# 真实历史全量重算 · 2026-12-16

本记录对应分支 `feat/historical-full-recompute-20261216`（起点 `main`
`554186fe411c7ff769260f2c8de8f0e87a965b51`）。范围是在冻结研究数据和统一收益口径
`equity_net_same_cost_v1` 上重算阶段三、阶段四四候选与阶段五 C13 的历史结果；
不修改 `research/phase2..phase5` 冻结源码、协议、旧报告和旧结果文件，不部署生产、
不修改生产数据库或定时器、不回填正式结果、不启动 v2 shadow/实盘。

## 1. 入口与原则

新增包 `app/backend/qp/research/recompute/`，CLI：

```bash
cd app/backend
python -m qp.research.recompute run \
  --dataset <frozen-dataset-dir> \
  --out <new-result.json> \
  [--verification-dir <new-dir>] \
  [--experiments-root <dir> --experiment-id <id>] \
  [--archive-phase3 <old.json> --archive-phase4 <old.json> --archive-phase5 <old.json>]
```

- 输入只通过 `open_frozen_dataset` 校验只读冻结包（manifest/content/table 哈希）。
- 校验前置：先运行现有独立 Python 与 DuckDB SQL 引擎的 C3、C13 对账；任一未
  `accepted=true` 或存在未解释差异即抛出 `RecomputeVerificationError`，不写出结果或验证报告。
- 结果 JSON 写入采用独占创建（拒绝覆盖已有文件），字段与顺序确定，不含墙钟时间。
- 可选 `--verification-dir` 以独占方式保存 C3/C13 原始对账报告；验证报告哈希写入结果 JSON。
- 可选 ExperimentStore 快照保存成功/失败实验、命令、参数、代码版本、输入表哈希、
  汇总结果 Parquet、结果与验证报告附件；快照审计哈希可独立校验。
- 谱系记录冻结数据 `dataset_id`、`content_sha256`、`manifest_sha256`、所有表哈希与行数、
  冻结研究脚本（phase-3/4/5）SHA-256、recompute 包源文件 SHA-256 与统一口径版本。
- 归档对比只读取旧结果并记录其 SHA-256，计算叶路径差异（数值容差 `1e-12` 相对/绝对），
  不修改旧文件；阶段五旧 `ew_20d` 按口径映射到新 `ew_broad_20d`。

## 2. 三个研究阶段的重算方式

- **阶段三质量分析**：从冻结 `events` 取 `weekly_macd` 的 `allowed_any` 事件，使用冻结
  `quality_analysis` 的统计函数（周聚类、bootstrap 10,000 次 seed 20261210、Holm、
  时机切片、板块、稳定性、分类），但把交易收益计算替换为共享 `compute_ledger` 的
  `canonical_phase3_simulate`（含佣金资金约束与十进制整手）；执行后恢复冻结模块原函数。
- **阶段四四候选比较**：从冻结 `events`/`daily_macd` 还原 C1–C4 候选（C1/C2 首次放行日、
  C3 `first_decision_date` 且 `allowed_first=false`、C4 日线金叉日），使用冻结
  `run_phase4_comparison.summarize` 与 `net_income_compare.horizon_result` 计算，逐事件
  明细再用共享 `compute_ledger`/`compute_benchmark_return` 校验净收益、毛收益、基准与超额；
  另将 C3 逐事件明细与独立 C3 对账报告中的 610 个（305 事件 × 2 成本）Python 行交叉核对。
- **阶段五 C13**：以已接受的 C13 Python-vs-DuckDB 对账报告为前置，从对账事件行还原四组合
  （`c13`、`ew_same_pool_20d`、`ew_broad_20d`、`benchmark_510300`）的汇总指标、逐年、滚动
  3 年、再平衡明细、差价与 30 万口径金额；仅允许注册的机器精度差异，语义或未解释差异阻断。
- **归档对比**：独立计算新旧 JSON 差异并保留旧结果哈希；不做旧结果覆盖或数值回写。

## 3. 真实 WSL 研究环境重算

输入冻结包（只读）：
`/home/quant/quant-runs/research-freeze-20261215/wsl-phase2-5-20261215`

- `dataset_id`: `wsl-phase2-5-20261215-1de98c0058e8`
- `content_sha256`: `1de98c0058e869648daddbf8919d961d2afeaa27a43fdcea8841ecc155e7caa8`
- `manifest_sha256`: `4714cca316c22ea1f1e74300256d76bb56b66e41c8cc20aa6e4096a8cb4a1666`
- 研究窗口：`2020-01-02..2026-11-13`；日历开市日 1,663；事件 2,946（周线 541 /
  日线 2,405）；行情 40 只 ETF。

执行命令（最终代码提交 `4099299fcb46061523be1eaa329b743fdadfe0e3` 的 WSL 测试检出）：

```bash
cd /home/quant/projects/quant-platform-tests/app/backend
env -i HOME=/home/quant PATH=/usr/bin:/bin LANG=C.UTF-8 \
  PYTHONPATH=/home/quant/projects/quant-platform-tests/app/backend \
  /home/quant/quant-dev/.venv/bin/python -m qp.research.recompute run \
  --dataset /home/quant/quant-runs/research-freeze-20261215/wsl-phase2-5-20261215 \
  --out /home/quant/quant-runs/research-recompute-20261216/historical-recomputation-verified.json \
  --verification-dir /home/quant/quant-runs/research-recompute-20261216/verification-verified \
  --experiments-root /home/quant/quant-runs/research-recompute-20261216/experiments \
  --experiment-id exp-historical-full-recompute-20261216-verified \
  --archive-phase3 /home/quant/quant-runs/phase3-quality-20261210/analysis-20261210.json \
  --archive-phase4 /home/quant/quant-runs/phase4-profit-candidates-20261210/phase4_comparison.json \
  --archive-phase5 /home/quant/quant-runs/phase5-rotation-20261210/c13-evaluation-20261210.json
```

产物（均只存研究环境，未提交仓库）：

| 产物 | 字节 | SHA-256 |
|---|---:|---|
| `historical-recomputation-verified.json` | 7,657,563 | `f85170564ac60c16f980421fd19054c2e4ab8e870e7614a9550d6a53cb435210` |
| `verification-verified/c3-reconciliation.json` | 2,265,229 | `4a6538b0c7ea2dad3438d723441c7b6914cf48f82b722cd417d6a2ab2b638fbe` |
| `verification-verified/c13-reconciliation.json` | 5,006,116 | `e1f58169a9981c73e0441913a00539d633b20bc50d28dd08f012da9114bb3e0e` |

实验快照：`exp-historical-full-recompute-20261216-verified`，状态 `succeeded`，
`results_rows=9`（阶段三 1 + 阶段四 4 + 阶段五 4 汇总行），`results.parquet` 9 行
SHA-256 `49ecb0a01b14c70fdd5090c6a3ad99b467bfdc39d855861df0bc448402f47688`；
审计记录 SHA-256 `e8ae6b46b3313476e14eac6e63c77e4ddb62adbaef070566242f67ecf812c537`；
`ExperimentStore.verify_experiment` 返回 `ok=true`，实验命令字段记录完整参数。早期试跑快照
`exp-historical-full-recompute-20261216-v1` 与 `...-final` 亦保留在同一实验目录审计链中，
数值结果与最终产物一致。

独立对账结果（作为发布前置）：

- C3：1,082 键（541 事件 × 2 成本模型）全部匹配，差异 0，`n_unexplained=0`，
  `accepted=true`。
- C13：257 键（4 组合调仓/摘要），476 项差异全部为已登记 `numeric_precision`
  （`c13_floating_accumulation`，相对/绝对阈值内），`n_unexplained=0`，`accepted=true`。

## 4. 重算结果摘要

### 4.1 阶段三（统一口径，281 个 `allowed_any` 事件，97 个周聚类）

| 指标 | 重算值 |
|---|---:|
| T+20 平均净收益 / 中位净收益 | +0.4290% / -0.3590% |
| T+20 平均超额 / 中位超额 | +0.6717% / +0.2637% |
| T+20 平均超额 95% CI / p | [-0.2990%, +1.6232%] / 0.1702 |
| T+20 双倍成本平均 / 中位净收益 | +0.2686% / -0.5183% |
| 时机切片 `critical` 平均超额 / CI / p | +2.4468% / [+0.4178%, +4.6832%] / 0.0128 |
| 判定 `classification` | `insufficient`（`ci_includes_zero`） |

稳定性检查全部通过（6 个有样本年中 4 年中位超额 >0；留一年均值全部 >0）。与旧归档
`analysis-20261210.json` 相比结论不变；711 个叶路径差异来自将冻结
`quality_analysis.simulate` 替换为统一口径的佣金资金约束。独立核对显示 281 个事件中
279 个受旧实现影响：旧实现按浮点整手且未把佣金纳入资金约束，最多多买 1,400 份
（primary 最多 700 份、double 最多 1,400 份），旧买入金额加费用最多超出名义本金约
599.90 元；统一口径按十进制同时满足比例与最低佣金约束，任何事件均不透支。其余统计逻辑
和协议定义未改，`classification` 与事件计数一致。

### 4.2 阶段四（phase4.first-decision.v2，四候选，T+20，扣成本）

| 候选 | 事件/成熟 | 周聚类 | 平均净收益 | 中位净收益 | 双倍成本 平均/中位 | p（均值=0） | Holm 阈值 | 值得 v2 |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| C1 | 281 / 280 | 97 | +0.4290% | -0.3590% | +0.2686% / -0.5183% | 0.5598 | 0.0250 | 否 |
| C2 | 44 / 43 | 19 | +1.6318% | +1.4924% | +1.4696% / +1.3301% | 0.1496 | 0.0125 | 否 |
| C3 | 305 / 303 | 126 | +0.6293% | -0.2526% | +0.4686% / -0.4121% | 0.2402 | 0.0167 | 否 |
| C4 | 1,070 / 1,059 | 169 | -0.1605% | -0.4822% | -0.3201% / -0.6415% | 0.6784 | 0.0500 | 否 |

- 结论：4 个候选都不达标，没有 v2 假设；周线 MACD + ETF 撑不起覆盖开支目标。
- C2 单仓位容量约 1.0 次/年、单次金额 +4,477 元、年金额覆盖 1.24%；2020–2025 按选中
  交易复利年化 +3.88%；C3（新定义 305 个首次拦截事件）平均 +0.6293% 但中位为负，
  单仓位容量约 6.5 次/年、年金额 -4,925 元（覆盖 -1.37%）。
- 旧归档 `phase4_comparison.json` 中 C3 仍是旧口径 260 个事件；重算按当前冻结协议
  使用 305 个 `allowed_first=false` 事件，并对 C1/C2/C4 使用统一整手含费口径。
  `archive_comparison.phase4` 对 `candidates`、`holm_family`、`overlap_week_keys`、
  `any_worth_v2_hypothesis`、`conclusion` 五个结果段记录 243 个旧/新叶路径差异；
  `meta` 段（9 个路径）不参与结果比较，旧文件未改。

### 4.3 阶段五（phase5.same-pool.v2，2020-01-02..2026-11-13，84 次调仓）

| 组合 | 总收益 | 年化 | 波动 | Sharpe | 最大回撤 | 平均换手/次 |
|---|---:|---:|---:|---:|---:|---:|
| C13 轮动 | +87.61% | +9.59% | 24.28% | 0.51 | 40.11% | 45.29% |
| 同池等权 `ew_same_pool_20d` | +54.88% | +6.58% | 18.48% | 0.45 | 27.18% | 8.12% |
| 宽池等权 `ew_broad_20d` | +51.38% | +6.22% | 18.62% | 0.43 | 28.72% | 6.79% |
| 510300 买入持有 | +10.82% | +1.51% | 19.01% | 0.18 | 42.13% | 99.80%* |

\* 基准为单次首日买入持有；`avg_turnover` 是首次建仓换手率口径。

- 区间总收益差：`top_minus_same_pool=+32.73pp`、`same_pool_minus_broad=+3.50pp`、
  `top_minus_broad=+36.23pp`（满足可加恒等式）；年化差分别为 +3.02pp / +0.35pp / +3.37pp。
- 30 万口径：C13 年化折算 **+28,777 元/年**，覆盖 360,000 的 **7.99%**。
- 旧归档 `c13-evaluation-20261210.json` 的 C13 为 +69.16% / +7.95%；旧 `ew_20d`（宽池）
  的既有汇总数值字段与重算 `ew_broad_20d` 及当前冻结脚本一致。旧报告早于 P1 的 C13
  开盘成交/收盘估值/缺价与现金舍入修复，也没有同池等权组合。重算在当前 WSL 环境直接跑
  当前冻结 `c13_evaluation.py` 的原始快照输出，与重算结果就共同汇总字段、spreads 和
  `money_300k` 差异 0、再平衡次数一致；当前脚本的完整 nav 序列与旧结果字段不在新输出
  结构中，已在 `archive_comparison.phase5.uncompared_fields_by_portfolio` 列明。37 个共同
  字段的旧/新叶路径差异及新增 `ew_same_pool_20d` 记录在 `archive_comparison.phase5`，
  旧文件未改。

## 5. 交叉核对与测试

- 当前冻结脚本对原始快照直接运行（输出置于研究环境新目录 `crosschecks/`，未改旧文件）：
  - `run_phase4_comparison.py` 输出与重算阶段四 C1–C4 候选汇总/事件结果差异 0；
  - `c13_evaluation.py analyze` 输出与重算阶段五四组合汇总/逐年/滚动/换手差异 0，spreads
    与 money_300k 相等；
  - `quality_analysis.py analyze` 使用冻结旧 `simulate`，与重算的 711 个叶路径差异全部
    对应统一口径佣金资金约束，判定/结论不变。
- 新增测试 `tests/test_historical_recompute.py`（10 项）与
  `tests/test_historical_recompute_properties.py`（3 项 Hypothesis 属性：统一整手不借现金且
  与共享账本一致、归档对比对数值变化敏感且不改旧文件、结果确定性与严格 JSON）。
- 定向测试：`python -m pytest -q --run-assets tests/test_historical_recompute.py
  tests/test_historical_recompute_properties.py tests/test_research_validation_c13.py
  tests/test_research_validation_reports.py` → **22 passed**。
- 全量 WSL 后端与资产回归（`/home/quant/quant-dev/test-backend`，包含全部后端与仓库资产
  测试）：**1,418 passed, 7 warnings**（新增 13 项测试全部包含在内）。
- `ruff check` 与 `ruff format --check` 通过（后端全量由 CI 复核）。

### 独立审查（另一会话）

- 独立审查结论 **ACCEPT**（对象 `47be0a0e6f2fa665a22332b9fe5f5b5be56801f5`），复跑新增
  11 项测试、4 文件定向套件 20 项、受影响验证测试 31 项均通过；独立核对真实产物哈希、
  `ExperimentStore.verify_experiment`、旧归档未变化、C3/C13 对账计数、400,000 组随机价格
  的资金约束与账本恒等式（最大相对误差 ~1.15e-15，零资金违约）及阶段三 279/281 事件差异。
- 审查提出并在 `4099299fcb46061523be1eaa329b743fdadfe0e3` 修复的非阻断项：归档比较对空
  字典/非字典段/`bool` 与整数类型差异的漏报，以及阶段五未比较字段未显式披露；公共阶段函数
  绕过对账接受检查；CLI 未捕获 `ValidationError`、未在写入前校验非法 experiment id、
  未拒绝符号链接输出路径、实验命令记录不完整；`_verify_case` 现在同时要求
  `n_unexplained=0`、空 `integrity_errors`，并仅在有差异时附带解释登记表；`47be0a0`
  修复了极端价格下属性测试恒等式绝对容差过严（改用相对 1e-12）。
- 文档已按审查复核结果更正（阶段三旧实现多买范围 100–1,400 份、阶段五未比较字段、
  阶段四归档比较段范围与 9 个 `meta` 路径说明）。
- 仍未消除的限制：阶段三及阶段四 C1/C2/C4 尚无独立 DuckDB SQL 引擎对账（使用冻结统计
  逻辑 + 共享统一账本逐事件校验，C3 另有独立行级核对）；CLI 先写结果文件再写实验快照，
  两个文件间不做跨文件事务（实验快照失败时返回非零错误，结果文件保留）；其余研究限制
  见下节。

## 6. 边界、未解决差异与后续

- 旧研究结果全部保留原文件与哈希，不覆盖、不隐藏差异；新旧差异通过独立
  `archive_comparison` 与上文解释呈现。
- 冻结数据集仍只有单一 `as_of=2026-11-13` 的 40 只 ETF 池，存在历史时点资格/幸存者偏差；
  日线成交量不能证明开盘实际成交深度；这些限制不在重算中消除，需在后续独立统计验证和
  实盘样本中披露。
- 独立 DuckDB SQL 对账覆盖 C3 T+20 与 C13 同池四组合（本次真实数据全部通过）；阶段三
  与阶段四 C1/C2/C4 使用冻结研究引擎 + 共享统一账本逐事件校验与 C3 独立交叉核对，尚未
  扩展独立 SQL 到全部候选或逐事件阶段三。
- 本次只重算冻结主窗口 2020-01-02..2026-11-13，不包含 2015–2019 连续补跑；历史统计
  显著性、多重检验与独立样本验证仍是后续阶段。
- 本次未部署生产、未修改生产数据/定时器、未回填正式记录、未修改冻结研究证据、未启用
  实盘或放宽晋级门槛。
