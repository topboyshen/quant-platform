# 收益计算口径统一 · 2026-12-16

本记录对应 `feat/return-convention-unification-20261216`。范围是统一内核结算与研究端的
收益口径；不修改阶段二至阶段五冻结源码、协议或历史报告，不部署生产、不修改生产数据、
不回填历史记录、不改变放行门禁或实盘边界。

## 1. 统一口径 `equity_net_same_cost_v1`

共享实现：`app/backend/qp/signals/return_convention.py`。

| 字段 | 定义 |
|---|---|
| `gross_return` | `exit_close / entry_open - 1`，标的价格毛收益（不含成本） |
| `entry_fill` / `exit_fill` | `entry_open*(1+slippage)` / `exit_close*(1-slippage)` |
| 整手数量 | 用十进制 `Decimal(str(...))` 计算：`lot_cost = entry_open*(1+slippage)*lot_size`；`lots = min((notional-min_commission)//lot_cost, notional//(lot_cost*(1+commission_rate)))`；`shares = lots*lot_size`；不足一手返回不可成交 |
| `buy_fee` / `sell_fee` | 买费 `max(buy_amount*commission_rate, min_commission)`；卖费 `max(sell_amount*commission_rate, min_commission) + sell_amount*stamp_duty_rate` |
| 现金与净值 | `cash_after_buy = notional - buy_amount - buy_fee`（不得透支）；`final_equity = cash_after_buy + sell_amount - sell_fee` |
| `net_return` | **`final_equity / notional - 1`**，未用现金计入初始名义本金，属于账户口径净收益 |
| `benchmark_return` | 基准在同一入场日开盘、出场日收盘、同一成本模型、同一名义本金与整手规则下的**净收益**；基准买不起一手时为 `None` |
| `excess_return` | **`net_return - benchmark_return`**；任一为空则为 `None` |
| 诊断字段 | 明细保留 `gross_return_on_notional`、`invested_fraction`、`buy_amount/buy_fee/sell_amount/sell_fee`、`cash_after_buy`、`final_equity`、`fees_return`、`slippage_return`、`benchmark_gross_return`、基准成交价/份额；恒等式 `net = gross_return_on_notional - slippage_return - fees_return`（浮点误差内） |

默认参数沿用冻结成本模型：一手 100 份、佣金 0.03%（最低 5 元）、滑点 0.05%、ETF 印花税 0。
内核 `OutcomeSettings` 默认名义本金 100,000；研究阶段四/验证协议默认 1,000,000；口径相同，
名义本金仍为各自参数。`fees_return` 与 `slippage_return` 统一以初始名义本金为分母。

## 2. 内核改动

- `qp.signals.outcome_core._filled` 改用共享计算：净值按初始名义本金含未用现金；
  `benchmark_return` 为同成本净收益；`excess_return = net - benchmark`；基准买不起一手时
  基准收益和超额留空而标的净收益保留。`OutcomeSettings` 增加 `lot_size=100`。
- 持仓未成交（`_pending_exit`）不再把基准毛收益填进 `benchmark_return`，统一为 `None`；
  所有由 `evaluate_decision` 产出的行（含未成交/不确定/冲突）带
  `return_convention = equity_net_same_cost_v1` 与 `details.return_convention`。
- 明细增加资金、费用、滑点、基准成交与 `benchmark_gross_return`；`outcome_explain` 证据白名单
  与 `returns` 投影增加口径标识与 `benchmark_gross_return`。
- 首值资金约束同时校验比例佣金和最低佣金；`entry_open=9,994`、名义本金 100 万时旧算法会买入
  一手但现金为负，统一后按不可成交处理（见研究对照测试）。

## 3. 历史数据与迁移

- 新迁移 `0021_return_convention.py` 给 `signals.decision_outcome`、`shadow_outcome`、
  `rule_shadow_outcome`、`chain_outcome` 增加可空 `return_convention` 列；只把存量行标记为
  `legacy_deployed_gross_benchmark_v0`（旧口径：已投入资金净收益、基准毛收益），**不改写任何
  历史收益数字**，不执行回填。标记通过 `ADD COLUMN ... DEFAULT` 的常量默认值在 DDL 阶段完成，
  不执行 `UPDATE`，因此不触发 `chain_outcome` 的 append-only UPDATE 触发器；随后立即
  `DROP DEFAULT`，新写入行仍由应用显式记录 `equity_net_same_cost_v1`。
- `outcome_pending`、`shadow`、`rule_shadow`、`chain_writer`、`chain_import` 均持久化/复制口径
  标识；`ChainOutcome` 视图 `SELECT o.*` 自动带出新列。
- `reconcile_recorded` 默认跳过非 `equity_net_same_cost_v1` 的存量行并汇总
  `legacy_convention` 计数，避免一次部署触发全历史重算；如将来另行授权回填，可显式传入
  `recompute_legacy_returns=True`，以追加修订方式按统一口径生成新 revision。

## 4. 研究端对照

- 阶段四 `net_income_compare` 与 C13 的现金/净值口径已与统一口径一致；阶段四的
  `_buy/_net_return` 在普通与边界用例上与共享实现精确一致（见资产测试）。
- 阶段三冻结 `quality_analysis.simulate` 的正常路径与统一口径一致；其冻结版本在
  “买入金额+佣金超过本金”边界没有佣金资金约束，本 PR 不修改该冻结源码和旧报告，仅以测试
  记录该历史差异，留待独立历史重算阶段按新协议处理。
- `qp.research.validation` 报告参数新增 `return_convention` 元数据，声明未来独立对账报告使用
  的统一口径；旧报告保持原样。

## 5. 测试与验证

```bash
cd app/backend
python -m pytest -q tests/test_return_convention.py
python -m pytest -q --run-assets tests/test_return_convention_research.py
```

- `tests/test_return_convention.py`：共享净收益/现金/费用/滑点恒等式、最低佣金资金约束、
  基准同成本净收益与超额、基准买不起时留空、内核字段与口径元数据、挂单不输出毛基准、
  迁移 `0021` 仅标记存量行且保留数值；`tests/test_m10_chain.py` 另含存在 append-only
  `chain_outcome` 存量行时迁移可执行的回归用例、历史行默认跳过与显式
  `recompute_legacy_returns` 路径的集成用例。
- `tests/test_return_convention_research.py`：与阶段四 `_buy/_net_return` 普通及边界价格逐一
  一致、基准净收益一致，以及冻结阶段三正常路径一致与资金边界差异记录。
- 同步更新 `tests/test_m4_outcomes.py`、`tests/test_m10_chain.py` 中原先断言旧口径数值的
  用例；M4 旧版导出 fixtures 保持原样未修改。

## 6. 边界

- 未部署、未回填、未修改生产数据库或定时器；迁移 0021 仅为代码与隔离测试验证。
- 历史 `legacy_deployed_gross_benchmark_v0` 行与统一口径行同时存在时，消费者需按
  `return_convention` 区分；默认对账不自动改写历史行。
- 研究真实历史全量重算、统计验证仍是后续独立验收阶段。
