# Operational alert rules (P1)

These rules are evaluated by `ops.healthcheck` (every 5 minutes) and enqueue
through the existing `notify.outbox` path. They do not add a timer, run other
jobs, or send directly.

| Rule | Trigger | Dedup |
|---|---|---|
| `job_consecutive:signals.shadow_outcomes` | latest two non-skipped timer runs failed, were blocked, or failed collection checks | once per ordered pair of timer run IDs per notification mode |
| `job_consecutive:<job>` for other jobs | latest two non-skipped runs are both `failed` or `blocked` | one row per key per hour |
| `backup_failure` | latest `ops.backup` run is `failed` or `blocked` | one row per hour |
| `market_source_failure` | latest successful `market.sources` result has failed sources other than eastmoney | one row per hour |
| `signal_macro_unavailable` | latest `signals.risk_snapshot` is missing all of VIX / US10Y / crude oil | one row per day |
| `signal_acceptance_failed` | latest `signals.acceptance` run is `failed` | one row per day |
| `signal_first_allowed` | first live `decision_state=allowed` decision exists | one row ever (`...:once`) |
| `signal_no_allowed` | latest `decision_state=allowed` decision is ≥30 days old | one row per ISO week |
| `signal_no_trigger` | latest `raw_trigger_count>0` decision is ≥30 days old | one row per ISO week |
| `signal_outcomes_stale` | latest `decision_outcome.entry_date` is ≥14 days old | one row per ISO week |

For shadow outcomes, a manual replay leaves the scheduled pair in place. A new
failed timer run forms a new pair and can trigger a warning in the same hour.
Existing hourly outbox entries for the same pair and mode count toward deduplication.

Signal rules live in `qp/signals/pipeline_alerts.py`; they only read the signal
tables and return alert descriptors. The existing fail-closed macro gate means
`signal_macro_unavailable` is a data-quality alert, not a trading instruction.

## Macro input availability (`market.health`)

`market.health` also evaluates `macro.data` from the latest
`signals.risk_snapshot` and writes the state to `ops.alert` (key
`market:health:macro.data`, severity `warning`), so a data gap appears in the
overview instead of only as `risk level=warning`:

| Snapshot state | `macro.data` | Meaning |
|---|---|---|
| VIX / US10Y / crude all missing | `warning` | 宏观输入全缺（非市场风险），fail-closed |
| one or two fields missing | `warning` | 宏观输入部分缺失（非市场风险），缺失字段 fail-closed |
| `level=warning`/`unavailable` with no missing fields | `warning` | 宏观风控状态异常（非市场风险） |
| inputs complete | `ok` | 数据完整；若 `level=critical`/`growth_blocked`，那是市场风险档，不是输入缺失 |

`signal_macro_unavailable` above remains the fast per-day outbox notification
for the all-missing case. Both are data-quality alerts, not trading
instructions.

## Delivery controls

`enqueue()` uses the normal notification mode. In the default `shadow` mode the
row is recorded but not sent; with `QP_NOTIFY_MODE=live` the normal
`notify.send` path applies `QP_NOTIFY_KILL_SWITCH` and the disabled file. The
alert rules never bypass those controls.

## Exclusions

- `eastmoney_names` is the documented fallback source (`KL-001`); an eastmoney-only
  failure is not a paging condition.
- `ops.healthcheck` and `ops.backup` are excluded from the generic
  consecutive-failure rule; backup has its own rule.
- Skipped/locked/duplicate runs do not count as failure attempts.

## Verification

- `tests/test_alert_rules.py`: consecutive failures, backup failure, source
  failure, eastmoney-only exclusion.
- `tests/test_pipeline_alerts.py`: stale/fresh pipeline samples, macro
  unavailable, acceptance failure, first-allowed one-time alert, day/week/once
  bucket dedup.
- Full backend: 689 passed, 44 skipped on 2026-12-06.

Rollback is code-only (remove the `evaluate_alerts` call or revert the commit);
there is no schema or timer change.
