# Release activation health gate (P1)

`app/deploy/bin/qp-release-activate` is the final switch step for a qp release.
The switch leaves DB migrations, scheduled jobs, notifications and business
data unchanged. Back up the DB and run `qp db upgrade` before switching.

## Preconditions

For scoped upgrades follow the [source and installed file comparison](RELEASE-SCOPE.md) before switching. Run `app/deploy/bin/qp-verify-release "$CANDIDATE" --candidate` on the sealed package. Leave historical releases untouched.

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
6. Run the optional smoke command, then the configured release identity check.
7. On a switch, restart, health, smoke or review failure, attempt to restore
   `current`, restart the previous release and check its health under the same
   lock. The activation exits nonzero even if the rollback succeeds.

`--dry-run` validates the two release paths and current symlink without switching,
checking the DB, or restarting anything.  `--db-check-cmd` overrides the default
`runuser -u qp -- env QP_APP_DIR=<release>/backend <release>/venv/bin/qp db check`
for staging or nonstandard database names.  The explicit `QP_APP_DIR` keeps the
check on the new release's migrations even when the caller's cwd is the old release.

## Release verification on nnG8

Use the installed [activator](bin/qp-release-activate) at
`/usr/local/sbin/qp-release-activate` for upgrades and manual rollbacks.
The activator holds an exclusive lock on `/opt/qp/.release-activation.lock`
while checking the previous release, switching, verifying and handling any rollback.
Keep the lock file in place between releases.

The optional hook at `/opt/qp/research-review-hook` must be a regular executable
owned by root without group or other write permission. A broken symlink or
unsafe hook stops activation before the switch. On nnG8 the installed hook
passes the resolved release path and health URL to
[the release reviewer](bin/qp-research-review-on-release). It runs as an
unprivileged user with read access to the sealed release.

1. Check the active symlink, release directory, name and digest. Require the API
   to report the same version, healthy status and a healthy database.
2. Run [the manifest verifier](bin/qp-verify-release) against the candidate.
   Check the manifest digest, exact file set and individual file hashes.
3. Repeat the identity and health checks and require the same full digest.
   Failures use the existing `research_review_failed` rollback path.

Keep the reviewer and manifest verifier together under
`/usr/local/lib/qp-release/`, owned by root and writable only by root.
When upgrading a host, install the reviewer before updating the hook.
Existing hooks may pass a former working directory as a leading argument.
The reviewer ignores that argument, even if the directory has been removed.
The same checks apply to upgrades and manual rollbacks.

Releases can proceed on any calendar day. No historical records, scheduled
research runs or observation counts are required. The independent 17:50
`signals.acceptance` data quality check continues on its own schedule.
Activation does not run a job or change the schedule.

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
in place. Do not reinstall retired timer, backup transfer or receipt-checking units,
scripts or credentials from historical release directories.

## Verification

- For releases with `CONTENT.sha256.json`, run `app/deploy/bin/qp-verify-release <release>`.
  Add `--checkout <clean-source-tree>` after building the pinned checkout's frontend to
  compare the listed files with that source and build. See the [0.3.166 example](REVIEW-2026-12-23.md).
- Check the activator with `bash -n app/deploy/bin/qp-release-activate`.
- From `app/backend`, run `python -m pytest -q --run-assets tests/test_release_activation.py tests/test_research_release_review.py`.
  The tests use temporary releases, real manifest verification and simulated
  service commands and API responses. They cover both hook formats.
- Record the activator's `ACTIVATE_OK` or `ROLLBACK_*` line with the deployment.
