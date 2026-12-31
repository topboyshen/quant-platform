# Dependency audit policy

The [dependency audit job](../../.github/workflows/ci.yml) blocks CI. It runs
`app/deploy/bin/dependency-audit.py` for the application and separate checks for
the imported projects below.

| Imported project | Blocking check |
|---|---|
| Research digest | Strict audit of the direct Python pins, npm audit at moderate or above, PDF worker tests and sample validation |
| QuantDinger backend snapshots | Each requirements file must pin LiteLLM. Audit each direct pin independently. |
| Retired QuantDinger UI | Frozen pnpm install, full audit including test dependencies, [all offline tests](../../web/qd-frontend/README.md#offline-checks) with no skips, and both Compose frontend probes |

Direct pin checks use `pip-audit --no-deps --disable-pip`. They cover the named
packages only. They do not resolve the complete historical deployment environments.

## Application categories

| Category | Rule |
|---|---|
| Blocked | Any Python advisory or npm finding rated `low`, `moderate`, `high` or `critical` without an active exception |
| Time-boxed exception | Record `expires` and `reason` in `app/backend/dependency-exceptions.json`. Expired exceptions fail the build |
| Investigate | Informational npm findings are printed for review |

## Frontend development dependencies

The application scan includes build, lint and test tools. A report without
development dependencies fails the check. Use `npm explain <package>` to
identify each parent. Update the parent and its compatible lockfile entries
before considering an override. Verify with a clean install, lint, tests
and a build. Check runtime exposure separately with `npm audit --omit=dev`.

## Exception record

```json
{
  "exceptions": [
    {
      "id": "CVE-2099-0000",
      "package": "example-package",
      "expires": "2026-12-31",
      "reason": "upstream fix not released; compensating control ..."
    }
  ]
}
```

For npm advisories the package name may be used as `id`/`package`. An exception
is valid only through the end of its expiry date. Do not use an exception as a
permanent allowlist; renew it with a new reason and review evidence.

## Commands

```bash
cd app/backend
python -m pip_audit --strict -r requirements.lock --format json
cd ../frontend
npm audit --include=dev --audit-level=low --json
python ../deploy/bin/dependency-audit.py
```

The Python report must cover every locked package at its declared version.
The frontend scan includes development dependencies and checks the advisory
counts against the individual findings. An error response, skipped package
or incomplete report fails the job. The offline regression cases are in
[`test_dependency_audit.py`](../backend/tests/test_dependency_audit.py).

The script intentionally treats Python advisories as blocking because
`pip-audit`'s JSON does not carry a stable severity field. If a Python advisory
needs an exception, record the advisory id and package explicitly.
