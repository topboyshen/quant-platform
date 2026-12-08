# ETF health check · reproducible run notes

This directory contains the frozen inventory, rules, and Step 2 artifacts for
the 2026-12-08 ETF model offline health check. The narrative report is
[`REPORT.md`](REPORT.md).

## Inputs

Raw inputs are not committed (size / production data). They live in WSL:

```text
/home/quant/quant-runs/etf-healthcheck-20261208/inputs/
  etf-score/                 # 16 x 20d + 16 x 5d dated score payloads
  etf_master.sqlite          # production master snapshot, bars through 2026-12-08
  qp-score/                  # frozen model artifacts, score_daily.py, calendar
```

The production source paths and all SHA-256 values are recorded in
`frozen_manifest.json`. The training snapshot and verification records are under
`/home/quant/quant-runs/etf-training-20261124/`.

## Environment

Use the training run's Python environment:

```bash
PY=/home/quant/quant-runs/etf-training-20261124/.venv/bin/python
```

It has pandas 2.3.3, numpy 2.0.2, scipy 1.18.1, scikit-learn 1.6.1, joblib 1.6.0.

## Run order

```bash
cd /home/quant/quant-runs/etf-healthcheck-20261208
$PY work/inventory_archive.py       # archive rows + per-file hashes
$PY work/inventory_holding.py       # complete holding periods + training/selection boundaries
$PY work/freeze.py                  # frozen_rules.json + frozen_manifest.json
$PY work/run_step2.py               # fixed-rule Step 2 results
$PY work/verify_step2.py            # independent recomputation of the 5d results
```

`freeze.py` must run before `run_step2.py`; the report records the frozen-rules
hash `9a68a29a39709063409311145bff239ec5a51ebda3f406482ee17b3c1fca5d98`.

## Outputs

- `archive_rows.json` — one row per archived score file.
- `archive_files_sha256.json` — SHA-256 of all 34 files in the archive directory.
- `holding_inventory.json` — complete periods, missing dates, training/selection boundaries.
- `frozen_rules.json` — pre-registered rules and thresholds.
- `frozen_manifest.json` — input hashes.
- `step2_summary.json` — full Step 2 output, including per-period per-code detail.
- `step2_periods.csv` — per-period IC, net returns, costs.
- `step2_daily.csv` — overlapping daily 5d IC series (background only).

## Notes

- The 5d archive has 12 overlapping daily complete samples but only 3
  non-overlapping fixed-schedule periods. The report uses the 3 non-overlapping
  periods; the 12 overlapping samples are background only.
- The 20d archive has no complete 20-session period as of 2026-12-08. The first
  one completes on 2026-12-14.
- The 2026-11-13 `research.etf_score_run` id=1 pilot is excluded; see the report.
