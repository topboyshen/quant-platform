# Freeze baseline — 2026-11-24 (release checked 2026-12-23)

This historical baseline records the feature freeze and the two-week stability
window before any M9 Phase 2 stop is considered. The installed release below
was checked on 2026-12-23. See the [subsequent test release](RELEASE-NOTES-2026-12-25-0.3.168-zh-CN.md)
for the 2026-12-25 activation and verification steps.

## 1. Freeze window

The read-only check on 2026-12-23 identified the following installed release.

- `RELEASE_NAME` was `0.3.166-rule-shadow-coverage-061ee63bed6e`.
- `RELEASE_BASE` recorded source `3c2d950e6774b86cde0fa0bc5c1b0bd4ca1cff8a` on top of `0.3.165-retire-profit-radar-c07b4a6b58b7`.
- The release contains migrations through Alembic `0022`. The live database revision and activation receipt require separate verification.
- [Release evidence and reproduction instructions](REVIEW-2026-12-23.md) cover all 631 manifest entries and the distinction between the installed code and the proposed changes.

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
`0.3.130-t21-eod-natural-e5cbf999` (2026-12-06 10:34 CST; PR #117),
`0.3.131-retired-unit-alerts-da89860b` (2026-12-06 13:07 CST; PR #118–#122),
`0.3.132-attribution-freshness-ed5c76f3` (2026-12-06 15:27 CST; PR #127),
`0.3.133-outcome-explain-notify-states-e33c7f3a` (2026-12-06 16:16 CST; PR #130),
`0.3.134-legacy-import-fidelity-61ea5c3a` (2026-12-06 16:23 CST; PR #131),
`0.3.135-pipeline-alerts-14b4876f` (2026-12-06 16:49 CST; PR #134),
`0.3.136-go-live-gate-5b74baeb` (2026-12-06 17:33 CST; PR #136),
`0.3.137-attribution-significance-50ee93c6` (2026-12-06 18:13 CST; PR #138),
`0.3.138-outcome-rotation-split-605160fa` (2026-12-06 18:36 CST; PR #140),
`0.3.139-first-allowed-alert-03f557b6` (2026-12-06 19:31 CST; PR #142),
`0.3.140-outcome-reconcile-basis-07cefac1` (2026-12-06 21:17 CST; PR #144),
`0.3.141-tencent-price-basis-provenance-1870e3f9` (2026-12-07 09:07 CST; PR #145) and
`0.3.142-research-run-retention-b3ac60de` (2026-12-07 20:57 CST; PR #148) and
`0.3.143-r10-market-health-f402429a` (2026-12-08 18:19 CST; PR #150)
are also in-freeze correctness fixes. They do not
change the freeze start or the earliest review date. `.129` has a retrospective
record, `.130` has a verification record and `.131`–`.143` have full release
records.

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
report preservation; 2026-12-06 added `.129`–`.140`, including `.132` attribution
freshness, `.133` notify states, `.134` legacy import fidelity, `.135` pipeline
alerts, `.136` go-live gate, `.137` attribution significance, `.138` outcome
rotation split, `.139` first-allowed alert and `.140` outcome reconcile basis;
2026-12-07 added `.141` Tencent price-basis provenance and `.142` research-run
retention / ops-alert approval; 2026-12-08 added `.143` R10 `market.health`
alert approval. None of
these days is a clean single-release baseline. `.107/.108` were the user-authorized C4
exception. No cosmetic or feature release is allowed before the 2026-12-09
review. The 10-trading-day observation window (2026-11-18 → 2026-12-01)
continues separately.

### 1.1 Historical release chain (`.139` → `.143`)

All five releases were activated on nnG8 with `DB_CHECK_OK` → `ACTIVATE_OK`;
each record below carries the full source SHA, content SHA256, backup, previous
release and activation receipt in its linked release note.

| Version | Source SHA | Activated (CST) | DB head | Previous / rollback target |
|---|---|---|---|---|
| `0.3.139-first-allowed-alert-03f557b6` | `1b9ae1977ed45500b3e8aa63cf98dd9c355655ef` | 2026-12-06 19:31:31 | `0017` (no migration) | `0.3.138-outcome-rotation-split-605160fa` |
| `0.3.140-outcome-reconcile-basis-07cefac1` | `16e47039087e481866b2e8dd2fe84acd0a5e5e02` | 2026-12-06 21:17:39 | `0017` (no migration) | `0.3.139-first-allowed-alert-03f557b6` |
| `0.3.141-tencent-price-basis-provenance-1870e3f9` | `82f4051dddb51fe17602cf3021a97ca6820097ad` | 2026-12-07 09:07:26 | `0018` (`0017 → 0018`) | `0.3.140-outcome-reconcile-basis-07cefac1` |
| `0.3.142-research-run-retention-b3ac60de` | `f4ce4db400da3284e18399e353c9af89443923d0` | 2026-12-07 20:57:41 | `0018` (no migration) | `0.3.141-tencent-price-basis-provenance-1870e3f9` |
| `0.3.143-r10-market-health-f402429a` | `38bb3694e1216a50db755f8c24f4e9d425bdbcc1` | 2026-12-08 18:19:11 | `0018` (no migration) | `0.3.142-research-run-retention-b3ac60de` |

Release keys are `production/<source-sha>`; the production audit stores at most
one activated record per key, and duplicate activation attempts are rejected by
key rather than appended.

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
