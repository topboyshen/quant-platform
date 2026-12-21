# 自然冻结腾讯 qfq 分页抓取 · 2026-12-21

分支 `fix/natural-qfq-pagination-20261221`（基于 `main` `8100ac13`，独立缺陷修复）。

## 1. 生产失败回执（保留原样）

- 2026-12-21 18:15 `research.freeze_daily`（job run `59804`，timer 触发）失败：
  `NaturalSourceError: tencent raw/qfq date mismatch for 510300: raw_only=[2024-04-30, 2024-05-06] qfq_only=[]; refusing cross-basis price fallback`。
- 2026-12-21 18:30 `research.dual_engine`（job run `59831`）因当日冻结数据集缺失返回
  `dataset_not_configured`（上游连带失败）。
- 同日 `qp-etf-score-daily.service` 因 515080 于 2026-12-21 除息（每份 0.02 元）被
  `update_master()` 阻断，属独立的 ETF master 公司行动恢复事项，不在本修复范围。

## 2. 根因

`qp/research/natural/builder.fetch_tencent_bars` 向腾讯网页端点
`web.ifzq.gtimg.cn/appstock/app/fqkline/get` 以日期区间请求 qfq 日线
（`param=<symbol>,day,<start>,<end>,2000,qfq`）。该端点对日期区间请求**最多返回 640 行**
（保留区间内最新的 640 行，更早的行被静默丢弃），且部分区间缓存会滞后一日。

- 自然冻结固定 `calendar_start=2024-04-30`；2026-12-17 为第 640 个交易日，qfq 恰好完整，
  当日数据集成功。
- 2026-12-18 起区间达到 641/642 个交易日，qfq 丢弃最早 1–2 日（`2024-04-30`、`2024-05-06`），
  而原始日线端点 `kline/kline` 返回完整区间。2026-12-18 的严格日期集合校验
  （`NATURAL-QFQ-STRICT-2026-12-18.md`）因此失败关闭；12-18 当日失败先由 oneshot
  provenance 缺陷触发，12-21 是严格校验生效后的首次自动运行。
- 修复前实测（2026-12-21 晚，nnG8）：`web.ifzq.../fqkline/get` 对
  `sh510300,day,2024-04-30,2026-12-21,2000,qfq` 返回 640 行（起点 2024-05-07），
  原始端点返回 642 行；且 `fqkline/get` 对部分区间参数返回滞后的缓存结果
  （例如 `sz159915` 的 `2026-12-17..2026-12-21` 区间止于 12-18，而
  `2026-12-16..2026-12-21` 含 12-21）。

## 3. 修复

- `qp/research/natural/builder.py`：
  - `TENCENT_QFQ_URL` 改为腾讯代理端点
    `https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get`；
  - 新增 `_fetch_tencent_qfq`：按 `param=<symbol>,day,,<cursor>,650,qfq` 从 `end` 向前分页
    （`QFQ_PAGE_SIZE=650`、`QFQ_MAX_PAGES=20`），每页最多 650 行；当最早返回日期已不晚于
    `start` 或返回行数小于页大小时停止；游标未严格前移或超过最大页数直接抛
    `NaturalSourceError`；合并所有页在 `[start, end]` 内的 qfq 行；
  - `fetch_tencent_bars` 仍要求 `set(raw) == set(qfq)` 完全一致，任何真实 qfq 滞后或历史缺失
    继续失败关闭，不做 raw/qfq 跨口径拼接；
  - 原始日线抓取不变（`kline/kline` 单次返回完整区间，实测 961 行以内无截断）；
  - 抽出 `_kline_entries` / `_parse_kline_row` 供原始与分页 qfq 共用，行校验规则与错误消息
    保持原样；qfq 载荷无 `qfqday` 时继续回退读取 `day` 键（无分红标的）。
- 不改冻结口径、窗口参数、systemd 定时器或观察根；不改 ETF 评分器与 master。

## 4. 回归测试

先确认新增测试在修复前失败（`git show HEAD:...builder.py` 还原旧实现运行）：
`test_fetch_tencent_bars_pages_qfq_past_endpoint_row_cap`、
`test_fetch_tencent_bars_accepts_day_key_in_paged_qfq`、
`test_fetch_tencent_bars_rejects_non_advancing_qfq_pages` 3 项失败（旧实现只取单页、截断日期
不匹配）；`test_fetch_tencent_bars_rejects_qfq_history_missing_older_pages` 在旧实现同样抛错，
作为失败关闭不变量保留。

修复后（nnG8 工作树 `/home/ubuntu/worktrees/overview-alerts-20261221`）：

- `tests/test_natural_freeze.py`：**18 passed**；
- `test_natural_freeze.py` + `test_dual_engine_job.py` + `test_natural_observation_provenance.py`
  + `test_dual_engine_observation.py` + `test_dual_engine_properties.py` + `test_m4_kline.py`
  （`QP_TEST_PGDATA` 指向临时目录）：**76 passed**；
- `ruff check` / `ruff format --check` 通过。

## 5. 真实数据只读验证（2026-12-21 晚，nnG8）

- 用修复后 `fetch_tencent_bars` 对全部 40 只标的抓取 `2024-04-30..2026-12-21`：
  40/40 成功，`set(raw) == set(qfq)` 全部相等，最新日期均为 `2026-12-21`；
  39 只 642 个交易日（`2024-04-30..2026-12-21`），512050 为 510 个交易日
  （`2024-11-15` 上市起），耗时约 48 秒。
- 与 2026-12-17 冻结源快照 `sources/2026-12-17/etf_master.sqlite` 的 640 个重叠交易日逐日
  对比：39/40 标的 `adj_open/high/low/close` 与腾讯 qfq 完全一致（差值 0）；515080 因
  2026-12-21 除息 0.02 元，历史 qfq 恰为旧值减 0.02（12-21 当日 qfq=raw=1.550，12-18 为
  1.559=raw 1.579-0.02），符合腾讯前复权在除息日重算的预期。

## 6. 影响与边界

- 生产 `0.3.161` 仍运行旧的单次区间 qfq 抓取；2026-12-21 自然冻结与双引擎观察失败按
  失败关闭保留，不补采、不回填、不手工触发。
- 本修复合入并部署后，下一次自然运行（下一交易日 18:15/18:30）将使用分页 qfq 抓取；
  若腾讯 qfq 当日确实尚未更新，仍按严格日期集合校验失败关闭。
