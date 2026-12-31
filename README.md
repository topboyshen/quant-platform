# quant-platform

[中文项目指南](README.zh-CN.md) · [Architecture](ARCHITECTURE.md) · [Research](research/README.md) · [Deployment and releases](app/deploy/README.md)

The nnG8 platform collects market data, evaluates signals, reconciles research results and delivers daily reports. Active development lives in [app/](app/README.md). The project is in development. Signal display and releases have no multi-day waiting period.

## Start here

| Task | Entry points |
|---|---|
| Change an API or page | [FastAPI](app/backend/qp/api/) · [Vue routes](app/frontend/src/router.ts) · [Tests](app/backend/tests/) |
| Trace a scheduled job | [Timeline](ARCHITECTURE.md#4-production-daily-timeline-scheduled-cst) · [Job registry](app/backend/qp/jobs/registry.py) · [Upstream checks](app/deploy/JOB-GATES.md) |
| Reproduce research | [Protocols, scripts and snapshots](research/README.md) · [On-demand reconciliation](app/deploy/CONTINUOUS-DUAL-ENGINE-RECONCILIATION-2026-12-16.md) |
| Inspect simulated account statements | [Offline monthly statements, withdrawal scenarios and local reconciliation](research/PERSONAL-ACCOUNT.md) |
| Verify return sources | [Matched risk, costs, drawdowns and forward evidence](research/RETURN-SOURCES-GUIDE.md) |
| Review personal costs | [Cash replicas, low-turnover control, dated expenses and local reports](research/FULL-COST-GUIDE.md) |
| Test trend timing | [Daily ETF breadth, exits, recovery and four-account comparison](research/TREND-GUIDE.md) |
| Verify a test release | [Receipts and runbooks](app/deploy/README.md) · [Activation](app/deploy/RELEASE-ACTIVATION.md) · [Recovery](app/deploy/BACKUP-RESTORE-RUNBOOK.md) |
| Investigate a limitation | [Known issues](app/deploy/KNOWN-LIMITATIONS.md) · [Legacy inventory](app/deploy/DECOMMISSION-ROADMAP.md) |

## New kernel

The Python 3.12 backend and Vue 3 frontend serve `/next/`. See the [application guide](app/README.md#tests-and-ci) for dependencies and the [CI workflow](.github/workflows/ci.yml) for release checks. From the repository root, `make help` lists local commands. After setup, `make docs` checks navigation and `make check` runs backend tests, repository asset checks and the frontend suite and build.

The [next-session view](app/deploy/RESEARCH-LIBRARY.md) shows signals as soon as the scheduled end-of-day run is complete and its data is usable. It distinguishes new signals from repeats. The independent 17:50 Shanghai time [quality check](app/deploy/M4-LIVE-RUNBOOK.md) monitors data and delivery. Historical returns and sample counts do not control signal visibility. Displaying a signal neither authorizes nor places an order.

## Imported legacy modules

Use the [repository map](ARCHITECTURE.md#1-repository-map) to locate a component and the [import inventory](docs/imports.md) for its origin, source revision and runtime path. Imported code, [dated research examples](research/quant-ai-daily/README.md) and [archives](archive/README.md) have separate retention rules. The deployed services on nnG8 run outside this checkout.
