# quant-ai-daily 每日候选研究快照

这次运行面向 **2026-08-17**。候选池有 3 只股票，策略 `rank-policy.v1` 因数据未就绪（`DATA_NOT_READY`）弃选。记录状态为 `PROVISIONAL`，候选数和执行上限均为 0。前瞻样本不足，无法据此判断模型有效性。

## 时间与材料

按北京时间，记录中的数据截止为 8 月 14 日 15:00。系统在 8 月 15 日 07:15:24 采集上下文，07:15:27 完成计算，07:15:34 提交。风险观测时间晚于数据截止，复核时应保留这个时间差。JSON 中带 `Z` 的时间均为 UTC。

| 文件 | 内容和范围 |
|---|---|
| [universe.json](2026-08-17/universe.json) | 当时的受控候选池配置，保留代码、名称和原始顺序。 |
| [context-summary.json](2026-08-17/context-summary.json) | 行情、风险、策略参数和信号统计。已省去逐条信号、采集源详情及内部审计编号。 |
| [computed.json](2026-08-17/computed.json) | 完整的历史计算记录，含策略版本、校准状态和弃选原因。Qlib、Kronos 只保留原记录中的证据摘要，无法据此重跑模型。 |
| [decision-receipt.json](2026-08-17/decision-receipt.json) | 决策、清单回执和台账回执的摘录。省去生产者身份、签名及重复的计算记录，供只读核对。 |

## 如何核对

在仓库根目录运行以下命令，逐项检查入库文件的 SHA-256。

```sh
(cd research/quant-ai-daily/2026-08-17 && sha256sum -c SHA256SUMS)
```

2026-12-11 从 nnG8 的 `/opt/qp/archive/quant-ai-daily/` 提取。以运行编号 `80b0e47e-3f46-55b6-bff8-1f6f96e7c621` 查询[研究台账](../research-ledger/migrations/003_daily_candidate_v1.sql)，确认清单和回执编号、候选池及上下文摘要、提交摘要、目标日与决策相符。`ledger.daily_candidate_entry` 对应明细为 0 条。

- `universeSnapshotHash` 对应按 `corePool` 原顺序提取的证券代码数组。`computeHash` 对应去掉顶层 `computeHash` 的计算记录。两者均对按键排序、紧凑序列化的 UTF-8 JSON 计算 SHA-256，中文直接编码。
- `sourceContextHash`、`sourceSubmissionHash` 和 `sourceRecordHash` 指向提取前的原始内容。归档时已在源机复算，并按[台账接收逻辑](../research-ledger/app/ledger_app.py)核对提交摘要。摘要核对不涵盖签名验证。

以下是源文件的字节级 SHA-256。仓库中的 JSON 已排版，行情和回执另做了字段筛选。私钥、证书和完整签名材料保留在 nnG8。

| 源文件（相对归档根目录） | SHA-256 |
|---|---|
| `config/universe.json` | `a9574a7d03b0aff36a9ae53fdf55b4417dc16012375c5dd748987b3622292d2f` |
| `state/context/current.json` | `ef803ca48ca47dcbc396b62965cbd85d56501a7ca9fb428b7d6f55469f5ceeca` |
| `state/computed/current.json` | `ba62cff5faa7c0335ac3f5ea68e63c9280315796ee11088a7aee716485097dff` |
| `state/outbox/2026-08-17/80b0e47e-3f46-55b6-bff8-1f6f96e7c621.json` | `950fe9bf5f95ecc064b369a3969cb6c218ce2705a087aa25edf6c2b259382f50` |
