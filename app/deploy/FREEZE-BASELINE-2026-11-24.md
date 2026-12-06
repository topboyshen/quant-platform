# Freeze baseline — 2026-11-24 (re-baselined 2026-12-06)

Status: **feature freeze active**. This document is the reference point for the
two-week stability window before any M9 Phase 2 stop is considered, and the
single source for the current production release, freeze start and earliest
Phase 2 review.

## 1. Freeze window

- Current production release: `0.3.131-retired-unit-alerts-da89860b`
- Current production deploy commit: `4df1cdb40fa1f5f8217bc92c296b71b8024c0243`
- Release record: [`RELEASE-NOTES-2026-12-06-0.3.131-zh-CN.md`](RELEASE-NOTES-2026-12-06-0.3.131-zh-CN.md)
- Freeze start: **2026-11-25 11:03 CST** (unchanged since the `.115` re-baseline;
  the freeze-start production release was `0.3.116-health-inventory-8375f5c8`,
  deploy commit `0a48377e5e5b677480484fa39f6289abec06da18`)
- Earliest Phase 2 stop review: **2026-12-09** (14 full days from the
  2026-11-25 11:03 start)
- Allowed during freeze: production incident fixes, security fixes, evidence
  corrections and documentation. New features and UI expansion are paused.

`0.3.117-correctness-batch1-f531e552` (2026-11-25 15:18 CST; PR #72),
`0.3.118-outcome-window-6f60f5a8` (2026-11-25 21:28 CST; PR #74, with the PR #73
documents in the release bundle), `0.3.119-acceptance-after-daily-report-6e5e111d`
(2026-11-26 10:12 CST; PR #84), `0.3.120-market-generation-bce0f98e`
(2026-11-26 19:17 CST; PR #86), `0.3.121-backtest-latest-7dfcb452`
(2026-11-28 14:22 CST; PR #93), `0.3.122-backtest-search-recovery-ad12fb37`
(2026-11-28 16:30 CST; PR #94) and `0.3.123-index-close-union-5f698f20`
(2026-11-28 18:31 CST; PR #100) are in-freeze correctness fixes.
`0.3.124-signals-run-detail-ac7dcc6f` (2026-11-29 11:19 CST; PR #103),
`0.3.125-monitor-running-count-f9176acc` (2026-11-29 12:03 CST; PR #104),
`0.3.126-calendar-explicit-closed-90bc6832` (2026-11-29 16:31 CST; PR #105),
`0.3.127-outcome-backup-joint-4d8ba9e8` (2026-11-30 11:00 CST; PR #107/#108),
`0.3.128-research-compare-report-5b69089f` (2026-11-30 11:52 CST; PR #109),
`0.3.129-outcomes-calendar-95a6d6b4` (2026-12-06 09:17 CST; PR #116),
`0.3.130-t21-eod-natural-e5cbf999` (2026-12-06 10:34 CST; PR #117) and
`0.3.131-retired-unit-alerts-da89860b` (2026-12-06 13:07 CST; PR #118–#122)
are also in-freeze correctness fixes. They do not
change the freeze start or the earliest review date. `.129` has a retrospective
record, `.130` has a verification record and `.131` has a full release record.

The 2026-11-24 business day is a **mixed-version day**: `.105` 09:02, `.106`
09:43, `.107` 15:12, `.108` 15:20, `.109` 16:50, `.110` 18:51 and `.111`
19:09 CST were all activated after the 09:30 open. 2026-11-25 added `.112`–`.118`
before/after the open: `.112`–`.116` incident/report-correctness fixes, `.117`
correctness batch 1, `.118` outcome-window/OHLC fix. 2026-11-26 added `.119`
acceptance-after-daily-report and `.120` market-generation compare; 2026-11-28
added `.121` backtest latest-trades selection, `.122` backtest search recovery
and `.123` index-close origin union. 2026-11-29 added `.124` signals run-detail
guard, `.125` monitor running count and `.126` calendar explicit-closed conflict;
2026-11-30 added `.127` outcome/backup joint fix and `.128` research-compare
report preservation; 2026-12-06 added `.129` (PR #116), `.130` (PR #117) and
`.131` (PR #118–#122). None of
these days is a clean single-release baseline. `.107/.108` were the user-authorized C4
exception. No cosmetic or feature release is allowed before the 2026-12-09
review. The 10-trading-day observation window (2026-11-18 → 2026-12-01)
continues separately.

## 2. Inventory snapshot

Generated read-only on nnG8:

```bash
sudo -u qp env QP_APP_DIR=/opt/qp/current/backend \
  /opt/qp/current/venv/bin/qp decommission inventory \
  --out /var/lib/qp/decommission-2026-11-24.json
```

- File: `/var/lib/qp/decommission-2026-11-24.json`
- SHA256: `e98f48460bad6e083309a7736e208b58356eab2286f3e6fdce44ad252de2c66a`
- Totals recorded by the tool: **5 system timers, 0 containers, 13,537,346 bytes**
  of captured paths.

System timers in the snapshot:

- `nng8-dashboard-cert-renew.timer`
- `quant-notify-maintenance-monitor.timer`
- `research-index-close-cache.timer`
- `research-ledger-healthcheck.timer`
- `research-trading-calendar-refresh.timer`

User timers are outside the qp service user's bus; the read-only `ubuntu` user
scan on the same day showed:

- `hermes-telegram-watchdog.timer`
- `research-data-bundle.timer`
- `launchpadlib-cache-clean.timer`

Scope caveat: the qp inventory captured `/opt/research-system-phase2` only.
Root-owned paths and any consumer not visible to `qp` must be captured again as
root before a Phase 2 decision; this snapshot is a baseline, not an execution
authorization.

## 3. What is explicitly not happening

- No legacy unit, timer or container has been stopped by this document.
- No data is being deleted or moved.
- Phase 2 still requires the per-unit evidence row in
  [`M9-EXECUTION-CHECKLIST.md`](M9-EXECUTION-CHECKLIST.md) and separate user
  authorization.
- A green qp health check is not a substitute for the per-unit replacement,
  consumer and rollback evidence.
