# 冻结 ETF 评分体检复跑

[原报告](REPORT.md)和[冻结规则](frozen_rules.json)继续作为 2026-12-08 基线。新工具对同一模型的后续归档做离线复核。原脚本会写固定目录，请勿直接对现存结果运行。复核无需训练、调用评分服务、访问业务 PostgreSQL 或修改交易日历。

## 准备输入

在本目录执行，使用 Python 3.12、NumPy 2.0.2 和 SciPy 1.18.1。提取阶段只用标准库。将以下环境变量指向可读文件或目录。

| 变量 | 内容 |
|---|---|
| `SCORES` | 两个周期的原始日期评分归档目录。保留原文件字节，跳过 latest 别名 |
| `CALENDAR` | 原始 trading-calendar.tsv，摘要须吻合冻结清单 |
| `BASE_MASTER` | 12 月 8 日主库快照，或包含该区间的独立留档。替代留档只能用于数值复现 |
| `MASTER` | 截至目标日的行情主库快照 |
| `PY` | 已具备上述依赖的 Python 解释器路径 |

`snapshot_inputs.py` 以 SQLite 只读模式提取指定时间范围内的复权开收盘及原始 OHLC。使用静止快照，检测到 SQLite 辅助文件或读取期间主文件变化时会中止。提取结果包含真实评分和行情，只存放在仓库外受限位置。示例将两次复核隔离，避免覆盖。

```bash
set -eu
set -o noclobber
umask 077
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
out=$(mktemp -d /tmp/etf-study.XXXXXXXX)
echo "$out"
"$PY" -IB snapshot_inputs.py --scores "$SCORES" --calendar "$CALENDAR" \
  --master "$BASE_MASTER" --through 2026-12-08 > "$out/base.json"
"$PY" -IB snapshot_inputs.py --scores "$SCORES" --calendar "$CALENDAR" \
  --master "$MASTER" --through 2026-12-25 > "$out/extension.json"
"$PY" -IB replay_healthcheck.py --input "$out/base.json" --out "$out/baseline"
"$PY" -IB replay_healthcheck.py --input "$out/extension.json" \
  --baseline "$out/base.json" --out "$out/extension"
(cd "$out/baseline" && sha256sum -c SHA256SUMS)
(cd "$out/extension" && sha256sum -c SHA256SUMS)
"$PY" -B -m unittest -v test_replay
```

保存两份输入 JSON 及其摘要后，可直接用后两条复核命令复跑到新的目录。输出目录已存在时会拒绝写入。`audit.json` 记录来源摘要、工具版本、主库摘要是否吻合原件及基线字段复核结果。需用原件或受控副本保全来源可信性。

工具只接受原冻结日历的完整 SHA-256。即使只向末尾追加日期，摘要变化也会中止复核。续期后须独立核实新来源、新摘要及原区间一致性，另行登记获准版本。保留本版规则、旧日历和现有输入，禁止用新摘要覆盖旧凭证。

## 复核口径

- 先验证冻结协议、日历和 32 份日期归档，以及模型版本、模型摘要、训练边界、标的池、时间和名次。12 月 2 日的历史缺口保持原状。复算 12 月 8 日的非重叠期、逐只交易、日频 IC、季度和自举统计，与 [Step 2](step2_summary.json) 校对。追加时还要对照两份提取结果的基线行情，发现历史变化即中止。
- `summary.json` 含两套成本下的逐只结果及各季度汇总。`periods.csv` 从 11 月 16 日起每隔 H 个开市日取样，次日开盘进场，第 H 个开市日收盘离场。按归档名次选前 20%，向上取整。每期重新按冻结本金模拟，报告各期净收益差的均值。`daily_overlapping.csv` 只供检查，不能用于增加独立期数。
- 每个锚点需至少 10 只合格标的。缺分、少于门槛、行情不全或 IC 无定义会单列状态，下一锚点保持不变。冻结日历截至 2026-12-31，超出日历的退出日期留空。
- 入场日和退出日均核验原始 OHLC、复权开收盘、封板判定所需的前收盘价为有限正数。每个交易日的复权开盘除以原始开盘、复权收盘除以原始收盘须在相对容差 `1e-9` 内一致，允许跨日因子调整。任一标的未通过则整期记作 `incomplete_prices`，不计入均值。
- 95% 区间按完整期间有放回抽样 10,000 次，种子为 20261208。单期自举重复同一个值，不能估计不确定性。任一指标区间含零或完整期少于 12 个均保留“证据不足”。该工具不评价组合叠加实验、交易时点可见性或实盘表现。
