# 行业趋势与市场主线 · 离线复算

[研究目录](README.md) · [冻结协议](INDUSTRY.md) · [计算代码](../app/backend/qp/research/industry/) · [离线页面](../app/frontend/src/views/research/IndustryStudy.vue)

第一阶段研究总仓位，第二阶段固定目标仓位和调仓频率，单独检验行业选择。D 和 P 都先用同一批合格 ETF，每 20 个开市日各选三只。D 在 P 的基础上优先选择内部扩散得到确认的组。只有调仓时改变了名单，才直接改变当期的选择。两套排序可能不同而名单相同。ETF 代理粗略对应行业，无法用行业名单反推出基金持仓。

## 准备两份独立输入

按[开发指南](../app/README.md)安装依赖。所有输入、登记目录和输出放在仓库外的私有路径。无需数据库、服务或凭据。程序不抓取数据，不改写原始目录，不创建排程。

1. `FROZEN` 指向与第一阶段相同的 [ETF 冻结包](../app/deploy/RESEARCH-FREEZE-LAYER-2026-12-15.md)，`PIN` 为事先留存的清单 SHA-256。ETF 还需 255 个预热交易日，首个执行计划用 251 日资格与五日确认。标的类别和存续依赖固定截面。
2. `STOCKS` 指向本阶段独立冻结的行业面板输入目录，`STOCK_PIN` 为该目录清单的 SHA-256。若已有冻结材料直接复算。每个清单都检查内容摘要，摘要不能证明数据源真实或逐日可得。
3. 向[实验登记工具](../app/deploy/EXPERIMENT-MANAGEMENT-2026-12-16.md)登记协议、代码提交、两份摘要、日期区间、全部比较和输出。在正式回放前登记，用 `--fixed-name` 固定归档文件名，输出目录为新的子目录。错误保留原记录，修复另行登记。通用源码不附带私人行情、实验结果或可交易指令。

### 从本地数据制作行业输入

`QLIB` 使用已经通过本地增量核验的版本。读取其 `.qlib-dolt-incremental.json`、`calendars/day.txt`、`instruments/all.txt` 及各证券的 `adjclose.day.bin`、`amount.day.bin`。要求 `targetDate` 为 2026-12-25，`sourceCommit` 与固定的 `REVISION` 相符。保留原始单精度值和缺失，另存从 2019-06-03 开始的窗口。沪深股票以交易所及代码共同识别。

两个 UTF-8 CSV 必须精确使用以下表头。日期为 ISO 日历日，股票和分类代码按文本读取。

| 输入 | 表头 | 约束 |
|---|---|---|
| `CLASSES` | `published,code,industry` | [证监会](https://www.csrc.gov.cn/csrc/c100103/common_list.shtml)及[中国上市公司协会](https://www.capco.org.cn/#/services/articleList?parentId=147&categoryId=127&expanded=116)行业大类。每个发布日期一张完整表，取官方页面发布日期，六位股票代码和两位行业大类。保存原文、日期、摘要和异常。双排序原件逐代码比对。 |
| `WEIGHTS` | `date,symbol,weight` | [中证全指](https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/indices/detail/files/zh_CN/000985factsheet.pdf)的历史截面，[上游数据](https://www.dolthub.com/repositories/chenditc/investment_data)固定到同一修订。交易日、六位代码加 `.SH` 或 `.SZ`、以百分点计的非负权重。只取沪深 A 股。 |

行业大类随标准变化，界面按发布体系显示简名。例如旧分类中的 83 表示卫生，新分类中的 83 表示教育。两段账户和行业序列都不跨空档拼接。权重用于近似市值加权，五日滞后为假设。没有权重历史发布时间与修订流水时不得宣称无前视。

```bash
(
  cd app/backend
  python -B -m qp.research.industry.prepare --qlib "${QLIB:?}" \
    --classifications "${CLASSES:?}" --weights "${WEIGHTS:?}" \
    --revision "${REVISION:?}" --out "${STOCKS:?}"
)
```

命令输出行业清单摘要。另行保存并与锁定记录比对。直接用临时重算的摘要替代已登记值会失去防错作用。

## 运行与查看

以下步骤从仓库根目录运行。首次直接复算使用新的 `OUT`。先核对两份输入，保留输出清单，再生成 HTML。若使用登记模式，将校验后的 `industry.json.gz` 在另一个目录复制为 `industry-<压缩文件的 SHA-256>.json.gz`。原归档不可改动。

```bash
(
  cd app/backend
  python -B -m qp.research.industry --dataset "${FROZEN:?}" --manifest-sha256 "${PIN:?}" \
    --stocks "${STOCKS:?}" --stocks-sha256 "${STOCK_PIN:?}" --out "${OUT:?}"
)
(
  cd "${OUT:?}"
  sha256sum -c SHA256SUMS
)
(
  cd app/frontend
  npm run export:industry -- "${OUT:?}"/industry-*.json.gz "${OUT:?}/ashare-industry.html"
)
```

也可在“研究 → 更多研究 → 行业主线”导入带摘要文件。浏览器只在本机解压，核对文件摘要、协议、观察日期、分组、净值、开支情景和固定判定。只打开可信来源的文件。HTML 内含数据，和 CSV 一样保留在私有目录。

| 核对位置 | 重点 |
|---|---|
| `coverage`、`industries` | 当时可用的分类、权重截面、覆盖率、同一批成分摘要及过线变化。覆盖不合格时看原因。09+32 只作代理，不能与原始两类重复计数。 |
| `universe`、`signals`、`decisions` | 预热、资格、确认、持续与失效、各账户预定名单。未出现与缺价、失格和中断分列。最终 ETF 收盘无下一日执行。 |
| `daily`、`events`、`issues`、`receipts` | 实际开盘订单与收盘资产、现金、应收分红、被阻止的买卖与减仓重试。逐日净值仅限连续无提款，逐笔事件覆盖两类连续账户。 |
| `cycles`、`outcomes`、`contrasts`、`blocks` | 按计划日对齐的换入与放弃。ETF 复权开盘毛回报、固定股票名单的收盘毛回报和真实模拟账户的收盘净差分开看。相同名单仍会承接前期余额差。 |
| `monthly`、`securities`、`windows`、`scenarios` | 归因毛额含分红，另扣佣金和滑点，计入现金舍入。每个完整月起跑的一年账本分别重置。四期块为主，二、六期为敏感性。 |

## 判定边界

唯一主终点为主账不提款 D 相对 P 的期末净差扣增量开支终值。D 自身盈利不能证明超额成立。相对 P 如果已经落后，负的盈亏平衡月费表示需要补贴，正支出只会扩大缺口。压力提款允许用本金，必须同时报告提足和保本情况。最大回撤与峰谷金额按同一最大比例回撤区间统计，15% 是本研究筛查线，个人限额待定。

即使全部回放检查通过，仍有固定池、代理偏差、可能修订、成交无法证实和样本复用等限制。不得将历史回放追加为前向观察。任何新版本需要先锁定独立命题、真实可得的输入、增量开支、退出处置和未见市场样本，再重新评审。
