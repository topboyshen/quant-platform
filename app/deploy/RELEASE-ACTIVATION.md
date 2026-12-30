# Release activation health gate (P1)

`app/deploy/bin/qp-release-activate` is the final switch step for a qp release.
The switch leaves DB migrations, scheduled jobs, notifications and business
data unchanged. Back up the DB and run `qp db upgrade` before switching.

## Preconditions

- New release has `backend/` and a working `venv/bin/qp`.
- Previous release is the current `/opt/qp/current` target.
- DB is already at the target migration and backed up.
- New release's runtime lock was installed with `qp-release-venv`.
- The database is at the release's Alembic head. Activation checks this before
  switching and exits `DB_CHECK_FAILED` without moving `current` if it is not.

## Command

```bash
sudo /usr/local/sbin/qp-release-activate \
  --release /opt/qp/releases/<new> \
  --previous /opt/qp/releases/<prev> \
  --health-url http://127.0.0.1:18800/api/health \
  --smoke 'cd /opt/qp/releases/<new>/frontend && npm run smoke'
```

## Switch sequence

1. Resolve both releases and take an exclusive lock next to `current`.
2. Recheck the current symlink **after** taking the lock, then validate any
   installed review hook and check the candidate CLI.
3. Run `qp db check` as the `qp` user (or `--db-check-cmd`). A revision
   mismatch leaves the previous release active.
4. Switch `current` atomically with `ln -sfnT ... current.tmp` and `mv -T`.
5. Restart `qp-api` and poll `/api/health` up to 30 times.
6. Run the optional smoke command, then the configured research review hook.
7. On a switch, restart, health, smoke or review failure, attempt to restore
   `current`, restart the previous release and check its health under the same
   lock. The activation exits nonzero even if the rollback succeeds.

`--dry-run` validates the two release paths and current symlink without switching,
checking the DB, or restarting anything.  `--db-check-cmd` overrides the default
`runuser -u qp -- env QP_APP_DIR=<release>/backend <release>/venv/bin/qp db check`
for staging or nonstandard database names.  The explicit `QP_APP_DIR` keeps the
check on the new release's migrations even when the caller's cwd is the old release.

## Research review on nnG8

Use the installed `/usr/local/sbin/qp-release-activate` for upgrades and manual
rollbacks, including those involving older release directories. Its source is
[qp-release-activate](bin/qp-release-activate). Keep the copy installed outside
the release tree so switching versions also works when the previous release
predates the research review hook.

The activator takes an exclusive lock on `.release-activation.lock` next to
`current` and runs the optional `research-review-hook` from that same directory.
The hook must be a regular executable owned by root, with no group or other
write permission. A missing hook preserves the original activation sequence.
A broken symlink or unsafe hook stops activation before the switch.
It receives the resolved candidate directory and the health URL. Failed review
uses the standard rollback path and emits `research_review_failed`.

On nnG8 the [host hook](observation/research-review-hook) runs as the observation
service owner. [The release reviewer](bin/qp-research-review-on-release) checks
the API version and database health, verifies the candidate's content manifest with
`qp-verify-release`, then runs the existing read-only observation checks.
Before 18:50 Beijing time, it uses trading days through the previous calendar
day. It uses the established observation calendar and stops at the window's
last date, 2027-01-06. On a closed day it checks through the most recent
trading session. Each due session needs a verified archive and one matching
scheduled comparison. The final window requires all ten distinct sessions.
No release runs a missed job or advances the observation count.
The original [evening reviewer](observation/review.py)
continues to validate the daily schedule. The
[timer drop-in](observation/activation-lock.conf) holds a shared lock while it
reads the version and runs the checks. It waits up to 600 seconds for an
activation or rollback. A lock timeout fails the service and requires review.

The reviewer records release checks separately in `observe/records/release-review-*.json`.
Once all checks pass and the API still serves the verified release, it
atomically replaces `observe/release-sha256`. When a check fails, the reviewer
leaves the existing binding alone. If the
final API check or binding replacement fails, the receipt records
`verified: false`. Use the activation result and the binding to confirm the
switch. A review receipt alone does not establish which version is running.
Releases that change the observation engine or depend on a replaced observation
window require a compatible and independently verified observation setup.

The nnG8 hook is installed at `/opt/qp/research-review-hook`. Install
`qp-research-review-on-release` and `qp-verify-release` together under
`/usr/local/lib/qp-release/`, and install `observation/review.py` in the
existing observer directory alongside `run.py`, `check_window.py` and
`check_compare.py`. The observer user needs access to the existing daily
checker and read-only DB queries, plus write access to its observer and
`records/` directories. For initial installation, seed `release-sha256`
with the full digest of an already verified release. The lock file stays at
`/opt/qp/.release-activation.lock`, owned by root and readable by the timer user.
Install `activation-lock.conf` under the observation service's user-unit
drop-in directory and reload the user manager. Release trees stay sealed.

### Retain scheduling evidence

This observer covers the existing ten-session window from 2026-12-23
through 2027-01-06 in Shanghai time. Keep its study start, ten distinct
sessions and original engine fingerprint fixed. The no-argument
`engine_fingerprint()` call in the installed checker always resolves this
window, including later reviews. Natural writes select the same engine
using the dataset end date and trigger. Manual runs and natural dates
outside the interval use the current research implementation.

The [frozen engine](../backend/qp/research/dualengine/validation_20261223)
contains the 19 validation modules from `0c52205e` byte for byte. Keep the
four original scripts under `research/` in the release tree alongside the
installed backend. The package alone cannot supply them. Source and wheel
installations must both reproduce the [original identity](CONTINUOUS-DUAL-ENGINE-RECONCILIATION-2026-12-16.md).
A mismatch stops a natural write before it can claim a day. Preserve the
original records, anchors, calendar and timer. Merging does not activate a
release. Do not rerun jobs to replace missing evidence.

The existing evening and release reviews share three files in
`/usr/local/lib/qp-test-169/`. Maintain them together as root-owned files
in a directory writable only by root. The host already provides the operator
and service account permissions.

| Repository source | Installed name | Mode | Responsibility |
| --- | --- | --- | --- |
| [Observer](observation/observe) | `observe` | 0755 | Validate the date and pass evidence to the worker only after successful collection |
| [Journal reader](observation/journal-evidence) | `journal-evidence` | 0755 | Read selected systemd lifecycle events and retain them across rotations |
| [Daily checker](observation/daily-check.py) | `check.py` | 0644 | Read the current release, frozen evidence and a read-only PostgreSQL snapshot as `qp` |

The journal reader is the only component that writes evidence. It locks
the private root-owned directory `/var/lib/qp-observation-journal/` (0700)
and atomically updates `events.jsonl` (0600). It retains individual events
across rotations. A valid pair requires the same boot, service and invocation
with the start before success. Duplicate events do not increase coverage.
Conflicts fail the review. A damaged historical checkpoint must not prevent
retention of new, valid journal events.

The journal had already rotated for 2026-12-23. The separate, private
`syslog-checkpoint.jsonl` records only three original runs from forwarded
systemd logs. The reader checks the digest and the successful research
review in `2026-12-29-prior-verification.json`, including the three run IDs.
The checker also matches timer receipts, execution times and the invocation
IDs from the freeze and dual-engine evidence. It labels historical proofs
explicitly. Even a partial native event for the service on that day prevents
fallback. Other dates require native journal evidence. Keep host evidence
and release receipts outside Git.

For each rule scan, reconcile the inserted count, distinct target codes,
signal type and links to the scan and scheduled close. The first two days
predate the version field and may omit it only for zero inserts and zero
stored samples. From December 25 the report also contains daily returns.
Compare the reported levels and returns to the stored rotation marks.
The 17:50 data check must attest to the same scheduled close and report
delivery. A later reassessment cannot replace that receipt. These checks
do not run the strategy or change the observed sample count.

## Rollback semantics

The automatic rollback restores the previous **venv and code**. It does not
downgrade the database. If a migration was applied, use the DB backup/restore
runbook separately. A failed rollback health check is printed as
`ROLLBACK_HEALTH_FAILED` and remains a paging condition.

The [daily cleanup](systemd/qp-release-prune.timer) at 04:10 Beijing time runs
independently of the activation lock. Schedule the switch outside that cleanup
and confirm that both the candidate and rollback target will be retained,
especially for manual switches to older versions.

Manage host timers separately from the application switch. Follow the
[current backup and restore runbook](BACKUP-RESTORE-RUNBOOK.md) when reverting
to an older release. Leave the local backup, Unraid export and quarterly drill
in place. Do not reinstall retired backup transfer or receipt-checking units,
scripts or credentials from historical release directories.

## Verification

- For releases with `CONTENT.sha256.json`, run `app/deploy/bin/qp-verify-release <release>`.
  Add `--checkout <clean-source-tree>` after building the pinned checkout's frontend to
  compare the listed files with that source and build. See the [0.3.166 example](REVIEW-2026-12-23.md).
- Check the launchers with `bash -n app/deploy/bin/qp-release-activate`,
  `bash -n app/deploy/observation/observe` and
  `bash -n app/deploy/observation/research-review-hook`.
- From `app/backend`, run `python -m pytest -q --run-assets tests/test_release_activation.py tests/test_research_release_review.py`.
  The tests use temporary releases and simulated services, calendars and receipts.
- Run `python -m pytest -q --run-assets tests/test_observation_journal.py tests/test_daily_observation_provenance.py`
  from `app/backend` for isolated journal, provenance and delivery checks. These tests use synthetic records.
- Existing deployment receipts should record the script's `ACTIVATE_OK` or
  `ROLLBACK_*` line.
