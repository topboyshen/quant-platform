#!/usr/bin/env python3
"""Build the ETF score archive inventory (no return calculation)."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

ROOT = Path("/home/quant/quant-runs/etf-healthcheck-20261208")
ARCHIVE = ROOT / "inputs" / "etf-score"
OUT = ROOT / "results"
OUT.mkdir(parents=True, exist_ok=True)

PATTERNS = {
    "20d": re.compile(r"^etf-score-(\d{4}-\d{2}-\d{2})\.json$"),
    "5d": re.compile(r"^etf-score-5d-(\d{4}-\d{2}-\d{2})\.json$"),
}


def sha256(path: Path) -> str:
    return hashlib.file_digest(path.open("rb"), "sha256").hexdigest()


def main() -> None:
    files = sorted(p for p in ARCHIVE.iterdir() if p.is_file())
    hashes = {p.name: sha256(p) for p in files}
    rows = []
    for horizon, pattern in PATTERNS.items():
        for path in files:
            match = pattern.match(path.name)
            if not match:
                continue
            payload = json.loads(path.read_text(encoding="utf-8"))
            scores = payload.get("scores") or []
            eligible = [row for row in scores if row.get("eligible")]
            rows.append(
                {
                    "horizon": horizon,
                    "file": path.name,
                    "file_sha256": hashes[path.name],
                    "score_date": match.group(1),
                    "data_cutoff": payload.get("data_cutoff"),
                    "generated_at": payload.get("generated_at"),
                    "model_version": payload.get("model_version"),
                    "model_sha256": payload.get("model_sha256"),
                    "model_text_sha256": payload.get("model_text_sha256"),
                    "train_start": payload.get("train_start"),
                    "train_end": payload.get("train_end"),
                    "label_horizon": payload.get("label_horizon"),
                    "data_master_snapshot": payload.get("data_master_snapshot"),
                    "metrics_basis": (payload.get("metrics") or {}).get("basis"),
                    "metrics_frozen_model_oos": (payload.get("metrics") or {}).get("frozen_model_oos"),
                    "n_scores": len(scores),
                    "n_eligible": len(eligible),
                    "eligible_codes": sorted(str(row["code"]) for row in eligible),
                    "score_min": min((float(row["score"]) for row in eligible), default=None),
                    "score_max": max((float(row["score"]) for row in eligible), default=None),
                }
            )
    rows.sort(key=lambda row: (row["horizon"], row["score_date"]))
    (OUT / "archive_rows.json").write_text(
        json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (OUT / "archive_files_sha256.json").write_text(
        json.dumps(hashes, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    for horizon in ("5d", "20d"):
        part = [row for row in rows if row["horizon"] == horizon]
        dates = [row["score_date"] for row in part]
        versions = sorted({row["model_version"] for row in part})
        model_shas = sorted({row["model_sha256"] for row in part})
        train_ends = sorted({row["train_end"] for row in part})
        snapshots = sorted({row["data_master_snapshot"] for row in part})
        print(
            json.dumps(
                {
                    "horizon": horizon,
                    "n_files": len(part),
                    "first_date": dates[0],
                    "last_date": dates[-1],
                    "dates": dates,
                    "model_versions": versions,
                    "model_shas": model_shas,
                    "train_ends": train_ends,
                    "label_horizons": sorted({row["label_horizon"] for row in part}),
                    "eligible_counts": sorted({row["n_eligible"] for row in part}),
                    "n_scores_counts": sorted({row["n_scores"] for row in part}),
                    "metrics_bases": sorted({str(row["metrics_basis"]) for row in part}),
                    "metrics_frozen_model_oos": sorted(
                        {str(row["metrics_frozen_model_oos"]) for row in part}
                    ),
                    "snapshot_first": snapshots[0],
                    "snapshot_last": snapshots[-1],
                },
                ensure_ascii=False,
            )
        )

    print("latest-vs-dated", hashes.get("latest.json") == hashes.get("etf-score-2026-12-08.json"))
    print(
        "latest-5d-vs-dated",
        hashes.get("latest-5d.json") == hashes.get("etf-score-5d-2026-12-08.json"),
    )
    print("files", len(files), "rows", len(rows))


if __name__ == "__main__":
    main()
