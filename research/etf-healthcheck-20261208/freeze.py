#!/usr/bin/env python3
"""Freeze the input hashes, test interval, and rules before opening returns."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path("/home/quant/quant-runs/etf-healthcheck-20261208")
ARCHIVE = ROOT / "inputs" / "etf-score"
SCORER = ROOT / "inputs" / "qp-score"
OUT = ROOT / "results"
TRAIN = Path("/home/quant/quant-runs/etf-training-20261124")


def sha256(path: Path) -> str:
    return hashlib.file_digest(path.open("rb"), "sha256").hexdigest()


def main() -> None:
    archive_hashes = json.loads((OUT / "archive_files_sha256.json").read_text())
    holding = json.loads((OUT / "holding_inventory.json").read_text())
    rules = {
        "version": "etf-healthcheck-20261208-v1",
        "status": "frozen_before_returns",
        "universe": {
            "source": "archived daily score payloads, scores[].eligible == true",
            "observed_eligible": "40/40 on every archived date",
            "fixed_pool": "fixed_40_current_pool",
            "score_use": "as archived; no recomputation, no re-ranking",
        },
        "archive": {
            "first_date": "2026-11-16",
            "last_date": "2026-12-08",
            "dates_per_horizon": 16,
            "missing_trading_dates": ["2026-12-02"],
            "excluded": [
                "latest.json / latest-5d.json (duplicates of 2026-12-08)",
                "research.etf_score_run id=1 at 2026-11-13 (pre-archive pilot, model_version qp-etf-lgbm20-v1, no 5d counterpart)",
            ],
            "known_event": "2026-12-02 missing and 2026-12-03 score regenerated after the 510050 corporate-action master rebuild (documented in app/deploy/ETF-510050-RECOVERY-2026-12-03.md)",
        },
        "oos_interval": {
            "training_label_end": {"5d": "2025-12-30", "20d": "2026-01-23"},
            "training_clean_start": {"5d": "2025-12-31", "20d": "2026-01-26"},
            "model_selection_cutoff": "2026-11-13",
            "selection_clean_start": "2026-11-16",
            "effective_test_start": "2026-11-16",
            "effective_test_end": "2026-12-08",
            "note": "The archive begins on the first trading session after the documented selection cutoff; it is the frozen-model forward interval.",
        },
        "holding_period": {
            "entry": "first trading session after the score date, at adjusted open",
            "exit": "H-th trading session counting the entry session as 1, at adjusted close",
            "h": {"5d": 5, "20d": 20},
            "calendar": "/opt/qp-score/trading-calendar.tsv (sha256 810f0686682237d1a48638f775eef9111bb268c44b1018907ae71a9ce358427a)",
            "complete": "all eligible ETFs have adjusted open at entry and adjusted close at exit, and exit <= 2026-12-08",
        },
        "rank_ic": {
            "method": "Spearman rank correlation between the archived score and the gross adjusted open-to-close total return over the holding period",
            "sampling": "fixed start at 2026-11-16; next sample every H trading sessions; non-overlapping",
            "primary_estimate": "mean of per-period ICs",
            "uncertainty": "95% percentile bootstrap over periods, 10,000 draws, seed 20261208",
            "positive_means": "higher score tended to earn a higher subsequent holding-period return",
        },
        "portfolio": {
            "high_group": "top 20% of eligible ETFs by archived score, equal weight",
            "top_n": "ceil(0.20 * n_eligible); with 40 eligible this is 8",
            "baseline": "all eligible ETFs that day, equal weight",
            "notional": 1000000.0,
            "lot": 100,
            "entry_fill": "adjusted open * (1 + slippage)",
            "exit_fill": "adjusted close * (1 - slippage)",
            "unfilled_entry": "budget stays in cash",
            "unsellable_exit": "position retained and marked at adjusted close; no sale fee",
            "net_return": "final portfolio value / initial notional - 1",
            "net_excess": "high-group net return - baseline net return",
        },
        "costs": {
            "primary": {
                "commission_rate": 0.0003,
                "min_commission": 5.0,
                "slippage_rate": 0.0005,
                "stamp_duty_rate": 0.0,
                "basis": "app/backend/qp/signals/outcome_core.py OutcomeSettings; ETF stamp duty 0",
            },
            "double": {
                "commission_rate": 0.0006,
                "min_commission": 10.0,
                "slippage_rate": 0.0010,
                "stamp_duty_rate": 0.0,
            },
            "reporting": "buy amount, sell amount, buy fee, sell fee, slippage cost, cash left, retained value, per period",
        },
        "thresholds": {
            "min_eligible_per_rebalance": 10,
            "min_complete_nonoverlapping_periods": 12,
            "direction_rule": "if complete non-overlapping periods < 12, conclusion is 不足以判断; if the 95% interval crosses zero, conclusion is 不足以判断",
            "locked_before_returns": True,
        },
        "quarterly": {
            "definition": "natural calendar quarter of the score date",
            "report": "mean rank IC and mean net excess per quarter",
        },
        "inventory_counts": {
            "5d": {
                "daily_complete": holding["horizons"]["5d"]["daily_complete"],
                "fixed_nonoverlapping_complete": holding["horizons"]["5d"]["fixed_complete"],
                "fixed_schedule": holding["horizons"]["5d"]["fixed_schedule"],
            },
            "20d": {
                "daily_complete": holding["horizons"]["20d"]["daily_complete"],
                "fixed_nonoverlapping_complete": holding["horizons"]["20d"]["fixed_complete"],
                "fixed_schedule": holding["horizons"]["20d"]["fixed_schedule"],
            },
        },
    }
    rules_path = OUT / "frozen_rules.json"
    rules_path.write_text(json.dumps(rules, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    inputs = {
        "archive_files": archive_hashes,
        "scorer": {
            path.name: sha256(path)
            for path in sorted(SCORER.iterdir())
            if path.is_file()
        },
        "master_snapshot": {
            "path": "production /var/lib/qp-score/etf_master.sqlite",
            "sha256": sha256(ROOT / "inputs" / "etf_master.sqlite"),
        },
        "training_snapshot": {
            "path": str(TRAIN / "inputs" / "etf_master.sqlite"),
            "sha256": sha256(TRAIN / "inputs" / "etf_master.sqlite"),
        },
        "verification": {
            "path": str(TRAIN / "results" / "verification.json"),
            "sha256": sha256(TRAIN / "results" / "verification.json"),
        },
        "research_results": {
            "path": str(TRAIN / "results" / "research-results.json"),
            "sha256": sha256(TRAIN / "results" / "research-results.json"),
        },
    }
    manifest = {
        "version": rules["version"],
        "rules_file": "frozen_rules.json",
        "rules_sha256": sha256(rules_path),
        "inputs": inputs,
    }
    (OUT / "frozen_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({"rules_sha256": manifest["rules_sha256"], "master": inputs["master_snapshot"], "files": len(archive_hashes)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
