# Backend type checks

Both mypy steps in the [CI workflow](../../.github/workflows/ci.yml) must
pass. The first checks critical modules and the market, reports and models
packages. The second checks every module in jobs and signals and reports
errors in imported project code, including research, collection, morning and
notification modules.

The active `qp.research.validation` package remains in the import graph.
The [original observation snapshot](CONTINUOUS-DUAL-ENGINE-RECONCILIATION-2026-12-16.md)
is loaded separately and checked against its recorded source hashes.
Keep the regression probe below pointed at the active package.

## Reproduce the checks

From `app/backend`, use the Python 3.12 environment prepared with
`requirements.lock` and the editable backend package, as in [setup](../README.md).

```sh
python -m pip install mypy==2.4.1
mypy --ignore-missing-imports --follow-imports=silent \
  qp/jobs/gates.py qp/jobs/market_health.py \
  qp/signals/acceptance.py qp/signals/attribution.py \
  qp/api/overview.py qp/api/chain.py \
  qp/signals/chain_base.py qp/signals/chain_writer.py qp/signals/chain_snapshot.py \
  qp/research/compare.py qp/market qp/reports qp/models
mypy --ignore-missing-imports qp/jobs qp/signals
```

For an independent run, add `--no-incremental --cache-dir=/dev/null` to each
command. Keep normal import traversal on the second pass. Its reported file
count covers the explicit targets. Imported modules can also produce errors.

## Baseline history

| Date | Scope and result |
|---|---|
| 2026-11-25 | Models reached zero errors at `a2d615a` and joined the blocking check. Separate jobs and signals runs each reported 152 errors. |
| 2026-12-07 | Market health joined the blocking check. The combined jobs and signals run reported 114 errors in 25 files. |
| 2026-12-26 | At `088cc777` the combined run reported 122 errors in 26 files. After the fixes the 32-file critical check and the 59-file jobs and signals check both passed with zero errors. The scopes overlap. |

## Regression check

In a disposable copy, add the following assignment to `qp/jobs/registry.py`,
`qp/signals/indicators.py` and `qp/research/validation/sql_c13.py`.

```python
_qp_regression_probe: int = "invalid"
```

The second command must return a nonzero exit code and three assignment
errors. The research file verifies diagnostics from imports. Discard the copy
and confirm that both unmodified checks succeed.
