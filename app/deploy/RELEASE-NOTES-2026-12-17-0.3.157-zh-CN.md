# 研究闭环补全与自然对账上线 · 2026-12-17 · 0.3.157

生产版本从 `0.3.155-research-r10-0a519fff` 切换到
`0.3.157-research-complete-d9990b703b66`：

- 代码提交：`ebf29e10ab4cf12d919cadcc265be41cc27e9b4f`（分支
  `research-completion-20261217`，基线 `7f7c080a`，PR #207 合并提交；本任务包含
  PR #187–#207 已合入代码与 2026-12-17 补全提交）；
- 发布包内容 SHA-256：`d9990b703b662eb0d887b98fd45e9824c7e9bcd140f4efd838bf04c52b7ed75a`，
  内容文件 744 个（`backend/`、`deploy/`、前端构建 `frontend/`、验证引擎所需
  `research/phase2..phase5` 脚本），`CONTENT.sha256.json` 744/744 自校验通过；
- 运行时锁：`requirements-runtime.lock` 28 pins，SHA-256
  `7256f1c59f74746f225c739679d8dfffdefeecb5fa4b5fa8a290891ec8796da5`（新增
  `duckdb==2.0.1`、`pyarrow==26.0.1` 供研究冻结/双引擎任务运行时导入）；
- venv 按运行时锁重建，确认 `duckdb 2.0.1`、`pyarrow 26.0.1` 与
  `qp.research.natural` / `qp.research.validation` 可导入；无前端/数据库锁以外变更。

## 1. 数据库迁移与备份

- 发布前备份：`/var/lib/qp/backups/qp-pre-0.3.156-20261217T2249.dump`
  （8,195,958 B；`pg_restore --list` 653 行；SHA-256
  `6917ccc8be785848d95d17712cb381018ad80d8a7a8e91fb9e31f76f10551829`）。
- `qp db upgrade` 从 `0020` 升级到 `0021`（收益口径迁移只增加可空
  `return_convention` 列并标记存量行为 `legacy_deployed_gross_benchmark_v0`，不改写历史数值）：
  `decision_outcome=3700`、`shadow_outcome=91`、`rule_shadow_outcome=25`、
  `chain_outcome=3700` 均标记为 legacy，无 NULL 行；`qp db check` 返回
  `current=0021, heads=[0021]`。

## 2. 部署事故与修复（0.3.156 → 0.3.157）

- `0.3.156-research-complete-daa56edf8dce` 首次激活后，`research.freeze_daily` 成功生成
  `/var/lib/qp/dual-engine/datasets/2026-12-17`，但随即的 `research.dual_engine` 自然观察因
  观察根下出现 `datasets`/`sources` 目录被 `verify_observations` 判为
  `observation_root_unexpected`，窗口 `failed`（job 49869）。
- 该次失败记录已完整归档在 `/var/lib/qp/dual-engine-deploy-incident-20261217`
  （未删除证据）；修复提交 `ebf29e1` 将自然冻结数据根独立为
  `QP_NATURAL_FREEZE_ROOT=/var/lib/qp/natural-freeze`（观察根只保留
  `experiments/`、`natural_claims/`、`audit.jsonl`），并新增
  `QP_NATURAL_WINDOW_START` 区分数据集窗口起点与观察窗口起点；重新构建
  `0.3.157-research-complete-d9990b703b66` 激活（无新增数据库迁移）。
- 激活后使用全新干净观察根 `/var/lib/qp/dual-engine` 重新运行当日自然任务（失败根保留作证据）。

## 3. 自然日冻结与双引擎自然观察

- 定时器已安装并启用：
  - `qp-research-freeze-daily.timer`：Mon-Fri 18:15 CST → `qp-job@research.freeze_daily.service`；
  - `qp-research-dual-engine.timer`：Mon-Fri 18:30 CST → `qp-job@research.dual_engine.service`；
  - 首次自动运行：2026-12-18 18:15 / 18:30 CST（周五交易日）。
- 环境（`/etc/qp/qp.env`）：`QP_DUAL_ENGINE_ROOT=/var/lib/qp/dual-engine`、
  `QP_NATURAL_FREEZE_ROOT=/var/lib/qp/natural-freeze`、`QP_DUAL_ENGINE_DATASET=`（空，使用
  当日冻结数据集）、`QP_DUAL_ENGINE_WINDOW_START=`（空，由最早自然记录推断观察窗口起点）。
- 2026-12-17 运行回执：
  - `research.freeze_daily` job 49875：succeeded，106.3 s，数据集
    `natural-ed48bffd7746`，`content_sha256=ed48bffd7746662965875b28f142e7d1bfd4958be5e02dcb4585db6a12b0758d`，
    `manifest_sha256=92ad91704b6dc6afecd193e5212519b606d5c1c9cd904a882bd5aa4a93e41a70`，
    路径 `/var/lib/qp/natural-freeze/datasets/2026-12-17`，事件 106、bar 25,468、
    日历 962、40 只 ETF，warnings 空；
  - `research.dual_engine` job 49879：succeeded，7.4 s，`trigger=natural`，
    `observed_on=2026-12-17`，观察快照
    `dual-20261217-natural-33ebd0cd`（`status=accepted`）；
    - C3：212 键全部匹配、0 差异、`accepted=true`；
    - C13：59 键、112 项已登记精度差异、0 未解释差异、`accepted=true`；
  - `verify_observations`：`ok=true, count=1`，记录为 natural accepted；
  - 10 交易日窗口：`status=pending, observed_days=1, required_days=10,
    trading_days_elapsed=1, window_start=2026-12-17, missing_days=[], failed_days=[],
    errors=[]`。剩余 9 个交易日将由每日 18:15/18:30 定时任务自然累计；任何缺失/失败/人工
    替代会使窗口失败关闭，不伪造完成。

## 4. 验证与测试

- 全量 WSL 后端与仓库资产回归（`/home/quant/quant-dev/test-backend --ref ebf29e1...`）：
  **1625 项通过、7 warnings**，退出码 0（见最终回执；同一提交为发布包代码提交）。
- 新研究定向验证：自然冻结真实源试运行、phase4 3,400 键与 phase3 1,686 键真实 WSL
  对账全部 accepted；统计 v2 真实 WSL 报告 `/home/quant/quant-runs/research-statistics-20261216/stats-report-v3.json`
  （SHA-256 `374fc016...9290b`）三项一致性检查通过、标签泄漏检查通过、
  `promotion_allowed=false`、幸存者偏差审计为 `risk_detected_static_current_pool`。
- 前端（nnG8 构建副本）：`npm ci` 245 包；`npm run lint` 通过；`npm test` 14 文件 /
  125 项通过；`npm run build` 通过。
- `/api/health`：`{"status":"ok","db":true,"version":"0.3.157-research-complete-d9990b703b66","package_version":"0.1.0"}`；
  `systemctl list-units --state=failed` 无失败单元。

## 5. 回退

- 代码回退到 `0.3.156` 仍带观察根缺陷，不建议回退；如需回到 `0.3.155`，必须先恢复发布前
  数据库备份（`0021` 不降级）再激活旧版本：
  ```bash
  sudo /opt/qp/releases/0.3.157-research-complete-d9990b703b66/deploy/bin/qp-release-activate \
    --release /opt/qp/releases/0.3.155-research-r10-0a519fff \
    --previous /opt/qp/current --health-url http://127.0.0.1:18800/api/health
  ```
- 自然观察证据与冻结快照均不可变；回退代码不删除
  `/var/lib/qp/natural-freeze` 与 `/var/lib/qp/dual-engine`（含归档的部署事故根）。
