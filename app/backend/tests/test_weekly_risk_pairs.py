import datetime as dt

import pytest

from qp.research.weekly_risk_pairs import analyze, pair_events, summarize

START = dt.date(2025, 1, 6)
DAYS = [START + dt.timedelta(days=i) for i in range(40) if i % 7 < 5]


def _event(*allowed, code="AAA", level="critical"):
    return {
        "code": code,
        "event_id": f"weekly_macd:{code}:2025-01-03",
        "first_decision_date": START,
        "data_date": dt.date(2025, 1, 3),
        "first_level": level,
        "allowed_dates": [DAYS[i] for i in allowed],
        "allowed_any": bool(allowed),
        "allowed_first": 0 in allowed,
    }


def _bars(code="AAA"):
    return {
        (code, day): {
            "open": 10.0 if i == 1 else 11.0,
            "close": 12.0 if i == 20 else 9.0,
            "raw_volume": 100,
            "has_adjust_record": True,
        }
        for i, day in enumerate(DAYS)
    }


def test_first_release_changes_entry_only_and_c2_is_conditional():
    events = [_event(5, 3), _event(2, code="BBB", level="growth_blocked"), _event(0, code="CCC")]
    bars = _bars() | _bars("BBB")
    a, b = pair_events(events, DAYS, bars, "primary")
    assert a["decision_date"] == START.isoformat()
    assert a["week"] == "2024-12-30"  # Same signal week even if the first decision came later.
    assert a["immediate"]["entry_date"] == DAYS[1].isoformat()
    assert a["wait"]["entry_date"] == DAYS[4].isoformat()
    assert a["wait"]["close"] == a["immediate"]["close"] == 12.0
    assert a["exit_date"] == DAYS[20].isoformat()
    assert a["immediate"]["shares"] == 99900
    expected = 99900 * (12 * 0.9995 * 0.9997 - 10 * 1.0005 * 1.0003) / 1e6
    assert a["immediate"]["net"] == pytest.approx(expected)
    assert a["delta"] == pytest.approx(a["wait"]["net"] - expected)
    assert pair_events(events, DAYS, bars, "double")[0]["immediate"]["net"] < expected
    assert a["c2"] and not b["c2"]
    summary = analyze([a, b], draws=0)
    assert summary["later_released"]["paired"] == 2
    assert summary["c2"]["paired"] == 1


@pytest.mark.parametrize("event", [_event(), _event(20)])
def test_cash_without_a_release_before_the_exit(event):
    (r,) = pair_events([event], DAYS, _bars(), "primary")
    assert r["wait"]["status"] == "cash"
    assert r["wait"]["net"] == r["cash"] == 0
    assert r["delta"] == -r["immediate"]["net"]
    assert summarize([r])["upside_missed"] == 1


@pytest.mark.parametrize(
    ("day", "field", "path", "reason"),
    [
        (4, "open", "wait", "unverified_open"),
        (1, "raw_volume", "immediate", "unverified_open"),
        (20, "close", "wait", "unverified_close"),
    ],
)
def test_unverified_prices_do_not_turn_into_cash(day, field, path, reason):
    bars = _bars()
    bars["AAA", DAYS[day]][field] = 0
    (r,) = pair_events([_event(3)], DAYS, bars, "primary")
    assert r[path]["status"] == reason
    assert r[path]["net"] is None and r["delta"] is None
    assert summarize([r])["paired"] == 0


def test_pending_stays_in_event_counts_but_out_of_means():
    (r,) = pair_events([_event()], DAYS[:20], _bars(), "primary")
    assert r["exit_date"] is r["cash"] is r["delta"] is None
    summary = analyze([r])["all"]
    assert summary["events"] == 1 and summary["mean_delta"] is None
    assert summary["unpaired_reasons"] == {"pending/pending": 1}


def test_reject_inconsistent_dates():
    with pytest.raises(ValueError, match="history"):
        pair_events([_event(1, 1)], DAYS, {}, "primary")
    with pytest.raises(ValueError, match="history"):
        pair_events([_event() | {"allowed_any": True}], DAYS, {}, "primary")
    with pytest.raises(ValueError, match="history"):
        pair_events([_event() | {"data_date": DAYS[1]}], DAYS, {}, "primary")
    with pytest.raises(ValueError, match="sessions"):
        pair_events([_event()], DAYS + DAYS, {}, "primary")


def test_grouped_weeks_and_largest_contributors():
    (r,) = pair_events([_event()], DAYS, _bars(), "primary")
    rows = [
        r | {"delta": -0.1},
        r | {"delta": -0.2},
        r | {"delta": 0.15, "week": "2025-03-03", "decision_date": "2025-03-03", "code": "BBB"},
    ]
    summary = analyze(rows, draws=500)
    assert summary == analyze(rows, draws=500)
    assert summary["all"]["weeks"] == 2
    assert summary["all"]["equal_week_mean"] == pytest.approx(0)
    assert summary["all"]["mean_delta"] == pytest.approx(-0.05)
    assert summary["all"]["event_mean_ci95"] == pytest.approx([-0.15, 0.15])
    assert summary["by_month"]["2025-01"]["contribution"] == pytest.approx(-0.1)
    assert summary["excluding"]["AAA"]["mean_delta"] == 0.15
    assert summary["excluding"]["BBB"]["mean_delta"] == pytest.approx(-0.15)


@pytest.mark.parametrize("cost", ["primary", "double"])
@pytest.mark.parametrize(("day", "paths"), [(1, ["immediate"]), (4, ["wait"]), (20, ["immediate", "wait"])])
def test_single_endpoint_fallback_preserves_c3_but_excludes_the_whole_pair(day, paths, cost):
    bars = _bars() | _bars("BBB")
    bars["AAA", DAYS[day]]["has_adjust_record"] = False
    bars["AAA", DAYS[20]]["close"] = 60.0
    bad, good = pair_events([_event(3), _event(3, code="BBB")], DAYS, bars, cost)
    assert bad["immediate"]["status"] == "filled" and bad["immediate"]["net"] > 4
    assert bad["single_end_fallback"] == paths
    for path in paths:
        assert bad[path]["price_basis"] == ("raw_close" if day == 20 else "raw_open")
    report = analyze([bad, good], draws=0)
    audit = report["price_basis_audit"]
    assert report["all"]["paired"] == 2
    assert audit["warning"] == "insufficient_evidence_inconsistent_price_basis"
    assert audit["single_end_events"] == audit["single_end_pairs"] == 1
    assert audit["single_end_paths"] == dict.fromkeys(paths, 1)
    for group in ("all", "c2"):
        result = audit["excluding_single_end_or_unknown"][group]
        assert result["paired"] == 1 and result["mean_delta"] == good["delta"]


def test_cash_and_double_raw_are_not_single_endpoint_fallbacks():
    bars = _bars()
    for i in (1, 20):
        bars["AAA", DAYS[i]]["has_adjust_record"] = False
    rows = pair_events([_event()], DAYS, bars, "primary")
    audit = analyze(rows, draws=0)["price_basis_audit"]
    assert audit["single_end_events"] == 0 and audit["filled_by_basis"] == {"raw": 1}
    assert audit["warning"] is None
    bars["AAA", DAYS[1]]["has_adjust_record"] = None
    audit = analyze(pair_events([_event()], DAYS, bars, "primary"), draws=0)["price_basis_audit"]
    assert audit["unknown_events"] == 1 and audit["warning"]
    assert audit["excluding_single_end_or_unknown"]["all"]["mean_delta"] is None
