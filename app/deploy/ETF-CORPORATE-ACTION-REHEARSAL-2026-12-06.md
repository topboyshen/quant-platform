# ETF 公司行动只读重算预演（2026-12-06）

> 状态：**只读预演工具 + 回归测试，未写生产**。本 PR 不修改
> `/var/lib/qp-score/etf_master.sqlite`、`/var/lib/qp/etf-score/`、QP
> `research.etf_score_run`、systemd timer、通知或历史行情。510050 在
> 2026-12-02 的除息恢复案例（PR #115）作为固定回归样本。

## 1. 目的与边界

生产器在日增量中检测到新公司行动时，会以
`Blocked: new corporate action requires master refresh` 停住。恢复记录已证明：
只追加 `corporate_action` 行、继续沿用旧 `total_return_factor` 是不完整的；
必须从除息日/拆分日起按同一口径重算因子。

本次先交付**只读重算预演**，回答两个问题：

1. 哪些 `(code, date)` 的 `total_return_factor` / `adj_*` 需要更新或新增？
2. 哪些已导入的评分批次（`research.etf_score_run`）的 cutoff 落在首个变更日
   之后，需要复核？

不包含：写入 master、自动修复、重算或覆盖历史评分 run、补发通知、启动
timer。自动写入是否开放，等本预演通过验收后另行决定。

## 2. 只读保证

实现位于 `app/backend/qp/research/etf_master_rehearsal.py`：

- master SQLite 以 `mode=ro` 打开，并设置 `PRAGMA query_only=ON`；
- 打开前后各计算一次文件 SHA-256，不一致即 `BLOCKED`；
- 评分 run 在 PostgreSQL `SET TRANSACTION READ ONLY` 事务中读取，读取前后
  各取一次指纹，不一致即 `BLOCKED`；
- 模块没有 apply / write 路径；CLI 只输出 JSON 或 Markdown 报告；
- 报告中的 `method` 只是建议值，不会写回。

## 3. 重算口径

与历史 `build_master.py` 输出一致：

- 每个标的首根 bar 的因子为 `1.0`；
- 现金分红在除息日：`factor *= (raw_close + dividend) / raw_close`；
- 拆分/折算在除息日：`factor *= previous_raw_close / raw_close`；
  仅当没有前一根 bar 时才回退到 `corporate_action.price_ratio`；
- `adj_open/high/low/close = raw * 当日 factor`；
- `split_factor` 为该标的所有拆分 `price_ratio` 的连乘（元数据）。

> 口径核对：`ETF-510050-RECOVERY-2026-12-03.md` §3 把分红公式写成
> `(当日 raw close + 现金分红) / 前日 raw close`。但生产 master 中 510050
> 2025-12-17、2026-12-02 的因子跳变，以及本次对全量 94,720 行的只读完整重建，
> 均符合 `(除息日 raw close + 现金分红) / 除息日 raw close`。本预演采用后者；
> 建议下次更新恢复记录时更正该行，避免手工恢复沿用错误分母。

增量与完整重建分别计算：

- **增量**：保留首个需重算日之前的既有因子，从该日起按事件继续累计；
- **完整重建**：完全不读既有因子，从首根 bar 用原始行情和公司行动重算；
- 两者在重算区间的最大差异必须 `<= 1e-7`，否则 `BLOCKED`。

## 4. 使用方式

合入后，在 QP 运行环境中：

```bash
qp research etf-master-rehearsal \
  --master /var/lib/qp-score/etf_master.sqlite \
  --require-score-runs \
  --out /tmp/etf-master-rehearsal-$(date +%F).json
```

从仓库直接运行：

```bash
cd app/backend
PYTHONPATH="$PWD" python -m qp.cli research etf-master-rehearsal \
  --master /path/to/etf_master.sqlite --require-score-runs
```

常用参数：

- `--score-db-url`：QP 数据库 URL；默认读 `QP_DATABASE_URL`；
- `--no-score-runs`：只做因子预演，跳过评分 run 查询；
- `--require-score-runs`：评分 run 不可读时直接 `BLOCKED`；
- `--markdown`：输出人读摘要；默认输出完整 JSON。

对 510050 这类“新事件尚未累计”的场景，预演应针对**master 的副本**运行
（副本中已由日增量写入新的 `corporate_action` 行和/或新 bar）。生产 master
本身保持只读，不在本工具中修改。

## 5. 输出

关键字段：

- `changes`：`updated` / `inserted` / `earliest` / `latest`；
- `codes[]`：每个受影响标的的 `recompute_from`、原因、逐日 updates/inserts、
  `prefix_max_full_diff`、`max_incremental_vs_full_diff`、action `applied` 标记；
- `score_runs.affected[]`：cutoff `>= earliest` 的 run（含 horizon、model、
  `data_master_snapshot`）；
- `checks`：`incremental_matches_full_rebuild`、
  `repeated_run_no_new_changes`、`master_unchanged`、`score_runs_unchanged`、
  `double_count_guard`、`errors`；
- `plan_sha256`：同一输入的稳定计划摘要；
- `verdict`：`READY` / `BLOCKED`。

## 6. 510050 固定回归样本

固定样本：
`app/backend/tests/fixtures/etf_master/510050-recovered-20261202.json`。

| 项目 | 值 |
|---|---|
| 除息日 | 2026-12-02 |
| 每份分红 | 0.052 |
| 除息日 raw close | 2.909 |
| 除息前因子（12-01） | 1.44278111 |
| 除息后因子（12-02 起） | 1.4685716282949468 |

夹具中 2026-11-27 的 seed 分红把 2006-2025 的历史分红压缩成一行，使
`1.44278111` 可由首根 bar 完整重建；2026-12-02 的日期、raw close、分红和
前后因子均为生产恢复记录中的真实值。seed 只用于保持样本小，不替代生产
master。

回归覆盖：

- 未累计事件：从 12-02 起更新，12-02/03/04 的新因子等于
  `1.4685716282949468`；
- 已恢复样本：计划变更为 0，12-02 事件标记 `applied=true`，不会重复计入；
- 已恢复后再来一根新 bar：只新增该 bar，因子沿用除息后值，不再乘一次
  分红；
- 拆分样本：`price_ratio` 被写成 1.999999 时，仍按
  `previous_close / ex_close = 2.0` 重算；
- 未来事件：只登记 `pending_actions`，不产生变更；
- 评分 run：cutoff 12-01 不受影响，12-03/12-04 被列出；读取前后指纹一致。

## 7. 验收映射

| 验收项 | 实现/证据 |
|---|---|
| 增量结果与完整重建一致 | 每个标的 `max_incremental_vs_full_diff <= 1e-7`；不一致进入 `inconsistent_codes` 并 `BLOCKED` |
| 重复执行不产生新变更 | 计划在内存中合并后再次检测，`repeated_run_no_new_changes=true`；同输入 `plan_sha256` 稳定 |
| 原始行情和历史 run 不被覆盖 | `mode=ro` + `query_only`；master 前后 SHA-256；run 只读事务 + 前后指纹；测试断言文件字节与 run 行不变 |
| 已复权样本不重复计入分红 | 510050 已恢复夹具计划 0 变更；事件后新 bar 只新增，因子不再次乘分红 |

## 8. 2026-12-06 只读复核证据

### 8.1 当前生产 master 副本

- 副本 SHA-256：`f1fcee47c4e0b47cefc5099e3d2f566fa59c9753206d283c13609b39be096b79`
- 预演结果：`verdict=READY`，`changes.total=0`
- 23 个有公司行动的标的全部 `applied=true`（含 510050 2026-12-02）
- `max_prefix_full_diff = 4.97e-9`，`max_incremental_vs_full_diff = 0`
- master 前后哈希一致，未写入

### 8.2 510050 除息前 scratch 副本

在副本中仅把 510050 的 12-02/03/04 因子回退为 `1.44278111`，模拟日增量
“只加事件、不更新因子”的状态；生产文件未动。

- `verdict=READY`，`recompute_from=2026-12-02`，`recompute_through=2026-12-04`
- `changes: 3 updated / 0 inserted`
- 12-02/03/04 新因子：`1.468571628294947`（与恢复记录
  `1.4685716282949468` 的差异为浮点末位）
- `prefix_max_full_diff = 4.88e-9`，`max_incremental_vs_full_diff = 2.70e-10`
- `incremental_matches_full_rebuild=true`、
  `repeated_run_no_new_changes=true`、`double_count_guard=true`
- master 前后哈希一致，未写入
- 本次 scratch 计划摘要：`dc94287aa88c0341be47787917dea94ec2f1f4880f2de1afe11ce1e9834fea7a`

生产 QP 评分 run 只读查询（`research.etf_score_run`）：

- cutoff 2026-12-01：run 24（20d）、25（5d），在首个变更日之前，不受影响；
- cutoff 2026-12-03：run 28（20d）、29（5d），会被预演列为 affected；
- cutoff 2026-12-04：run 30（20d）、31（5d），会被预演列为 affected。

（本次 scratch 预演未连接生产数据库；affected 列表由
`cutoff >= 2026-12-02` 规则和上述只读 run 清单对照得出。生产 master 副本的
预演本身为 0 变更。）

## 9. 后续门禁

本 PR 不开放自动写入。要通过“是否开放自动写入”的门禁，至少需要：

1. 本预演在真实新事件上连续通过上述四项验收；
2. 人工确认 scratch 副本的重算结果与官方公告/恢复记录一致；
3. 明确写入前的备份、原子替换、失败回滚和评分 run 复核流程；
4. 另行评审后再增加 apply 路径，且默认仍为 dry-run。
