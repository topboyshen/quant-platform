# 个人账户全成本 · 复算和月度核对

[研究目录](README.md) · [事前规则](FULL-COST.md) · [账本实现](../app/backend/qp/research/full_cost/) · [本地页面](../app/frontend/src/views/research/FullCost.vue)

这套工具只读本地文件。它不调用券商、业务数据库、通知或调度服务。固定本金和策略参数，输出模拟账目、独立对照及证据缺口。历史候选继续暂停晋级。真实净收益、本人亏损上限、税费及盘口可成交性保持未核实。账目复算通过不代表有持续超额收益。

## 1. 准备历史报告

从仓库根目录开始，按[开发说明](../app/README.md)准备 Python 和前端依赖。将已有[冻结数据集](../app/deploy/RESEARCH-FREEZE-LAYER-2026-12-15.md)目录设为 `DATASET`，将独立保管的数据清单摘要设为 `FROZEN_SHA256`。新输出用新目录，保留旧版本。

```bash
set -euo pipefail
umask 077
ROOT=$(pwd)
PY="$ROOT/.venv/bin/python"
LOCAL="$HOME/.full-cost"
mkdir -p "$LOCAL"
cd "$ROOT/app/backend"
"$PY" -B -m qp.research.full_cost \
  --dataset "${DATASET:?}" --manifest-sha256 "${FROZEN_SHA256:?}" \
  --out "$LOCAL/history-01"
(cd "$LOCAL/history-01" && sha256sum -c SHA256SUMS)
cd "$ROOT/app/frontend"
npm run export:costs -- "$LOCAL"/history-01/costs-*.json.gz "$LOCAL/full-cost-01.html"
```

可直接打开 HTML，或在本机应用“研究 → 全成本”选择 `costs-<sha256>.json.gz`。浏览器核对摘要与金额，压缩后最大 32 MB，解压后最大 96 MB。页面仅在内存中处理数据。HTML 包含所选文件的副本。所有输入、报告及回执留在仓库之外，避免公开个人路径、账目和研究数据。文件名摘要用于发现意外改动，来源需独立确认。

正式历史回放先按[实验管理](../app/deploy/EXPERIMENT-MANAGEMENT-2026-12-16.md)登记版本、协议摘要、参数和数据清单。使用 `{dataset}`、`{output_dir}/results` 和 `--fixed-name`。登记输出为该目录下的 `costs.json.gz`、`SHA256SUMS` 和下面九份 CSV。完成 `run`、`reproduce`、`verify --inventory` 后，只给核验过的报告副本补上文件摘要。实验库原件不改名。额外凭证和自填费率复算另存，单独保留其摘要，不能覆盖原登记。

| 输出 | 核查内容 |
|---|---|
| `monthly.csv` | 按成本档、起点、模式和账户列出完整月结及末尾未完月。独立提款和共同提款分开 |
| `checks.csv` | 连续账的信号日、执行日、合格池、目标、风险估计、缩放与实际份额。中间检查只列需要交易的目标 |
| `daily.csv` | 连续账每日原价持仓、余额、可取额、应收、净值及回撤 |
| `events.csv` | 连续账的实际模拟成交、目的、参考价、数量前后、最低费、滑点和公司行动 |
| `issues.csv` | 缺价、冻结、未成交、延用前收、应收和现金限制 |
| `windows.csv` | 完整一年重置、共同提款与独立缺口。相邻窗口重叠，不能解释成未来胜率 |
| `scenarios.csv` | 每档 8 组预算、现金口径、自身盈亏、经济净增和完整月的配对重抽区间 |
| `expenses.csv` | 输入记录序号、归属、现金、分钟、时薪、估值日期和折算系数。匿名凭证号不输出 |
| `review.csv` | 当月交易后净差及按覆盖情况计算的外部开支、绝对盈亏与相对净增 |

主动 Mr、同池原等权 Er 和低换手等权 L 都单独起账。主要差额为 Mr 减 L。重配日使用截至前一开市日收盘的 60 个日收益预测波动，L 的中间检查用留存持仓相对上个收盘资产扣除应收后的实际权重。禁买、不可成交、强制退出和风险减持各自保留。连续历史的价格盈亏保留份额折算、扣除未到账分红。双倍档同时加倍最低收费及佣金、滑点。主动不利档只将 Mr 每边滑点从 0.05% 提到 0.10%。所有档位从头计算。开盘价定量和全日交易量筛查只用于历史诊断。

## 2. 外部开支和费用凭证

以下为虚构样例。保存为本机 UTF-8 CSV，向历史命令另加 `--expenses "$LOCAL/full-cost-expenses.csv"`。每个新输出改用独立目录。多月输入可一次性提交。

```csv
id,day,kind,owner,treatment,cash,minutes,hourly_rate
dev01,2024-03-01,development,active,outside,600,0,
host01,2024-03-02,compute,common,outside,20,0,
work01,2024-03-29,review,active,outside,0,30,100
simple01,2024-03-29,subscription,benchmark,outside,10,0,
fee01,2024-03-29,commission,active,embedded,5,0,
complete01,2024-03-31,coverage,all,complete,,,
```

- `id` 为每笔凭证的唯一代号，限 1 至 48 个英文字母、数字、下划线或短横线。不填姓名、账户和密码。重复代号直接拒绝，同一凭证换代号重复录入需要人工查重。按发生日填人民币非负金额、整数分钟和每小时折价。无工时填 0，时薪留空。有工时而时薪未知时保留现金口径。
- `owner` 为共同承担 `common`、仅主动 `active`、仅简单对照 `benchmark`。前向副本另支持仅联合模型 `ai`。共同开支在相对比较中抵消，自身盈亏照扣。A 对 G 仅扣 AI 增量，A 对 L 扣完整差额。
- `outside` 纳入经营判断。支持 `data`、`compute`、`power`、`storage`、`inference`、`maintenance`、`recovery`、`review`、`development`、`subscription`。一次性投入只填一次。`sunk` 单列沉没成本，仅在包含沉没成本的汇总中再扣一次。输入限制在对应模拟覆盖期内。
- `commission`、`tax`、`spread`、`impact`、`fund_fee`、`slippage`、`exchange_fee` 仅允许 `embedded` 备注，工时为零。此标志不会补录实际税费。只在确认费用已进入净值时使用。账内新增开支须重算资金路径。
- `coverage` 是对双方当月开支均已列全的明确声明，包括确认当月确实没有开支。完整月用最后一个自然日，未完月用报表截止日。没有声明时已列金额可见，未知净收益留空。完整覆盖只表示用户填报范围，仍无法证明真实全成本。
- 逐笔开支按支付日收盘后计入，休市日用此前最近收盘，首日收盘前的起点用本金。全期终值系数为对照期末净值除以该日对照净值。月账用当月终点，不能把逐月相对净增简单相加冒充全期终值。页面试算另用完整月末支付及期初一次性开支。
- 自填统一成交费率可附加 `--rates 0.0003 5 0.0005 0 0`，依次为佣金比例、最低收费元、每边滑点、买入额外比例、卖出额外比例。后两项按成交额另计，已纳入佣金的项目不能重复填报。示例仅作接口说明。阶梯费率和逐品种税则未建模。
- 单月交割另加 `--receipt standard Mr 2024-03 "$LOCAL/personal-receipts.csv"`，按[脱敏交割格式](PERSONAL-ACCOUNT.md)提供。费用档可用 `standard`、`double`、`adverse` 或已填 `custom`。仅匹配连续账户成交、费用和结算条目，差异记录不写回。没有真实交割、报价深度、公司行动到账及税单时，真实净收益保持未知。

## 3. 核对已存在的前向证据

将 `OBSERVER_PROTOCOL` 设为登记时协议原件的绝对路径。使用[独立观察器](../app/deploy/attribution/README.md)准备的运行包时，取包内 `ATTRIBUTION.md`。后续编辑过的说明页无法通过原登记摘要核对。

另设 `OBSERVATIONS` 为既有观察回执目录，`OBSERVER_SOURCE` 为登记时的源码归档，`BASELINE` 为原诊断目录，`REGISTRATION_SHA256` 为独立保存的登记摘要。选择已完成观察的上海日期 `AS_OF`。本命令既不启动也不续期观察器。

```bash
cd "$ROOT/app/backend"
"$PY" -B -m qp.research.full_cost.observer \
  --observations "${OBSERVATIONS:?}" --source "${OBSERVER_SOURCE:?}" \
  --protocol "${OBSERVER_PROTOCOL:?}" --baseline "${BASELINE:?}" \
  --registration-sha256 "${REGISTRATION_SHA256:?}" --as-of "${AS_OF:?}" \
  --out "$LOCAL/observer-01.json"
DIGEST=$(sha256sum "$LOCAL/observer-01.json" | cut -d' ' -f1)
cp -n "$LOCAL/observer-01.json" "$LOCAL/observer-$DIGEST.json"
cd "$ROOT/app/frontend"
npm run export:costs -- "$LOCAL"/history-01/costs-*.json.gz \
  "$LOCAL/full-cost-paired-01.html" "$LOCAL/observer-$DIGEST.json"
```

在页面打开历史报告后，可再打开 `observer-<sha256>.json`。原始来源校验由命令行执行。原联合协议是唯一的前向评审入口。缺记录、缺封存、评分晚到或原账户不一致时中止。及时封存的明确回退仍计持仓和费用。观察器的 `source_time` 是开始读取的时间，封存可随后完成，必须仍在信号日且写入该日回执，早于执行日。只在首次已封存决策执行后生成正式个人副本。无封存的旧诊断不输出 A。

副本默认只重放原价格路径。若另有完整公司行动证据，附加 `--actions FILE SHA256`，旧诊断另用 `--diagnostic-actions FILE SHA256`。文件为 UTF-8 JSON，包含对应快照 `input_sha256`、按顺序列全执行起始日至终点的 `sessions`、排序后全部品种 `codes`、布尔值 `complete` 和 `events` 数组。每条事件包括 `day`、`code`、`kind`、正数 `value`。现金分红用 `dividend` 和每份金额，折算用 `split_or_conversion` 和新旧份额比。仅确认完整覆盖时才能声明空数组。单独重跑应收、折算和持仓，未知到账日不转可用现金。重大价格跳变若已被原协议拒绝，不能用附加文件绕过。观察副本可另传 `--expenses`，只接受正式样本覆盖的日期。跨入下月后，上月按自然月末核对开支，本月按最后观察日核对。

## 4. 月度复核

先核对各条证据的日期、摘要和缺件，再看现金与份额是否平衡。记录当月和累计的现金、应收、交易成本、时间、绝对盈亏、相对净增、回撤金额、未成交及有效期数。检查风险差异、剔除强年和成本压力。固定池偏差、同指数穿透、真实可成交性、未核实费用及个人风险约束仍会限制结论。禁止通过改基准、放宽压力线、追补日期或反复调参寻求通过。只输出月度研究判断。
