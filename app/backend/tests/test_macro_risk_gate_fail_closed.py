"""A1 regression tests: incomplete or mismatched macro inputs must fail closed.

Covers the 2026-12-22 review findings:
- a stale/missing VIX previously let an over-threshold US10Y downgrade the
  outcome from a full block ("warning") to an industry-only block
  ("growth_blocked"), opening 27/40 targets;
- FRED CSV parsing did not verify the date column or the requested series
  column and silently kept the first of conflicting duplicate observations.
"""

from __future__ import annotations

import csv
import datetime as dt
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from qp.research.natural import NaturalSourceError
from qp.research.natural import builder as natural_builder
from qp.signals import macro
from qp.signals.eod import run_eod
from qp.signals.risk import gate_action
from qp.signals.universe import TARGETS, Target

NOW = 1_700_000_000.0
FIELDS = ("vix", "us_10y", "crude_oil")
FRESH = {name: NOW - 60 for name in FIELDS}


def _evaluate(values, *, stamps=None, previous=None):
    return macro.evaluate_risk(
        values,
        previous_state=previous,
        now=NOW,
        source_timestamps=FRESH if stamps is None else stamps,
    )


def _allowed_count(level: str) -> int:
    return sum(gate_action(level, target.sector, target.name) == "allowed" for target in TARGETS)


@pytest.mark.parametrize("missing", FIELDS)
def test_missing_required_field_blocks_all_targets_even_with_breaches(missing):
    values = {"vix": 15.0, "us_10y": 5.0, "crude_oil": 95.0, missing: None}
    stamps = {name: ts for name, ts in FRESH.items() if name != missing}
    state = _evaluate(values, stamps=stamps)
    assert state["level"] == "warning"
    assert state["missing_fields"] == [missing]
    assert missing in state["message"]
    if missing != "us_10y":
        assert "US10Y=5.00" in state["message"]
    if missing != "crude_oil":
        assert "CRUDE=95.00" in state["message"]
    assert _allowed_count(state["level"]) == 0
    assert all(gate_action(state["level"], target.sector, target.name) == "blocked" for target in TARGETS)


@pytest.mark.parametrize("missing", FIELDS)
def test_missing_required_field_without_breach_still_blocks_all_targets(missing):
    values = {"vix": 15.0, "us_10y": 4.0, "crude_oil": 70.0, missing: None}
    stamps = {name: ts for name, ts in FRESH.items() if name != missing}
    state = _evaluate(values, stamps=stamps)
    assert state["level"] == "warning"
    assert state["missing_fields"] == [missing]
    assert state["message"] == f"DATA_PARTIAL: {missing}"
    assert _allowed_count(state["level"]) == 0


def test_all_missing_macro_stays_unavailable_warning():
    state = macro.evaluate_risk({"vix": None, "us_10y": None, "crude_oil": None}, now=NOW)
    assert state["level"] == "warning"
    assert state["missing_fields"] == list(FIELDS)
    assert state["message"].startswith("DATA_UNAVAILABLE")
    assert _allowed_count(state["level"]) == 0


def test_vix_critical_keeps_highest_priority_full_block():
    state = _evaluate(
        {"vix": 18.0, "us_10y": 5.0, "crude_oil": None},
        stamps={"vix": NOW - 60, "us_10y": NOW - 60},
    )
    assert state["level"] == "critical"
    assert _allowed_count(state["level"]) == 0


def test_stale_provider_timestamp_is_missing_and_blocks_with_breach():
    values = {"vix": 40.0, "us_10y": 5.0, "crude_oil": 80.0}
    stamps = {"vix": NOW - 31 * 86400, "us_10y": NOW - 60, "crude_oil": NOW - 60}
    state = _evaluate(values, stamps=stamps)
    assert state["vix"] is None
    assert state["level"] == "warning"
    assert state["missing_fields"] == ["vix"]
    assert "US10Y=5.00" in state["message"]
    assert _allowed_count(state["level"]) == 0


@pytest.mark.parametrize(
    ("values", "level"),
    [
        ({"vix": 17.5, "us_10y": 4.54, "crude_oil": 88.5}, "ok"),
        ({"vix": 17.51, "us_10y": 4.0, "crude_oil": 70.0}, "critical"),
        ({"vix": 15.0, "us_10y": 4.55, "crude_oil": 70.0}, "growth_blocked"),
        ({"vix": 15.0, "us_10y": 4.0, "crude_oil": 88.51}, "growth_blocked"),
    ],
)
def test_complete_input_keeps_existing_thresholds_and_industry_rule(values, level):
    state = _evaluate(values)
    assert state["level"] == level
    assert state["missing_fields"] == []
    if level == "ok":
        assert _allowed_count(level) == len(TARGETS)
    elif level == "growth_blocked":
        assert gate_action(level, "成长", "创业板ETF") == "blocked"
        assert gate_action(level, "宽基", "沪深300ETF") == "allowed"
        assert gate_action(level, "防御", "黄金ETF") == "allowed"
        assert 0 < _allowed_count(level) < len(TARGETS)
    else:
        assert _allowed_count(level) == 0


def test_fresh_cache_restores_complete_input_but_expired_cache_blocks():
    previous = {
        "vix": 15.0,
        "us_10y": 4.0,
        "crude_oil": 70.0,
        "observed_at": {name: NOW - 100 for name in FIELDS},
        "source_timestamps": {name: NOW - 120 for name in FIELDS},
    }
    fresh = {"us_10y": NOW - 60, "crude_oil": NOW - 60}
    complete = macro.evaluate_risk(
        {"vix": None, "us_10y": 5.0, "crude_oil": 70.0},
        previous_state=previous,
        now=NOW,
        source_timestamps=fresh,
    )
    assert complete["level"] == "growth_blocked"
    assert complete["missing_fields"] == []
    assert complete["cached_fields"] == ["vix"]
    assert gate_action(complete["level"], "宽基", "沪深300ETF") == "allowed"

    expired = dict(previous, observed_at={name: NOW - 901 for name in FIELDS})
    blocked = macro.evaluate_risk(
        {"vix": None, "us_10y": 5.0, "crude_oil": 70.0},
        previous_state=expired,
        now=NOW,
        source_timestamps=fresh,
    )
    assert blocked["level"] == "warning"
    assert blocked["missing_fields"] == ["vix"]
    assert "US10Y=5.00" in blocked["message"]
    assert gate_action(blocked["level"], "宽基", "沪深300ETF") == "blocked"


def _macro_series(dates: list[dt.date], closes: list[float]) -> natural_builder.MacroSeries:
    return natural_builder.MacroSeries(dates=list(dates), opens=[None] * len(dates), closes=list(closes))


def test_build_risk_days_blocks_all_when_vix_stale_and_rate_breaches():
    day = dt.date(2026, 12, 22)
    recent = day - dt.timedelta(days=1)
    macro_series = {
        "vix": _macro_series([day - dt.timedelta(days=31)], [40.0]),
        "us_10y": _macro_series([recent], [4.0]),
        "crude_oil": _macro_series([recent], [80.0]),
    }
    levels: list[str] = []
    allowed: list[int] = []
    for rate in (4.0, 5.0):
        macro_series["us_10y"] = _macro_series([recent], [rate])
        risk = natural_builder.build_risk_days([day], macro_series)[day]
        levels.append(risk["level"])
        allowed.append(_allowed_count(risk["level"]))
        assert risk["missing"] == "vix"
        if rate == 5.0:
            assert "US10Y=5.00" in risk["message"]
    assert levels == ["warning", "warning"]
    assert allowed == [0, 0]


def test_build_risk_days_full_input_keeps_industry_rule():
    day = dt.date(2026, 12, 22)
    recent = day - dt.timedelta(days=1)

    def series(close: float) -> natural_builder.MacroSeries:
        return _macro_series([recent], [close])

    ok_risk = natural_builder.build_risk_days(
        [day], {"vix": series(15.0), "us_10y": series(4.0), "crude_oil": series(70.0)}
    )[day]
    assert ok_risk["level"] == "ok" and ok_risk["missing"] == ""
    assert _allowed_count(ok_risk["level"]) == len(TARGETS)
    growth_risk = natural_builder.build_risk_days(
        [day], {"vix": series(15.0), "us_10y": series(5.0), "crude_oil": series(70.0)}
    )[day]
    assert growth_risk["level"] == "growth_blocked"
    assert gate_action(growth_risk["level"], "成长", "创业板ETF") == "blocked"
    assert 0 < _allowed_count(growth_risk["level"]) < len(TARGETS)


def test_natural_freeze_blocks_every_event_when_vix_is_stale(tmp_path):
    from test_natural_freeze import _small_natural_fixture

    days, _root, args = _small_natural_fixture(tmp_path, "a1-stale-vix")
    macro_series = dict(args["macro"])
    macro_series["vix"] = _macro_series([dt.date(2020, 12, 1)], [40.0])
    macro_series["us_10y"] = _macro_series(list(args["open_dates"]), [5.0] * len(args["open_dates"]))
    result = natural_builder.run_daily_freeze(**(args | {"macro": macro_series}))
    assert result["ok"] is True
    events_path = Path(result["source_path"]) / "weekly_macd_events.csv"
    with events_path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert rows
    assert {row["first_level"] for row in rows} == {"warning"}
    assert all(row["allowed_any"] == "False" and row["allowed_dates"] == "" for row in rows)


def test_eod_signal_path_blocks_when_vix_missing_and_rate_breaches(engine):
    from test_m4_eod import FakeFetcher, macro_ok, result, weekly_cross_bars

    bars = weekly_cross_bars(offset_days=-252)
    day = bars[-1].date
    risk_state = _evaluate(
        {"vix": None, "us_10y": 5.0, "crude_oil": 70.0},
        stamps={"us_10y": NOW - 60, "crude_oil": NOW - 60},
    )
    with Session(engine) as session:
        out = run_eod(
            session,
            decision_date=day,
            fetcher=FakeFetcher({"510300": result(bars)}),
            macro_slice=macro_ok(day),
            risk_state=risk_state,
            targets=[Target("510300", "沪深300ETF", "宽基")],
        )
        session.commit()
    try:
        assert out["signal_count"] == 1
        assert out["blocked_signal_count"] == 1
    finally:
        from qp.models.signals import TrendSignal

        with Session(engine) as session:
            session.query(TrendSignal).filter(TrendSignal.decision_date == day).delete()
            session.commit()


class _CsvResp:
    def __init__(self, body: bytes):
        self._body = body

    @property
    def body(self) -> bytes:
        return self._body

    def text(self) -> str:
        return self._body.decode("utf-8")


def _series_rows() -> dict[str, tuple[str, str]]:
    return {
        "VIXCLS": ("2026-12-01", "20.5"),
        "DGS10": ("2026-12-01", "4.12"),
        "DCOILWTICO": ("2026-12-01", "61.3"),
    }


def _csv_body(header: list[str], rows: list[tuple[str, str]]) -> bytes:
    lines = [",".join(header)] + [",".join(row) for row in rows]
    return ("\n".join(lines) + "\n").encode()


def test_fred_csv_reads_by_header_name_and_accepts_column_order():
    rows = _series_rows()

    def fetch(url, *, params=None, **kwargs):
        series = params["id"]
        day, value = rows[series]
        return _CsvResp(_csv_body(["observation_date", series], [(day, value)]))

    parsed = natural_builder.fetch_macro_series(fetch_fn=fetch)
    assert parsed["vix"].closes == [20.5]
    assert parsed["us_10y"].closes == [4.12]
    assert parsed["crude_oil"].closes == [61.3]

    def swapped_fetch(url, *, params=None, **kwargs):
        series = params["id"]
        day, value = rows[series]
        return _CsvResp(_csv_body([series, "DATE"], [(value, day)]))

    swapped = natural_builder.fetch_macro_series(fetch_fn=swapped_fetch)
    assert swapped["vix"].closes == [20.5]
    assert swapped["us_10y"].closes == [4.12]
    assert swapped["crude_oil"].closes == [61.3]

    now = dt.datetime(2026, 12, 2, tzinfo=dt.UTC).timestamp()
    value, meta = macro.fetch_fred_value("VIXCLS", swapped_fetch, now=now)
    assert value == 20.5 and meta["source"] == "fred_vixcls_daily"


def test_fred_csv_rejects_wrong_series_missing_columns_and_duplicate_conflicts():
    now = dt.datetime(2026, 12, 2, tzinfo=dt.UTC).timestamp()

    def all_dgs10(url, *, params=None, **kwargs):
        return _CsvResp(b"observation_date,DGS10\n2026-12-01,4.12\n")

    with pytest.raises(NaturalSourceError, match="VIXCLS"):
        natural_builder.fetch_macro_series(fetch_fn=all_dgs10)
    with pytest.raises(ValueError, match="VIXCLS"):
        macro.fetch_fred_value("VIXCLS", all_dgs10, now=now)

    def missing_series(url, *, params=None, **kwargs):
        return _CsvResp(b"observation_date,OTHER\n2026-12-01,1.0\n")

    with pytest.raises(NaturalSourceError, match="VIXCLS"):
        natural_builder.fetch_macro_series(fetch_fn=missing_series)

    def missing_date(url, *, params=None, **kwargs):
        return _CsvResp(b"when,VIXCLS\n2026-12-01,1.0\n")

    with pytest.raises(NaturalSourceError, match="VIXCLS"):
        natural_builder.fetch_macro_series(fetch_fn=missing_date)

    def conflicting(url, *, params=None, **kwargs):
        return _CsvResp(b"observation_date,VIXCLS\n2026-12-01,15.0\n2026-12-01,16.0\n")

    with pytest.raises(NaturalSourceError, match="conflict"):
        natural_builder.fetch_macro_series(fetch_fn=conflicting)
    with pytest.raises(ValueError, match="conflict"):
        macro.fetch_fred_value("VIXCLS", conflicting, now=now)


def test_eod_rechecks_recent_legacy_cached_state(engine, tmp_path):
    from sqlalchemy import delete

    from qp.models.signals import RiskState
    from qp.signals.eod import load_risk_state

    now = dt.datetime(2026, 12, 22, 7, 30, tzinfo=dt.UTC)
    published = now - dt.timedelta(seconds=30)
    values = {"vix": None, "us_10y": 5.0, "crude_oil": 80.0}
    stamps = {"us_10y": published.timestamp(), "crude_oil": published.timestamp()}
    previous = {
        **values,
        "level": "growth_blocked",
        "message": "GROWTH_BLOCK: US10Y=5.00 >= 4.55",
        "timestamp": published.timestamp(),
        "observed_at": stamps,
        "source_timestamps": stamps,
        "available_at": stamps,
        "sources": {"us_10y": "sample", "crude_oil": "sample"},
        "missing_fields": ["vix"],
        "cached_fields": [],
    }

    def unavailable(*_args, **_kwargs):
        raise RuntimeError("offline")

    try:
        with Session(engine) as session:
            session.add(
                RiskState(
                    observed_at=published,
                    level=previous["level"],
                    values=values,
                    sources=previous["sources"],
                    override=False,
                    message=previous["message"],
                    raw=previous,
                )
            )
            session.flush()
            state = load_risk_state(
                session,
                now=now.timestamp(),
                fetch_fn=unavailable,
                override_path=tmp_path / "absent.json",
                publish=False,
            )
            assert state["level"] in {"warning", "unavailable"}
            assert sum(gate_action(state["level"], target.sector, target.name) == "allowed" for target in TARGETS) == 0
    finally:
        with Session(engine) as session:
            session.execute(delete(RiskState).where(RiskState.observed_at == published))
            session.commit()
