# quant-platform architecture

[中文指南](README.zh-CN.md) · [Application](app/README.md) · [Research](research/README.md) · [Runbooks and release records](app/deploy/README.md)

The repository combines the active application with imported systems and research snapshots. A checkout is separate from the installed release. Identify a running service by its release directory, content manifest and health response. See the [release scope guide](app/deploy/RELEASE-SCOPE.md) for comparing deployed files with a Git revision.

The [legacy freeze](app/deploy/FREEZE-BASELINE-2026-11-24.md) began on 2026-11-25 at 11:03 CST. Trading execution remains outside the application.

## 1. Repository map

| Area | Role |
|---|---|
| [Backend](app/backend/) and [frontend](app/frontend/) | FastAPI, SQLAlchemy, Alembic, Vue 3 and TypeScript. Active service development belongs here. |
| [Deployment](app/deploy/README.md) | Service definitions, release scripts, runbooks and dated records. |
| [Research](research/README.md) | Offline account and ETF comparisons, thirteen trend studies, historical results and imported sources. Only the four dated phase 2–5 script directories ship with the service. |
| [market-data](market-data/), [ops](ops/) and [web](web/) | Imported data collectors, operational tooling and historical web applications. |
| [signals](signals/), [execution](execution/) and [reports](reports/) | Imported applications and snapshots. The active signal code is [app/backend/qp/signals](app/backend/qp/signals/). |
| [Import inventory](docs/imports.md) and [archive](archive/README.md) | Original paths, source revisions, import methods and [retirement criteria](app/deploy/DECOMMISSION-ROADMAP.md). |
| [Local tools](tools/) and [CI](.github/workflows/ci.yml) | Developer commands and automated checks. |

## 2. The `app/` kernel

### 2.1 Backend

FastAPI application with a single PostgreSQL 16 database, split by schema:

| Schema | Purpose |
|---|---|
| `core` | users/sessions/service tokens |
| `market` | instruments, calendar, index close, source health |
| `signals` | EOD runs, target decisions, record chain, shadows |
| `research` | imported research, C13/ETF score shadows |
| `reports` | archived report snapshots and historical deliveries |
| `notify` | outbox and delivery state |
| `ops` | job definitions/runs, backups, health, alerts, inventory |
| `execution` | reserved execution mirror |
| `archive` | reserved |

Alembic migrations end at [`0022_retire_profit_radar`](app/backend/migrations/versions/0022_retire_profit_radar.py).
Use `qp db check` to verify a particular database against the release before activation.

### 2.2 Jobs and timers

- Job registry (`qp.jobs.registry`) writes one `ops.job_run` per invocation.
- Per-job PostgreSQL advisory locks prevent overlapping runs; optional dedup
  keys make retries idempotent.
- `QP_JOB_GATES=1` adds same-day upstream checks for the signal chain; a
  missing/failed/stale upstream records status `blocked`. Default is off.
- systemd timers live in `app/deploy/systemd`; the full production list is
  `systemctl list-timers --all` on nnG8.

### 2.3 Record chain (signals)

The ETF record chain is a controlled successor to `target_decision`:

- **Dual-write**: `signals.eod` writes `target_decision`, then
  `signals.chain.register_run` appends immutable `chain_*` rows.
- **Implementation**: `signals/chain.py` is a compatibility facade over
  `chain_base` (identity/primitives), `chain_writer` (dual-write/outcomes) and
  `chain_snapshot` (snapshot assembly); the historical `qp.signals.chain`
  import surface is unchanged.
- **Identity**: deterministic `decision_uid`, input-evidence digest, universe and
  batch versions.
- **Snapshots**: `chain_snapshot` is the read envelope; `chain_snapshot_item`
  carries funnel/sample/progress/loss buckets.
- **Evidence links**: `chain_evidence_link` records `sidecar_kind=db_row`,
  expected vs observed digest, and `present/verified`, `present/failed` or
  `missing/pending`; `register_run` also takes a per-run advisory lock so
  concurrent writers cannot duplicate decisions or links.
- **Read switch**: `QP_CHAIN_READS=1` reads the snapshot. A missing snapshot
  falls back to `target_decision` with `source=legacy_fallback`,
  `fallback=true`, `stale_or_fallback=true`; `QP_CHAIN_READS_FALLBACK=0`
  restores the strict empty response.
- **Performance attribution**: `GET /api/signals/chain/attribution` and
  `qp chain attribution` are read-only. They use the latest outcome revision,
  current eligibility/state, sector and known signal types, report matured vs
  pending coverage, and withhold a performance claim below the 30-sample
  threshold. `migrated_v1` rows without `raw_signals` are explicitly
  `unknown`, never inferred; if they also lack chain state, signal/risk state
  falls back to `target_decision` and the source is labelled in the payload.

External artifacts (model files, frozen inputs, exported score payloads) are
not decisions, so they use a separate **artifact evidence manifest** rather than
`chain_evidence_link`: every required file is bound to host/owner/mode/bytes,
version and SHA-256, with `verified` only on an expected-identity match,
`unknown` when no expectation exists, and `missing`/`mismatch` kept explicit.
See [`app/deploy/EVIDENCE-MANIFEST.md`](app/deploy/EVIDENCE-MANIFEST.md).

The decision detail endpoint uses the `db_row` evidence link to expand legacy
`target_decision` / `trend_signal` details on demand, labelled
`source=legacy_target_decision` and `chain_native=false`. The snapshot and list
endpoints never load that detail, so the chain stays light.

### 2.4 Research shadows

- C13 rotation shadow (`signals.rotation_shadow`) — 250-day top-8, daily.
- Rule shadow v2 (`signals.rule_shadow`) — daily volume breakout, shadow only.
- ETF score shadow (`research.etf_score_run` / `etf_score`) — offline frozen
  model produces `latest.json` and `latest-5d.json`; qp imports with strict
  artifact/content checks. 20d and 5d are independent observation versions.
- Research imports (ledger, phase2, QuantDinger history) are read-only mirrors.

None of these writes an order, notification or formal decision by itself.

### 2.5 Reports and notifications

- 15:50 EOD report: market context, risk gate, signal funnel and research
  eligibility from `signals.watchdog`.
- The 17:40 research report shows 20d and 5d coverage and cutoffs separately.
  The rotation section distinguishes daily and cumulative returns. Without a
  prior open-day mark the daily return stays unavailable.
- With `QP_SIGNALS_COMBINED_REPORT=1`, the 17:40 delivery also carries the EOD report.
- Delivery goes through `notify.outbox`; `QP_SIGNALS_NOTIFY_MODE=shadow|live`
  controls live sends, `QP_NOTIFY_KILL_SWITCH` and the disabled file are hard
  stops.

## 3. Data flows

### 3.1 EOD signal chain

```
market data (legacy source)
  → signals.eod (15:30)
  → target_decision
  → chain.register_run (dual-write)
  → chain_snapshot (15:55)
  → /api/signals/etf-pool + /api/signals/chain/*
```

### 3.2 ETF research score

```
qp-etf-score-daily.service (host-managed scorer with its own model and calendar)
  → /var/lib/qp/etf-score/latest.json (+ latest-5d.json)
  → research.etf_score_import
  → research.etf_score_run / etf_score
  → /api/research/etf-score + /next/research/etf-score
```

See the [daily timeline](#4-production-daily-timeline-scheduled-cst) for both scheduled passes.
Check the [cutoff and coverage for each horizon](app/deploy/README.md#etf-评分更新).
An import can succeed with a duplicate snapshot or skip a missing file.

### 3.3 Daily reports

```
signals.watchdog (15:50) → EOD report → notify.outbox → Telegram
ETF 20d/5d shadow + C13 rotation
  → research.etf_shadow_report (17:40)
  → notify.outbox → Telegram (shadow or live per switch)
```

### 3.4 Research inputs and on-demand reconciliation

The [freeze job](app/backend/qp/research/natural/) records scheduled inputs and their provenance. The [dual-engine reader](app/backend/qp/research/dualengine/) can reconcile C3 and C13 against a frozen dataset on request. There is no observation-day counter, scheduled review or release wait. The [rule shadow](app/backend/qp/signals/rule_shadow.py) still collects signal events and measures outcomes at their actual maturities.

### 3.5 Qlib and stock candidates

An upstream check records the source date. A separate host updater maintains the local Qlib tree. Check the last trading day in that tree independently of the release tag, which can be a later publication date.

```
local Qlib tree → qp-market-read.service
  ├─ on success → market.ingest_legacy → Qlib catalog and market summary → market.health
  └─ on success → qp-decision-stocks.service → stock rankings and same-day archive
```

The [market reader](app/deploy/systemd/qp-market-read.service) and its [stock drop-in](app/deploy/systemd/qp-market-read-decision.conf) start two independent consumers. Health runs on its own timer. Compare the dates and receipts for both consumers. A delayed generation can refresh rankings, but only a valid same-day close can create a [daily record](app/deploy/RESEARCH-LIBRARY.md#启用和核验私有日线档案). See the [full-release and incremental reader](app/deploy/QLIB-RELEASE-DECISION-2027-01-01.md).

### 3.6 Simulated account and historical reports

The [daily decision and ledger readers](app/deploy/RESEARCH-LIBRARY.md#30-万元共用账户) share one simulated cash balance. The [historical comparisons](research/README.md#30-万元组合与-etf-研究) use frozen inputs and independent balances. The [publisher](app/deploy/bin/qp-research-library) checks the allocation, ETF exit and seat reports in that order. The [portfolio view](app/frontend/src/views/research/PortfolioReport.vue) selects a report from a private catalog. Switching comparisons writes nothing to the account.

## 4. Production daily timeline (scheduled, CST)

Times are Shanghai time. Each unit defines its own days of the week. The signal acceptance check runs Monday through Friday and skips confirmed market holidays. A holiday skip is separate from a successful trading-day evaluation.

| Time | Unit | Effect |
|---|---|---|
| 03:50 | `qp-backup.timer` | pg_dump, 14-day retention |
| 04:10 | `qp-release-prune.timer` | release retention |
| 04:15 | `qp-unraid-publish.timer` (host-managed) | publish the daily dump and verification files locally for Unraid to pull |
| 04:30 | [`qp-restore-drill.timer`](app/deploy/systemd/qp-restore-drill.timer) | quarter start only, local recovery drill on an isolated cluster |
| 04:45 | `qp-research-weekly-publish.timer` (host-managed) | Sunday only, prepare the local research export for a separate pull |
| 06:30 | `qp-market-calendar.timer` | trading calendar |
| 06:40 / 23:20 | `qp-market-qlib_check.timer` | compare upstream Qlib dates |
| 06:45 / 17:00 / 23:25 | `qp-market-read.timer` | read the local tree and start the [two consumers](#35-qlib-and-stock-candidates) on success |
| 06:55 / 09:05 / 13:05 / 19:05 | `qp-market-sources.timer` | source availability |
| 07:00 / 17:15 / 23:45 | `qp-market-compare.timer` | compare market sources |
| 07:05 / 17:20 / 23:50 | `qp-market-health.timer` | check freshness and reconcile alerts |
| 08:30 | `qp-market-cninfo.timer` | CNINFO announcement count |
| 08:30 | `qp-signals-attribution.timer` | Monday only, weekly attribution |
| 09:40 / 16:40 | `qp-research-ledger.timer` | research ledger import |
| 15:30 | `qp-signals-eod.timer` | EOD decisions |
| 15:36 | `qp-signals-shadow-record.timer` | shadow record |
| 15:37 / 16:00 | `qp-signals-rule-shadow.timer` | rule shadow v2, retry only for missing coverage or a new EOD batch |
| 15:40 | `qp-signals-watchdog.timer` | market/risk/signal audit |
| 15:47 / 15:57 | `qp-signals-repair.timer` | turnover repair |
| 15:48 | `qp-signals-eod-retry.timer` | EOD retry |
| 15:50 | `qp-signals-watchdog.timer` (second slot) | EOD report |
| 15:50 / 16:40 | `qp-signals-rotation-shadow.timer` | C13 rotation |
| 15:55 | `qp-signals-chain-snapshot.timer` | chain snapshot |
| 16:10 | `qp-signals-outcomes.timer` | outcome collection |
| 16:15 / 16:45 | `qp-signals-shadow-outcomes.timer` | shadow maturity |
| 16:17 | `qp-signals-rule-shadow-outcomes.timer` | rule shadow maturity |
| 16:30 / 16:40 | `qp-market-index_close.timer` | index close mirror |
| 16:45 | `qp-research-phase2.timer` | phase 2 import |
| 16:45 / 17:15 | `qp-etf-score-daily.timer` | [Host-managed 20d/5d score producer](app/deploy/README.md#etf-评分更新) under `/opt/qp-score/` |
| 16:55 / 17:25 | [`qp-research-etf-score.timer`](app/deploy/systemd/qp-research-etf-score.timer) | score import |
| 17:10 | `qp-market-instruments.timer` | weekday instrument names |
| 17:30 | `qp-research-backtests.timer` | import historical backtests |
| 17:40 | `qp-research-ai.timer` | import existing AI records |
| 17:40 | `qp-research-etf-shadow.timer` | ETF research report |
| 17:50 | `qp-research-projects.timer` | import research projects |
| 17:50 | `qp-signals-acceptance.timer` | independent data quality and delivery checks |
| 18:10 | `qp-research-compare.timer` | business and R10 notification checks, daily |
| 18:15 | `qp-research-freeze-daily.timer` | freeze inputs with scheduler evidence on open weekdays |

Recurring services have separate schedules for [collection](app/deploy/systemd/qp-collect.timer), [notifications](app/deploy/systemd/qp-notify.timer), [health checks](app/deploy/systemd/qp-healthcheck.timer) and [Telegram route checks](app/deploy/systemd/qp-telegram-egress.timer).
Retries use the slots configured for each timer. Check `ops.job_run` for
application jobs and the systemd journal for the external scorer.

## 5. Failure semantics

- **Fail closed**: strict import contracts, artifact hashes, trading-calendar
  coverage, and missing-snapshot handling never silently advance state.
- **Immutable history**: chain rows and evidence links are append-only; a rerun
  adds an attempt/revision, not a rewrite.
- **Evidence honesty**: a file that exists but has no expected hash is
  `unknown`, not verified; failed and skipped runs keep their recorded status.
- **Signal visibility** depends on a complete scheduled run and usable inputs.
  Historical profitability and observation counts do not gate display.
  The simulated ledger never places live orders.
- **Secrets**: tokens/DSNs live in root:qp 0640 files, never in the repo.

## 6. Testing and CI

See the [local setup and test commands](app/README.md#tests-and-ci).

- Backend tests use `pytest` with embedded PostgreSQL (`pgserver`). The [CI workflow](.github/workflows/ci.yml) enforces an 85% coverage floor.
- Test isolation: `tests/conftest.py` pins runtime switches to test defaults
  (`QP_JOB_GATES=0`, shadow notification modes, `QP_RECORD_CHAIN=0`, ...), so a
  production release tree cannot change assertions through its environment.
  Tests that read repo-level docs, lockfiles, deploy units or frontend source
  are marked `assets`; default `pytest` skips them and CI runs
  `pytest --run-assets -m assets` after the unit suite. A release tree can
  therefore run `pytest` without carrying docs, frontend source or lockfiles.
- Dependencies: `app/backend/requirements.lock` (test extra) is the CI source;
  `app/backend/requirements-runtime.lock` is the release source, installed by
  `app/deploy/bin/qp-release-venv`. The runtime pins are a subset of the test
  lock (`tests/test_lockfiles.py`).
- Frontend: Vitest + `vue-tsc` + Vite build; Playwright smoke logs in and walks
  the top-level pages against an isolated migrated test database.
- Security: ruff `E/F/I/UP/B` + `ruff format --check` + Gitleaks full-history
  scan. Dependency audit is blocking under
  [`app/deploy/DEPENDENCY-POLICY.md`](app/deploy/DEPENDENCY-POLICY.md), with
  time-boxed exceptions. Both [mypy checks](app/deploy/TYPE-CHECK-BASELINE.md)
  block CI. The first covers critical modules and `qp/market`, `qp/reports` and
  `qp/models`. The second follows imports from all of `qp/jobs` and `qp/signals`.

## 7. Recovery and RTO

The [restore procedure](app/deploy/BACKUP-RESTORE-RUNBOOK.md) checks two PostgreSQL system identifiers before it creates a scratch database. The comparison cluster is read-only. Restoration, migration and acceptance run in the dedicated cluster. The drill confirms the temporary database identity again before cleanup. Evaluate `formal_daily_backup`, recovery-point checks and `cleanup` together.

The 04:30 quarterly drill uses the local 03:50 dump. The 04:15 export and this drill both run on the source host. Count an independent copy only after checking the file on the receiving device against the scheduled backup receipt. The recovery targets are a login page within 15 minutes of starting retrieval on a prepared host and a recovery point within one natural day.

| Evidence | Scope |
|---|---|
| [2026-12-25 test release](app/deploy/RELEASE-NOTES-2026-12-25-0.3.169-zh-CN.md) | 40.2 s from offsite download to browser login page on the same host in a separate cluster. |
| [2026-11-25 isolated host](app/deploy/RESTORE-DRILL-2026-11-25.md) | About 19 s summed across the measured steps, including 14.5 s to transfer the offsite copy to MS02u. |
| [2026-11-18 database drill](app/deploy/BACKUP-RESTORE-RUNBOOK.md) | 7 s on the same host including restore (4 s) and migrations (1 s), without an application or browser check. |

These historical measurements cover the listed drills. Current copy availability and full-host recovery, including credentials, networking, TLS and timers, need separate evidence.

## 8. Documentation index

[Application development](app/README.md) · [Research and reproduction](research/README.md) · [Operations and release history](app/deploy/README.md) · [Import sources](docs/imports.md) · [Archive policy](archive/README.md)
