"""Natural daily freeze pipeline, window parameterization and timer tests."""

from __future__ import annotations

import datetime as dt
import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _research_validation_support import TARGET_CODES, build_validation_dataset, make_weekly_event  # noqa: E402

from qp.jobs.registry import JOBS  # noqa: E402
from qp.research.freeze.reader import verify_frozen_dataset  # noqa: E402
from qp.research.natural import (  # noqa: E402
    NaturalBuildError,
    NaturalSourceError,
    build_risk_days,
    fetch_daily_bars,
    fetch_macro_series,
    run_daily_freeze,
)
from qp.research.natural.builder import (  # noqa: E402
    FRED_SERIES,
    TENCENT_RAW_URL,
    BarValues,
    MacroSeries,
)
from qp.research.validation import run_c3_reconciliation, run_c13_reconciliation  # noqa: E402
from qp.signals.universe import TARGETS  # noqa: E402


def _weekdays(start: dt.date, end: dt.date) -> list[dt.date]:
    days = []
    day = start
    while day <= end:
        if day.weekday() < 5:
            days.append(day)
        day += dt.timedelta(days=1)
    return days


def _synthetic_bars(codes, days):
    bars = {}
    for index, code in enumerate(codes):
        raw = {}
        qfq = {}
        for i, day in enumerate(days):
            price = 1.0 + 0.12 * math.sin((i + index * 3) / 18.0) + i * 0.0004 + index * 0.4
            open_ = round(price, 6)
            close = round(price + 0.004, 6)
            row = BarValues(
                open=open_,
                high=round(max(open_, close) + 0.01, 6),
                low=round(min(open_, close) - 0.01, 6),
                close=close,
                volume=100000.0 + i * 100.0 + index,
            )
            raw[day] = row
            qfq[day] = BarValues(
                open=round(row.open * 0.9, 6),
                high=round(row.high * 0.9, 6),
                low=round(row.low * 0.9, 6),
                close=round(row.close * 0.9, 6),
                volume=row.volume,
            )
        bars[code] = (raw, qfq)
    return bars


def _macro(days: list[dt.date]) -> dict[str, MacroSeries]:
    return {
        "vix": MacroSeries(dates=list(days), opens=[None] * len(days), closes=[15.0] * len(days)),
        "us_10y": MacroSeries(dates=list(days), opens=[None] * len(days), closes=[2.0] * len(days)),
        "crude_oil": MacroSeries(dates=list(days), opens=[None] * len(days), closes=[50.0] * len(days)),
    }


class _FakeResp:
    def __init__(self, payload=None, body: bytes | None = None):
        self.payload = payload
        self.body = body

    def json(self):
        return self.payload


def test_natural_builder_produces_verified_reconciled_dataset(tmp_path):
    codes = (
        "510300",
        "510500",
        "159915",
        "588000",
        "512480",
        "512890",
        "513180",
        "512000",
        "512170",
    )
    days = _weekdays(dt.date(2020, 1, 2), dt.date(2021, 6, 30))
    calendar_start = dt.date(2020, 1, 2)
    window_start = dt.date(2021, 1, 4)
    as_of = dt.date(2021, 6, 30)
    bars = _synthetic_bars(codes, days)
    macro = _macro(_weekdays(dt.date(2019, 1, 2), as_of))
    targets = tuple(target for target in TARGETS if target.code in codes)
    result = run_daily_freeze(
        as_of=as_of,
        root=tmp_path / "natural",
        open_dates=days,
        bars_by_code=bars,
        macro=macro,
        window_start=window_start,
        calendar_start=calendar_start,
        targets=targets,
    )
    assert result["ok"] is True and result["reused"] is False
    assert result["events"] > 0
    assert result["tables"]["instruments"] == len(codes)
    assert result["tables"]["calendar"] == (as_of - calendar_start).days + 1
    dataset_path = Path(result["path"])
    assert verify_frozen_dataset(dataset_path)["ok"] is True
    # Second call reuses the immutable dataset without rebuilding.
    reused = run_daily_freeze(
        as_of=as_of,
        root=tmp_path / "natural",
        open_dates=[],
        bars_by_code={},
        macro={},
        window_start=window_start,
        calendar_start=calendar_start,
        targets=targets,
    )
    assert reused["reused"] is True and reused["dataset_id"] == result["dataset_id"]

    # Reconciliation engines honor the dataset manifest window (2021, synthetic).
    c3 = run_c3_reconciliation(dataset_path)
    assert c3["summary"]["accepted"] is True
    assert c3["summary"]["n_unexplained"] == 0
    c13 = run_c13_reconciliation(dataset_path)
    assert c13["summary"]["accepted"] is True
    assert c13["summary"]["n_unexplained"] == 0


def test_c3_reconciliation_uses_manifest_window_past_frozen_constant(tmp_path):
    start = dt.date(2026, 11, 2)
    end = dt.date(2026, 12, 10)
    days = _weekdays(start, end)
    event = make_weekly_event(
        TARGET_CODES[1],
        days[5],
        allowed_first=False,
        data_date=days[5],
        allowed_dates=[],
        allowed_any=False,
    )
    fixture = build_validation_dataset(
        tmp_path,
        subdir="shifted-window",
        start=start,
        end=end,
        events=[event],
    )
    report = run_c3_reconciliation(fixture["out_dir"])
    assert report["summary"]["accepted"] is True
    assert report["summary"]["n_unexplained"] == 0
    event_rows = [entry["python"] for entry in report["events"] if entry["python"].get("cost_model") == "primary"]
    assert len(event_rows) == 1
    assert event_rows[0]["status"] == "matured"
    assert event_rows[0]["entry_date"] == days[6].isoformat()
    assert event_rows[0]["exit_date"] == days[25].isoformat()
    assert event_rows[0]["exit_date"] > "2026-11-13"


def test_c13_reconciliation_uses_manifest_window_past_frozen_constant(tmp_path):
    from _research_validation_support import build_c13_dataset

    start = dt.date(2026, 11, 2)
    end = dt.date(2026, 12, 10)
    fixture = build_c13_dataset(
        tmp_path,
        subdir="shifted-c13",
        start=start,
        end=end,
        prehistory_start=dt.date(2025, 5, 1),
    )
    report = run_c13_reconciliation(fixture["out_dir"])
    assert report["summary"]["accepted"] is True
    assert report["summary"]["n_unexplained"] == 0
    summaries = [
        entry["python"]
        for entry in report["events"]
        if entry["python"].get("record_type") == "summary" and entry["python"].get("portfolio") == "c13"
    ]
    assert len(summaries) == 1
    assert summaries[0]["rebalances_count"] >= 1


def test_fetch_parsers_and_fail_closed_publication_lag(tmp_path):
    start = dt.date(2026, 12, 1)
    end = dt.date(2026, 12, 3)
    day_rows = [
        ["2026-12-01", "1.000", "1.010", "1.020", "0.990", "1000.000"],
        ["2026-12-02", "1.010", "1.020", "1.030", "1.000", "1100.000"],
    ]
    qfq_rows = [
        ["2026-12-01", "2.000", "2.020", "2.040", "1.980", "1000.000"],
        ["2026-12-02", "2.020", "2.040", "2.060", "2.000", "1100.000"],
    ]

    def fake_fetcher(url, *, params=None, **kwargs):
        param = params["param"]
        symbol = param.split(",")[0]
        rows = day_rows if url == TENCENT_RAW_URL else qfq_rows
        key = "day" if url == TENCENT_RAW_URL else "qfqday"
        return _FakeResp({"data": {symbol: {key: rows}}})

    from qp.research.natural import builder as builder_module

    raw, qfq = builder_module.fetch_tencent_bars("510300", start, end, fetch_fn=fake_fetcher)
    assert len(raw) == 2 and len(qfq) == 2
    with pytest.raises(NaturalSourceError):
        fetch_daily_bars(["510300"], start, end, fetch_fn=fake_fetcher)

    # Macro parser handles FRED CSV bodies.
    def fake_fred(url, *, params=None, **kwargs):
        series = params["id"]
        body = f"observation_date,{series}\n2026-12-01,20.5\n2026-12-02,.\n2026-12-03,21.0\n".encode()
        return _FakeResp(body=body)

    macro = fetch_macro_series(fetch_fn=fake_fred)
    assert set(macro) == set(FRED_SERIES)
    assert macro["vix"].dates == [dt.date(2026, 12, 1), dt.date(2026, 12, 3)]
    assert macro["vix"].closes == [20.5, 21.0]
    assert all(open_ is None for open_ in macro["vix"].opens)


def test_natural_weekly_events_and_risk_days_are_deterministic(tmp_path):
    days = _weekdays(dt.date(2020, 1, 2), dt.date(2021, 6, 30))
    codes = ("510300", "510500", "159915")
    bars = _synthetic_bars(codes, days)
    macro = _macro(_weekdays(dt.date(2019, 1, 2), days[-1]))
    decision_dates = [day for day in days if day >= dt.date(2021, 1, 4)]
    risk = build_risk_days(decision_dates, macro)
    assert all(entry["level"] == "ok" for entry in risk.values())
    from qp.research.natural import generate_weekly_events

    effective = {code: pair[1] for code, pair in bars.items()}
    first = generate_weekly_events(effective, decision_dates, risk)
    second = generate_weekly_events(effective, decision_dates, risk)
    assert first == second
    assert first
    for row in first:
        assert row["first_decision_date"] <= row["last_decision_date"]
        if row["allowed_any"] == "True":
            assert row["allowed_dates"]
        else:
            assert row["allowed_dates"] == ""


def test_missing_adjust_factor_suffix_fails_closed_instead_of_raw_fallback(tmp_path):
    codes = ("510300", "510500", "159915")
    days = _weekdays(dt.date(2020, 1, 2), dt.date(2020, 3, 31))
    bars = _synthetic_bars(codes, days)
    raw_510300, qfq_510300 = bars["510300"]
    qfq_510300 = dict(qfq_510300)
    del qfq_510300[max(qfq_510300)]
    bars["510300"] = (raw_510300, qfq_510300)
    root = tmp_path / "natural-fallback"
    with pytest.raises(NaturalBuildError):
        run_daily_freeze(
            as_of=days[-1],
            root=root,
            open_dates=days,
            bars_by_code=bars,
            macro=_macro(_weekdays(dt.date(2019, 1, 2), days[-1])),
            window_start=days[0],
            calendar_start=days[0],
            targets=tuple(target for target in TARGETS if target.code in codes),
        )
    assert not (root / "datasets" / days[-1].isoformat()).exists()
    assert not (root / "sources" / days[-1].isoformat()).exists()


def test_natural_builder_rejects_qfq_lag_instead_of_splicing_raw(tmp_path):
    codes = ("510300", "510500", "159915")
    days = _weekdays(dt.date(2020, 1, 2), dt.date(2020, 3, 31))
    bars = _synthetic_bars(codes, days)
    raw_510300, qfq_510300 = bars["510300"]
    qfq_510300 = dict(qfq_510300)
    del qfq_510300[max(qfq_510300)]
    bars["510300"] = (raw_510300, qfq_510300)
    root = tmp_path / "natural-qfq-lag"
    with pytest.raises(NaturalBuildError):
        run_daily_freeze(
            as_of=days[-1],
            root=root,
            open_dates=days,
            bars_by_code=bars,
            macro=_macro(_weekdays(dt.date(2019, 1, 2), days[-1])),
            window_start=days[0],
            calendar_start=days[0],
            targets=tuple(target for target in TARGETS if target.code in codes),
        )
    assert not (root / "datasets" / days[-1].isoformat()).exists()
    assert not (root / "sources" / days[-1].isoformat()).exists()


def test_fetch_tencent_bars_rejects_qfq_lag_suffix(tmp_path):
    from qp.research.natural import builder as builder_module

    start = dt.date(2026, 12, 1)
    end = dt.date(2026, 12, 2)
    raw_rows = [
        ["2026-12-01", "1.000", "1.010", "1.020", "0.990", "1000.000"],
        ["2026-12-02", "1.010", "1.020", "1.030", "1.000", "1100.000"],
    ]
    qfq_rows = [["2026-12-01", "2.000", "2.020", "2.040", "1.980", "1000.000"]]

    def fake_fetcher(url, *, params=None, **kwargs):
        symbol = params["param"].split(",")[0]
        rows = raw_rows if url == TENCENT_RAW_URL else qfq_rows
        key = "day" if url == TENCENT_RAW_URL else "qfqday"
        return _FakeResp({"data": {symbol: {key: rows}}})

    with pytest.raises(NaturalSourceError):
        builder_module.fetch_tencent_bars("510300", start, end, fetch_fn=fake_fetcher)


def test_fetch_tencent_bars_pages_qfq_past_endpoint_row_cap(monkeypatch):
    from qp.research.natural import builder as builder_module

    days = _weekdays(dt.date(2026, 11, 2), dt.date(2026, 11, 13))
    start, end = days[0], days[-1]
    raw_rows = [[day.isoformat(), "1.000", "1.010", "1.020", "0.990", "1000.000"] for day in days]
    qfq_history = [[day.isoformat(), "2.000", "2.020", "2.040", "1.980", "1000.000"] for day in days]
    qfq_params: list[str] = []

    def fake_fetcher(url, *, params=None, **kwargs):
        symbol = params["param"].split(",")[0]
        if url == builder_module.TENCENT_RAW_URL:
            return _FakeResp({"data": {symbol: {"day": raw_rows}}})
        qfq_params.append(params["param"])
        _, _, _, end_text, count_text, _ = params["param"].split(",")
        eligible = [row for row in qfq_history if row[0] <= end_text]
        # Model Tencent's 640-row date-range cap: at most four rows per response.
        return _FakeResp({"data": {symbol: {"qfqday": eligible[-min(int(count_text), 4) :]}}})

    monkeypatch.setattr(builder_module, "QFQ_PAGE_SIZE", 4, raising=False)
    raw, qfq = builder_module.fetch_tencent_bars("510300", start, end, fetch_fn=fake_fetcher)
    assert set(raw) == set(qfq) == set(days)
    assert qfq[days[0]].close == 2.02
    assert qfq_params[0] == f"sh510300,day,,{end.isoformat()},4,qfq"
    assert len(qfq_params) == 3
    ends = [param.split(",")[3] for param in qfq_params]
    assert ends == sorted(ends, reverse=True) and len(set(ends)) == 3


def test_fetch_tencent_bars_accepts_day_key_in_paged_qfq(monkeypatch):
    from qp.research.natural import builder as builder_module

    days = _weekdays(dt.date(2026, 11, 2), dt.date(2026, 11, 6))
    start, end = days[0], days[-1]
    rows = [[day.isoformat(), "2.000", "2.020", "2.040", "1.980", "1000.000"] for day in days]

    def fake_fetcher(url, *, params=None, **kwargs):
        symbol = params["param"].split(",")[0]
        if url == builder_module.TENCENT_RAW_URL:
            return _FakeResp({"data": {symbol: {"day": rows}}})
        _, _, _, end_text, count_text, _ = params["param"].split(",")
        eligible = [row for row in rows if row[0] <= end_text]
        # Model Tencent's date-range row cap: at most three rows per response.
        return _FakeResp({"data": {symbol: {"day": eligible[-min(int(count_text), 3) :]}}})

    monkeypatch.setattr(builder_module, "QFQ_PAGE_SIZE", 3, raising=False)
    raw, qfq = builder_module.fetch_tencent_bars("510300", start, end, fetch_fn=fake_fetcher)
    assert set(raw) == set(qfq) == set(days)


def test_fetch_tencent_bars_rejects_qfq_history_missing_older_pages(monkeypatch):
    from qp.research.natural import builder as builder_module

    days = _weekdays(dt.date(2026, 11, 2), dt.date(2026, 11, 13))
    start, end = days[0], days[-1]
    raw_rows = [[day.isoformat(), "1.000", "1.010", "1.020", "0.990", "1000.000"] for day in days]
    # Tencent qfq only serves the newest six sessions; older history is missing.
    qfq_history = [[day.isoformat(), "2.000", "2.020", "2.040", "1.980", "1000.000"] for day in days[4:]]

    def fake_fetcher(url, *, params=None, **kwargs):
        symbol = params["param"].split(",")[0]
        if url == builder_module.TENCENT_RAW_URL:
            return _FakeResp({"data": {symbol: {"day": raw_rows}}})
        _, _, _, end_text, count_text, _ = params["param"].split(",")
        eligible = [row for row in qfq_history if row[0] <= end_text]
        # Model Tencent's 640-row date-range cap: at most four rows per response.
        return _FakeResp({"data": {symbol: {"qfqday": eligible[-min(int(count_text), 4) :]}}})

    monkeypatch.setattr(builder_module, "QFQ_PAGE_SIZE", 4, raising=False)
    with pytest.raises(NaturalSourceError, match="date mismatch"):
        builder_module.fetch_tencent_bars("510300", start, end, fetch_fn=fake_fetcher)


def test_fetch_tencent_bars_rejects_non_advancing_qfq_pages(monkeypatch):
    from qp.research.natural import builder as builder_module

    days = _weekdays(dt.date(2026, 11, 2), dt.date(2026, 11, 13))
    start, end = days[0], days[-1]
    raw_rows = [[day.isoformat(), "1.000", "1.010", "1.020", "0.990", "1000.000"] for day in days]
    # Server ignores the end cursor and always returns the same newest page.
    newest = [[day.isoformat(), "2.000", "2.020", "2.040", "1.980", "1000.000"] for day in days[-4:]]

    def fake_fetcher(url, *, params=None, **kwargs):
        symbol = params["param"].split(",")[0]
        if url == builder_module.TENCENT_RAW_URL:
            return _FakeResp({"data": {symbol: {"day": raw_rows}}})
        return _FakeResp({"data": {symbol: {"qfqday": newest}}})

    monkeypatch.setattr(builder_module, "QFQ_PAGE_SIZE", 4, raising=False)
    with pytest.raises(NaturalSourceError, match="did not advance"):
        builder_module.fetch_tencent_bars("510300", start, end, fetch_fn=fake_fetcher)


def test_freeze_daily_job_registration_and_timer_template():
    from qp.jobs import research as _research_jobs  # noqa: F401

    assert "research.freeze_daily" in JOBS
    assert "18:15" in (JOBS["research.freeze_daily"].schedule_hint or "")
    deploy = Path(__file__).resolve().parents[2] / "deploy"
    timer = (deploy / "systemd" / "qp-research-freeze-daily.timer").read_text(encoding="utf-8")
    assert "Unit=qp-job@research.freeze_daily.service" in timer
    assert "18:15:00 Asia/Shanghai" in timer
    assert "Persistent=false" in timer
    env = (deploy / "qp.env.example").read_text(encoding="utf-8")
    assert "research.freeze_daily" in env
    assert "QP_NATURAL_FREEZE_ROOT" in env


def test_build_risk_days_treats_month_old_macro_as_missing():
    decision_days = [dt.date(2026, 12, 21), dt.date(2026, 12, 22)]
    risk = build_risk_days(decision_days, _macro([dt.date(2026, 11, 20)]))
    for day in decision_days:
        entry = risk[day]
        assert entry["level"] == "warning"
        assert entry["vix"] is None and entry["us_10y"] is None and entry["crude_oil"] is None
        assert sorted(entry["missing"].split(",")) == ["crude_oil", "us_10y", "vix"]


def test_build_risk_days_still_accepts_holiday_gap():
    decision_day = dt.date(2021, 11, 29)
    risk = build_risk_days([decision_day], _macro([dt.date(2021, 11, 24)]))
    assert risk[decision_day]["level"] == "ok"


def _small_natural_fixture(tmp_path, name):
    codes = ("510300", "510500", "159915")
    days = _weekdays(dt.date(2020, 1, 2), dt.date(2021, 6, 30))
    bars = _synthetic_bars(codes, days)
    macro = _macro(_weekdays(dt.date(2019, 1, 2), days[-1]))
    targets = tuple(target for target in TARGETS if target.code in codes)
    root = tmp_path / name
    kwargs = {
        "as_of": days[-1],
        "root": root,
        "open_dates": days,
        "bars_by_code": bars,
        "macro": macro,
        "window_start": dt.date(2021, 1, 4),
        "calendar_start": days[0],
        "targets": targets,
    }
    return days, root, kwargs


def test_reused_source_bundle_reports_events_count_after_interrupted_retry(tmp_path):
    _days, _root, kwargs = _small_natural_fixture(tmp_path, "natural-retry")
    first = run_daily_freeze(**kwargs)
    assert first["events"] > 0
    from qp.research.natural import builder as builder_module

    builder_module._cleanup(Path(first["path"]))
    retry = run_daily_freeze(
        as_of=kwargs["as_of"],
        root=kwargs["root"],
        open_dates=kwargs["open_dates"],
        bars_by_code={},
        macro={},
        window_start=kwargs["window_start"],
        calendar_start=kwargs["calendar_start"],
        targets=kwargs["targets"],
    )
    assert retry["reused"] is False
    assert retry["events"] == first["events"]


def test_reused_dataset_rejects_changed_research_window(tmp_path):
    _days, root, kwargs = _small_natural_fixture(tmp_path, "natural-window-mismatch")
    run_daily_freeze(**kwargs)
    with pytest.raises(NaturalBuildError, match="parameters mismatch"):
        run_daily_freeze(
            as_of=kwargs["as_of"],
            root=root,
            open_dates=[],
            bars_by_code={},
            macro={},
            window_start=dt.date(2021, 2, 1),
            calendar_start=kwargs["calendar_start"],
            targets=kwargs["targets"],
        )


def test_reused_source_bundle_rejects_changed_research_window(tmp_path):
    _days, root, kwargs = _small_natural_fixture(tmp_path, "natural-source-mismatch")
    first = run_daily_freeze(**kwargs)
    from qp.research.natural import builder as builder_module

    builder_module._cleanup(Path(first["path"]))
    with pytest.raises(NaturalBuildError, match="source bundle parameters mismatch"):
        run_daily_freeze(
            as_of=kwargs["as_of"],
            root=root,
            open_dates=kwargs["open_dates"],
            bars_by_code={},
            macro={},
            window_start=dt.date(2021, 2, 1),
            calendar_start=kwargs["calendar_start"],
            targets=kwargs["targets"],
        )
