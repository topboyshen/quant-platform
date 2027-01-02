# quant-platform

[中文项目指南](README.zh-CN.md) · [Architecture](ARCHITECTURE.md) · [Research](research/README.md) · [Deployment and releases](app/deploy/README.md)

Quant Platform brings daily signals, a simulated account and research reports together. Active development lives in [app/](app/README.md).

After login, `/next/` opens daily decisions. Use the simulated ledger for holdings, costs and exits, Research for the thirteen studies and historical scenarios, and More for operations and archives. The [page directory](README.zh-CN.md#日常使用) lists direct paths.

## Start here

| Task | Entry points |
|---|---|
| Change an API or page | [FastAPI](app/backend/qp/api/) · [Vue routes](app/frontend/src/router.ts) · [Tests](app/backend/tests/) |
| Trace a scheduled job | [Timeline](ARCHITECTURE.md#4-production-daily-timeline-scheduled-cst) · [Job registry](app/backend/qp/jobs/registry.py) · [Upstream checks](app/deploy/JOB-GATES.md) |
| Trace a signal or account entry | [Decision center](app/deploy/RESEARCH-LIBRARY.md#每日交易决策中心) · [Simulated ledger](app/deploy/RESEARCH-LIBRARY.md#信号账本) |
| Compare ETF budgets, exits and replacements | [Portfolio reports](research/README.md#30-万元组合与-etf-研究) · [Exit rules](research/etf_capture/README.md) · [Seat allocation](research/etf_seats/README.md) |
| Check how much ETF returns depend on one month or trade | [Return attribution](research/etf_drivers/README.md) · [Return durability](research/etf_durability/README.md) |
| Reproduce research | [Account and costs](research/README.md#账户与成本) · [All thirteen studies](research/README.md#趋势研究) · [Offline replay](research/README.md#离线复算) |
| Investigate stale stock rankings | [Qlib and stock candidates](ARCHITECTURE.md#35-qlib-and-stock-candidates) · [Daily archive](app/deploy/RESEARCH-LIBRARY.md#启用和核验私有日线档案) |
| Investigate a stale ETF score | [Generation and import checks](app/deploy/README.md#etf-评分更新) · [Read-only corporate action rehearsal](app/deploy/ETF-CORPORATE-ACTION-REHEARSAL-2026-12-06.md) |
| Verify a test release | [Receipts and runbooks](app/deploy/README.md) · [Activation](app/deploy/RELEASE-ACTIVATION.md) · [Recovery](app/deploy/BACKUP-RESTORE-RUNBOOK.md) |
| Investigate a limitation | [Known issues](app/deploy/KNOWN-LIMITATIONS.md) · [Legacy inventory](app/deploy/DECOMMISSION-ROADMAP.md) |

## Local development

The Python 3.12 backend and Vue 3 frontend serve `/next/`. See the [application guide](app/README.md#tests-and-ci) for dependencies and the [CI workflow](.github/workflows/ci.yml) for release checks. Run `make help` at the repository root. Use `make docs` for navigation and `make reports` for synthetic reader and accounting tests. `make check` runs the backend, asset and report suites, then tests and builds the frontend.

The [next-session view](app/deploy/RESEARCH-LIBRARY.md) shows signals as soon as the scheduled end-of-day run is complete and its data is usable. It distinguishes new signals from repeats. The independent 17:50 Shanghai time [quality check](app/deploy/M4-LIVE-RUNBOOK.md) monitors data and delivery. Historical returns and sample counts do not control signal visibility. Displaying a signal neither authorizes nor places an order.

## Imported legacy modules

Use the [repository map](ARCHITECTURE.md#1-repository-map) to locate a component and the [import inventory](docs/imports.md) for its origin, source revision and runtime path. Imported code, [dated research examples](research/quant-ai-daily/README.md) and [archives](archive/README.md) have separate retention rules. The deployed services on nnG8 run outside this checkout.
