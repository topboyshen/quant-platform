# 完整 Qlib release 代次的个股候选与日线档案（2027-01-01）

## 1. 背景

2026-12-31 22:13 的 Qlib 增量更新在 `price_conversion` 阶段以
`overlap_mismatch:2026-12-29:close` 失败。生产树最后一日 `2026-12-30` 来自上游发布前的
Dolt 提交 `m0ff5cda…`；上游在当日发布前按 provider 对账修订了 12-30 共 2,075 个标的的
复权收盘（原始收盘不变），并以 `a4ro4old…` 发布 2026-12-30 完整包。新旧固定源的
12-29 一致，12-30 的复权值不同，因此以 12-30 末锚定比例的增量转换先在 12-29 报差异。

按既有完整 release 切换流程恢复后的 Qlib 树是 release 模式（无
`.qlib-dolt-incremental.json`）。2026-12-31 新上线的 `decision_stocks.py` 只接受增量
manifest，在 release 模式下会因缺少该文件失败，导致 `qp-decision-stocks.service`
（`qp-market-read.service` 的 `OnSuccess` 附加步骤）失败，个股候选排名与每日交易
档案都无法恢复。

同时，`RESEARCH-LIBRARY.md` 约定“隔日更新只刷新展示，不回填历史信号”，原实现遇到
延迟代次（日历最后一日早于当日）直接返回，未刷新展示。

## 2. 修改

- `deploy/reader/decision_stocks.py`
  - 读取代次时区分增量 manifest 与完整 release：增量路径保留原
    `qlib_incremental.valid_generation` 校验；release 路径要求仓库内
    `.qlib-release` 与父目录 `.tag` 相同且为规范日期，且日历最后一日等于该 release
    标签日。不再为 release 模式伪造 Dolt 提交，`revision` 使用真实 release 标签。
  - 两种代次都核对 `.qlib-release` 与父目录 `.tag` 一致。
  - `freeze` 对 `day < now.date()` 的延迟代次只构建并校验展示面板，写入
    `stocks.json` 刷新个股候选；不写 `stock-YYYY-MM-DD.json`、不推进
    `stock.head`。同日 15:00 后首次收盘代次仍独占写档案；重复读取同日沿用冻结榜单。
- `backend/qp/signals/stock_journal.py`
  - `checked_panel` 与 `check_record` 的代次 `revision` 接受原来的 32 位增量 Dolt
    提交，或等于记录日的 release 标签日（`YYYY-MM-DD`）；其他日期/格式仍拒绝。
  - 排名、覆盖、日期、账本链与价格证据校验不变。
- 测试：`deploy/tests/test_research_decision_stocks.py` 增加 release 代次构建、
  标签/日期不一致拒绝、release 代次当日档案、延迟代次只刷新展示；`deploy/tests/
  test_research_decision_market.py` 增加 release 标签 revision 的接受/拒绝；
  `backend/tests/test_stock_source.py` 增加 release 标签 revision 与其记录日一致
  性的后端用例。

## 3. 保留边界

- 不改变排名、资格、行业覆盖、模拟账户与交易规则。
- 不改写历史 Qlib 文件或既有 journal；不手工补跑或回填历史信号。
- 独立数据质量检查 `research-data/data_health.py` 保持原样；release 模式与增量
  模式仍须通过其代次/覆盖/参考价格检查。
- 延迟代次展示面板与同日档案共用同一套 `build` 与 `checked_panel` 校验。

## 4. 验收

- 定向单测（nnG8 工作树）：`test_research_decision_stocks.py` 18 项、
  `test_research_decision_market.py` 11 项、`test_stock_source.py` 23 项通过；
  ruff lint/format 通过。
- 在隔离的官方 2026-12-30 release 树上只读运行新版 reader：`build` 输出
  `day=2026-12-30`、`revision=2026-12-30`、9 个行业 27 个候选；延迟 journal 运行
  只写展示 `stocks.json`，`stock.head` 保持创世值且无 `stock-*.json`。
- 后端全量测试与生产部署结果另见交付回执。
