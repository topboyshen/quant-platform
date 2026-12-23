# M4 信号任务与影子环境自检

2026-11-12 完成一个完整交易日和部署自检，M3 影子验收 PASS。M4 于 2026-11-13 部署，
旧系统与 qp 并行验收的阶段已结束。当前信号生产者为 qp。正式通知、验收与回滚见
[M4 实时通知手册](M4-LIVE-RUNBOOK.md)，记录链快照及一致性核对见
[记录链手册](CHAIN-SHADOW-RUNBOOK.md)。

## 1. 信号任务

任务注册在 `qp/jobs/signals.py`。下表时间均为上海时间，定时任务在周一至周五运行。

| job | 时点 | 行为 |
|---|---|---|
| `signals.eod` | 15:30 | 扫描 40 只 ETF，评估趋势和风险，写入 `signals.*` |
| `signals.watchdog` | 15:40、15:50 | 审计 EOD 终态，通知按 `QP_SIGNALS_NOTIFY_MODE` 入队 |
| `signals.total_amount_repair` | 15:47、15:57 | 补同日空缺的 `total_amount` |
| `signals.eod_retry` | 15:48 | 仅重试当日最近一次因 `data_unavailable` 失败的定时运行，或同原因且三个信号计数均为 0 的部分成功运行 |
| `signals.outcomes` | 16:10 | 采集 1、3、5、10、20 个交易日的结果 |
| `signals.acceptance` | 17:50 | 核对当日运行、通知与数据完整性 |

这些任务由对应的 timer 调用 `qp-job@<job>.service`，停机期间错过的时点不会自动补跑。
`signals.execution_digest` 已于 2026-11-13 取消定时，仅供手工生成前一日摘要，写入文件和影子记录。

## 2. 结果窗口与缺数处理

`signals.outcomes` 的入场日与期限日以 `market.trading_day[origin=qp]` 交易日历为准。
基准 510300 只提供价格，价格缺口不会改变交易窗口。

- 日历缺失或不完整时，任务跳过计算并在 `skipped` 中记录 `trading_calendar_missing` 或
  `trading_calendar_incomplete`。
- 基准日线缺失或 OHLC 自相矛盾时不写入成交结果。任务结果中的 `data_gaps` 和
  `invalid_bars` 记录标的、来源、日期与原因，`waiting_data` 统计正在等补数的决策。
- 数据补齐后重跑会按同一窗口写入。`(decision_id, horizon_sessions)` 唯一，重复运行只有一份结果。
- 修订已写入的结果需要启用记录链（`QP_RECORD_CHAIN=1`）。未开启时返回 `record_chain_disabled`。
  先预览差异，再追加修订。

  ```bash
  qp signals outcomes --reconcile --dry-run
  qp signals outcomes --reconcile  # 追加 chain_outcome 修订，保留 decision_outcome 原值
  ```

## 3. 隔离的影子环境

只在新建测试环境中为 approved-signals 接收和手工摘要创建独立密钥。已有密钥不得覆盖，
密钥值不得出现在日志、工单或聊天中。

```bash
sudo install -d -o qp -g qp -m 0750 /var/lib/qp/signals/digests
sudo sh -C -c 'umask 027; openssl rand -hex 32 > /etc/qp/approved_signals_hmac'
sudo sh -C -c 'umask 027; openssl rand -hex 32 > /etc/qp/dedirock_digest_hmac'
sudo chown root:qp /etc/qp/approved_signals_hmac /etc/qp/dedirock_digest_hmac
sudo chmod 0640 /etc/qp/approved_signals_hmac /etc/qp/dedirock_digest_hmac
```

在测试环境的 `qp.env` 中只填写密钥路径，两个通知开关均使用影子模式。

```ini
QP_APPROVED_SIGNALS_HMAC_FILE=/etc/qp/approved_signals_hmac
QP_APPROVED_SIGNALS_MAX_SKEW_SEC=300
QP_EXECUTION_DIGEST_HMAC_FILE=/etc/qp/dedirock_digest_hmac
QP_EXECUTION_DIGEST_DIR=/var/lib/qp/signals/digests
QP_RISK_OVERRIDE_FILE=/var/lib/qp/radar_risk_override.json
QP_NOTIFY_MODE=shadow
QP_SIGNALS_NOTIFY_MODE=shadow
```

## 4. 只读自检

核对任务注册、定时器与影子库中的通知投递次数。全新隔离的影子库中
`notify.delivery_attempt` 应为零，生产库已有正式投递记录，不能套用这一判断。

```bash
sudo -u qp /opt/qp/current/venv/bin/qp job list | grep '^signals\.'
systemctl list-timers --all 'qp-signals-*.timer'
sudo -u postgres psql -d qp -Atc 'select count(*) from notify.delivery_attempt;'
```

手工触发 `signals.eod` 会额外产生一次运行记录。自检时只查看已有记录。
