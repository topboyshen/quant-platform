# 研究门禁与独立验证加固 · 2026-12-18

本记录对应独立开发分支 `fix/research-gate-verification-20261218`（基于
`research-completion-20261217` `3aaa1a851c526f5203a4059fb75eac5393d77a3c`）。
它只加固验证、重算与统计门禁，不改变冻结研究源码、冻结数据或任何 2026-12-17
生产部署验证记录；不修改生产配置、数据库或观察根。

## 1. 独立审查发现的代码门禁问题（已先写回归测试复现）

独立对抗性复核确认以下问题可在独立环境中复现，修复前相关回归测试运行结果为
**10 failed, 2 passed**（失败记录保留）：

1. **空对账可被接受**：`reconcile_results` 在两侧均无输出键时生成 0 差异报告并
   `accepted=true`；phase4/phase3 空结果或加载失败时可被误当作已验证。
   - 修复：`qp/research/validation/compare.py` 对空键集写入 `empty_results`
     完整性错误并令 `accepted=false`。
2. **接受门禁过于宽松**：`require_accepted_report` 只做 truthy 判断，允许
   `n_unexplained=false`、缺失 `integrity_errors` 或非列表值。
   - 修复：`qp/research/recompute/common.py` 要求 `accepted is True`、
     `n_unexplained` 为非 bool 的整数 0、`integrity_errors` 为存在且为空的列表。
3. **phase3 重算未要求独立对账报告且未校验覆盖范围**：此前
   `recompute_phase3` 不接收/不验证 phase3 对账结果，空报告也可通过。
   - 修复：`qp/research/recompute/phase3.py` 接收 `validation_phase3_report`，
     调用严格接受门禁，并核对报告 Python 事件键集合与冻结 `weekly_macd`
     `allowed_any` 事件 × T+5/T+10/T+20 × primary/double 完全一致；缺键/多键/
     非法行抛出 `RecomputeVerificationError`。`runner.py` 传入真实验证报告。
4. **phase3 价格基础不一致**：Python phase3 适配器沿用 `coalesce(adj_*, raw_*)`，
   `adj_*` 为 NULL 时与冻结价格基础（存在复权记录时使用 adj 值）不一致；
   SQL 的 `bars_present` 只检查部分日期/字段，遇 NULL 复权字段可能判为可交易。
   - 修复：`python_phase3.py` 新增 `load_phase3_bars`，按冻结 SQL 的
     `case when a.code is null then b.* else a.adj_* end` 语义加载，并跳过 OHLC
     非有限/非正的行；`sql_phase3.py` 的 `bars_present` 要求入场与出场日全部
     OHLC 均存在、有限且为正。`recompute/phase3.py` 使用同一冻结价格基础加载器。
5. **C13 多年窗口硬编码 2026-12-31**：Python C13 加载器与 SQL 默认 `bar_end`
   限制在 2026-12-31，2027 年自然观察窗口会提前截断或失败。
   - 修复：`python_c13.py` 新增 `_load_c13_bars`，按 manifest
     `research_window.end` 扩展上限（不改变历史 2026 窗口查询范围）；
     `sql_c13.py` 仅在 manifest 窗口晚于默认 `bar_end` 时覆盖内部 bar 上限，
     报告参数对历史与 2026 自然数据集保持不变。
6. **统计门禁只检查 c3/c13**：`qp/research/statistics/engine.py` 未强制四份验证
   报告中的 phase4/phase3 条目。
   - 修复：统计门禁要求 `verification` 中 `c3`、`c13`、`phase4`、`phase3`
     四个条目全部 `accepted=true`、`n_unexplained == 0`、摘要接受且无完整性错误。
7. **自然源文档口径**：`natural/builder.py` 文档字符串误写宏观数据来自 Yahoo；
   实际抓取 FRED（VIXCLS/DGS10/DCOILWTICO）。已更正文档字符串，抓取与对齐逻辑未变。

## 2. 回归测试

新增/加强测试位于：

- `app/backend/tests/test_research_validation_phase4_phase3.py`
  （空对账拒绝、C13 2027 窗口、phase3 NULL 复权字段价格基础）
- `app/backend/tests/test_historical_recompute.py`
  （严格接受门禁、phase3 对账报告要求与事件覆盖交叉校验）
- `app/backend/tests/test_statistical_validation.py`
  （四份验证报告缺失/拒绝/非法计数均拒绝）

在 nnG8 独立 worktree 运行受影响的研究验证、重算与统计测试（含 `--run-assets`）：
**78 passed**。命令：

```bash
cd /home/ubuntu/worktrees/research-gate-verification-20261218
PYTHONPATH=app/backend /home/ubuntu/.venvs/qp-dev/bin/python -m pytest \
  app/backend/tests/test_historical_recompute.py \
  app/backend/tests/test_historical_recompute_properties.py \
  app/backend/tests/test_statistical_validation.py \
  app/backend/tests/test_statistical_validation_properties.py \
  app/backend/tests/test_research_validation_c3.py \
  app/backend/tests/test_research_validation_c13.py \
  app/backend/tests/test_research_validation_c13_review.py \
  app/backend/tests/test_research_validation_phase4_phase3.py \
  app/backend/tests/test_research_validation_properties.py \
  app/backend/tests/test_research_validation_reports.py \
  app/backend/tests/test_return_convention_research.py \
  --run-assets -q
```

## 3. WSL 独立复算与统计 v4（冻结证据保持不变）

在不修改冻结数据与原始证据的前提下，于独立 WSL 目录对冻结数据集
`wsl-phase2-5-20261215`（SQLite `2a6071…`、manifest `4714cca…`、content
`1de98c…`）重新执行四门禁对账、历史重算与统计验证：

- 四门禁重算结果：
  `/home/quant/quant-runs/research-recompute-20261218/historical-recomputation-verified-20261218.json`
  SHA-256 `3caffa99c1fbe080d9076916b9d7c2aec8f576451e5d226caeece62c94ff7dc3`
  - c3 验证报告 SHA-256 `d3676390e21366df697f58af0fd43725bdea6492480ce3303f84e6158548f28f`
  - c13 验证报告 SHA-256 `e1f58169a9981c73e0441913a00539d633b20bc50d28dd08f012da9114bb3e0e`
  - phase4 验证报告 SHA-256 `5ae3927dd7f0b10e734ced3671e431206776ecac7eeef176319182ba44b0cc49`
  - phase3 验证报告 SHA-256 `349e510896827cc9dc7ac524a51f07e8ea655618602198e643e14371679380f8`
- 统计 v4（四个验证输入全部接受，输入路径稳定）：
  `/home/quant/quant-runs/research-statistics-20261218/stats-report-v4.json`
  SHA-256 `38762523278178a10725633d0b41646745d20aa18f97bbc3e893273984f43384`
  - `results`、`summary`、`parameters` 的 JSON 与不可变 v3 报告完全一致；
  - v3 报告 `/home/quant/quant-runs/research-statistics-20261216/stats-report-v3.json`
    SHA-256 保持 `374fc016f58213d0f58f2d685ef3f60340a45aa345e9881ce230fc36d0a9290b`，
    未被覆盖或改写。

## 4. 文档修正与仍存限制（不夸大结论）

- `RESEARCH-COMPLETION-2026-12-17.md` 中 C2 逐年剔除说明已修正为：仅 C2 各折
  均正，其中 1 折聚类数 11 低于 12 的样本门槛（其余 18/17/15/15）；独立复核记录
  phase3 受影响计数为 278（非 279），v4 结果与 v3 一致。
- 仍存但已披露的低风险限制：
  - 2026 为部分年（至 2026-11-13），年度化仍按 3 个完整年折算，不能作为完整年度
    收益推断；为保持冻结统计协议 v2 可比性，本分支未改变该口径。
  - OOS 分折样本门槛存在 C1 30 / 分折 12 的不同阈值定义，报告已显式披露；
    不改变其“冻结样本时间稳定性诊断、非未见样本留出验证”的定位。
  - 数值解释阈值实现为 `delta <= 1e-12 * max(1, |left|, |right|)`；C13
    `c13_floating_accumulation` 差异（历史 476 项/257 键，自然 2026-12-17 112 项/59 键）
    全部为浮点累积库序列化差异，最大绝对差 9.31e-10、选择/成交字段零差异。
  - FRED CSV 仅提供收盘序列（不含盘中开盘），`oil_ambiguous` 在 FRED 源下保持
    false；宏观发布对齐已由独立复核回放确认，但历史 FRED 修订 vintage 不在冻结
    证据中，不能作 point-in-time 宏观修订推断。
  - 2015–2019 因数据缺失标记为不可验证；旧冻结目录中的矛盾结论不再作为依据，
    不伪造历史资格、point-in-time universe 或未来上市信息。
  - 静态 40 只当前池存在幸存者偏差（`risk_detected_static_current_pool`，
    `passed=false`），统计报告保持 `promotion_allowed=false`。
  - 归档的旧重算/`stats-report-v3` 证据链按不可变原则保留，其本身不含
    phase4/phase3 四门禁条目；可追溯链由新重算结果与 v4 提供。生产 `.157` 仍运行
    旧代码，本分支修复与 v4 尚未部署上线。
