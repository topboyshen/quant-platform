# research-data

`research-data` 是一套本地研究数据快照与离线验证工具。它把 Qlib 量价数据和经校验的市场数据固化到 SQLite，供复盘、筛选和回测使用；它不负责自动交易、自动发布，也不负责向 Research Ledger 写入业务记录。

项目的研究结论与治理边界分别见 [RESEARCH_FINDINGS.md](RESEARCH_FINDINGS.md) 和 [policy/EDGE_POLICY.md](policy/EDGE_POLICY.md)。当前公开策略没有形成可投入资本的稳定 edge，相关业务写入调度保持冻结。

## 数据链路

生产链路按 `Asia/Shanghai` 时间由用户 crontab 调度：

```text
22:00  独立 Qlib 更新任务
  ↓
22:30  有界监督入口 → 读取独立、当日已绑定的交易日历
  ↓
       休市正常结束；交易日 full 先封存当日 AkShare
  ↓
       full 合同：Qlib 当日门禁 → 原完整性门禁
       core 合同（须独立启用）：只读 Qlib 摘要，不称完整快照
  ↓
snapshot.db（SQLite，本地 append-only 快照）
```

- 22:00 的 Qlib 更新脚本位于 Qlib 部署目录，不属于本仓库。它检查上游 release、验证下载包，并以目录替换方式安装新一代数据。
- 22:30 的任务先读取已有、当日、受身份/哈希约束的交易日历；没有可信日历则 deferred，不能仅按 Qlib 旧目标或星期推断今天无需运行。
- 快照与健康检查默认读取 AStock 项目中的日历凭证。若要改用 Radar 原始日历，须在两处显式指定同一个 `RESEARCH_DATA_CALENDAR_FILE` 绝对路径。仅接受来源为 `akshare.tool_trade_date_hist_sina`、覆盖当天前后交易日且生成未超过 7 天的文件。指定文件无效时拒绝本次判断，不自动切换来源。旧版 `+derived` 和 `+derived.state_council_2027` 凭证仅供历史核验，不能用于新写入。历史缺口核验仍要求原始归档。
- full 合同在独立日历确认当前交易日后，先封存或复用当日 AkShare 市场 stage，再读取并检查 Qlib；Qlib 落后或读取失败仍保留已封存的 stage，不组装混合日期快照。
- 只有 `qlib_not_current_for_expected_trading_day` 且同日 stage 经有界只读核验匹配时，既有监督者才按 30 秒间隔重试，总尝试最多 20 次。所有尝试共用原 runId、锁和预算；22:40 禁止新尝试、22:40:30 停止新采集/写入、最晚 22:42 的硬截止及原 11 分钟运行上限均不重置。没有新增 timer 或入口。
- 重试绑定首轮 stage 的日期、payload 和 record 哈希；等待期间文件消失或变化会失败关闭，不重新采集来替换原封存。不得跨日重试或回填历史；休市在入口结束，不采集。
- stage 存在只证明市场截面已封存，不代表完整快照通过。只有当日 Qlib 与全部原完整性门禁通过后才追加 full 行；旧行存在不能把本次上游不可读变成正常跳过。
- 两种 CLI 都经过单次监督者：调用预算、整件任务预算、同 runId 终态、锁、失败关闭；发生不可确认提交时只读检查并保留 reconciliation 状态，不自行补写。
- 调度的权威配置是生产用户的 crontab。文档只描述依赖顺序，不复制完整 crontab 命令；部署检查时应使用 `crontab -l` 核对。

这是 cron 驱动的批处理项目，没有常驻的 `research-data.service`。缺少常驻业务服务不是故障；应通过 cron、结构化运行记录和 SQLite 状态判断健康度。

## 快照安全模型

`daily_snapshot.py` 不接受历史日期参数；live 入口只处理独立日历确认的当前上海交易日。只读兼容历史产物不代表允许新的历史补写。

写入前会执行以下门禁：

1. 四只参考证券的 `close`、`high`、`low`、`amount` 必须指向同一最新交易日。
2. Qlib release tag 与数据目录 inode 在扫描前后必须保持一致，防止读取更新中的混合代数据。
3. 市场覆盖率、关键来源完整性、有限数值和严格 JSON 必须通过校验；AkShare 封存至少需要 50 个结构完整的行业板块，以及有效的涨跌、平盘和涨跌停核心计数。
4. Qlib 交易日必须与一个已封存、哈希和内部日期均通过校验的 AkShare 市场截面一致；绝不使用较新交易日的实时页面代替。
5. SQLite 在事务前后执行 `PRAGMA quick_check`。

AkShare 暂存文件默认位于 `~/.local/state/research-data/akshare-market/YYYY-MM-DD.json`。目录必须由运行用户拥有且权限为 `0700`，文件必须为 `0600`；文件包含严格 JSON、采集时间窗、payload SHA-256 和整条记录 SHA-256。同日相同 payload 是幂等操作，同日不同 payload、符号链接、权限异常、哈希错误或字段篡改都会失败关闭，既有文件不会被覆盖。

`snapshot` 表以交易日为主键，写入策略为只追加：

- 新目标日期通过全部门禁后使用普通 `INSERT` 新增一行。
- 已存在且内部日期、来源状态和 JSON 均有效的目标日期返回 `skipped_existing`；该快速路径会先封存或校验复用当天 AkShare，但在其余外部来源采集前结束，并且不替换旧行。
- 已封存的旧 stage/行保留原样；本次采集失败不得通过它们掩盖今天未成功运行。
- 底层存储层只允许完全相同 payload 的幂等重试；同一日期的不同 payload 会被拒绝为冲突。
- 旧的异常历史行不会被自动改写，也不会阻止新的干净日期追加。

因此，失败不能通过覆盖已有数据“自愈”。如果日期、来源、Qlib generation、完整性或 SQLite 状态不满足要求，本次运行会失败关闭，已有快照保持不变。

## 本地状态与运行结果

默认运行文件：

| 内容 | 默认位置 |
|---|---|
| SQLite 快照 | `~/research-data/snapshot.db` |
| 最新结构化状态 | `~/.local/state/research-data/last-run.json` |
| AkShare 不可变暂存 | `~/.local/state/research-data/akshare-market/` |
| cron 追加日志 | 仓库内 `snapshot.log` |
| Qlib 数据 | `~/qlib/data/cn_data` |

测试或隔离运行可使用以下环境变量改变写入位置：

- `RESEARCH_DATA_SNAPSHOT_DB`
- `RESEARCH_DATA_STATE_DIR`
- `RESEARCH_DATA_AKSHARE_STAGE_DIR`

受监督 worker 记录同 runId 单次证据，外层监督者核对退出码和终态后才发布 `last-run.json`；标准输出/syslog 保留运行证据。常见状态包括：

- `inserted`：新日期已追加。
- `skipped_existing`：目标日期已有经过验证的不可变快照。
- `skipped_non_trading`：当日受绑定日历证明休市，在入口结束，不采集或写业务行。
- `deferred`：期望日期未能证明、Qlib 落后或必需当日来源不可用；退出码为 69，不用旧日成功遮蔽本次结果。
- `rejected`：数据或完整性门禁未通过。
- `temporary_failure`：进程锁或 SQLite busy 等临时条件阻止运行。
- `usage_error`：调用方式不受支持，例如传入历史日期。
- `failed`：未分类异常。

`sourceAsOf.akshareActivity.kind=trade_date` 与
`liveAndRollingSources.sources` 中的 `akshareSectors` 为兼容既有读取方而保留；新增的
`provenance=immutable_stage` 和 `sourceAsOf.akshareStage` 是封存来源的权威元数据。
只要结果含有 `warnings` 或 `akshareStage.status=unavailable`，即使主状态是
`inserted` 或 `skipped_existing`，也应作为暂存链路告警调查。

排障时应先核对三处记录的 `runId`、`status`、`target`、Qlib tag、payload SHA-256 和时间字段是否一致，不要先手工重跑生产任务。

### 公告采集与诊断

巨潮公告使用同一直接 HTTPS Session 获取官方证券映射和公告列表，不切换代理、
不猜测缺失的 orgId、不改日期或市场筛选范围。每个失败请求最多尝试 3 次，
连接/读取超时为 5/15 秒，退避 1/2 秒；仅超时、连接错误和 HTTP 429/5xx 重试。
403、重定向、非法 JSON、证券错配、缺失字段及不完整页面均失败关闭。
逐证券重试不会反复抓取已经成功的证券，但任一证券最终失败仍拒绝整个快照。
只有明确的 totalAnnouncement=0 才允许空公告列表，接口故障不等于没有公告。

公告失败状态包含 `sourceErrors`，只保留来源、请求阶段、证券代码、错误类型、
尝试次数、HTTP 状态及有限枚举 `validationReason`；不会记录原始异常、URL 查询串、响应正文或请求头。
来源完整性拒绝同时附带 `target` 和 `qlibTag`，便于区分日期与网络问题。
故障注入测试只使用模拟请求，不运行生产快照；修复后仍等待自然调度验收。

2026-09-08 起，公告 `date` 明确是源披露日期标签，不是首次观察时间。每条记录
新增 `dateKind`、实际 `observedAt` 和 `nextDayDisclosure`。仅下一自然日的午夜
标签且证券/机构/附件路径日期与 ID 一致时兼容；放行依据存入 `disclosureEvidence`。
不推断假期后的下一交易日，不允许更远未来，不改写源日期或观察时间。
这只验证 API 元数据相互一致，不表示已下载或鉴真 PDF。
详见 [公告日期兼容与证据说明](CNINFO_FIX_NOTES.md)。

### 概念数据采集与诊断

2026-09-10 修复候选将概念来源明确改为同花顺公开 F10 HTTPS 页面，替代持续 403
的百度接口；不是隐式失败回退，也不把人工行业标签填作概念。原百度采集器保留
作为历史实现与回归材料，但生产入口使用 `ths_concept_source.py`。

新类别 `概念` 对应同花顺“常规概念”，另保留“其他概念”。不伪造原百度行业/地域
类别，也不声称两个供应商分类相同。每证券附 `evidence`：实际 URL、代码/市场、
采集开始与观察时间、响应 SHA-256、解析器版本、分类体系及来源概念 ID。
身份由页面标题、隐藏证券代码和市场字段共同校验；表头、每行及编号均严格检查。
没有经验证的合法空表合同，空表/JS 空壳/错误页一律拒绝。

### 股东研究与封存时间保护

旧 `mootdx.F10(name='股东研究')` 在栏目不存在时可能返回其他栏目字典，而不是文本；
把返回值切片会失败。新 `shareholder_source.py` 明确使用同花顺股东研究页，保留
`insiders` 历史字段名，但它不是高管交易库。每证券改为 `{text, evidence}`：仅摘录
已校验最新可见股东表，最多 3000 字，明确完整摘录长度、截断状态、来源表格日期
与摘要。来源日期不是首次观察时间，也不保证是完整报告期末股东名单。

两来源保持直连、TLS 校验、固定公开路径、1 MiB 响应上限和有限重试；每个页面连同重试、
退避及读取共用 45 秒 Linux 主线程硬截止，已有闹钟或不支持的线程环境失败关闭。403、重定向、
证书及结构错误不重试。不会登录、执行网页脚本、解验证码或切换代理。
逐证券失败写入脱敏 `sourceErrors`；成功证券保留，但任一失败仍拒绝整个快照。
空字符串或仅存在证券 key 已不能通过新的完整性门禁。

新 AkShare 封存增加采集时间保护：同日窗口必须从 15:10 CST 起，不接受未来来源日、
逆序或跨 CST 日窗口。早间不得永久占用当天不可变文件。旧封存读取不重判当下时钟，
目标日原始封存和真实时间窗仍保留。旧实现的延后组装曾通过 `assemblyKind=delayed_observation`
标注真实观察时间，这些历史件和读兼容仍保留；当前受监督 live 入口拒绝旧日新写，不能凭旧件说明恢复历史补写。
同日记录仍为 `same_day_observation`。历史设计见 [当时修复说明](SOURCE_REPAIR_2026-09-10.md)。

### 候选轻量化与统一告警

2026-10-02 核心解耦/同日有界等待、合同日期区间与保留历史的前向 full 回退，
详见 [当前实施候选说明](docs/ESSENTIAL_CORE_20261002.md)。未创建活动政策或部署；
`evidence/core-contract-policy-20261008.json` 只是最早生效10-08的候选。

`snapshot-contract.json` 缺失时仍选 `research.full-snapshot.v1`；只有独立批准的 policy 与首个生效交易日才切换 `research.core-market.v1`。core 使用独立库/表/状态，是 Qlib 市场摘要，明确非完整价格归档，附录为按需 `not_requested`，不放宽旧 full 合同。

定时 wrapper 不发送通知；现有健康告警状态机统一判新增、恶化、恢复和未运行，23:00 独立检查当日审计是否真实产出。`businessAtoms` 在不可观测阶段保留，历史缺口不每日重报。timer/override 为待审候选，不因文件存在而认为已安装或自然验收通过。

## 开发环境

生产使用 Python 3.12 和仓库内 `.venv/`。直接依赖固定在 [requirements.txt](requirements.txt)；虚拟环境、运行日志和生产 SQLite 均不纳入 Git。

关键文件：

- `daily_snapshot.py`：采集、校验、锁、状态记录与 append-only 持久化。
- `qlib_io.py`：严格读取并对齐 Qlib 二进制特征。
- `config/stocks.json`：研究观察池及其可证伪假设。
- `review.py`、`screen.py`、`chip.py`：复盘、筛选与本地研究工具。
- `signal_rules.py`：扫描与逐笔诊断共用的五规则；完整均量窗口排除信号日。
- `strategies.py`、`backtest.py`：研究扫描与逐笔价格情景，不构成生产交易信号或策略盈利验证。
- `backtest_sweep.py`、`backtest_benchmark.py`、`backtest_oos.py`：保留旧接口名，自动扫描、基准及样本外诊断入口已阻断。
- `ARCHITECTURE.md`：完整架构与数据流说明。

### 回测诊断的输出与兼容边界

`backtest.py` 只计算收盘后信号对应的次日开盘价格情景。开盘准入只使用前收盘和开盘价；
入场日最终高低收盘不参与该决定。历史涨跌幅、费用、停牌、成交与流动性仍未逐日验证。
多个信号可能重叠，工具没有资金、仓位或持仓冲突模型，因此不计算组合/累计收益或独立同分布置信区间。

主入口按策略输出 JSON 描述统计，`portfolio_status=not_modeled`；收益列表中的 NaN 表示
退出尚未出现或无法定价，并以 `excluded_unpriced_count` 单独计数，不能填零或视作已完成交易。
旧调用方若依赖文本报表、累计收益或所有收益均为有限数值，需要适配这些变化。

自动参数扫描、错时基准比较和事后历史切分不能提供可信验证，相关入口会在读取数据前明确停止。
恢复这些入口需要另行实现并核验研究协议、匹配时点的基准和样本外方案；保留方法名不表示计算仍可用。
纯合成离线测试仅证明代码行为，不证明历史策略收益、成交可行性或生产准入，也不解除 `FROZEN`。

## 安全离线测试

单元测试使用临时目录、模拟数据源和临时 SQLite，不需要生产数据库，也不应调用外部行情或模型。为进一步隔离默认路径，可在仓库根目录执行：

```bash
test_root="$(mktemp -d)"
RESEARCH_DATA_SNAPSHOT_DB="$test_root/snapshot.db" \
RESEARCH_DATA_STATE_DIR="$test_root/state" \
.venv/bin/python -W error::ResourceWarning -m unittest discover -s tests -p 'test_*.py' -v
rm -rf "$test_root"
```

该命令只用于测试。不要把 `daily_snapshot.py` 本身当作测试命令：直接运行它会读取本地 Qlib，在新目标日期上连接外部数据源，并可能写入生产 SQLite。

## 运维与恢复边界

- 先检查 Qlib 更新日志、`last-run.json`、`snapshot.log` 和 syslog，再决定是否需要维护。
- `skipped_existing` 是正常幂等结果，不需要重跑；仍应检查其 `akshareStage` 字段，确认当天暂存成功。
- `deferred` 通常表示 Qlib 与实时页面存在固有发布时差。先确认当前交易日暂存文件已安全生成，再等待 Qlib 追上；不要把较新日期 payload 改名成目标日期，也不要手工补跑生产任务。
- `rejected` 时应定位日期分歧、覆盖率、来源错误或 generation 变化；不要修改旧行来绕过门禁。
- `temporary_failure` 时应确认是否仍有合法进程或数据库锁；不要并发启动第二个生产任务。
- 新日期采集失败时不会插入半成品。修复外部条件后，应优先等待下一次自然调度；任何人工生产运行都需要单独批准。
- 本仓库没有数据库恢复自动化，也不把 `snapshot.db` 纳入 Git。恢复介质、保留周期和恢复演练属于主机运维范围，不能从 Qlib 数据或 Git 仓库推定已有可用备份。
- 恢复时不得覆盖一个已存在但 payload 不同的日期。应先以只读方式验证数据库、目标日期和 payload 哈希，再制定单独的恢复方案。
- 部署暂存机制以前没有封存的日期保持为显式空缺。尤其不能用后一天抓取的 payload 伪造历史暂存；历史缺口只能在存在权威、可验证的同日来源时通过单独方案处理。

Research Ledger、Phase2 API 及其业务 timers 是独立系统。`research-data` 测试不得连接其生产 PostgreSQL；本项目的定时快照也不应被解释为解除 `FROZEN` 或允许自动交易。
