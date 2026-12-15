# 研究数据冻结层 · 2026-12-15

本记录对应 PR 1（`feat/research-freeze-20261215`）。范围仅限研究数据冻结与只读读取机制；
不修改 `research/phase2-longhistory-20261209` 至 `research/phase5-rotation-20261210`
的冻结材料，不触碰生产数据库、定时器、部署或实盘开关。

## 1. 入口与依赖

- 包：`app/backend/qp/research/freeze/`
- CLI：`python -m qp.research.freeze build|verify|show`
- 测试锁新增固定版本：`duckdb==2.0.1`、`pyarrow==26.0.1`、`hypothesis==6.174.1`、
  `sortedcontainers==2.4.0`（仅测试/研究环境；`requirements-runtime.lock` 不变）。
- 大规模原始行情、事件表、生产数据不进入仓库；冻结输出写入获准研究环境目录，
  本地开发与 CI 只使用合成快照和临时目录。

## 2. 冻结约定

| 项目 | 冻结口径 |
|---|---|
| 格式 | `qp-research-freeze`，`schema_version=1.0` |
| 表 | `instruments`、`calendar`、`corporate_actions`、`universe`、`quality`、`bars_raw`、`adjust_factors`、`bars_adjusted`、`events`、`decisions` |
| 价格口径 | `adjusted_total_return_with_raw_fallback`：存在 `adjust_factor` 记录时使用 `adj_*`（NULL 保持 NULL，不逐字段回退原价）；不存在记录时回退原始 OHLC |
| 可见时间 | 交易日/决策日 15:00 Asia/Shanghai 转为 UTC；事件的完整聚合行 `visible_at` 取首次决策、最后决策与全部 `allowed_dates` 中最晚日期，`first_visible_at` 取 `first_decision_date`；逐日决策另存 `decisions` 表 |
| 事件表 | 阶段二 `weekly_macd` 与阶段四 C4 `daily_macd` 原样保留并归一化；`allowed_dates` 解析为日期列表，未映射列进入 `extra_json`，每行记录源行 SHA-256 |
| 版本 | `content_sha256` 由冻结表哈希、模式、窗口参数、价格口径、可见性策略和警告计算；`dataset_id = <name>-<content_sha256 前 12 位>`；`manifest.sha256` 保护 manifest 字节 |
| 不可变 | 输出目录存在即拒绝覆盖；构建在临时目录完成并原子改名；文件权限只读（0444） |
| 实验快照 | `ExperimentStore` 以写一次目录保存成功/失败实验（命令、参数、代码版本、输入表哈希、结果 Parquet、附件、错误），并追加 `audit.jsonl`；`verify_experiment` 校验文件哈希 |

## 3. 完整性与反例检查

构建前在内存中执行并阻断错误：

- 重复：`duplicate_bar`、`duplicate_adjust_factor`、`duplicate_calendar_date`、
  `duplicate_instrument`、`duplicate_universe_row`、`duplicate_corporate_action`、
  `duplicate_quality`、`duplicate_event`、`duplicate_decision`。
- 缺失/非法：必需字段、日期、布尔值、数值合法性；非有限与非正价格；孤立复权记录；
  事件与标的对应关系。
- 时间错位：决策日必须为窗口内开市日；`allowed_dates` 不得早于首次决策或晚于最后决策；
  `universe.eligible_from` 不得早于 `first_bar`；日历文件开市日集合必须与快照一致；
  标的 `bars` 计数必须与窗口内原始 bar 一致。
- 未来数据：晚于研究窗口结束日的 bar/复权/日历行被剔除并以 `future_rows_excluded`
  警告记入 manifest；事件首次决策晚于窗口结束报错；读取器 `as_of` 按 `visible_at`
  过滤 PyArrow 表与 DuckDB 视图，不会返回截止时间之后才可见的行。

## 4. 读取与只读性

- `open_frozen_dataset(path)` 先校验 `manifest.sha256`、`content_sha256`、每张表文件路径、
  字节数、SHA-256、Parquet schema 与行数，任一失败抛出 `FreezeIntegrityError`。
- `FrozenDataset.read_table(name, as_of=...)` 返回 PyArrow 表；`connect(as_of=...)`
  返回内存 DuckDB 连接，每张表是 `read_parquet` 只读视图；写入/删除冻结表失败，
  且不会改动冻结目录文件。
- `verify_frozen_dataset(path)` 返回机器可读报告（`ok`、`errors`、`warnings`、
  `manifest_sha256`）。

## 5. 测试与验证

- `app/backend/tests/test_research_freeze.py`：清单/哈希/字段定义、价格口径（复权记录
  存在但字段 NULL 不回退、无记录回退原价）、事件/决策/可见性过滤、未来追加剔除、
  各类反例、不可变/篡改检测、DuckDB 只读、实验快照与失败审计、日历不一致、仅日线事件。
- `app/backend/tests/test_research_freeze_properties.py`（Hypothesis）：`as_of`
  过滤与 DuckDB 视图一致且单调、插入顺序不影响内容哈希、任意表任意单字节篡改被检测、
  随机重复事件被阻断、未来追加不改变冻结表。
- 实现前先提交测试并确认收集阶段失败（`ModuleNotFoundError: qp.research.freeze`），
  再实现；实现后定向 18 项测试通过。

### 真实研究环境验证（WSL，只读源数据）

在 WSL 研究环境对阶段二至阶段五原始输入构建冻结包，输出未提交到仓库：

- 输出：`/home/quant/quant-runs/research-freeze-20261215/wsl-phase2-5-20261215`
- `snapshot_sha256`: `2a6071dccb5d6b7a0c1fe7c267e2dd5a77bbbb5e20f7a6ad94286e496aad6121`
- `weekly_macd` 事件文件 SHA-256：`bd5b2d47e56bce9f1a632faa2f63c8a32ebef0fe337eaf91a491e1ab5b2a591e`（541 行）
- `daily_macd` 事件文件 SHA-256：`d6b684455db58412f6e56424e312c21fd288ac2b391ad752f12980b7d29b236f`（2,405 行）
- 日历文件 SHA-256：`7f58961b38f6f418d3ea47365262bdd3bf8282401442747b2153a505f468f31d`（1,663 个开市日）
- 冻结表行数：`bars_raw=94120`、`adjust_factors=94120`、`bars_adjusted=94120`、
  `calendar=2509`、`corporate_actions=111`、`events=2946`、`decisions=3724`、
  `instruments=40`、`quality=40`、`universe=40`
- `dataset_id`: `wsl-phase2-5-20261215-1de98c0058e8`
- `content_sha256`: `1de98c0058e869648daddbf8919d961d2afeaa27a43fdcea8841ecc155e7caa8`
- `manifest_sha256`: `4714cca316c22ea1f1e74300256d76bb56b66e41c8cc20aa6e4096a8cb4a1666`
- 警告：`future_rows_excluded`（bars 280、adjust_factors 280、calendar 0）

数据事实与限制：

- 快照 bar/复权表实际包含 2026-11-16..2026-11-24 的 280 行（每只 7 行），晚于
  研究窗口结束日 2026-11-13；冻结层按窗口结束日剔除并记录警告，剩余 94,120 行与
  快照 `meta.bars=94120` 及 `instrument.bars` 一致。
- 阶段二 `inputs/manifest.json` 中 `eastmoney_check.json` 与 `qfq_sample_check.json`
  在 manifest 生成后被更新导致哈希不一致；40 只原始/前复权行情文件、日历与快照哈希
  均匹配。该事实只作为环境记录，不修改冻结证据。
- `universe` 仅含单一 `as_of=2026-11-13`，历史时点资格不完整，幸存者偏差保持原披露。
- 本次未改动生产环境；研究原始数据仍只存放在 WSL 研究环境。
