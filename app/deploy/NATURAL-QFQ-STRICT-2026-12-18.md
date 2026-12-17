# 自然冻结价格口径严格化 · 2026-12-18

分支 `fix/natural-qfq-strict-20261218`（基于 `3aaa1a8`，独立缺陷修复 PR）。

## 问题

自然日冻结管线此前允许腾讯前复权（qfq）端点比原始日线少尾部若干日：`fetch_tencent_bars`
保留 raw-only 尾部日期，`effective_bars` 与快照写入对该日回退原始 OHLC，只在冻结算子
中产生 `missing_adjust_record` 警告。该行为把原始价与前复权价拼接到同一条价格序列：
在 qfq 滞后跨过除权除息日或两端复权基准不一致时，会制造与真实经济收益无关的跳变，
进而污染周线 MACD 事件与 C13 动量/收益。2026-12-17 22:20 的 `/tmp` 试运行曾对 159920
触发该回退（正式 22:57 生产数据集时 qfq 已补齐，warnings 为空），但规则本身不满足
失败关闭要求。

## 修复

- `qp/research/natural/builder.fetch_tencent_bars`：原始与 qfq 日期集合必须完全一致；
  存在任何 raw-only 或 qfq-only 日期即抛 `NaturalSourceError`，不再做尾部交集或回退。
- `qp/research/natural/builder.effective_bars`：日期不一致抛 `NaturalBuildError`；
  所有有效价格均来自 qfq（成交量仍来自原始日线）。
- `qp/research/natural/builder._write_snapshot`：写入前强制 `set(raw) == set(qfq)`，
  每个 bar 日期都必须有对应 `adjust_factor` 行，不再有缺失 adjust 记录的自然数据集。
- 文档：更正 `RESEARCH-COMPLETION-2026-12-17.md` 中原始价回退说明；历史试运行记录保留。

## 回归测试（先写测试并确认失败，再修复）

- `tests/test_natural_freeze.py::test_natural_builder_rejects_qfq_lag_instead_of_splicing_raw`
  （修复前 `run_daily_freeze` 成功并回退原始价；修复后抛 `NaturalBuildError`，不生成
  sources/datasets）。
- `tests/test_natural_freeze.py::test_fetch_tencent_bars_rejects_qfq_lag_suffix`
  （修复前返回 raw 2 日/qfq 1 日；修复后抛 `NaturalSourceError`）。
- `test_missing_adjust_factor_suffix_fails_closed_instead_of_raw_fallback` 取代原先断言
  回退成功的旧测试。

## 影响与边界

- 仅修改尚未部署的开发分支；生产 0.3.157 仍运行旧行为，2026-12-18 后的自然观察由
  只读独立验收脚本另行核对实际 dataset 的 `adjust_factors` 行数、警告与 qfq 完整性。
- 若未来 qfq 端点滞后，当日 `research.freeze_daily` 将失败关闭，自然窗口该日缺失并失败，
  不生成拼接口径的替代证据。
- 冻结价格口径本身（`adjusted_total_return_with_raw_fallback`）未改，仅自然管线要求输入
  完整 qfq，避免跨口径拼接。
