"""ETF master corporate-action rehearsal: read-only, idempotent, 510050 regression."""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from qp.models.research import EtfScore, EtfScoreRun
from qp.research.etf_master_rehearsal import (
    MasterRehearsalError,
    build_plan,
    markdown,
    read_master,
    rehearse,
)

FIXTURE = Path(__file__).parent / "fixtures" / "etf_master" / "510050-recovered-20261202.json"
POST_EVENT = dt.date(2026, 12, 2)


def sample() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def write_master(
    path: Path,
    *,
    bars: list[dict],
    actions: list[dict],
    factors: list[dict],
    meta: dict[str, str] | None = None,
) -> Path:
    """Create a minimal master with the production table shapes."""

    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    try:
        connection.executescript(
            """
            CREATE TABLE bar(
                code text, date text, open real, high real, low real, close real,
                volume real, amount real, source text, primary key(code, date)
            );
            CREATE TABLE adjust_factor(
                code text, date text, split_factor real, adj_close real, adj_open real,
                adj_high real, adj_low real, total_return_factor real, method text,
                primary key(code, date)
            );
            CREATE TABLE corporate_action(
                code text, ex_date text, type text, price_ratio real, dividend real,
                cumulative_delta real, source text, confidence text,
                primary key(code, ex_date, type)
            );
            CREATE TABLE meta(key text primary key, value text);
            """
        )
        for bar in bars:
            close = float(bar["close"])
            connection.execute(
                "INSERT INTO bar VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    bar["code"],
                    bar["date"],
                    float(bar.get("open", close)),
                    float(bar.get("high", close)),
                    float(bar.get("low", close)),
                    close,
                    None,
                    None,
                    bar.get("source", "fixture"),
                ),
            )
        for action in actions:
            connection.execute(
                "INSERT INTO corporate_action VALUES (?,?,?,?,?,?,?,?)",
                (
                    action["code"],
                    action["ex_date"],
                    action["type"],
                    action.get("price_ratio"),
                    action.get("dividend"),
                    action.get("cumulative_delta"),
                    action.get("source"),
                    action.get("confidence"),
                ),
            )
        closes = {(bar["code"], bar["date"]): float(bar["close"]) for bar in bars}
        for factor in factors:
            code = factor["code"]
            day = factor["date"]
            value = float(factor["total_return_factor"])
            close = closes.get((code, day), 0.0)
            connection.execute(
                "INSERT INTO adjust_factor VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    code,
                    day,
                    float(factor.get("split_factor", 1.0)),
                    float(factor.get("adj_close", close * value)),
                    float(factor.get("adj_open", close * value)),
                    float(factor.get("adj_high", close * value)),
                    float(factor.get("adj_low", close * value)),
                    value,
                    factor.get("method", "fixture"),
                ),
            )
        for key, value in (meta or {}).items():
            connection.execute("INSERT INTO meta VALUES (?,?)", (key, value))
        connection.commit()
    finally:
        connection.close()
    return path


def sample_master(
    tmp_path: Path,
    *,
    recovered: bool,
    drop_last_factor: bool = False,
    future_event: bool = False,
) -> Path:
    data = sample()
    bars = [{"code": data["code"], **bar} for bar in data["bars"]]
    if not future_event:
        actions = [dict(action, code=data["code"]) for action in data["actions"]]
    else:
        actions = [dict(action, code=data["code"]) for action in data["actions"][:1]]
        actions.append(
            {
                "code": data["code"],
                "ex_date": "2026-12-07",
                "type": "dividend",
                "dividend": 0.01,
                "source": "fixture_future",
                "confidence": "fixture",
            }
        )
    factors = []
    for bar in bars:
        day = dt.date.fromisoformat(bar["date"])
        if recovered and day >= POST_EVENT:
            value = data["post_event_factor"]
        else:
            value = data["pre_event_factor"]
        if drop_last_factor and day == dt.date(2026, 12, 4):
            continue
        factors.append(
            {
                "code": data["code"],
                "date": bar["date"],
                "total_return_factor": value,
                "method": "sse_dividend_rebuild" if day >= POST_EVENT else "fixture",
            }
        )
    return write_master(
        tmp_path / "etf_master.sqlite",
        bars=bars,
        actions=actions,
        factors=factors,
        meta={"snapshot_id": '"fixture-510050"', "codes": '"1"'},
    )


def test_future_action_is_pending_without_changes(tmp_path):
    path = sample_master(tmp_path, recovered=False, future_event=True)
    before = path.read_bytes()

    report = rehearse(path)

    assert report["verdict"] == "READY"
    assert report["read_only"] is True
    assert report["master"]["sha256"] == report["master"]["sha256_after"]
    assert report["master"]["unchanged"] is True
    assert path.read_bytes() == before
    assert report["changes"] == {
        "total": 0,
        "updated": 0,
        "inserted": 0,
        "earliest": None,
        "latest": None,
    }
    assert report["master"]["pending_actions"] == [
        {
            "code": "510050",
            "ex_date": "2026-12-07",
            "type": "dividend",
            "reason": "future_action_has_no_bar_yet",
        }
    ]


def test_510050_unapplied_event_updates_from_ex_date(tmp_path):
    path = sample_master(tmp_path, recovered=False)
    before = path.read_bytes()

    report = rehearse(path)

    assert report["verdict"] == "READY"
    assert report["recompute_from"] == "2026-12-02"
    assert report["recompute_through"] == "2026-12-04"
    assert report["changes"] == {
        "total": 3,
        "updated": 3,
        "inserted": 0,
        "earliest": "2026-12-02",
        "latest": "2026-12-04",
    }
    code = report["codes"][0]
    assert code["code"] == "510050"
    assert code["recompute_from"] == "2026-12-02"
    assert "unapplied_action:dividend" in code["reasons"]
    updates = {row["date"]: row for row in code["updates"]}
    assert set(updates) == {"2026-12-02", "2026-12-03", "2026-12-04"}
    for row in updates.values():
        assert row["total_return_factor"] == pytest.approx(sample()["post_event_factor"], abs=1e-12)
        assert row["old_total_return_factor"] == pytest.approx(sample()["pre_event_factor"], abs=1e-12)
    actions = {row["ex_date"]: row for row in code["actions"]}
    assert actions["2026-11-27"]["applied"] is True
    assert actions["2026-12-02"]["applied"] is False
    assert report["checks"]["incremental_matches_full_rebuild"] is True
    assert report["checks"]["repeated_run_no_new_changes"] is True
    assert report["checks"]["master_unchanged"] is True
    assert report["checks"]["errors"] == []
    assert path.read_bytes() == before


def test_510050_recovered_master_is_not_double_counted(tmp_path):
    path = sample_master(tmp_path, recovered=True)
    before = path.read_bytes()

    report = rehearse(path)

    assert report["verdict"] == "READY"
    assert report["changes"]["total"] == 0
    code = report["codes"][0]
    assert code["recompute_from"] is None
    assert code["updates"] == [] and code["inserts"] == []
    assert all(row["applied"] for row in code["actions"])
    assert "510050@2026-12-02:dividend" in report["checks"]["already_applied_actions"]
    assert report["checks"]["double_count_guard"] is True
    assert report["checks"]["repeated_run_no_new_changes"] is True
    assert path.read_bytes() == before

    # A new bar after an already-applied event carries the factor forward; the
    # dividend is not applied a second time.
    new_bar_path = sample_master(tmp_path / "new-bar", recovered=True, drop_last_factor=True)
    new_bar_report = rehearse(new_bar_path)
    assert new_bar_report["changes"]["inserted"] == 1
    assert new_bar_report["changes"]["updated"] == 0
    code = new_bar_report["codes"][0]
    assert code["recompute_from"] == "2026-12-04"
    assert code["reasons"] == ["missing_factor_row"]
    assert code["inserts"][0]["total_return_factor"] == pytest.approx(sample()["post_event_factor"], abs=1e-12)
    assert new_bar_report["checks"]["double_count_guard"] is True


def test_plan_is_deterministic(tmp_path):
    path = sample_master(tmp_path, recovered=False)
    first = build_plan(read_master(path))
    second = build_plan(read_master(path))
    assert first["plan_sha256"] == second["plan_sha256"]
    assert first["changes"] == second["changes"]


def test_split_uses_previous_close_and_dividend_uses_ex_date_close(tmp_path):
    bars = [
        {"code": "159901", "date": "2026-01-05", "close": 100.0},
        {"code": "159901", "date": "2026-01-06", "close": 50.0},
        {"code": "159901", "date": "2026-01-07", "close": 49.0},
        {"code": "159901", "date": "2026-01-08", "close": 48.0},
        {"code": "159901", "date": "2026-01-09", "close": 48.0},
    ]
    actions = [
        {
            "code": "159901",
            "ex_date": "2026-01-06",
            "type": "split_or_conversion",
            "price_ratio": 1.999999,
            "source": "fixture",
        },
        {
            "code": "159901",
            "ex_date": "2026-01-08",
            "type": "dividend",
            "dividend": 1.0,
            "source": "fixture",
        },
    ]
    factors = [
        {"code": "159901", "date": "2026-01-05", "total_return_factor": 1.0},
        {"code": "159901", "date": "2026-01-06", "total_return_factor": 2.0},
    ]
    path = write_master(tmp_path / "split.sqlite", bars=bars, actions=actions, factors=factors)

    report = rehearse(path)

    assert report["verdict"] == "READY"
    code = report["codes"][0]
    assert code["recompute_from"] == "2026-01-07"
    inserts = {row["date"]: row for row in code["inserts"]}
    assert set(inserts) == {"2026-01-07", "2026-01-08", "2026-01-09"}
    assert inserts["2026-01-07"]["total_return_factor"] == pytest.approx(2.0)
    assert inserts["2026-01-08"]["total_return_factor"] == pytest.approx(2.0 * 49.0 / 48.0)
    assert inserts["2026-01-09"]["total_return_factor"] == pytest.approx(2.0 * 49.0 / 48.0)
    actions = {row["ex_date"]: row for row in code["actions"]}
    assert actions["2026-01-06"]["applied"] is True
    assert actions["2026-01-06"]["expected_factor"] == pytest.approx(2.0)
    assert actions["2026-01-08"]["applied"] is False
    assert report["checks"]["incremental_matches_full_rebuild"] is True
    assert code["prefix_max_full_diff"] == 0.0
    assert code["max_incremental_vs_full_diff"] == 0.0


def test_invalid_master_inputs_are_rejected(tmp_path):
    with pytest.raises(MasterRehearsalError, match="master_not_found"):
        read_master(tmp_path / "missing.sqlite")

    bars = [{"code": "510050", "date": "2026-12-01", "close": 2.965}]
    factors = [{"code": "510050", "date": "2026-12-01", "total_return_factor": 1.0}]
    bad_action = [
        {
            "code": "510050",
            "ex_date": "2026-11-28",
            "type": "dividend",
            "dividend": 0.01,
        }
    ]
    path = write_master(tmp_path / "bad-action.sqlite", bars=bars, actions=bad_action, factors=factors)
    with pytest.raises(MasterRehearsalError, match="action_without_bar"):
        read_master(path)

    unknown = [{"code": "510050", "ex_date": "2026-12-01", "type": "merger", "price_ratio": 1.0}]
    path = write_master(tmp_path / "unknown.sqlite", bars=bars, actions=unknown, factors=factors)
    with pytest.raises(MasterRehearsalError, match="unknown_action_type"):
        read_master(path)

    stray_factor = factors + [{"code": "510050", "date": "2026-11-30", "total_return_factor": 1.0}]
    path = write_master(tmp_path / "stray.sqlite", bars=bars, actions=[], factors=stray_factor)
    with pytest.raises(MasterRehearsalError, match="factor_without_bar"):
        read_master(path)

    action_only = [{"code": "159901", "ex_date": "2026-12-01", "type": "dividend", "dividend": 0.01}]
    path = write_master(tmp_path / "action-only.sqlite", bars=bars, actions=action_only, factors=factors)
    with pytest.raises(MasterRehearsalError, match="action_without_bars"):
        read_master(path)


def test_master_schema_and_values_are_rejected(tmp_path):
    empty = tmp_path / "empty.sqlite"
    with sqlite3.connect(empty) as connection:
        connection.execute("CREATE TABLE bar(code text)")
    with pytest.raises(MasterRehearsalError, match="missing_tables"):
        read_master(empty)

    no_bars = write_master(tmp_path / "no-bars.sqlite", bars=[], actions=[], factors=[])
    with pytest.raises(MasterRehearsalError, match="master_has_no_bars"):
        read_master(no_bars)

    bars = [{"code": "510050", "date": "2026-12-01", "close": 2.965}]
    bad_dividend = [{"code": "510050", "ex_date": "2026-12-01", "type": "dividend", "dividend": None}]
    path = write_master(tmp_path / "bad-dividend.sqlite", bars=bars, actions=bad_dividend, factors=[])
    with pytest.raises(MasterRehearsalError, match="bad_dividend"):
        read_master(path)

    bad_split = [
        {
            "code": "510050",
            "ex_date": "2026-12-01",
            "type": "split_or_conversion",
            "price_ratio": 0,
            "dividend": 0,
        }
    ]
    path = write_master(tmp_path / "bad-split.sqlite", bars=bars, actions=bad_split, factors=[])
    with pytest.raises(MasterRehearsalError, match="bad_price_ratio"):
        read_master(path)

    factors = [{"code": "510050", "date": "2026-12-01", "total_return_factor": 0}]
    path = write_master(tmp_path / "bad-factor.sqlite", bars=bars, actions=[], factors=factors)
    with pytest.raises(MasterRehearsalError, match="bad_adjust_factor"):
        read_master(path)

    bad_date = [{"code": "510050", "date": "not-a-date", "close": 2.965}]
    path = write_master(tmp_path / "bad-date.sqlite", bars=bad_date, actions=[], factors=[])
    with pytest.raises(MasterRehearsalError, match="bad_bar.date"):
        read_master(path)


def test_missing_factors_are_inserted_from_first_bar(tmp_path):
    bars = [
        {"code": "510050", "date": "2026-12-01", "close": 2.965},
        {"code": "510050", "date": "2026-12-02", "close": 2.909},
    ]
    path = write_master(tmp_path / "no-factors.sqlite", bars=bars, actions=[], factors=[])

    report = rehearse(path)

    assert report["verdict"] == "READY"
    code = report["codes"][0]
    assert code["recompute_from"] == "2026-12-01"
    assert code["reasons"] == ["no_existing_factors"]
    assert [row["date"] for row in code["inserts"]] == ["2026-12-01", "2026-12-02"]
    assert all(row["total_return_factor"] == pytest.approx(1.0) for row in code["inserts"])
    assert report["checks"]["incremental_matches_full_rebuild"] is True


def test_split_on_first_bar_uses_stored_ratio_and_warns(tmp_path):
    bars = [{"code": "510050", "date": "2026-12-01", "close": 50.0}]
    actions = [
        {
            "code": "510050",
            "ex_date": "2026-12-01",
            "type": "split_or_conversion",
            "price_ratio": 2.0,
            "dividend": 0.0,
        }
    ]
    factors = [{"code": "510050", "date": "2026-12-01", "total_return_factor": 2.0}]
    path = write_master(tmp_path / "first-split.sqlite", bars=bars, actions=actions, factors=factors)

    report = rehearse(path)

    assert report["verdict"] == "READY"
    assert report["master"]["warnings"] == ["split_on_first_bar_uses_stored_price_ratio:510050:2026-12-01"]
    assert report["changes"]["total"] == 0
    assert report["codes"][0]["actions"][0]["expected_factor"] == pytest.approx(2.0)


def test_score_query_failure_blocks_when_required(tmp_path):
    from sqlalchemy import create_engine

    path = sample_master(tmp_path, recovered=False)
    broken = create_engine("sqlite://")

    report = rehearse(path, score_engine=broken, require_score_runs=True)

    assert report["verdict"] == "BLOCKED"
    assert report["score_runs"]["available"] is False
    assert "OperationalError" in report["score_runs"]["reason"]
    assert report["checks"]["errors"] == ["score_runs_required_but_unavailable"]
    assert "errors: score_runs_required_but_unavailable" in markdown(report)


def _clear_scores(engine) -> None:
    with Session(engine) as session:
        session.execute(delete(EtfScore))
        session.execute(delete(EtfScoreRun))
        session.commit()


def _seed_scores(engine) -> list[dict]:
    rows = [
        ("qp-etf-fixture-20", 20, dt.date(2026, 12, 1)),
        ("qp-etf-fixture-5a", 5, dt.date(2026, 12, 3)),
        ("qp-etf-fixture-5b", 5, dt.date(2026, 12, 4)),
    ]
    with Session(engine) as session:
        for index, (version, horizon, cutoff) in enumerate(rows):
            session.add(
                EtfScoreRun(
                    model_version=version,
                    model_sha256=str(index + 1) * 64,
                    data_cutoff=cutoff,
                    label_horizon=horizon,
                    data_master_snapshot="fixture-master",
                    notes="",
                )
            )
        session.commit()
        return [
            {
                "id": row.id,
                "model_version": row.model_version,
                "data_cutoff": row.data_cutoff.isoformat(),
                "label_horizon": row.label_horizon,
            }
            for row in session.scalars(select(EtfScoreRun).order_by(EtfScoreRun.id))
        ]


def test_affected_score_runs_are_reported_and_untouched(tmp_path, engine):
    _clear_scores(engine)
    try:
        seeded = _seed_scores(engine)
        path = sample_master(tmp_path, recovered=False)

        report = rehearse(path, score_engine=engine, require_score_runs=True)

        assert report["verdict"] == "READY"
        assert report["score_runs"]["available"] is True
        assert report["score_runs"]["required"] is True
        assert report["score_runs"]["since"] == "2026-12-02"
        assert report["score_runs"]["total"] == 3
        assert [row["data_cutoff"] for row in report["score_runs"]["affected"]] == [
            "2026-12-03",
            "2026-12-04",
        ]
        assert report["score_runs"]["fingerprint_before"] == report["score_runs"]["fingerprint_after"]
        assert report["score_runs"]["unchanged"] is True
        assert report["checks"]["score_runs_unchanged"] is True

        with Session(engine) as session:
            stored = [
                {
                    "id": row.id,
                    "model_version": row.model_version,
                    "data_cutoff": row.data_cutoff.isoformat(),
                    "label_horizon": row.label_horizon,
                }
                for row in session.scalars(select(EtfScoreRun).order_by(EtfScoreRun.id))
            ]
        assert stored == seeded
    finally:
        _clear_scores(engine)


def test_required_score_runs_block_when_not_configured(tmp_path):
    path = sample_master(tmp_path, recovered=False)

    free = rehearse(path)
    assert free["verdict"] == "READY"
    assert free["score_runs"]["available"] is False
    assert free["score_runs"]["required"] is False

    required = rehearse(path, require_score_runs=True)
    assert required["verdict"] == "BLOCKED"
    assert required["checks"]["errors"] == ["score_runs_required_but_unavailable"]


def test_missing_adjusted_fields_are_repaired_without_changing_factor(tmp_path):
    path = sample_master(tmp_path, recovered=True)
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE adjust_factor SET adj_open=NULL, adj_high=NULL, adj_low=NULL, adj_close=NULL "
            "WHERE code='510050' AND date='2026-12-04'"
        )
    before = path.read_bytes()

    report = rehearse(path)

    assert report["verdict"] == "READY"
    assert report["changes"]["updated"] == 1
    assert report["changes"]["inserted"] == 0
    update = report["codes"][0]["updates"][0]
    assert update["date"] == "2026-12-04"
    assert update["total_return_factor"] == pytest.approx(sample()["post_event_factor"], abs=1e-12)
    assert update["old_adj_close"] is None
    assert report["checks"]["repeated_run_no_new_changes"] is True
    assert path.read_bytes() == before


def test_cli_refuses_to_overwrite_master_with_report(tmp_path, monkeypatch, capsys):
    from qp.cli import main

    monkeypatch.delenv("QP_DATABASE_URL", raising=False)
    path = sample_master(tmp_path, recovered=False)
    before = path.read_bytes()
    assert (
        main(
            [
                "research",
                "etf-master-rehearsal",
                "--master",
                str(path),
                "--no-score-runs",
                "--out",
                str(path),
            ]
        )
        == 2
    )
    assert path.read_bytes() == before
    assert "refusing_to_overwrite_master_with_report" in capsys.readouterr().out


def test_cli_help_and_markdown_output(tmp_path, monkeypatch, capsys):
    from qp.cli import main

    with pytest.raises(SystemExit) as out:
        main(["research", "etf-master-rehearsal", "--help"])
    assert out.value.code == 0

    monkeypatch.delenv("QP_DATABASE_URL", raising=False)
    path = sample_master(tmp_path, recovered=False)
    assert main(["research", "etf-master-rehearsal", "--master", str(path), "--no-score-runs", "--markdown"]) == 0
    text = capsys.readouterr().out
    assert "verdict: **READY**" in text
    assert "3 update / 0 insert" in text
    assert "affected score runs: unknown (score_database_not_configured)" in text
