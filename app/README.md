# quant-platform application

[Project guide](../README.zh-CN.md) · [Architecture](../ARCHITECTURE.md) · [Research inputs](../research/README.md) · [Operations and releases](deploy/README.md)

The FastAPI backend and Vue 3 frontend serve the application under `/next/`. The deployed release lives outside the checkout. Read the installed manifest and API health response to identify a running version.

## Layout

| Work area | Source and checks |
|---|---|
| Backend | [API](backend/qp/api/) · [CLI](backend/qp/cli.py) · [Models](backend/qp/models/) · [Alembic migrations](backend/migrations/versions/) · [Tests](backend/tests/) |
| Scheduled jobs | [Registry](backend/qp/jobs/registry.py) · [Gates](backend/qp/jobs/gates.py) · [Units](deploy/systemd/) |
| Research and signals | [Research jobs](backend/qp/jobs/research.py) · [Research methods](backend/qp/research/) · [Signal jobs](backend/qp/jobs/signals.py) · [Signal logic](backend/qp/signals/) |
| Web application | [Routes](frontend/src/router.ts) · [Views](frontend/src/views/) · [API client](frontend/src/api/) · [Browser checks](frontend/e2e/) |
| Release operations | [Runbooks and receipts](deploy/README.md) · [Scripts](deploy/bin/) · [Configuration example](deploy/qp.env.example) |

Schemas in database `qp`: `core`, `market`, `research`, `signals`, `execution`,
`reports`, `ops`, `notify`, `archive`. Auth is a single admin account plus
service tokens (`qpst_…`, sha256 stored). The session cookie is HttpOnly, Secure,
SameSite=Lax, Path=/next/.

## What runs

- **Market** — collection, Qlib freshness/read, source probes, calendar and
  health comparison. `market.health` is the aggregate status; Qlib is read-only
  from qp's perspective.
- **Signals** — EOD at 15:30, retry slot, watchdog, total-amount repair,
  outcome collection, execution digest and acceptance. The ETF record chain
  dual-writes `signals.chain_*` and builds the 15:55 snapshot. `signals/chain.py` is a compatibility facade over
  `chain_base`, `chain_writer` and `chain_snapshot`.
- **Research** — read-only imports (ledger, phase2, backtests, AI, projects),
  ETF score import (20d/5d), research comparison and the read-only
  ETF/rotation/rule shadows. Research never creates orders or formal decisions.
- **Reports** — 15:50 EOD daily report and 17:40 ETF research shadow report are
  separate by default. `QP_SIGNALS_COMBINED_REPORT=1` selects one report at 17:40.
- **Notifications** — `notify.outbox` + `notify.delivery_attempt`. General
  notifications and signal/report delivery default to `shadow`. The host can
  enable live delivery independently for each. The outbox and attempt history
  retain failures and retries.
- **Ops** — `ops.job_run` (advisory locks, dedup keys), same-day upstream gates,
  healthcheck, inventory/alerts, local backup and restore drill.

## Modes and boundaries

- `QP_RECORD_CHAIN=1` enables the record-chain dual-write.
- `QP_CHAIN_READS=1` reads the chain snapshot; `QP_CHAIN_READS_FALLBACK=0`
  disables the legacy fallback.
- `QP_JOB_GATES=1` enables same-day upstream gates. A gate currently proves a
  recent successful upstream run. Check the artifact actually consumed separately.
- `QP_NOTIFY_MODE` controls general outbox rows; `QP_SIGNALS_NOTIFY_MODE`
  controls signal/report rows.
- ETF scores, rotation, rule-v2 and attribution are read-only research views.
  Attribution below 30 eligible samples is explicitly labelled insufficient.

## Tests and CI

Use Linux, Python 3.12 and Node.js 22.22.2 or later in the 22.x line. Install dependencies from the repository root.
The restore asset tests also use `rsync` and PostgreSQL utilities. Use the [CI workflow](../.github/workflows/ci.yml) for the full set of checks.

```bash
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r app/backend/requirements.lock
python -m pip install --no-deps -e app/backend
npm --prefix app/frontend ci
make help
```

The [Makefile](../Makefile) uses `.venv/bin/python` when available. Set `PYTHON` to choose another interpreter with the same dependencies.

| Command | Scope |
|---|---|
| `make docs` | Check navigation, documentation coverage and Git ignore rules. |
| `make verify` | Reproduce the [development review cases](deploy/DEVELOPMENT-REVIEW-2026-12-25.md) with synthetic inputs. Redirect stdout to retain the JSON report. |
| `make backend` | Run the regular backend tests. |
| `make assets` | Run repository checks for documentation, locks, deployment, recovery and frontend contracts. |
| `make reports` | Run the synthetic reader, account ledger and [report publisher](deploy/RESEARCH-LIBRARY.md) tests. No private reports are needed. |
| `make frontend` | Run lint, Vitest, acceptance helper tests and a Vite build. |
| `make check` | Run backend, assets, reports and frontend. |

The [local runner](../tools/test_backend.py) clears inherited `QP_*`, `PG*` and `PYTEST_*` variables. It creates a fresh local cluster for each suite and stops it when pytest exits. Without Make, run `python tools/test_backend.py backend` or `python tools/test_backend.py assets` in the activated environment. To run individual files or cases, supply pytest selectors relative to `app/backend`.

```bash
python tools/test_backend.py backend tests/test_entry_consistency.py
python tools/test_backend.py assets tests/test_docs.py
```

CI additionally enforces 85% backend coverage, Ruff, [both mypy checks](deploy/TYPE-CHECK-BASELINE.md), Gitleaks, dependency audits and [browser smoke and event acceptance](deploy/E2E-ACCEPTANCE-2026-12-16.md). The browser workflow provisions an isolated database and a short-lived test identity. The [Vite development and preview proxies](frontend/vite.config.ts) target local port 18800, which is also the nnG8 service port. Use an isolated development host for interactive tests.

## Releases and recovery

- `deploy/bin/qp-release-activate` checks the release and database
  head, switches `current`, restarts `qp-api`, polls health and optionally runs
  a smoke check. A failed restart or check triggers rollback.
- Automatic rollback restores code and venv only. It does not downgrade the
  database. For migration recovery, see the backup and restore runbook.
- Use `deploy/bin/qp-release-venv` with the target release's own runtime lock.
- `ops.backup` creates a local custom-format dump at 03:50 Beijing time with
  a 14-day default retention. At 04:15 the host publishes a local export for
  Unraid to pull. Verify receipt separately on the receiving device.
  The quarterly 04:30 drill uses the local dump, two distinct PostgreSQL clusters and
  explicit socket paths and ports. Report recovery-point acceptance and cleanup
  separately from the time to reach a login page.

## Documentation index

- [Task-based runbooks and release history](deploy/README.md)
- [Daily timeline](../ARCHITECTURE.md#4-production-daily-timeline-scheduled-cst)
- [Research sources and reproduction](../research/README.md)
- [Release environment](deploy/DEPLOY-LOCK.md) · [Activation](deploy/RELEASE-ACTIVATION.md) · [Backup and restore](deploy/BACKUP-RESTORE-RUNBOOK.md)
