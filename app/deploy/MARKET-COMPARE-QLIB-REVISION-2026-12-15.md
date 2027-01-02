# snapshot.core_vs_qp 与 Qlib 历史数据修订（2026-12-15）

> 状态：根因已查明，对比规则已修复，并于 2026-12-15 09:56 CST 随
> `0.3.154-qlib-revision-4f53cae8` 发布。本文只记录本次排查与代码行为，不改写
> legacy 封存行、不修改 Qlib 树、不手工消除告警。

## 1. 现象

2026-12-15 07:00 CST 的 `market.compare` 对 `2026-12-11` 的
`snapshot.core_vs_qp` 报 `mismatch`（差异 3：`breadth,topGainers,topLosers`），
随后总览出现三条同源待处理项：

- `market:compare:snapshot.core_vs_qp`（运维告警，07:00 起 firing）
- `market:health:compare.latest`（运维告警，07:05 起 firing）
- 市场健康卡 `compare.latest = warning`

前一日 23:45 及更早的对比均为 `match`。

## 2. 根因

- **Qlib 树发生了历史修订**：2026-12-15 04:48–05:07 CST，
  `/home/ubuntu/qlib/data/cn_data` 对 `2026-12-11` 的 2108 个标的、10 个字段
  做了手工修订；`2026-12-14` 对 `SZ000972`、`SH688130` 另有修订。修订记录写在
  `.qlib-dolt-incremental.json` 的 `manualRepair`：
  `completedAt = 2026-12-15T04:51:20.769509+08:00`，
  `sourceCommit = o65cl8m810l7p8g05e7vb9gal2mqvcku`，
  `reason = release_append preserved pre-correction 2026-12-11 adjclose/factor`。
- **legacy 封存行早于修订**：`market_summary(origin=legacy, 2026-12-11)` 的
  `generated_at = 2026-12-11T22:30:02.303575+08:00`，是修订前的旧数据：
  breadth `up 2877 / down 2559 / flat 147`，topLosers 为 8 只北交所
  `-92.53% ~ -77.79%` 的旧值（超出北交所 30% 涨跌幅限制，显然错误）。
- **qp 影子摘要与 legacy 算法一致**：06:45 的 `qp-market-read` +
  `market.ingest_legacy` 用修订后的树重算 `origin=qp` 摘要：
  breadth `up 2923 / down 2483 / flat 177`，topLosers 为正常
  `-17.01% ~ -9.98%`。在同一修订后的树上直接运行 legacy
  `research-data/qlib_summary.qlib_market("2026-12-11")`，输出与 qp 影子摘要
  逐字段一致（coverage `5583/5586/3`、breadth、三个 top 列表相同）。
- 因此 `snapshot.core_vs_qp` 检测到的差异不是 qp 影子摘要实现与 legacy
  算法分歧，也不是当日行情异常，而是 legacy 封存基线早于一次已记录的源数据修订；
  旧基线中的错误值已经被修订后的树修正。

## 3. 修复

- **采集**（`qp/collect/market.py`）：从增量 manifest 的 `manualRepair`
  （含 `laterDateRepairs`、`carriedFactorSlots`）提取日期、带时区的
  `completed_at`、`source_commit`、`reason`，写入对应日期的摘要
  `source_revision`；缺少时区、非法日期或不完整字段一律忽略。
- **对比**（`qp/jobs/market_compare.py`）：同代次摘要存在差异，且 qp 摘要带有
  合法的 `source_revision.completed_at`、该时间晚于 legacy 行的
  `generated_at` 时，`snapshot.core_vs_qp` 判为 `revised` 而不是 `mismatch`。
  detail 保留原始 `diff_fields`、`source_revision.completed_at`、
  `legacy_generated_at` 与 `source_commit`，summary 说明差异由历史修订解释；
  `diffs` 计 0（不计为不一致）。其他情况（无修订记录、时间无效/无时区、
  修订早于 legacy 封存）仍按原规则判 `mismatch`。
- **告警与健康**：`market.compare` 将 `revised` 视为已解释的完成项，可解析既有
  `market:compare:*` 告警；`compare.latest` 将 `revised` 计入实比、不计缺失与
  差异，健康卡恢复 `ok` 并在摘要注明“已解释源数据修订 N 项”。
- **前端**（`app/frontend/src/views/Compare.vue`）：新增状态“源数据修订”
  （`revised`），顶部计数展示修订项数，不再显示为证据不足或不一致。
- **持久化**（`qp/jobs/market_ingest.py`）：后续增量 manifest 重写会省略
  `manualRepair`；若新摘要没有 `source_revision`、但重算事实与已存 qp 摘要
  完全一致，则保留已记录的修订来源；若事实变化则丢弃旧标记，避免掩盖新的
  不一致。

## 4. 验证

- 单测：`tests/test_m3_verdict.py` 覆盖修订晚于封存判 `revised`、修订早于封存
  仍判 `mismatch`、修订时间缺失/无时区/非法仍判 `mismatch`、`compare.latest`
  对 `revised` 判 `ok`、`market.compare` 解析既有告警；`tests/test_m3.py`
  覆盖 manifest 修订解析与摘要附加；`tests/test_market_publish_p1.py` 覆盖
  重写 manifest 时修订来源的保留与事实变化后的丢弃。
- 真实只读采集：在 nnG8 对当前 Qlib 树执行新版 `qp.collect.market`，
  `issues=[]`，`2026-12-11` 与 `2026-12-14` 摘要均带
  `source_revision`，其余摘要字段与 06:45 一致。
- 后端全量（nnG8 worktree，2026-12-15）：`1179 passed, 154 skipped`；
  仓库资产测试 `154 passed`。
- 前端（同一 worktree）：`npm run lint` 通过；`npm test` 14 个文件 / 125 项
  通过；`npm run build`（vue-tsc + vite build）通过。
- 静态检查：`ruff check app/backend`、`ruff format --check app/backend` 通过。

## 完整发布包切换后的复核

增量树中的日期修订说明可能随整树替换而消失。新发布包还会变更历史无效标的范围。导入仍保留原始事实，比较器在缺少修订字段且两代标签不同时，核对最近一条已解释的定时比较回执。

切换前的修订凭据、封存时间、数据日、原始摘要和差异字段必须一致。回执必须来自唯一成功的自然定时任务。新旧有效标的数量必须一致，结构错误、缺失封存摘要和有冲突的显式修订一律不沿用。结果保留全部差异、原回执编号和摘要。后续对账和健康任务按原定时自然运行。

为复核 2026 年 12 月 11 日已有修订，切换前备份中的摘要按以下方式独立复算。采用 UTF-8、键名升序、无多余空格的 JSON，SHA-256 取十六进制小写值。

1. 保留封存行的完整数据和原始载荷校验值。对已修订的 qp 行去除来源修订、代次、无效标的及原因和覆盖汇总，另保留覆盖中的 `valid`。涨跌家数和三个榜单的数值、顺序均参与核对。
2. 对上述封存数据、载荷校验值和可比数据组成的三元素数组计算摘要。再将此摘要和当时的 `source_revision` 比较回执组成二元素数组计算摘要。回执包含修订完成时间、原始封存时间和修订来源提交。
3. 旧版回执没有 `revision_sha256`，仅可与切换前备份独立计算的 `6c6b90c160733b781ef7e368b62a73658ccca7d752e39569fbcd5017a0431764` 核对，并且必须同时满足上述定时任务与来源条件。新版回执直接记录自身的摘要。不得用待检查的新树计算并替换旧凭据。
