"""Command line entry point for independent statistical validation."""

from __future__ import annotations

import argparse
import json
import os
import uuid
from pathlib import Path
from typing import Any

from qp.research.freeze import ExperimentStore
from qp.research.freeze.errors import FreezeError
from qp.research.validation.common import ValidationError

from .common import STATISTICS_FORMAT, STATISTICS_SCHEMA_VERSION, statistics_code_version, write_statistics_report
from .errors import StatisticsError
from .runner import run_statistical_validation


def _experiment_result_rows(report: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    candidates = report.get("results", {}).get("phase4_candidates", {}).get("candidates", {})
    for name, entry in sorted(candidates.items()):
        rows.append(
            {
                "record_type": "summary",
                "domain": "statistical_validation",
                "metric": f"candidate_{name}",
                "numeric_value": entry.get("full_sample", {})
                .get("primary", {})
                .get("permutation", {})
                .get("p_two_sided"),
                "text_value": report.get("summary", {}).get("candidates", {}).get(name, {}).get("confirmation_status"),
                "status": "measured",
            }
        )
    portfolios = report.get("summary", {}).get("portfolios", {})
    for name, entry in sorted(portfolios.items()):
        rows.append(
            {
                "record_type": "summary",
                "domain": "statistical_validation",
                "metric": f"portfolio_{name}",
                "numeric_value": entry.get("period_mean"),
                "text_value": "period_available" if entry.get("period_returns_available") else "period_unavailable",
                "status": "measured",
            }
        )
    rows.append(
        {
            "record_type": "summary",
            "domain": "statistical_validation",
            "metric": "phase4_full_replication_ok",
            "numeric_value": None,
            "text_value": str(report.get("summary", {}).get("phase4_full_replication_ok")),
            "status": "verified",
        }
    )
    return rows


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Independent statistical validation")
    sub = parser.add_subparsers(dest="command", required=True)
    validate = sub.add_parser("validate", help="Validate verified recomputation statistics and rolling/OOS stability")
    validate.add_argument("--dataset", type=Path, required=True)
    validate.add_argument("--recompute-report", type=Path, required=True)
    validate.add_argument("--out", type=Path, required=True)
    validate.add_argument("--experiments-root", type=Path, default=None)
    validate.add_argument("--experiment-id", default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    store = ExperimentStore(args.experiments_root) if args.experiments_root is not None else None
    command = [
        "python",
        "-m",
        "qp.research.statistics",
        "validate",
        "--dataset",
        str(args.dataset),
        "--recompute-report",
        str(args.recompute_report),
        "--out",
        str(args.out),
    ]
    for flag, value in (
        ("--experiments-root", args.experiments_root),
        ("--experiment-id", args.experiment_id),
    ):
        if value is not None:
            command.extend([flag, str(value)])
    handle = None
    try:
        if args.out.exists() or args.out.is_symlink():
            raise FileExistsError(f"refusing to overwrite existing statistics report: {args.out}")
        if args.experiment_id is not None:
            experiment_id = str(args.experiment_id)
            if (
                not experiment_id
                or "/" in experiment_id
                or "\\" in experiment_id
                or experiment_id in {".", ".."}
                or any(ord(char) < 32 for char in experiment_id)
            ):
                raise ValueError(f"invalid experiment_id: {experiment_id!r}")
            if store is not None and (store.experiments_dir / experiment_id).exists():
                raise FileExistsError(f"refusing to overwrite existing experiment snapshot: {experiment_id}")
        handle = args.dataset
        report_data = json.loads(args.recompute_report.read_text(encoding="utf-8"))
        report = run_statistical_validation(
            args.dataset,
            report_data,
            recompute_report_path=args.recompute_report,
        )
        if store is None:
            write_statistics_report(report, args.out)
        else:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            temporary = args.out.parent / f".{args.out.name}.tmp-{uuid.uuid4().hex}"
            try:
                write_statistics_report(report, temporary)
                store.record(
                    experiment_id=args.experiment_id,
                    name="independent-statistical-validation",
                    dataset=args.dataset,
                    status="succeeded",
                    command=command,
                    parameters=report["parameters"],
                    code_version=report["code_version"],
                    results=_experiment_result_rows(report),
                    artifacts={"statistics-report.json": temporary},
                )
                if args.out.exists() or args.out.is_symlink():
                    raise FileExistsError(f"refusing to overwrite existing statistics report: {args.out}")
                os.replace(temporary, args.out)
            except Exception:
                try:
                    temporary.unlink()
                except OSError:
                    pass
                raise
    except (
        StatisticsError,
        ValidationError,
        FreezeError,
        FileExistsError,
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
    ) as exc:
        if store is not None and handle is not None and args.experiment_id:
            target = store.experiments_dir / args.experiment_id
            if not target.exists():
                try:
                    store.record(
                        experiment_id=args.experiment_id,
                        name="independent-statistical-validation",
                        dataset=handle,
                        status="failed",
                        command=command,
                        parameters={},
                        code_version=statistics_code_version(),
                        error=str(exc),
                    )
                except Exception:
                    pass
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    summary = {
        "ok": True,
        "out": str(args.out),
        "format": STATISTICS_FORMAT,
        "schema_version": STATISTICS_SCHEMA_VERSION,
        "summary": {
            "phase4_full_replication_ok": report["summary"]["phase4_full_replication_ok"],
            "phase3_t20_cross_check_ok": report["summary"]["phase3_t20_cross_check_ok"],
            "phase5_yearly_consistency_ok": report["summary"]["phase5_yearly_consistency_ok"],
            "promotion_allowed": report["summary"]["promotion_allowed"],
        },
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
