"""Offline stock studies share a launcher but pin different upstream ledgers."""

import json
from importlib import import_module
from unittest.mock import Mock

import pytest

from qp.research import study_cli


@pytest.mark.parametrize(
    ("stage", "pins"),
    [
        ("persistence", ()),
        ("rotation", ("leaders", "trades")),
        *[
            (name, ("trades",))
            for name in ("restart", "precursor", "relay", "horizon", "capture", "rebound", "patience", "competition")
        ],
    ],
)
def test_study_cli_preserves_input_order_and_fixed_name(stage, pins, tmp_path, monkeypatch, capsys):
    command = import_module(f"qp.research.{stage}.__main__")
    args = [stage, "--fixed-name"]
    for name in ("dataset", "stocks", "trading", "parent", "out"):
        args.extend([f"--{name}", str(tmp_path / name / "file")])
    for name in ("manifest", "stocks", "trading", "parent", *pins):
        args.extend([f"--{name}-sha256", f"sha-{name}"])
    monkeypatch.setattr("sys.argv", [*args, "--signal-root", "root"])
    monkeypatch.setattr(study_cli.Stocks, "read", Mock(return_value="stocks"))
    monkeypatch.setattr(study_cli, "inputs", Mock(return_value=("market", "source")))
    monkeypatch.setattr(study_cli.Tape, "read", Mock(return_value="tape"))
    study = command.Study(report={"verdict": {"status": "synthetic"}})
    build = Mock(return_value=study)
    writer = Mock(return_value="fixed.json.gz")
    monkeypatch.setattr(command, "build", build)
    monkeypatch.setattr(command, "write_report", writer)

    assert command.main() == 0
    build.assert_called_once_with(
        "tape", "source", "root", tmp_path / "parent/file", "sha-parent", *(f"sha-{p}" for p in pins)
    )
    writer.assert_called_once_with(study, tmp_path / "out/file", True)
    assert json.loads(capsys.readouterr().out) == {
        "report": "fixed.json.gz",
        "status": "synthetic",
        "promotion_allowed": False,
    }
