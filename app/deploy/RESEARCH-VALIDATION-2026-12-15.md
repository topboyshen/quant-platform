# DuckDB 独立研究验证引擎 · 2026-12-15

本记录对应 PR 2（`feat/research-duckdb-validation-20261215`，分支基于 PR 1
`feat/research-freeze-20261215` 的 `8bdb22d`；依赖 PR #187 的冻结数据层）。范围仅限
C3 T+20 与 C13 的离线独立验证，不修改 `research/phase2..phase5` 冻结材料、旧结果、
生产数据库、定时器、部署或实盘开关。

## 1. 分层与共享边界

- 共享层（允许）：`qp.research.freeze` 冻结输入协议、字段定义、价格口径、可见时间；
  `qp.research.validation.parameters` 参数清单与参数表。
- 现有 Python 研究引擎（保持原文件不改）：通过适配器把冻结 Parquet 还原为原引擎输入：
  - `python_engine.py`：内存 SQLite（`calendar`/`bar`/`adjust_factor`）+ 事件 CSV 形态
    字典，调用 phase-4 `net_income_compare.horizon_result` 与 `build_candidates`；
  - `python_c13.py`：同一内存 SQLite，调用 phase-5 `build_calendar`、`load_bars`、
    `rebalance_plan`、`run_portfolio`；仅在运行时包装 `trade` 以捕获原引擎内部成交明细，
    不修改冻结脚本。
- DuckDB SQL 引擎（独立实现，不导入/不调用旧引擎核心逻辑）：
  - `sql_c3.py`：DuckDB SQL CTE 独立完成 C3 候选筛选、交易日索引、成熟度、成交判断、
    整手数量（Decimal）、佣金/最低佣金、滑点、现金、毛/净收益、基准、超额、MDD；
  - `sql_c13.py`：DuckDB SQL 独立完成 C13 交易日历、历史 session、信号池资格与动量排名、
    Top8/同池等权/宽池等权/基准目标、缺失与停牌判断、先卖后买排序成交（递归 CTE）、
    整手资金约束、佣金/滑点、现金 4 位小数银行家舍入、NAV 估值、组合指标/年度/滚动统计。
- 对账器 `compare.py`：逐事件/逐调仓/逐组合输出 Python 与 SQL 结果、入选/排除原因、
  每个字段差异与差异类型、已解释差异登记、最小可复现样本、机器可读 JSON 报告。

## 2. 覆盖矩阵

| 场景 | 覆盖位置 |
|---|---|
| 前视偏差 / 未来数据追加 | C3 未来窗口扩展与大额后续价格变动不改变较早事件；C13 未来扩展不改变共同调仓；PR1 `as_of`/未来行检查 |
| 乱序修订 | PR1 插入顺序不影响内容哈希；PR2 乱序快照与修订前后版本隔离 |
| 精度变化 | C3 六位小数行情；C13 六位小数行情与跨年调仓；C13 机器精度差异登记 |
| 停牌 / 零成交量 | C3 入场与出场 `volume=0 -> unfillable`；C13 目标零成交量 `missing` 且不取消其他标的 |
| 缺失行情 | C3 入场/出场缺失 `missing_price`，持仓日缺失使 MDD 留空但保留已核实净收益；PR1 缺失复权字段不回退原价 |
| 涨跌停 | C3 涨停/跌停价且零成交量不可成交；正成交量时按冻结协议仅以成交量作为成交证据（限制单列） |
| 最低佣金 | C3 自定义零费率成本模型触发最低 5 元买卖佣金；C13 小额调仓最低佣金 |
| 现金不足 | C3 一手含佣金超 100 万不可买；C13 买入按可用现金缩减数量 |
| 跨年持仓 | C3 2024-12→2025 成熟；C13 2024-12/2025 跨年调仓 |
| 重复事件 | PR1 构建期 `duplicate_event` 阻断；PR2 SQL 引擎唯一性预检抛出 `ValidationInputError`；对账器重复输出键阻断验收 |
| 基准不可交易 | C3 基准缺失/零量/买不起时基准收益与超额留空；C13 基准首日未成交 `benchmark_entry_unfilled` 且不计收益 |
| 排除原因 | C3 非 C3 事件输出 `allowed_first_true`、`status=excluded`、交易字段为空 |

## 3. 差异登记与验收规则

`EXPLAINED_DIFFERENCES` 当前仅登记一项：

- `c13_floating_accumulation`（scope `c13_same_pool`）：既有 phase-5 Python `mark()` 按字典
  插入顺序逐笔累加并将 `pstdev/median` 用精确有理数实现；独立 DuckDB SQL 使用无序
  `SUM/AVG/STDDEV_POP/POWER`。仅允许在登记字段上出现 `numeric_precision`（相对误差
  <=1e-12）差异；成交量、成交价、数量、佣金、现金 4 位舍入、目标、资格、缺失、日期和状态
  必须精确一致，任何语义或数值口径不一致均计为未解释并阻止 `accepted=true`。

## 4. 测试

```bash
cd app/backend
python -m pytest -q --run-assets \
  tests/test_research_validation_c3.py \
  tests/test_research_validation_c13.py \
  tests/test_research_validation_reports.py \
  tests/test_research_validation_properties.py
```

- 4 个文件共 24 项：C3 12 项、C13 5 项、报告/分类/CLI 4 项、Hypothesis 属性 3 项。
- 测试先于实现加入并确认收集失败（C3 `ModuleNotFoundError: qp.research.validation`，
  C13 `ImportError: run_c13_reconciliation`），实现后全部通过。
- 反例/变异：C3 打乱插入顺序、未来数据追加、修订版本隔离、重复事件守卫、基准不可成交、
  资金不足、最低佣金；C13 零成交量、基准未建仓、跨年与未来扩展。

## 5. 真实 WSL 研究环境对账（只读冻结输入）

- 冻结包：`/home/quant/quant-runs/research-freeze-20261215/wsl-phase2-5-20261215`
  - `dataset_id`: `wsl-phase2-5-20261215-1de98c0058e8`
  - `content_sha256`: `1de98c0058e869648daddbf8919d961d2afeaa27a43fdcea8841ecc155e7caa8`
  - `manifest_sha256`: `4714cca316c22ea1f1e74300256d76bb56b66e41c8cc20aa6e4096a8cb4a1666`
  - 引擎源码 SHA-256：`quality_analysis b9ed6841…060c`、`net_income_compare
    933da486…5761`、`run_phase4_comparison 65bf2c68…0236`、`c13_evaluation
    a47f8d26…136b`；DuckDB `2.0.1`。
- 命令：
  ```bash
  python -m qp.research.validation reconcile --case c3 \
    --dataset /home/quant/quant-runs/research-freeze-20261215/wsl-phase2-5-20261215 \
    --out /home/quant/quant-runs/research-validation-20261215/c3-report-final.json
  python -m qp.research.validation reconcile --case c13 \
    --dataset /home/quant/quant-runs/research-freeze-20261215/wsl-phase2-5-20261215 \
    --out /home/quant/quant-runs/research-validation-20261215/c13-report-final.json
  ```
- 输出（未提交仓库）：
  - `c3-report-final.json`：2,265,123 bytes，SHA-256
    `50424c6cc1aa329d3c64d1774c93964f51c3b435d585e1c9f8b540b35c381300`；
    1,082 键（541 个周线事件 × 2 成本模型，305 个 C3 候选 × 2），1,082 匹配，
    **0 差异，accepted=true**。
  - `c13-report-final.json`：5,004,696 bytes，SHA-256
    `5f74fe1650dba7d30fa0ac0902327f932edd26f8f981da322414ef03728c3f68`；
    257 键（84×3 组合调仓 + 1 基准调仓 + 4 组合摘要），51 匹配，206 键含差异，
    共 461 项差异，全部为登记字段 `numeric_precision`（`nav_close` 141、`value_open`
    153、`turnover` 140、`avg_exposure` 4、`avg_turnover` 1、`final_nav` 2、
    `max_drawdown` 1、`nav_max` 1、`nav_min` 2、`rolling_3y` 3、`sharpe` 4、
    `total_return` 2、`vol` 4、`yearly` 3），**未解释差异 0，accepted=true**。
    所有成交明细、目标、资格、缺失、`cash_after`、`shares_after` 精确一致。

## 6. 独立审查反例与修复

独立审查在初版 `df8c48a` 上复跑 24 项测试通过，但发现并复现了：

- C13 SQL 买入可负担数量公式漏乘 `(1+slippage)`：在现金受限且整手边界介于两种公式之间的
  合成场景中，Python 买入 500 份、SQL 买入 600 份，对账器正确报告未解释差异并拒绝通过；
  已修正 `c13_buy_qty` 并加入回归反例 `test_c13_cash_constrained_buy_uses_slippage_in_affordability`。
- C13 参数覆盖只作用于 SQL 引擎而 Python 引擎仍用冻结常量：现在 `run_c13_reconciliation`/
  `run_c13_python` 显式拒绝任何非默认参数并登记 `unsupported_parameter`，不再产生误导性报告。
- `shares_after` 未列入 C13 对账字段：已加入 `C13_REBALANCE_FIELDS`。
- 仅含已解释精度差异的通过报告仍输出 `minimal_failure_sample`：现仅在存在未解释差异时
  生成最小失败样本。
- C3 SQL 日历窗口改用与 phase-4 相同的冻结常量（2020-01-02..2026-11-13），避免与 manifest
  窗口不一致；C13 报告固定 `SET threads=1` 使浮点聚合可复现。

修复后 PR 2 定向 27 项测试全部通过（原 24 项 + 审查反例 3 项）。

## 7. 未解决差异与边界

- 未解释差异：无。C13 浮动累加机器精度差异已逐项登记（`c13_floating_accumulation`），
  报告保留每个字段的 Python/SQL 原值，不修改旧结果、不隐藏差异。
- 限制：真实 WSL 快照的 `universe` 仅一个 `as_of=2026-11-13`，历史时点资格与幸存者偏差
  保持原披露；涨跌停仅能以成交量与 OHLC 判断，无法证明开盘可成交深度；C13 合成测试用
  9 只冻结池标的覆盖资格/调仓机制，真实对账使用全部 40 只；C13 SQL 引擎由 Python 驱动
  按调仓日顺序执行 SQL 语句（状态与计算均在 DuckDB SQL 临时表/查询中完成）。
- 本次未修改生产环境或旧研究结果文件；原始数据仍只在 WSL 研究环境；冻结快照与最终
  JSON 报告不提交仓库。
