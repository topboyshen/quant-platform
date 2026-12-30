# 收益来源验证 · 运行与核对

[研究目录](README.md) · [事先固定的协议](RETURN-SOURCES.md) · [个人月结](PERSONAL-ACCOUNT.md) · [计算代码](../app/backend/qp/research/return_sources/) · [报告页面](../app/frontend/src/views/research/ReturnSources.vue)

本工具用于复核历史收益、识别停止条件。它不接入交易账户、业务数据库或通知服务。收益来源页只加载历史报告。前向观察另有只读验收命令，两个入口都没有交易或自动晋级权限。

## 1. 本地生成报告

按[开发环境说明](../app/README.md)安装依赖。准备[冻结行情包](../app/deploy/RESEARCH-FREEZE-LAYER-2026-12-15.md)，将其绝对路径写入 `DATASET`，将独立保存的清单摘要写入 `FROZEN_SHA256`。从仓库根目录运行。输出目录及离线文件必须尚不存在。

```bash
set -euo pipefail
umask 077
ROOT=$(pwd)
LOCAL="$HOME/.return-sources"
mkdir -p "$LOCAL"
cd "$ROOT/app/backend"
"$ROOT/.venv/bin/python" -m qp.research.return_sources \
  --dataset "${DATASET:?}" --manifest-sha256 "${FROZEN_SHA256:?}" --out "$LOCAL/run-01"
(cd "$LOCAL/run-01" && sha256sum -c SHA256SUMS)
cd "$ROOT/app/frontend"
npm run export:sources -- "$LOCAL"/run-01/sources-*.json.gz "$LOCAL/return-sources-01.html"
```

直接打开 HTML，或在本地应用的“研究 → 收益来源”选择 `sources-<sha256>.json.gz`。两种入口使用同一组件。离线文件内嵌模拟结果，禁止外部请求。保留文件名，核对来源与 SHA256SUMS，妥善保管所有本地产物。文件名摘要能发现意外变更，无法证明来源。输入上限为压缩后 32 MB、解压后 96 MB。

第一次正式回放应先[登记不可变实验](../app/deploy/EXPERIMENT-MANAGEMENT-2026-12-16.md)。固定当前代码提交、数据集清单、协议摘要、参数和输出。登记时将上述 Python 命令的输入目录写为 `{dataset}`，输出写为 `{output_dir}/results`，附加 `--fixed-name`。登记的输出映射包括 `sources.json.gz`、下列七个 CSV 和 `SHA256SUMS`，路径为 `results/` 加各自文件名。完成 `run`、`reproduce`、`verify --inventory` 后，只复制经核验的压缩报告到工作目录，按压缩文件摘要补上文件名。原快照保持不变。

## 2. 读结论

先看两档交易费用下的合并结论。任一档触发协议中的停止条件就显示“暂停晋级”，切换至另一档不会解除。可核验的完整自然年不足三年会标为证据不足。即使未触发停止条件，仍限于历史研究。15% 是回撤压力情景，个人账户可承受亏损留空。

- **收益与风险**比较六个独立账户。M、E 复核原月结中不提款的原价成交账户。Mr、Er 使用同样的调仓前波动率限制，实际风险可能偏离。Mc、Ec 共享相同目标仓位，两者之差衡量组合选择、交易成本和资金路径的共同影响。净增按 Mr 减 Er 计算。另用 Mc 减 Ec 加两边各自缩放的净影响复核。
- **年度与区间**把自然年和滚动 12 个月分开。年度重新投入同一本金并重置调仓时钟。剔除检查按各费用档自己的净增排名。滚动窗口相互重叠，其中的正数比例不能解释为未来胜率。敏感性分析排除 Mr 或 Er 不提款账户出现调仓未成交的窗口，含估算折算日冻结、缺价和单一价等。保留沿用前收估值的披露。
- **开支与提款**区分外部开支、交易成本与从账户取出的现金。月均新增开支为现金加时间折价，缺任一输入就保留未知。名义净增扣除完整月数乘月均开支。按等权折算时，每月开支分别乘以 Er 末次资产除以该月末资产，求和后从全期净增扣除。两项是不同情景，不重复扣费。按本金年化折算只描述量级。独立提款检查每组能否取足，同额提款只比较共同现金流下的损益。
- **ETF 与月账**展示毛贡献和扣费差。每个最大回撤段从高点后的第一个交易日算至低点收盘，各账户使用同一段日期。亏得较少也能产生正相对贡献。应收分红只记一次，不能用于交易或提款。未完月只参加连续估值。存在固定池幸存者偏差、折算估计和开盘成交不确定性。

## 3. 查明细

| 文件 | 口径 |
|---|---|
| `signals.csv` | 每个需要调仓的开市日，列出前一信号日、合格排序、两组预测波动率和六组目标仓位。 |
| `monthly.csv` | 按费用、起点、账户和月份索引。`hold` 不提款，`draw` 各自筹款，`matched` 各自筹资后同步支付较小金额。 |
| `windows.csv` | 每个 12 月窗口的净损益、归因、提款缺口、同额取款和剩余资产。 |
| `daily.csv` | 不提款连续账户逐日净值、现金、应收、收益、风险与买卖双边换手。 |
| `fills.csv` | 连续账户成交、折算及分红事件。成交现金已计佣金和滑点。 |
| `issues.csv` | 各路径的未成交原因、前收估值、应收、折算与整手限制等。无记录时允许空表。 |
| `contributions.csv` | `period=total` 为全段，各账户代号指该账户的最大回撤区间。金额为各证券毛贡献，另在报告中核对费用和尾差。 |

## 4. 验收现有前向观察

原[联合观察协议](ATTRIBUTION.md)独立比较 A 和 G。事前封存缺失时停止跨期归因。评分回退保留真实模拟仓位、交易费用及连续收益。仅完整且评分有效的非重叠周期增加计数。首个周期只对账，首次评审固定在第 12 个有效期末。

将 `OBSERVER_PROTOCOL` 设为登记时协议原件的绝对路径。使用[独立观察器](../app/deploy/attribution/README.md)准备的运行包时，取包内 `ATTRIBUTION.md`。后续编辑过的说明页无法通过原登记摘要核对。

以下命令只读取按原协议保存的文件。设置 `OBS` 为含有登记文件、启动脚本和正式记录的目录，`OBSERVER_SOURCE` 为登记时封存的 Python 目录，`REGISTRATION_SHA256` 为独立保管的登记摘要，`BASELINE` 为含 `inputs.json`、`result.json` 的原诊断目录。`AS_OF` 采用上海时间当日观察结束后的日期，格式为 YYYY-MM-DD。归档中不能包含晚于该日期的正式记录。

```bash
ROOT=$(pwd)
cd "$ROOT/app/backend"
"$ROOT/.venv/bin/python" -m qp.research.return_sources.forward \
  --observations "${OBS:?}" --registration-sha256 "${REGISTRATION_SHA256:?}" \
  --source "${OBSERVER_SOURCE:?}" --protocol "${OBSERVER_PROTOCOL:?}" \
  --baseline "${BASELINE:?}" --as-of "${AS_OF:?}"
```

命令核对登记、协议、冻结源码、历史基线、正式记录摘要链、开市日序号、事前封存及相应上一开市日评分凭证，并用原分析器重建联合账户。预检和历史诊断不参加计数。工作日槽位是原观察器理论上限，包含可能休市的日子。外部记录链不具备独立时间戳证明。命令不会设置或续期任务。

返回码 0 表示现有归档核验通过，仍需查看 `valid_periods`、`first_review` 和 `disposition`。返回码 1 表示存在缺日或警告，先逐日核查。返回码 2 表示输入、封存链或重算失败，不得据此给出评审结果。缺失证据不回填，合成测试不作为正式观察。
