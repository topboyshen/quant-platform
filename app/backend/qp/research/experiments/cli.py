"""Command line entry point for unified experiment management."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from .errors import ExperimentInputError
from .manager import ExperimentManager


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="qp.research.experiments",
        description="Register immutable experiment plans, archive failures and verify reproductions.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    def add_root(sub: argparse.ArgumentParser) -> None:
        sub.add_argument(
            "--root",
            default=os.environ.get("QP_RESEARCH_EXPERIMENTS_ROOT"),
            help="experiment management root (or QP_RESEARCH_EXPERIMENTS_ROOT)",
        )

    register = subparsers.add_parser("register", help="register an immutable experiment plan")
    add_root(register)
    register.add_argument("--spec", required=True, help="JSON plan specification file")
    register.add_argument("--plan-id", default=None, help="override plan_id from spec")

    run = subparsers.add_parser("run", help="execute a registered plan")
    add_root(run)
    run.add_argument("--plan-id", required=True)
    run.add_argument("--experiment-id", default=None)
    run.add_argument("--dataset", default=None, help="alternate verified path for the same frozen dataset")
    run.add_argument("--code-version-json", default=None)

    reproduce = subparsers.add_parser("reproduce", help="reproduce an existing experiment snapshot")
    add_root(reproduce)
    reproduce.add_argument("--experiment-id", required=True)
    reproduce.add_argument("--new-experiment-id", default=None)
    reproduce.add_argument("--dataset", default=None)
    reproduce.add_argument("--code-version-json", default=None)
    reproduce.add_argument("--allow-code-version-mismatch", action="store_true")

    show = subparsers.add_parser("show", help="show an experiment snapshot")
    add_root(show)
    show.add_argument("--experiment-id", required=True)

    show_plan = subparsers.add_parser("show-plan", help="show a registered plan")
    add_root(show_plan)
    show_plan.add_argument("--plan-id", required=True)

    list_cmd = subparsers.add_parser("list", help="list experiments")
    add_root(list_cmd)
    list_cmd.add_argument("--status", default=None)
    list_cmd.add_argument("--plan-id", default=None)
    list_cmd.add_argument("--tag", default=None)

    plans = subparsers.add_parser("plans", help="list registered plans")
    add_root(plans)

    failures = subparsers.add_parser("failures", help="list archived failed experiments")
    add_root(failures)
    failures.add_argument("--plan-id", default=None)
    failures.add_argument("--tag", default=None)

    verify = subparsers.add_parser("verify", help="verify a plan, experiment or entire inventory")
    add_root(verify)
    target = verify.add_mutually_exclusive_group()
    target.add_argument("--plan-id", default=None)
    target.add_argument("--experiment-id", default=None)
    target.add_argument("--inventory", action="store_true")
    return parser


def _emit(payload: Any) -> bool:
    try:
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
    except Exception:
        return False
    print(encoded)
    return True


def _manager(root: str | None) -> ExperimentManager:
    if not root:
        raise ExperimentInputError("--root or QP_RESEARCH_EXPERIMENTS_ROOT is required")
    return ExperimentManager(Path(root))


def _parse_code_version(raw: str | None) -> dict[str, Any] | None:
    if raw is None:
        return None
    try:
        parsed = json.loads(raw)
    except Exception as exc:
        raise ExperimentInputError(f"invalid --code-version-json: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ExperimentInputError("--code-version-json must decode to an object")
    return parsed


def _resolve_spec_path(value: Any, base: Path) -> Any:
    if not isinstance(value, str) or not value:
        return value
    path = Path(value)
    if path.is_absolute():
        return str(path)
    return str((base / path).resolve())


def _load_spec(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_text(encoding="utf-8")
        spec = json.loads(raw)
    except Exception as exc:
        raise ExperimentInputError(f"invalid plan spec {path}: {exc}") from exc
    if not isinstance(spec, dict):
        raise ExperimentInputError("plan spec must be a JSON object")
    return spec


def _handle_register(manager: ExperimentManager, args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    spec_path = Path(args.spec).resolve()
    spec = _load_spec(spec_path)
    base = spec_path.parent
    plan_id = args.plan_id or spec.get("plan_id")
    if not isinstance(plan_id, str) or not plan_id:
        raise ExperimentInputError("plan_id is required in spec or --plan-id")
    dataset = spec.get("dataset")
    if isinstance(dataset, str):
        dataset = _resolve_spec_path(dataset, base)
    working_dir = spec.get("working_dir")
    if working_dir is not None:
        working_dir = _resolve_spec_path(working_dir, base)
    result = manager.register_plan(
        plan_id=plan_id,
        name=spec.get("name", ""),
        dataset=dataset,
        command=spec.get("command"),
        outputs=spec.get("outputs"),
        parameters=spec.get("parameters", {}),
        hypothesis=spec.get("hypothesis", ""),
        protocol=spec.get("protocol", ""),
        tags=spec.get("tags", []),
        code_version=spec.get("code_version"),
        timeout_seconds=spec.get("timeout_seconds", 600),
        working_dir=working_dir,
    )
    return {"ok": True, "plan": result}, 0


def _handle_run(manager: ExperimentManager, args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    recorded = manager.run_plan(
        args.plan_id,
        experiment_id=args.experiment_id,
        dataset=args.dataset,
        code_version=_parse_code_version(args.code_version_json),
    )
    ok = recorded.get("status") == "succeeded"
    payload: dict[str, Any] = {
        "ok": ok,
        "plan_id": args.plan_id,
        "experiment": recorded,
    }
    if not ok:
        payload["error"] = recorded.get("error")
    return payload, 0 if ok else 1


def _handle_reproduce(manager: ExperimentManager, args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    recorded = manager.reproduce(
        args.experiment_id,
        new_experiment_id=args.new_experiment_id,
        dataset=args.dataset,
        code_version=_parse_code_version(args.code_version_json),
        allow_code_version_mismatch=args.allow_code_version_mismatch,
    )
    ok = bool(recorded.get("reproduction", {}).get("matched"))
    payload: dict[str, Any] = {
        "ok": ok,
        "source_experiment_id": args.experiment_id,
        "experiment": recorded,
        "reproduction": recorded.get("reproduction"),
    }
    if not ok:
        payload["error"] = recorded.get("error")
    return payload, 0 if ok else 1


def _handle_verify(manager: ExperimentManager, args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    if args.plan_id is not None:
        report = manager.verify_plan(args.plan_id)
    elif args.experiment_id is not None:
        report = manager.verify_experiment(args.experiment_id)
    else:
        report = manager.verify_inventory()
    return report, 0 if report.get("ok") else 1


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        manager = _manager(args.root)
        if args.command == "register":
            payload, code = _handle_register(manager, args)
        elif args.command == "run":
            payload, code = _handle_run(manager, args)
        elif args.command == "reproduce":
            payload, code = _handle_reproduce(manager, args)
        elif args.command == "show":
            payload = {"ok": True, "experiment": manager.get_experiment(args.experiment_id)}
            code = 0
        elif args.command == "show-plan":
            payload = {"ok": True, "plan": manager.get_plan(args.plan_id)}
            code = 0
        elif args.command == "list":
            experiments = manager.list_experiments(
                status=args.status,
                plan_id=args.plan_id,
                tag=args.tag,
            )
            payload = {"ok": True, "experiments": experiments, "count": len(experiments)}
            code = 0
        elif args.command == "plans":
            plans = manager.list_plans()
            payload = {"ok": True, "plans": plans, "count": len(plans)}
            code = 0
        elif args.command == "failures":
            failures = manager.list_failures(plan_id=args.plan_id, tag=args.tag)
            payload = {"ok": True, "failures": failures, "count": len(failures)}
            code = 0
        elif args.command == "verify":
            payload, code = _handle_verify(manager, args)
        else:
            raise ExperimentInputError(f"unknown command: {args.command}")
    except Exception as exc:
        _emit({"ok": False, "error": str(exc), "error_type": type(exc).__name__})
        return 1
    if not _emit(payload):
        _emit(
            {
                "ok": False,
                "error": "result is not strict JSON serializable",
                "error_type": "SerializationError",
            }
        )
        return 1
    return code


if __name__ == "__main__":
    sys.exit(main())
