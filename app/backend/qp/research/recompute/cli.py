"""Command line entry point for full historical recomputation."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from qp.research.freeze import ExperimentStore
from qp.research.freeze.errors import FreezeError
from qp.research.validation.common import ValidationError, as_dataset

from .archive import compare_archived_results
from .common import recompute_code_version, write_recompute_result
from .errors import RecomputeError
from .runner import PHASES, run_historical_recomputation


def _experiment_result_rows(report: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    results = report.get("results", {})
    phase3 = results.get("phase3")
    if isinstance(phase3, dict):
        summary = phase3.get("full_sample", {}).get("h20", {})
        classification = phase3.get("classification") or {}
        rows.append(
            {
                "record_type": "summary",
                "phase": "phase3",
                "metric": "classification",
                "text_value": str(classification.get("final")),
                "numeric_value": summary.get("mean_excess"),
                "status": classification.get("reason"),
            }
        )
    phase4 = results.get("phase4")
    if isinstance(phase4, dict):
        for name, candidate in sorted((phase4.get("candidates") or {}).items()):
            primary = (candidate or {}).get("primary") or {}
            rows.append(
                {
                    "record_type": "summary",
                    "phase": "phase4",
                    "metric": f"candidate_{name}",
                    "text_value": "worth_v2" if candidate.get("worth_v2_hypothesis") else "not_worth_v2",
                    "numeric_value": primary.get("mean_net"),
                    "status": "holm_reject" if (candidate.get("holm") or {}).get("reject") else "holm_not_rejected",
                }
            )
    phase5 = results.get("phase5")
    if isinstance(phase5, dict):
        for name, portfolio in sorted((phase5.get("portfolios") or {}).items()):
            metrics = (portfolio or {}).get("metrics") or {}
            rows.append(
                {
                    "record_type": "summary",
                    "phase": "phase5",
                    "metric": f"portfolio_{name}",
                    "text_value": str(portfolio.get("return_status")),
                    "numeric_value": metrics.get("total_return"),
                    "status": str(portfolio.get("return_status")),
                }
            )
    return rows


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Historical full research recomputation")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="Recompute full historical research results from a frozen dataset")
    run.add_argument("--dataset", type=Path, required=True)
    run.add_argument("--out", type=Path, required=True)
    run.add_argument("--phases", default=",".join(PHASES))
    run.add_argument("--verification-dir", type=Path, default=None)
    run.add_argument("--experiments-root", type=Path, default=None)
    run.add_argument("--experiment-id", default=None)
    run.add_argument("--archive-phase3", type=Path, default=None)
    run.add_argument("--archive-phase4", type=Path, default=None)
    run.add_argument("--archive-phase5", type=Path, default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    phases = tuple(part.strip() for part in str(args.phases).split(",") if part.strip())
    store = ExperimentStore(args.experiments_root) if args.experiments_root is not None else None
    command = [
        "python",
        "-m",
        "qp.research.recompute",
        "run",
        "--dataset",
        str(args.dataset),
        "--out",
        str(args.out),
        "--phases",
        str(args.phases),
    ]
    for flag, value in (
        ("--verification-dir", args.verification_dir),
        ("--experiments-root", args.experiments_root),
        ("--experiment-id", args.experiment_id),
        ("--archive-phase3", args.archive_phase3),
        ("--archive-phase4", args.archive_phase4),
        ("--archive-phase5", args.archive_phase5),
    ):
        if value is not None:
            command.extend([flag, str(value)])
    handle = None
    try:
        if args.out.exists() or args.out.is_symlink():
            raise FileExistsError(f"refusing to overwrite existing result: {args.out}")
        if args.experiment_id is not None:
            experiment_id = str(args.experiment_id)
            if not experiment_id or "/" in experiment_id or "\\" in experiment_id or experiment_id in {".", ".."}:
                raise ValueError(f"invalid experiment_id: {experiment_id!r}")
        handle = as_dataset(args.dataset)
        report = run_historical_recomputation(
            handle,
            phases=phases,
            verification_dir=args.verification_dir,
        )
        if any((args.archive_phase3, args.archive_phase4, args.archive_phase5)):
            report["archive_comparison"] = compare_archived_results(
                report,
                phase3_path=args.archive_phase3,
                phase4_path=args.archive_phase4,
                phase5_path=args.archive_phase5,
            )
        write_recompute_result(report, args.out)
        if store is not None:
            artifacts: dict[str, Path] = {"result.json": args.out}
            if args.verification_dir is not None:
                for name in (
                    "c3-reconciliation.json",
                    "c13-reconciliation.json",
                    "phase4-reconciliation.json",
                    "phase3-reconciliation.json",
                ):
                    candidate = args.verification_dir / name
                    if candidate.is_file():
                        artifacts[name] = candidate
            store.record(
                experiment_id=args.experiment_id,
                name="historical-full-recompute",
                dataset=handle,
                status="succeeded",
                command=command,
                parameters=report["parameters"],
                code_version=report["code_version"],
                results=_experiment_result_rows(report),
                artifacts=artifacts,
            )
    except (RecomputeError, ValidationError, FreezeError, FileExistsError, OSError, ValueError, KeyError) as exc:
        if store is not None and handle is not None and args.experiment_id:
            target = store.experiments_dir / args.experiment_id
            if not target.exists():
                try:
                    store.record(
                        experiment_id=args.experiment_id,
                        name="historical-full-recompute",
                        dataset=handle,
                        status="failed",
                        command=command,
                        parameters={"phases": list(phases)},
                        code_version=recompute_code_version(),
                        error=str(exc),
                    )
                except Exception:
                    pass
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    summary = {
        "ok": True,
        "out": str(args.out),
        "phases": list(phases),
        "verification": {case: report["verification"][case]["summary"] for case in ("c3", "c13", "phase4", "phase3")},
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
