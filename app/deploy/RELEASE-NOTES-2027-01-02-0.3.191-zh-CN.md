# 0.3.191 · 前瞻账户、周归因与市场修订凭据

本轮用于自有资金增值与风险管理。模拟交易、历史研究和提款情景分别统计。交易规则、历史记录、报价来源、定时安排和独立数据验收保持原样。发布时核对[源码与运行包](RELEASE-SCOPE.md)，版本和提交以激活后的清单为准。

## 查看结果

- [模拟账户](RESEARCH-LIBRARY.md)分别列出持仓估值、已结算净盈亏、收盘最大回撤和首批 ETF 的 T+20 结算。仅使用定时信号。相同代码、信号类型、来源日只认首次记录，预算调整前的原始订单按原预算计算。对照使用同一预算、交易日期及费用的 510300。尚未到期时不估算结算收益，缺少任意对照时不合计超额。
- 组合测算只展示历史情景。个人现金开支和时间折价另计。提款缺口按输入的全年净利润占比试算，不写入模拟账户。
- [周归因](ATTRIBUTION-SIGNIFICANCE.md)分开报告全部持有期的放行信号评估日期、选定持有期的成熟样本截止日期和停止采集的研究基线。过期未收集的结果和独立数据故障仍须排查。
- [C13 轮动影子](C13-ROTATION-SHADOW-RUNBOOK.md)沿用 250 日动量、前 8 名、20 日调仓。按同一起点比较 510300 和等权净值，独立于 30 万元账户。积累三至六个月后再作阶段对照，不回填缺失交易。
- [市场修订凭据](MARKET-COMPARE-QLIB-REVISION-2026-12-15.md)在完整包换代时核对原始修订、封存快照和全部可比事实。遇到新差异仍报警，不修改封存数据。

## 工作日休市复核

在目标日的两次自然定时结束后，从仓库根目录执行只读查询。将示例日期换成已确认的工作日休市日。

```sh
psql -X -d qp -v ON_ERROR_STOP=1 -v day=2027-02-05 -f tools/check_holiday_receipts.sql
```

[查询](../../tools/check_holiday_receipts.sql)按上海时间核对 15:55 的链快照和 17:50 的验收。两项都必须恰有一份成功的定时回执，业务日期与日历吻合，且明确记载因休市跳过。只有两行均为 `verified` 才能确认。手动运行不能代替定时回执。结果为 `waiting` 或 `not_seen` 时等待或检查调度，保留原记录。

## 历史版本补记

下表覆盖 v0.3.146 之后、此次发布之前可追溯到主分支历史的 30 个版本。标签指向发布所用的源码或对应的合并提交。定向发布仅证明该次交付的文件范围，完整构建仍需对应的前端产物、依赖与发布清单。补记日期不代表当时的上线日期。

| 版本 | 提交 | 内容 | 证据 |
|---|---|---|---|
| v0.3.190 | [`57dbb4c9d4`](https://github.com/topboyshen/quant-platform/commit/57dbb4c9d4906c8aa57dc3327e6cc13276e18f20) | 整理发布与文档检查 | 完整发布清单 [#275](https://github.com/topboyshen/quant-platform/pull/275) |
| v0.3.189 | [`0da3d97468`](https://github.com/topboyshen/quant-platform/commit/0da3d97468f1bf2e824306c02216b0cb93d58d12) | ETF 持仓竞争与换仓成本 | 完整发布清单 [#274](https://github.com/topboyshen/quant-platform/pull/274) |
| v0.3.188 | [`c9fe700850`](https://github.com/topboyshen/quant-platform/commit/c9fe7008502b22a14303ea9da638242e630d8885) | ETF 行情捕获与利润回吐 | 完整发布清单 [#273](https://github.com/topboyshen/quant-platform/pull/273) |
| v0.3.187 | [`923e82574c`](https://github.com/topboyshen/quant-platform/commit/923e82574c46b3c39ceb15ebd7ed28a949e4940d) | 退出路径对照与 Qlib 只读守候 | 完整发布清单 [#272](https://github.com/topboyshen/quant-platform/pull/272) |
| v0.3.186 | [`fec9e8a7a3`](https://github.com/topboyshen/quant-platform/commit/fec9e8a7a39297569a7314ea376a6982651ef995) | 统一源码基线与组合全成本测算 | 完整发布清单 [#271](https://github.com/topboyshen/quant-platform/pull/271) |
| v0.3.185 | [`bb076043e9`](https://github.com/topboyshen/quant-platform/commit/bb076043e95afbabbdbddb7346435557aee25028) | 兼容隔日发布标签，延迟只更新展示 | 定向发布的 7 个变更文件及 [#270](https://github.com/topboyshen/quant-platform/pull/270) 最终回执 |
| v0.3.184 | [`d878669c3b`](https://github.com/topboyshen/quant-platform/commit/d878669c3b2018ad5767b1a420601763623480c5) | 完整包读取，首版 | 定向发布的 8 个变更文件及 [#270](https://github.com/topboyshen/quant-platform/pull/270) 首次回执 |
| v0.3.182 | [`5791a6ed67`](https://github.com/topboyshen/quant-platform/commit/5791a6ed67a42e4e312d45b414e0bc2ebbb5a9d1) | 精简运行证据与账户页面 | 发布增量与源码树 [#269](https://github.com/topboyshen/quant-platform/pull/269) |
| v0.3.180 | [`1ee48cce6c`](https://github.com/topboyshen/quant-platform/commit/1ee48cce6c57f579369592a8c869c70b4535cc89) | 整合交易、账户和研究入口 | 前端定向发布回执 [#268](https://github.com/topboyshen/quant-platform/pull/268) |
| v0.3.178 | [`dc49e5d71b`](https://github.com/topboyshen/quant-platform/commit/dc49e5d71b1fc6dc1ee7d35933cb4761d85245c4) | ETF 每笔 7 万元，最多 3 笔 | 发布回执 [#267](https://github.com/topboyshen/quant-platform/pull/267) |
| v0.3.177 | [`d1b029efd7`](https://github.com/topboyshen/quant-platform/commit/d1b029efd7f6cf9bd718c29582ed42f07ef5c7eb) | ETF 限额与个股预留 | 发布回执 [#266](https://github.com/topboyshen/quant-platform/pull/266) |
| v0.3.176 | [`ceaf595c1c`](https://github.com/topboyshen/quant-platform/commit/ceaf595c1c3cc6d232da4ce38872323eae232941) | ETF 与个股共用模拟账户 | 发布回执 [#265](https://github.com/topboyshen/quant-platform/pull/265) |
| v0.3.175 | [`3bec5fd904`](https://github.com/topboyshen/quant-platform/commit/3bec5fd90438b356ffbec1d469199e6c7af3b92b) | 每日交易决策中心 | 发布回执 [#264](https://github.com/topboyshen/quant-platform/pull/264) |
| v0.3.174 | [`86dae42b7c`](https://github.com/topboyshen/quant-platform/commit/86dae42b7c1ac34c845abd25b843f2088e0cb933) | 前端依赖修复 | 发布回执 [#263](https://github.com/topboyshen/quant-platform/pull/263) |
| v0.3.173 | [`6c675022f2`](https://github.com/topboyshen/quant-platform/commit/6c675022f2b920ff7fec2667c078b77d1443ba7f) | 合并研究入口与回放工具 | 发布回执 [#262](https://github.com/topboyshen/quant-platform/pull/262) |
| v0.3.172 | [`8cd92bd8e9`](https://github.com/topboyshen/quant-platform/commit/8cd92bd8e95fdc3e5781b02b3a35e62246b6fb46) | 移除观察日等待 | 定向发布回执 [#257](https://github.com/topboyshen/quant-platform/pull/257) |
| v0.3.171 | [`a0896e1e68`](https://github.com/topboyshen/quant-platform/commit/a0896e1e6898de0967c6e4310505da273147463d) | 根盘使用率 95% 告警 | 定向发布回执 [#248](https://github.com/topboyshen/quant-platform/pull/248) |
| v0.3.170 | [`285bdce5b4`](https://github.com/topboyshen/quant-platform/commit/285bdce5b4801a009ff6ff5dbe72d7eef4864afe) | 信号直接展示 | 定向发布回执 [#247](https://github.com/topboyshen/quant-platform/pull/247) |
| v0.3.168 | [`41d33ec940`](https://github.com/topboyshen/quant-platform/commit/41d33ec94045af769b07a7d5c6c0ba78c76f0c8b) | 核算、回放隔离与恢复测试 | 发布说明 [#219](https://github.com/topboyshen/quant-platform/pull/219) |
| v0.3.167 | [`55502c4eae`](https://github.com/topboyshen/quant-platform/commit/55502c4eae42824b41d6ee91eef8f14b130eafde) | 复评问题整改 | 发布回执 [#218](https://github.com/topboyshen/quant-platform/pull/218) |
| v0.3.166 | [`3c2d950e67`](https://github.com/topboyshen/quant-platform/commit/3c2d950e6774b86cde0fa0bc5c1b0bd4ca1cff8a) | 规则影子扫描覆盖 | 发布基线和交付记录 [#218](https://github.com/topboyshen/quant-platform/pull/218) |
| v0.3.165 | [`f82bff05f2`](https://github.com/topboyshen/quant-platform/commit/f82bff05f2127f3ef333a2fd245da8a68f84ee69) | 停用旧收益雷达 | 连续交付记录 [#218](https://github.com/topboyshen/quant-platform/pull/218) |
| v0.3.164 | [`292692cace`](https://github.com/topboyshen/quant-platform/commit/292692caceebddb6c4956e92ef9f61506a2c61d5) | 停用旧版导出与影子比较 | 连续交付记录 [#218](https://github.com/topboyshen/quant-platform/pull/218) |
| v0.3.163 | [`2bfafa7710`](https://github.com/topboyshen/quant-platform/commit/2bfafa77103b1d38cdbc135943338316c2b3e589) | 研究复核与来源证据 | 发布回执 [#216](https://github.com/topboyshen/quant-platform/pull/216) |
| v0.3.162 | [`c306d989c7`](https://github.com/topboyshen/quant-platform/commit/c306d989c78d9c2b7974ba3aad031cff572557af) | 前复权价格分页 | 后端程序与测试文件逐份核对 [#215](https://github.com/topboyshen/quant-platform/pull/215) |
| v0.3.157 | [`ebf29e10ab`](https://github.com/topboyshen/quant-platform/commit/ebf29e10ab4cf12d919cadcc265be41cc27e9b4f) | 研究冻结数据目录拆分 | 发布说明所列源码，后经 [#208](https://github.com/topboyshen/quant-platform/pull/208) 合入 |
| v0.3.155 | [`3ed6509f7b`](https://github.com/topboyshen/quant-platform/commit/3ed6509f7bb2c4886b5ecec17a97df678daf2339) | 研究对账与运行检查 | 发布说明 [#188](https://github.com/topboyshen/quant-platform/pull/188) |
| v0.3.154 | [`608c5c9615`](https://github.com/topboyshen/quant-platform/commit/608c5c961571316157e953e96604e32b7ec1b395) | Qlib 历史修订说明 | 发布说明 [#173](https://github.com/topboyshen/quant-platform/pull/173) |
| v0.3.153 | [`1f910eb9c4`](https://github.com/topboyshen/quant-platform/commit/1f910eb9c43e623f4fc96db2920148cb266b74b4) | 影子价格精度 | 发布说明 [#168](https://github.com/topboyshen/quant-platform/pull/168) |
| v0.3.148 | [`7976f28654`](https://github.com/topboyshen/quant-platform/commit/7976f286543c4e355c85523557028b6bbc492a8a) | 数据完整性与研究冻结 | 发布回执 [#166](https://github.com/topboyshen/quant-platform/pull/166) |

### 暂缺标签的版本

- 0.3.150 和 0.3.169 的回执指向本地候选，主分支中没有对应提交。后续整合不替代原始提交。
- 0.3.183 为限定范围的休市修复。发布文件与后来合入的提交存在差别。
- 0.3.147、149、151、152、156、158 至 161、179 和 181 缺少能唯一确定发布提交的证据。版本名、时间顺序和相近功能不足以定标。
