"""Command line entry point for full historical recomputation."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from qp.research.freeze import ExperimentStore
from qp.research.freeze.errors import FreezeError
from qp.research.validation.common import as_dataset

from .archive import compare_archived_results
from .common import recompute_code_version, write_recompute_result
from .errors import RecomputeError
from .runner import PHASES, run_historical_recomputation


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
    ]
    handle = None
    try:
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
                for name in ("c3-reconciliation.json", "c13-reconciliation.json"):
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
                artifacts=artifacts,
            )
    except (RecomputeError, FreezeError, FileExistsError, OSError, ValueError, KeyError) as exc:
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
        "verification": {case: report["verification"][case]["summary"] for case in ("c3", "c13")},
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
