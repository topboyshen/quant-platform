# 独立统计验证 · 2026-12-16

本记录对应分支 `feat/independent-statistical-validation-20261216`（起点 `main`
`2c2e0d25514da16e18c74e910da907ed4d260145`，即 PR #199 合并提交）。范围是对
已验证的真实历史全量重算结果做**独立统计验证**：重新实现统计计算、滚动/时间切分
稳定性检验、置换检验与多重检验校正、组合再平衡区间与配对差异检验。不修改冻结研究
证据、旧报告、生产数据、定时器或部署，不启用实盘，不降低策略晋级门槛，不生成新的
v2 候选结论。

## 1. 入口、输入门禁与原则

新增包 `app/backend/qp/research/statistics/`，CLI：

```bash
cd app/backend
python -m qp.research.statistics validate \
  --dataset <frozen-dataset-dir> \
  --recompute-report <verified-recomputation.json> \
  --out <new-statistics-report.json> \
  [--experiments-root <dir> --experiment-id <id>]
```

- 输入门禁：要求重算报告格式 `qp-research-recomputation`、schema `1.0`、统一收益口径
  `equity_net_same_cost_v1`；C3/C13 对账均 `accepted=true`，`n_unexplained` 必须为整数 0
  （拒绝布尔、浮点、字符串或空值），`summary.accepted=true`、`summary.n_unexplained=0` 且
  `integrity_errors` 为空列表；三阶段结果（phase3/4/5）与各候选/组合/事件行结构完整，
  非法形状一律转为 `StatisticsInputError`；报告内 `dataset_id`、`content_sha256`、
  `manifest_sha256` 必须与只读打开校验后的冻结数据集一致，`meta.min_clusters` 若存在须与
  固定协议阈值一致。任一不满足即 `StatisticsInputError`，不写出报告。
- 独立实现：统计模块不导入冻结的 phase-3/4/5 研究脚本或它们的 bootstrap 辅助函数；
  自己实现周聚类、cluster bootstrap、符号翻转置换检验、Holm 校正、移动块 bootstrap、
  年度/滚动/分段与再平衡配对统计。
- 结果一致性：独立复算的 phase4 四候选全样本字段与 phase3 T+20 全样本/critical 切片
  必须与已验证重算报告一致（容差 `1e-12`）；阶段五年逐收益连乘必须与公布总收益一致
  （容差 `1e-9`，`return_status=available` 时缺失收益/总收益视为不一致）。任何不一致抛出
  `StatisticsVerificationError`，阻断输出。
- 结果 JSON 确定性排序、严格 JSON（在写文件前递归拒绝任何 NaN/Infinity，而不是转成字符串）、
  独占写入拒绝覆盖/符号链接；负累计收益的年化值返回 `None` 而非复数；重复再平衡日期或
  非正 NAV 拒绝；CLI 先校验重复/控制字符 experiment id，结果先在临时文件生成并完成
  ExperimentStore 快照后再原子替换到目标路径，失败不残留输出文件并写入失败审计。
- 明确披露：候选与策略池都是在同一全样本上选出的，不是盲测；2026 截至 2026-11-13 为
  部分年度；没有 2027 live 或未使用留出期，故 `same_data_exploration=true`、
  `independent_unseen_holdout=false`、`promotion_allowed=false`。本阶段不产生 v2 晋级。

## 2. 方法与固定参数

- 候选事件（C1–C4，T+20）：按 `decision_date` 的 ISO 周聚类（与冻结协议一致），
  primary/double cost 分别独立复算；cluster bootstrap 10,000 次 seed `20261210`
  （复现协议 CI/p）；符号翻转置换检验 10,000 次 seed `20261211`（两侧 p 与正向单侧 p）；
  Holm-Bonferroni 家族 C1–C4，α=0.05（全样本及两个分段分别校正）。
- 时间稳定性：逐年 2020–2026 走步统计（mean/median net、mean/median excess、双倍成本
  均值、正负年份）；滚动 3 年窗口 2020–2022/2021–2023/2022–2024/2023–2025/2024–2026
  （最后一个含 2026 部分年，已标记）；预注册分段 `early_2020_2022`（2020–2022 三个完整年）
  与 `late_2023_2025`（2023–2025 三个完整年），分别计算 cluster bootstrap CI/p、置换 p 与
  double cost 均值/中位。样本门槛固定为：全样本 C1 30 个周聚类、C2–C4 12 个周聚类且需
  至少 3 个有样本年份；分段统一使用 12 个周聚类（不随候选变化）；不使用重算报告中可被
  篡改的 `meta.min_clusters` 作为计算阈值。
- 组合（C13、同池等权、宽池等权、510300）：逐年收益连乘核对公布总收益；日历 3 年滚动
  分段与 early/late 三个完整年分段；再平衡收盘到收盘区间收益（83 个约 20 交易日区间，
  排除首个建仓前 stub 与最后再平衡后片段），循环移动块 bootstrap（块长 4，10,000 次
  seed `20261210`）与符号翻转置换（10,000 次 seed `20261211`）；配对差异使用共同再平衡
  区间（C13−同池、C13−宽池、同池−宽池），三比较家族做 Holm 校正（因比较相关，标注为
  探索性）。基准仅 1 次再平衡，区间统计标记 `unavailable`，仅报告年度/滚动分段。
- 明确限制：没有使用日度 NAV 路径重采样（区间收益来自再平衡收盘 NAV）；分段/滚动结果
  是同一数据上的时间稳定性诊断，不是独立未见样本确认。

## 3. 真实 WSL 运行与产物

输入：

- 冻结数据集：`/home/quant/quant-runs/research-freeze-20261215/wsl-phase2-5-20261215`
  `dataset_id=wsl-phase2-5-20261215-1de98c0058e8`，content
  `1de98c0058e869648daddbf8919d961d2afeaa27a43fdcea8841ecc155e7caa8`，manifest
  `4714cca316c22ea1f1e74300256d76bb56b66e41c8cc20aa6e4096a8cb4a1666`。
- 已验证重算报告：`/home/quant/quant-runs/research-recompute-20261216/historical-recomputation-verified.json`
  （文件 SHA-256 `f85170564ac60c16f980421fd19054c2e4ab8e870e7614a9550d6a53cb435210`，
  canonical content SHA-256 `f69f1eadcfed8c160fa701f161267dc446f009e4214bee432fd958fe27013e4a`）。

命令（代码提交 `94b203cfdec8e946f6718d54dd8e17480280c5a5` 的 WSL 检出）：

```bash
cd /home/quant/projects/quant-platform-tests/app/backend
env -i HOME=/home/quant PATH=/usr/bin:/bin LANG=C.UTF-8 \
  PYTHONPATH=/home/quant/projects/quant-platform-tests/app/backend \
  /home/quant/quant-dev/.venv/bin/python -m qp.research.statistics validate \
  --dataset /home/quant/quant-runs/research-freeze-20261215/wsl-phase2-5-20261215 \
  --recompute-report /home/quant/quant-runs/research-recompute-20261216/historical-recomputation-verified.json \
  --out /home/quant/quant-runs/research-statistics-20261216/stats-report-v2.json \
  --experiments-root /home/quant/quant-runs/research-statistics-20261216/experiments \
  --experiment-id exp-independent-statistical-validation-20261216-v2
```

产物（研究环境，未提交仓库）：

| 产物 | 字节 | SHA-256 |
|---|---:|---|
| `stats-report-v2.json` | 93,934 | `24f94a04c75623fe741b1f4b621bd9022995d485c861c1bae5629bb1423f475a` |

实验快照 `exp-independent-statistical-validation-20261216-v2`：状态 `succeeded`，
`results_rows=9`，`results.parquet` SHA-256
`88c3570d0422a48079fc75dc5e59471106d30022dfd876a79ceb3c28443f25b2`，
实验记录摘要（`experiment.json` / `audit.jsonl` 的 `record_sha256`）为
`43b4de60bd66a80c076e0c92d3f1892bd8bb910bd1346695c604761dee6a55b4`
（追加后的 `audit.jsonl` 文件整体 SHA-256 为
`ae2892c8976b171d6bb4f559c2364558cca5b370b78d116da947fc155a043aa3`），
`ExperimentStore.verify_experiment` 返回 `ok=true`；完整命令与参数已记录。首轮报告 v1
与实验快照 `...-v1` 保留在同一目录审计链中，修复后结果仅样本门槛/核对项数变化，统计数值
结论一致。

## 4. 验证结果

### 4.1 输入与一致性门禁

- phase4 四候选全样本复算与重算报告一致：`phase4_full_replication_ok=true`。
- phase3 T+20 全样本与 critical 切片 10 项核对全部一致：`phase3_t20_cross_check_ok=true`。
- phase5 四组合逐年收益连乘与公布总收益一致：`phase5_yearly_consistency_ok=true`
  （最大绝对差 2.22e-16）。

### 4.2 Phase 4 C1–C4（全样本 + 时间切分）

全样本（primary cost，周聚类；置换检验与协议 bootstrap 并列）：

| 候选 | 周聚类 | 平均净收益 | 协议 bootstrap p | 置换两侧 p | 置换正向单侧 p | 置换 Holm 校正 p | 全样本 Holm 通过 |
|---|---:|---:|---:|---:|---:|---:|---|
| C1 | 97 | +0.4290% | 0.5598 | 0.5585 | 0.2776 | 1.000 | 否 |
| C2 | 19 | +1.6318% | 0.1496 | 0.2038 | 0.0993 | 0.8152 | 否 |
| C3 | 126 | +0.6293% | 0.2402 | 0.2421 | 0.1214 | 0.8152 | 否 |
| C4 | 169 | -0.1605% | 0.6784 | 0.7226 | 0.6436 | 1.000 | 否 |

时间切分（完整年 early 2020–2022 / late 2023–2025；2026 仅列入逐年表）：

| 候选 | early 聚类 / 样本门槛 | early 平均净收益 / 置换 p | late 聚类 / 样本门槛 | late 平均净收益 / 置换 p | 正收益年份（2020–2026） | 正收益滚动 3 年窗口数 | early/late Holm 通过 |
|---|---:|---:|---:|---:|---|---:|---|
| C1 | 20 / 是（≥12） | -0.4609% / 0.6520 | 59 / 是 | +1.3947% / 0.1752 | 3（2021,2024,2025） | 2/5 | 否/否 |
| C2 | 8 / 否（<12） | +2.3107% / 0.0763 | 7 / 否（<12） | +0.8876% / 0.8620 | 3（2021,2025,2026） | 4/5 | 否/否 |
| C3 | 77 / 是 | +1.1609% / 0.0923 | 33 / 是 | -0.4711% / 0.6615 | 3（2020,2025,2026） | 2/5 | 否/否 |
| C4 | 33 / 是 | +0.6141% / 0.5083 | 108 / 是 | +0.2193% / 0.7253 | 4（2020,2021,2024,2025） | 3/5 | 否/否 |

说明：C2 的 early 分段协议 bootstrap p=0.0352，但仅 8 个周聚类（<12，样本门槛未达）、
置换两侧 p=0.0763，且 late 仅 7 个聚类、Holm 校正不通过；不能据此作为晋级依据。
所有候选全样本和两分段置换 Holm 均不拒绝，结论与重算阶段一致：无 v2 假设。

### 4.3 Phase 5 组合与配对区间检验

逐年收益（2026 截至 11-13）：

| 组合 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026* | 正收益年数 | 正收益滚动 3 年窗口 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| C13 | +44.41% | +8.39% | -13.92% | -2.71% | +8.35% | +50.65% | -12.32% | 4 | 3/5（2020–22、2023–25、2024–26*） |
| 同池等权 | +30.44% | +6.01% | -15.11% | -0.65% | +14.15% | +28.36% | -9.37% | 4 | 3/5 |
| 宽池等权 | +32.54% | +4.78% | -17.06% | -1.00% | +14.19% | +28.24% | -9.35% | 4 | 3/5 |
| 510300 | +28.18% | -4.03% | -20.10% | -9.76% | +17.34% | +20.81% | -11.85% | 3 | 2/5（2023–25、2024–26*） |

early 2020–2022 / late 2023–2025 年化：C13 +10.45% / +16.67%；同池等权 +5.49% / +13.33%；
宽池等权 +4.82% / +13.18%；510300 -0.58% / +8.55%。

再平衡区间统计（83 个收盘到收盘区间，移动块长 4，10,000 次）：

| 组合 | 区间均值 | 区间中位 | 正收益区间率 | 块 bootstrap 95% CI | 块 bootstrap p | 置换两侧 p | 置换正向单侧 p |
|---|---:|---:|---:|---|---:|---:|---:|
| C13 | +0.9506% | +0.8807% | 54.2% | [-0.3929%, +2.3312%] | 0.1670 | 0.1666 | 0.0852 |
| 同池等权 | +0.6944% | +0.2193% | 54.2% | [-0.3287%, +1.7495%] | 0.1786 | 0.2546 | 0.1281 |
| 宽池等权 | +0.6646% | +0.2878% | 51.8% | [-0.3562%, +1.7211%] | 0.1984 | 0.2770 | 0.1403 |
| 510300 | 不可用（仅 1 次再平衡） | — | — | — | — | — | — |

配对区间差异（共同 83 个区间，三比较 Holm 家族）：

| 比较 | 区间均值差 | 中位差 | 正差异率 | 块 bootstrap 95% CI | 块 bootstrap p | 置换两侧 p | 置换 Holm 校正 p | 通过 |
|---|---:|---:|---:|---|---:|---:|---:|---|
| C13 − 同池等权 | +0.2562% | +0.8413% | 55.4% | [-0.5872%, +1.0648%] | 0.5340 | 0.5631 | 1.000 | 否 |
| C13 − 宽池等权 | +0.2859% | +0.8239% | 56.6% | [-0.5748%, +1.1144%] | 0.5012 | 0.5238 | 1.000 | 否 |
| 同池等权 − 宽池等权 | +0.0297% | -0.0004% | 49.4% | [-0.0849%, +0.1475%] | 0.6262 | 0.5705 | 1.000 | 否 |

结论：C13 的区间/年度正收益点在 83 个再平衡区间与配对差异检验下均未达到统计显著；
年度与 early/late 差异存在明显阶段依赖；不构成策略优势确认或上线依据。
`promotion_allowed=false`、`independent_unseen_holdout=false` 保持。

## 5. 测试与回归

- 新增 `tests/test_statistical_validation.py` 10 项与
  `tests/test_statistical_validation_properties.py` 5 项 Hypothesis 属性测试
  （bootstrap/块 bootstrap 边界与确定性、置换检验边界与正单侧单调、Holm 校正边界与单调、
  事件周聚类均值范围/周键完整；另覆盖端到端复算一致性、篡改/未验证报告阻断、输入门禁
  类型与形状校验、分段/全样本门槛、严格 JSON 拒绝非有限值、负年化与异常 NAV、CLI 失败
  审计与不可变写出、多年滚动/分段/配对区间）。
- 定向测试（默认模式与 `--run-assets`）：`python -m pytest -q tests/test_statistical_validation.py
  tests/test_statistical_validation_properties.py` → **15 passed**。
- 全量 WSL 后端与资产回归（最终提交，包含全部后端与仓库资产测试）：**1,433 passed, 7 warnings**，退出码 0。
- `ruff check` 与 `ruff format --check`：新包与测试通过（后端全量由 CI 复核）。

### 独立审查与修复（另一会话）

- 首轮独立审查在 `f23ae897...` 上确认核心真实数据复算完全一致、产物可字节复现，但给出
  **REJECT** 及非阻断/契约问题；已在 `94b203cfdec8e946f6718d54dd8e17480280c5a5` 修复：
  - 分段样本门槛统一使用声明的 12（C1 early 20 个聚类现为 `sample_ok=true`），全样本
    `sample_ok` 增加至少 3 个样本年条件，并固定使用 C1=30、C2–C4=12 协议阈值，不信任可被
    篡改的 `meta.min_clusters`（若存在且与协议不符直接拒绝）。
  - `n_unexplained` 严格要求整数 0（拒绝布尔/浮点/字符串/空值）、校验
    `summary.n_unexplained=0` 与空 `integrity_errors`；畸形报告结构统一转为
    `StatisticsInputError`；CLI 捕获更多异常类型并输出 JSON 错误。
  - 写文件前完成严格 JSON 序列化；递归拒绝 NaN/Infinity 而不是转成字符串；非有限输入在
    bootstrap/块 bootstrap/置换检验中直接拒绝；负累计收益年化返回 `None` 而非复数；
    重复再平衡日期或非正 NAV 拒绝；`return_status=available` 时缺失年度/总收益视为不一致。
  - CLI 先校验重复/含控制字符的 experiment id；结果先在临时文件生成并完成 ExperimentStore
    快照后再原子替换到目标路径；失败不残留输出文件并尽可能写入失败审计；畸形 JSON/缺失
    报告在 dataset 句柄赋值后触发失败审计。
  - 修复后重新运行真实 WSL 验证生成 `stats-report-v2.json`（SHA-256
    `24f94a04...f475a`）与实验 `...-v2`，统计数值结论不变，仅 C1 early `sample_ok`、
    phase3 核对项数（10 项）和报告哈希变化；新增 4 项回归测试（共 15 项）。
- 修复增量已请求独立审查复核，最终结论见 PR 验收回执。

## 6. 边界与残余限制

- 这是同一全样本上的独立统计复算与时间稳定性/滚动诊断，不是盲测或未见样本 OOS 确认；
  2027 live 或未使用留出期才能提供真正的独立确认。
- 组合区间统计使用再平衡收盘 NAV，未对日度 NAV 路径或盘中执行细节做重采样；基准仅
  1 次再平衡，无区间序列；区间统计排除首个 stub 与最后再平衡后片段。
- 配对差异三个比较并非独立（C13−宽池 = C13−同池 + 同池−宽池），Holm 结果按探索性
  披露；C2 早期分段样本极小，bootstrap 与置换结论不一致，已如实列报、不作晋级依据。
- 阶段三 T+5/T+10 与 phase3 全部板块/分类没有逐事件行在此模块中独立复算；本次独立
  统计验证聚焦 T+20 候选结论与阶段五组合结论，并在重算报告一致性校验中覆盖 phase3
  T+20 全样本与 critical 切片。
- 原有研究数据偏差（2026-11-13 静态 40 ETF 池、历史资格缺失、日线成交量无法证明开盘
  深度）不在本阶段消除。
- 本次未部署生产、未修改生产数据/定时器、未回填正式记录、未改动冻结研究证据、未启用
  实盘或放宽晋级门槛。
