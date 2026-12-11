# Same-day upstream job gates (P1)

## Purpose

Timers still start jobs at fixed times, but selected downstream jobs now verify
that their upstream `ops.job_run` **succeeded on the same Asia/Shanghai business
day** before doing work. A missing, failed, stale or future upstream run returns
a structured block; the job runner records status `blocked` (not a silent
success).

## Enablement

```ini
QP_JOB_GATES=0   # default: gates report disabled and preserve legacy behavior
QP_JOB_GATES=1   # enforce in production
```

Keep the default off until the first natural-day check is complete. Rollback is
an env-only change to `0` plus a `qp-job@` restart; no schema change.

## Applied gates

| Downstream | Upstream | Max age |
|---|---|---:|
| `signals.rule_shadow` | `signals.eod` or an executed `signals.eod_retry` | 8h |
| `signals.chain_snapshot` | same EOD sources, with a verified timer batch | 8h |
| `signals.chain_window` | `signals.chain_snapshot` | 8h |
| `signals.acceptance` | `signals.outcomes` | 8h |

The gate accepts a `succeeded` run that finished today and is within the age
window. It does not treat `skipped_locked`, `skipped_dup`, `failed` or a
previous day's success as upstream success. Applied signal gates also pass
`expected_date=<today>`, making the artifact date part of the contract:

| Artifact date | Result |
|---|---|
| missing / unparseable | `upstream_artifact_unknown` |
| later than expected | `upstream_artifact_future` |
| earlier than expected | `upstream_artifact_stale` |
| exactly expected | accepted |

The date is read from explicit result fields (`decision_date`, `as_of`,
`business_date`, `data_cutoff`, ...); callers that require same-day input must
pass `expected_date`.

For the generic job gate, a later failed or blocked run is reported as
`later_failure` and `latest_status`; it does not invalidate an older valid
artifact by default. Callers that know the later failure invalidates their
artifact can pass `require_latest_success=True` to get
`upstream_superseded`. This avoids the opposite mistake of blocking every
downstream job after a harmless retry failure.

## EOD recovery

`require_eod_success()` selects the most recent actual timer attempt across
both EOD jobs. A successful retry with `retried=false` supplies no data and
leaves the previous attempt in effect. A later running, failed or blocked
attempt blocks consumption. The original failure remains in the job log.

The selected job must point to a complete, successful `signals.eod_run`
for the same open business day. The snapshot additionally verifies that
every target belongs to the selected run's canonical timer batch and checks
both the batch key and the run ID before writing a snapshot. If the two jobs
finish out of start order, a mismatch between the selected job and the latest
scheduled EOD attempt blocks the downstream job. Its gate records the job ID,
`eod_run_id` and `batch_key` separately.

Manual and API invocations receive separate manual batch keys. A scheduled
retry requires an earlier EOD run marked `details.batch_source=timer` for
that date. Historical rows without this marker cannot initiate that retry.
The regression suite in `tests/test_eod_retry_gate_p1.py` exercises recovery,
no-op retries, missing batches, closed days and mismatched attempts.

The daily report, acceptance checks and shadow comparison use the same
scheduled attempt for each day. Earlier attempts are retained for audit.
For cumulative progress, the 15:50 Shanghai snapshot includes the day's
scheduled decisions as pending. Prior days use only revisions visible before
the cutoff. A retry owns its own pending horizons. Reconciling an older
retry that lacks those records appends evidence only for the bound attempt.
Two writers computing the same snapshot reuse one stored artifact.

Manual runs retain their own decisions and risk snapshots. They cannot replace
scheduled signals, update the shared macro or risk cache, or supply a scheduled
shadow comparison. A skipped manual run also carries its source. The amount
repair job checks the selected timer run again after fetching its input.

EOD registration and snapshot publication use transaction advisory locks keyed
by business date. With the gate enabled, publication requires PostgreSQL
`READ COMMITTED`. After computing the snapshot and comparison, the publisher
takes a PostgreSQL SHARE lock on `ops.job_run` immediately before the last
gate read and holds it through commit. This closes the gap where a new job
could register or finish after that read. Other job writers can wait briefly
during this interval. Lock acquisition times out after two seconds and blocks
publication with `upstream_job_lock_timeout`. A change in the job, EOD run or
batch rolls back both writes. The scheduled `signals.rule_shadow` job uses
the same transaction and final gate after retrieving quotes, without requiring
a chain batch. Failure rolls back both new samples and any bindings added to
offline samples. A comparison for another run cannot satisfy
acceptance even when all aggregate counts match. See the
[PR 166 regression record](P1-PR166-2026-12-11.md) for verification steps.

## Evidence

- `blocked` is stored in `ops.job_run.status`; the overview reports failed and
  blocked jobs separately so a gate block is not mistaken for an execution failure.
- `require_job_success()` returns the upstream run id, finish time, age, latest
  run status, optional `later_failure`, and artifact date (when parseable).
- Successful downstream jobs record the adopted gate under `result.upstream_gate`
  (`upstream_run_id`, `artifact_date`, `later_failure`, ...), so a later audit can
  see which upstream run and artifact the job actually trusted.
- Unit tests: `tests/test_job_gates.py` covers missing/failed/stale/future,
  stale artifact date, skipped runs, later failure visibility and the strict
  `require_latest_success` option. Job tests run with gates disabled by default,
  preserving existing fixtures.

## Rollout

1. Deploy code with `QP_JOB_GATES=0`; verify no behavior change.
2. Set `QP_JOB_GATES=1` on a trading day before 15:30, restart the job units.
3. Observe one full day: `signals.eod` succeeds, downstream jobs are not blocked;
   if a block appears, inspect the gate reason before retrying.
4. If a false block occurs, set `QP_JOB_GATES=0` immediately and keep the
   `blocked` run row as evidence.
