# 市场趋势识别与择时价值 · 历史复算

[研究目录](README.md) · [冻结协议](TREND.md) · [计算代码](../app/backend/qp/research/trend/) · [离线页面](../app/frontend/src/views/research/TrendStudy.vue)

本工具比较同一篮子上的参与程度。M 采用基础波动预算，T 按市场方向和 ETF 宽度调整，K 始终取半，L 每 60 日重配全池。B 只记录宽基买入持有。主问题是 T 相对 M 多留了多少钱。T 自身盈利、回撤下降和相对 K 或 L 领先都不能代替这个问题。

## 本地复算

先按[应用指南](../app/README.md)准备依赖。将 FROZEN 设为已有[冻结包](../app/deploy/RESEARCH-FREEZE-LAYER-2026-12-15.md)的绝对路径。PIN 取自事先独立保留的清单摘要。OUT 选仓库外尚未创建的私有目录。以下命令分别从仓库根目录运行。

```bash
(
  cd app/backend
  python -B -m qp.research.trend --dataset "${FROZEN:?}" \
    --manifest-sha256 "${PIN:?}" --out "${OUT:?}"
)
(
  cd "${OUT:?}"
  sha256sum -c SHA256SUMS
)
(
  cd app/frontend
  npm run export:trend -- "${OUT:?}"/trend-*.json.gz "${OUT:?}/ashare-trend.html"
)
```

打开生成的 HTML，或在“研究 → 更多研究 → 市场趋势”选择带文件摘要的压缩包。导出的 HTML 内嵌完整模拟资料，不要上传到公共仓库。浏览器核验压缩包、日期、两日确认、净资产恒等式和经济对照，摘要只能检查一致性。来源真实性、公告是否及时和盘口深度需要另外核实。

需要正式留档时，先按[实验管理说明](../app/deploy/EXPERIMENT-MANAGEMENT-2026-12-16.md)登记协议、源码、参数和清单，使用 `{dataset}` 和 `{output_dir}/results` 并加 `--fixed-name`。登记产物包括 `trend.json.gz`、`SHA256SUMS` 和下表 15 个 CSV。执行 `run`、`reproduce` 和 `verify --inventory`，核验后给结果副本补上内容摘要，保留原档和失败记录。

| 文件 | 作用 |
|---|---|
| `universe.csv`、`signals.csv` | 每个代码的资格、金额、排序、均线、缺口与收盘判定。含两日预热判定和末日尚无执行结果的观察 |
| `decisions.csv`、`receipts.csv` | 先生成日终计划，再分别给各成交条件的次日账户记录生成摘要。逐日串联，仅证明本次回放内部顺序 |
| `daily.csv`、`events.csv`、`issues.csv` | 连续路径的余额、应收、持仓、未成差额、待重试上限、逐笔交易和异常。未成功交易仍需核对持仓 |
| `monthly.csv`、`securities.csv`、`windows.csv` | 逐月结算、连续路径分证券损益、所有 12 个月重置。独立提款与等额提款另列 |
| `episodes.csv`、`branches.csv` | 每段从 T 当时的资产和份额开始重放 M，检查首见走弱、首次减仓、首见修复和恢复成交。正负贡献按每日毛差划分，反弹错失已包含在负贡献里 |
| `timing.csv`、`scenarios.csv`、`expenses.csv` | 事后暴露分解、区间和费用情景、可选开支明细。开支表只有表头表示未提供 |

## 解释结果

1. 先看标准费和零增量开支下的 T−M。使用上一收盘前的历史计算下一开市日目标，日线价格和成交约束仅作历史模拟。缺价当日的旧仓仍估值，原有降仓要求继续重试。信号日未知不会触发新目标。长期降仓贡献、择时共同变动和余项合起来再计交易摩擦，才能对到连续账户差额。
2. T 相对 K 的优势需要额外覆盖计算、维护和复核费用。用 `--expenses` 输入[全成本指南](FULL-COST-GUIDE.md)中的脱敏模板。本实验 active 代表 T，benchmark 代表 M，common 代表共同开支。凭证只用于 T 与 M 的经济账。其他对照只给交易后差额及情景。无完整覆盖和时薪时实际值未知。
3. 重抽按配对的 20 日周期进行。月末支付先折到所属周期末，重抽后再按对照复合，一次开发费只扣一次。独立样本可行性另以标准费用下的周期损益率差乘初始本金，按 4 期移动块抽取，居中后按每年 252 日加入假设增量，比较均值是否越过零假设的 97.5% 分位。这只是对配对均值检出能力的估算。
4. 停止条件以[协议](TREND.md)为准。固定池保留幸存者与分类偏差。代码暂代指数身份，行业主题不等于逐日行业权重。缺少公司行动付款凭证时应收不可动用。未知状态、受阻卖出、折算日无价新仓、部分回补和开放区间均单列。工具不接交易、数据库、通知或定时器。

## 独立保存逐日名册

另用本地命令核验来源文件。它与固定池模拟分开，不能补记过去的自然样本。须独立保留来源公告、时点证明和原始文件。以下为格式示例，字段值为虚构测试数据。

```json
{
  "as_of": "2024-01-05",
  "published": "2024-01-05T13:00:00+08:00",
  "received": "2024-01-05T14:00:00+08:00",
  "complete": true,
  "members": [{
    "code": "100001", "category": "broad", "index": "TEST-1",
    "effective": "2024-01-04", "visible": "2024-01-03T12:00:00+08:00",
    "status": "active", "domestic_equity": true, "leveraged": false,
    "source_sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "disposition_sha256": null
  }]
}
```

类别限 `broad`、`sector_theme`、`dividend`。状态限 `active`、`suspended`、`terminated`。终止条目需要另附处置凭证的摘要。出现换指数须以新生效时间、当时已知的新标识和原公告摘要更新当天快照，禁止修改旧快照。声明完整不代表已核实全市场存续史。

```bash
cd app/backend
python -B -m qp.research.trend.roster --input "${ROSTER:?}" \
  --sha256 "${ROSTER_SHA256:?}" --day "${DAY:?}" --out "${PRIVATE_ROSTERS:?}"
```

按上海时间当日 15 时截止，拒绝无时区、迟到、未来生效、重复、缺处置来源和覆盖同名输出。原始来源需自行保存在私有目录。尚未覆盖真实退出结算、指数关系和逐日存续前，禁止把这批记录与固定池结果拼在一起。没有观察排程。
