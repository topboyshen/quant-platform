# quant-platform

[中文项目指南](README.zh-CN.md) · [Development and tests](app/README.md#tests-and-ci) · [Release and recovery](app/README.md#releases-and-recovery)

The nnG8 platform collects market data, runs research and signal checks, and delivers daily reports. Start in [app/](app/README.md) for active development. The [repository map](ARCHITECTURE.md#1-repository-map) explains the imported systems and their runtime boundaries.

| Task | Start here |
|---|---|
| Trace a job | [Daily timeline](ARCHITECTURE.md#4-production-daily-timeline-scheduled-cst) · [Job gates](app/deploy/JOB-GATES.md) |
| Review research | [Validation](app/deploy/RESEARCH-VALIDATION-2026-12-15.md) · [Natural observations](app/deploy/NATURAL-OBSERVATION-PROVENANCE-2026-12-18.md) |
| Check a release | [nnG8 test release on 2026-12-25](app/deploy/RELEASE-NOTES-2026-12-25-0.3.168-zh-CN.md) · [Activation](app/deploy/RELEASE-ACTIVATION.md) · [Restore](app/deploy/BACKUP-RESTORE-RUNBOOK.md) |
| Check an imported system | [Retirement plan](app/deploy/DECOMMISSION-ROADMAP.md) · [Known limitations](app/deploy/KNOWN-LIMITATIONS.md) · [Archive policy](archive/README.md) |
| Revisit an example | [Daily candidate research snapshot for 2026-08-17](research/quant-ai-daily/README.md) |

The checkout and the installed services have separate paths on nnG8.
The legacy directories below contain imported snapshots or read-only sources.

## New kernel

`app/backend` (FastAPI + SQLAlchemy + Alembic) and `app/frontend` (Vue 3) serve
`/next/`. PostgreSQL 16 is split by schema; jobs run through `ops.job_run` with
advisory locks. ETF research scores are a read-only shadow; no order or formal
decision is produced.

Acceptance PASS (including `natural_pass=true`), a go-live-gate PASS, an EOD
trigger, or a shadow hit is **not** a live-trading authorization. The gate
counts only live EOD allowed decisions with matured T+20 outcomes; legacy
imports, shadow/counterfactual results, and the no-trigger baseline are
excluded. See [`app/deploy/SIGNAL-GO-LIVE-GATE.md`](app/deploy/SIGNAL-GO-LIVE-GATE.md).

Daily signal/report chain (CST): 15:30 EOD → 15:50 EOD daily report → 15:55
chain snapshot → 16:12 chain window → 16:45/16:55 ETF score → 17:40 ETF
research shadow report. The combined-report switch is off in production. Full timeline and data
flows: [`ARCHITECTURE.md` §4](ARCHITECTURE.md#4-production-daily-timeline-scheduled-cst).

## Imported legacy modules

The table records imports and dated observations. See the [inventory](app/deploy/DECOMMISSION-ROADMAP.md#2-inventory-and-status) for the evidence behind retirement decisions.

| Module | Path | Source on nnG8 | Import mode | Import and inventory notes |
|---|---|---|---|---|
| market data | `market-data/research-data` | `~/research-data` (git fabed60) | history + deployed-tree overlay | active legacy source |
| market data | `market-data/qlib-scripts` | `~/qlib/scripts` (non-git) | snapshot | active legacy |
| research | `research/astock` | `~/AStock_AI_System` (topboyshen/AStock_AI_System 14e8216) | snapshot (history had gitleaks findings) | morning producer inactive in inventory |
| research | `research/research-ledger` | `/opt/research-ledger` (git 7255251) | history + overlay | frozen import-only source |
| research | `research/research-system-phase2` | `/opt/research-system-phase2` (git 8837c0a) | history | frozen import-only source |
| signals | `signals/trading-radar` | `~/trading-radar` (topboyshen/trading-radar 679fd53) | snapshot (history had gitleaks findings) | retired runtime, data retained |
| signals | `signals/signal-bus` | `~/signal-bus` (topboyshen/signal-bus 2479057) | history | no active unit in 2026-11-25 scan |
| execution | `execution/quantdinger` | `~/QuantDinger` (vendor: brokermr810/QuantDinger 3551b8e + local changes) | snapshot (vendor; history had findings) | retired runtime |
| reports | `reports/daily-report-tracking` | `~/releases/daily-report-tracking-release-20261109.2/candidate` | snapshot | frozen read-only source |
| ops | `ops/dashboard` | `~/ops/dashboard` (git 03a2c17) | history + overlay | active ops |
| ops | `ops/opt/*` | `/opt/{nng8-operations,quant-nng8-sync-writer,nng8-sync,qd-*}` | snapshot | active ops |
| ops | `ops/nginx` | `/etc/nginx` (sanitized templates) | new | active ops |
| web | `web/shell` | new unified entry shell | new | frozen |
| web | `web/qd-frontend` | QD Vue source (Quant-Server release etf-named-triggers-20261106.1 build tree) | snapshot | retired runtime |
| web | `web/workbench` | `/opt/nng8-dashboard` static site | snapshot | frozen |

Excluded on import: secrets, `.env*`, keys/certs, databases, logs, data/,
runtime/, models, archives, node_modules, venvs, release evidence, files > 5 MB.
Original repos remain untouched (read-only; never pushed from here).
Third-party: QuantDinger (see its LICENSE/TRADEMARKS), qlib and hermes-agent stay
external.
