# qfq 40/40 补跑与复权口径对照（2026-12-10）

> 结论先说：**Eastmoney 已解封，qfq 40/40 补齐并完成全量复跑**。
> qfq 40/40 的 median E/W/P = **45 / 24 / 44**，与 adj 基线完全相同；`E_y≥6` 年数 **6/7**；
> 分支仍为 **`v1_sufficient`**。allowed 事件对称差 **9**（qfq 独有 2、adj 独有 7），均为边际事件。

## 1. 运行身份与边界

| 项 | 值 |
|---|---|
| 窗口 | 2020-01-02 .. 2026-11-13，1663 个决策日 |
| 窗口长度 / 原油口径 | 280 根 / `prior_close` |
| 研究执行提交 | `b6795d66fec4470d820ed45bf3a7a8d11d2341c6`（当前 `HEAD`） |
| 快照 sha256 | `2a6071dccb5d6b7a0c1fe7c267e2dd5a77bbbb5e20f7a6ad94286e496aad6121`（与 expected 一致） |
| qfq 数据源 | 仅 Eastmoney `push2his` `fqt=1`；未用 Yahoo / Tencent / BaoStock 替代 |
| 复跑输出 | `/home/quant/quant-runs/phase2-longhistory-20261209/run-20261210-qfq` |

边界：未改 v1 规则/阈值/40 ETF 池；未部署、未 push、未发 Telegram、未写生产库。
`PROTOCOL.md`、`PROTOCOL-v2.md`、`replay.py` 均未修改。

## 2. 解封与补数

- 探测：`515080` `fqt=1` 返回 **HTTP 200**，`data.klines` 1000 条，判定解封。
- `bars_qfq` 从 **23 → 40**，本次补齐 **17 只**；`bars_raw` 同为 40；manifest
  `eastmoney_failures=[]`、`eastmoney_codes_qfq=40`。
- `159611` 的 `fqt=1` 补数遇到间歇性 `Remote end closed connection without response`
  （Eastmoney 短时限流）；在同一端点、用同一 `replay.fetch_eastmoney_history` 解析路径重试成功，
  未更换数据源。raw 侧 40/40 一次通过。

校验结果：

| 步骤 | 结果 |
|---|---|
| `replay.py validate` | `fixtures=PASS macro=PASS` |
| `replay.py crosscheck` | 40 只：snapshot `adj` 触发 541 vs Eastmoney `qfq` 545；`day_mismatch_count=171`（decision_date/code/data_date 级别，属复权口径差异） |
| crosscheck raw 对照 | 530 / 530，`events_only_*=0`，`day_mismatch_count=0` → 抓取与解析管线与快照逐事件一致 |
| `qfq_sample_check.py` | codes=40：adj allowed 281 / qfq 276；median E/W/P 45/24/44 vs 45/24/44；symdiff 9；`decision_same=True` |

说明：`qfq_sample_check.py` 的模块 docstring 仍写着 23 只/被封（脚本未改动），实际已按目录中的 40 只运行。

## 3. 全量 qfq 复跑

```bash
python3 replay.py run --basis qfq --sensitivity \
  --out /home/quant/quant-runs/phase2-longhistory-20261209/run-$(date +%Y%m%d)-qfq
# run complete: 2433 signal-days, 545 events, 276 counterfactual rows
```

按年：

| 年 | 决策日 | 窗口开 | 事件 | allowed(any) | allowed 周 | episode |
|---|---:|---:|---:|---:|---:|---:|
| 2020 | 243 | 30 | 61 | 8 | 7 | 7 |
| 2021 | 243 | 85 | 78 | 39 | 22 | 37 |
| 2022 | 242 | 2 | 97 | 0 | 0 | 0 |
| 2023 | 242 | 145 | 68 | 47 | 28 | 44 |
| 2024 | 242 | 190 | 93 | 80 | 28 | 76 |
| 2025 | 243 | 132 | 80 | 57 | 26 | 54 |
| 2026 | 208 | 113 | 68 | 45 | 24 | 45 |
| **合计** | **1663** | **697** | **545** | **276** | — | — |

决策指标（v2 口径：按年 `allowed_any` / `allowed_weeks` / `allowed_episodes` 的 7 年中位数）：

| 指标 | qfq 40/40 | adj 基线 | 差异 |
|---|---:|---:|---:|
| median E | **45** | 45 | 0% |
| median W | **24** | 24 | 0% |
| median P | **44** | 44 | 0% |
| `E_y≥6` 年数 | **6** | 6 | 相同 |
| 分支 | **`v1_sufficient`** | `v1_sufficient` | 相同 |

数据质量与 adj 基线一致：`coverage=0.999856`、`data_failed=9`、`insufficient_bars=755`、
`macro_missing_days=0`、`oil_ambiguous_days=15`。

## 4. 与 adj 基线的差异

基线：`/home/quant/quant-runs/phase2-longhistory-20261209/run-20261209`（adj，40 只）。

| 项 | adj | qfq | 差异 |
|---|---:|---:|---:|
| 触发事件 | 541 | 545 | +4 |
| allowed(any) | 281 | 276 | −5 |
| allowed(first) | 236 | 234 | −2 |
| 反事实成熟样本 | 280 | 275 | −5 |
| 反事实净收益均值 | +0.2593% | +0.2539% | −0.0054pp |
| 反事实净收益中位数 | −0.5287% | −0.4973% | +0.0314pp |

逐年 E（allowed_any）：adj `8/41/0/47/80/60/45`，qfq `8/39/0/47/80/57/45`；
W 完全相同 `7/22/0/28/28/26/24`；P：adj `7/38/0/44/76/57/45`，qfq `7/37/0/44/76/54/45`。

allowed 事件对称差 **9**：

- 仅 qfq 有（2）：`159901@2021-10-29`、`512690@2021-05-28`
- 仅 adj 有（7）：`159901@2021-06-04`、`159901@2021-11-05`、`510500@2025-02-21`、
  `512480@2021-05-21`、`512690@2021-06-04`、`512800@2025-11-28`、`515880@2025-02-21`

## 5. 结论

1. **qfq 40/40 已补齐并跑完**：median E/W/P = **45 / 24 / 44**，与 adj 基线相对差均为 **0%**。
2. `E_y≥6` 年数为 **6**，分支 **仍为 `v1_sufficient`**——复权口径不改变 v2 的计数结论。
3. allowed 对称差 9（2 / 7），集中在 2021、2025 的边际事件；触发总数 +4 而 allowed −5，
   说明 qfq 与 adj 的差别主要是少数临界日的触发判定，不改变年度中位数与分支。
4. 反事实中位数仍为负（−0.50%），不构成 alpha 证据。
5. 数据管线自证：raw 40/40 与快照逐事件一致（0 差异），qfq 的差异不是抓取/解析错误。

## 6. 复现

```bash
cd research/phase2-longhistory-20261209
python3 replay.py fetch
python3 replay.py validate
python3 replay.py crosscheck
python3 qfq_sample_check.py
python3 replay.py run --basis qfq --sensitivity \
  --out /home/quant/quant-runs/phase2-longhistory-20261209/run-$(date +%Y%m%d)-qfq
```

## 附：解封前的替代口径证据（2026-12-10 00:15，保留）

解封前（本机 IP 被封）曾用两条替代路径评估口径稳健性；现已被上面的 40/40 真 qfq 结果取代为主证据，
仅作跨源参考。当时生成的 `qfq_sample_check.json` / `eastmoney_check.json` 已被本次 40 只结果覆盖。

| 口径 | 触发 | allowed | median E | median W | median P | E_y≥6 | 分支 |
|---|---:|---:|---:|---:|---:|---:|---|
| 23 只快照 `adj` | 322 | 167 | 26 | 20 | 24 | 6 | v1_sufficient |
| 23 只真 Eastmoney `qfq` | 327 | 163 | 25 | 20 | 24 | 6 | v1_sufficient |
| 40 只快照 `adj` | 541 | 281 | 45 | 24 | 44 | 6 | v1_sufficient |
| 40 只 Yahoo 复权（**非** Eastmoney qfq） | 549 | 277 | 43 | 23 | 42 | 6 | v1_sufficient |

- 23 只真 qfq 同口径 allowed 对称差 4（仅 adj 有 4、仅 qfq 有 0）。
- Yahoo 40 只 allowed 对称差 28（仅 adj 16、仅 Yahoo 12），反事实中位数同为 −0.53%。
- Yahoo 行只回答「换一家复权数据结论是否变」，不是 Eastmoney qfq，也未用于本次主结论。
