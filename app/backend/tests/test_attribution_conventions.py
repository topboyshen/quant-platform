"""Attribution historical cutoff and net/excess significance convention tests."""

from __future__ import annotations

import contextlib
import json

from test_m16_attribution import _row
from test_signal_data_quality import DAY, EXIT, ONE, _at, _batch, _revise
from test_signal_data_quality import db as db

import qp.api.main  # noqa: F401
from qp.api.chain import chain_attribution
from qp.cli import main
from qp.jobs import signals
from qp.signals import attribution


def test_cli_and_api_honor_historical_as_of_cutoff(db, monkeypatch, capsys):
    run = _batch(db)
    _revise(db, run, revision=2, collected=_at(EXIT, 16))
    _revise(db, run, revision=3, collected=_at(EXIT + ONE, 16), invalid=True)
    db.flush()

    historical = attribution.report(
        db,
        horizon=20,
        start=DAY,
        end=DAY,
        group_by="eligibility",
        as_of=EXIT,
    )
    assert historical["overall"]["n"] == 1
    assert historical["as_of"] == EXIT.isoformat()
    assert historical["end"] == DAY.isoformat()
    current = attribution.report(db, horizon=20, start=DAY, end=DAY, group_by="eligibility")
    assert current["overall"]["n"] == 0

    capped = attribution.report(
        db,
        horizon=20,
        start=DAY,
        end=EXIT + ONE,
        group_by="eligibility",
        as_of=EXIT,
    )
    assert capped["end"] == EXIT.isoformat()
    assert capped["overall"]["n"] == 1

    api = chain_attribution(
        horizon=20,
        start=DAY,
        end=DAY,
        group_by="eligibility",
        as_of=EXIT,
        db=db,
    )
    assert api["overall"]["n"] == 1
    assert api["as_of"] == EXIT.isoformat()
    assert api["end"] == DAY.isoformat()

    monkeypatch.setattr("qp.db.session_scope", lambda: contextlib.nullcontext(db))
    args = [
        "chain",
        "attribution",
        "--horizon",
        "20",
        "--start",
        DAY.isoformat(),
        "--end",
        DAY.isoformat(),
        "--group-by",
        "eligibility",
    ]
    assert main([*args, "--as-of", EXIT.isoformat()]) == 0
    cli_historical = json.loads(capsys.readouterr().out)
    assert cli_historical["overall"]["n"] == 1
    assert cli_historical["as_of"] == EXIT.isoformat()
    assert cli_historical["end"] == DAY.isoformat()

    assert main(args) == 0
    cli_current = json.loads(capsys.readouterr().out)
    assert cli_current["overall"]["n"] == 0
    assert cli_current["as_of"] != EXIT.isoformat()


def _rows_for(net_values, excess_values):
    rows = []
    for offset, (net, excess) in enumerate(zip(net_values, excess_values, strict=True)):
        entry = DAY + 60 * ONE + offset * ONE
        rows.append(
            _row(
                trade_date=entry - ONE,
                entry_date=entry,
                exit_date=entry + 20 * ONE,
                net_return=net,
                excess_return=excess,
                benchmark_return=net - excess,
                signal_types=["trend"],
            )
        )
    return rows


def test_significance_keeps_net_and_excess_crossing_flags_separate():
    net_crosses = [0.001] * 31 + [0.032]
    excess_excludes = [0.02] * 32
    report = attribution.build_report(
        _rows_for(net_crosses, excess_excludes),
        horizon=20,
        as_of=DAY + 60 * ONE + 32 * ONE + 25 * ONE,
    )
    for role in ("executable", "eligible"):
        block = report["significance"][role]
        assert "crosses_zero" not in block
        assert block["net_crosses_zero"] is True
        assert block["excess_crosses_zero"] is False
        assert block["net"]["crosses_zero"] is True
        assert block["excess"]["crosses_zero"] is False
    assert [warning["code"] for warning in report["warnings"]] == [
        "executable_net_ci_crosses_zero",
        "eligible_net_ci_crosses_zero",
    ]
    text = signals._attribution_text(report)
    sig_lines = [line for line in text.splitlines() if "显著性：" in line]
    assert len(sig_lines) == 2
    for line in sig_lines:
        before_excess, marker, after_excess = line.partition("；平均超额")
        assert marker
        assert "区间跨 0，不能判定为正" in before_excess
        assert "区间跨 0，不能判定为正" not in after_excess
    rendered = attribution.markdown(report)
    assert "获准记录净收益 95% CI" in rendered
    assert "获准记录超额 95% CI" in rendered

    net_excludes = [0.02] * 32
    excess_crosses = [0.001] * 31 + [0.032]
    report2 = attribution.build_report(
        _rows_for(net_excludes, excess_crosses),
        horizon=20,
        as_of=DAY + 60 * ONE + 32 * ONE + 25 * ONE,
    )
    for role in ("executable", "eligible"):
        block = report2["significance"][role]
        assert block["net_crosses_zero"] is False
        assert block["excess_crosses_zero"] is True
    assert [warning["code"] for warning in report2["warnings"]] == [
        "executable_ci_crosses_zero",
        "eligible_ci_crosses_zero",
    ]
    text2 = signals._attribution_text(report2)
    for line in (line for line in text2.splitlines() if "显著性：" in line):
        before_excess, marker, after_excess = line.partition("；平均超额")
        assert marker
        assert "区间跨 0，不能判定为正" not in before_excess
        assert "区间跨 0，不能判定为正" in after_excess
