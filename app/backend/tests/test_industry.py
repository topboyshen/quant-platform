"""Only invented prices, stocks, calendars and returns."""

from __future__ import annotations

import datetime as dt
import gzip
import json
import math
import struct
from array import array
from dataclasses import replace
from pathlib import Path

import pytest

from qp.research.industry import BANDS, BOOKS, BY_CODE, CASES, GROUPS, PROTOCOL
from qp.research.industry.__main__ import cell, verify, write_report
from qp.research.industry.account import Band, Ledger
from qp.research.industry.effects import contrast, opening
from qp.research.industry.members import Member, Series, Stocks, classes, effective, members, weights
from qp.research.industry.panel import Panel, combined, forward, profile, summarize
from qp.research.industry.prepare import freeze, series, sha
from qp.research.industry.signals import confirm, observe, plan, quote, ranks
from qp.research.industry.study import build, evaluate
from qp.research.personal.market import Bar, Date, Market
from qp.research.personal.report import Row
from qp.research.trend.signals import BENCH

CODES = sorted(BY_CODE)
DAY = dt.timedelta(days=1)


def quote_series(price, amount=None):
    return Series(array("f", price), array("f", amount or [1e6] * len(price)))


def fixture():
    months = {f"2020-{m:02d}": [Date(2020, m, i) for i in range(2, 12)] for m in range(1, 13)}
    sessions = [d for ds in months.values() for d in ds] + [Date(2021, 1, 2)]
    days = [sessions[0] - DAY * i for i in range(255, 0, -1)] + sessions
    bars: dict[Date, dict[str, Bar]] = {}
    for i, d in enumerate(days):
        bars[d] = {}
        for j, c in enumerate([BENCH, *CODES]):
            p = 1 + i * j / 1000
            bars[d][c] = Bar(p, p, p, p, 1e6, 5e6)
    names = {c: c for c in [BENCH, *CODES]}
    return Market("a" * 64, names, sessions, bars, {}, {}, months)


def stock_fixture(market):
    days = sorted(market.bars)
    rising = quote_series([1] * 240 + [1 + i / 100 for i in range(1, len(days) - 239)])
    flat = quote_series([2] * len(days))
    labels = {f"{i:06}": g.split("+")[i % len(g.split("+"))] for i, g in enumerate(list(GROUPS) * 280)}
    index = dict.fromkeys(labels, 100 / len(labels))
    dates = [days[200], days[300]]
    prices = {c: rising if g == "44" else flat for c, g in labels.items()}
    return Stocks(days, prices, dict.fromkeys(dates, labels), dict.fromkeys(days[210::15], index), {}, "b" * 64)


def synthetic_band():
    market = fixture()
    panel = Panel()
    for d in sorted(market.bars)[250:]:
        panel.lookup[d] = {
            g: dict(
                day=str(d), group=g, published=None, snapshot=None, reason=None, diffusion=g == "44", active=g == "44"
            )
            for g in GROUPS
        }
    signals = observe(market, panel)
    limits = (str(market.sessions[0]), str(market.sessions[-1]))
    return Band.select("recent", limits, market, signals), panel


@pytest.mark.assets
def test_protocol_and_fee_stress_stay_pinned():
    assert sha(Path(__file__).resolve().parents[3] / "research/INDUSTRY.md") == PROTOCOL
    assert set(BOOKS) == set("DPREV") and len(BY_CODE) == 9
    assert sorted(BY_CODE.values()) == sorted(GROUPS)
    assert BANDS["recent"] == ("2024-03-01", "2026-11-13")


def test_members_never_change_before_publication_or_use_stale_weights(tmp_path):
    today = Date(2024, 5, 10)
    old = today - 366 * DAY
    delayed = today - 7 * DAY
    assert effective(today, delayed, [old, today], [delayed, today - DAY]) == (old, delayed)
    assert effective(today, delayed, [old - DAY], [today - 76 * DAY]) == (None, None)
    assert effective(today, delayed, [today - DAY], [today - 75 * DAY]) == (today - DAY, today - 75 * DAY)
    p = tmp_path / "test.csv"
    p.write_text("published,code,industry\n2023-05-10,000001,06\n2024-05-10,000001,09\n")
    labels = classes(p, today)
    with pytest.raises(ValueError):
        classes(p, today - DAY)
    p.write_text("date,symbol,weight\n2024-05-03,000001.SZ,1\n")
    stocks = Stocks([], {}, labels, weights(p, {delayed}), {}, "")
    assert list(members(stocks, min(labels), delayed)) == ["06"]
    assert list(members(stocks, today, delayed)) == ["09"]
    with pytest.raises(ValueError):
        weights(p, {today})
    for entry in ("2024-05-03,000001.SZ,1", "2024-05-03,000001.SH,1", "2024-05-03,300100.SZ,nan"):
        p.write_text("date,symbol,weight\n2024-05-03,000001.SZ,1\n" + entry + "\n")
        with pytest.raises(ValueError):
            weights(p, {delayed})
    p.write_text("published,code,industry\n2024-05-10,000001,06\n2024-05-10,000001,09\n")
    with pytest.raises(ValueError):
        classes(p, today)


def test_feature_offsets_strict_history_and_missing_endpoint():
    raw = struct.pack("<3f", 3, 2.5, 3.5)
    a, b, c, d = struct.unpack("<4f", series(raw, 2, 6, 7))
    assert math.isnan(a) and math.isnan(d) and (b, c) == (2.5, 3.5)
    for bad in (raw[:-1], struct.pack("<2f", 2.5, 1), struct.pack("<2f", 7, 1)):
        with pytest.raises(ValueError):
            series(bad, 2, 6, 7)
    with pytest.raises(ValueError):
        quote_series([1, math.inf])
    s = quote_series([math.nan] + [1] * 80 + [0])
    assert not s.valid(79) and s.valid(80) and not s.valid(81)
    assert s.return_at(1, 80) == 0 and s.return_at(1, 81) is None
    a = quote_series([1] * 80, [1] * 79 + [math.nan])
    assert not a.valid(79)


def test_matching_counts_price_majority_and_amount_shares():
    rising = quote_series([1] * 60 + [2] * 19 + [3], [2] * 60 + [4] * 20)
    falling = quote_series([2] * 60 + [1] * 20)
    bucket = [Member(str(i), 1, rising if i < 5 else falling) for i in range(8)]
    assert combined("09+32", {"09": bucket[:3], "32": bucket[3:]}) == bucket
    p = profile(bucket, 79)
    r = summarize("06", bucket, p, 2 * p.latest, 3 * p.earlier, None)
    assert r["diffusion"] and r["active"] and r["above"] == 5 and r["above_before"] == 0
    assert r["advances"] == 5 and r["unchanged"] == 3 and r["ew20"] == r["weighted20"]
    assert summarize("06", bucket[:-1], profile(bucket[:-1], 79), 1, 1, None)["reason"] == "too_few"
    for count, weight, reason in [(4, 1, "low_count_coverage"), (1, 6, "low_weight_coverage"), (1, 1, None)]:
        expanded = bucket + [Member(str(20 + i), weight, None) for i in range(count)]
        assert summarize("06", expanded, profile(expanded, 79), 1, 1, None)["reason"] == reason
    heavy = [replace(m, weight=10 if i == 0 else 1, series=falling if i >= 4 else rising) for i, m in enumerate(bucket)]
    r = summarize("06", heavy, profile(heavy, 79), 1, 1, None)
    assert r["narrow"] and not r["diffusion"] and r["breadth"] == 0.5
    result = forward(Stocks([], {}, {}, {}, {}, ""), [*bucket, Member("xx", 1, None)], 59, 79)
    assert result["stock_matched"] == 8 and result["stock_count"] == 9 and result["stock_cap"] == result["stock_ew"]


def test_freeze_empty_window_and_pin_corruption(tmp_path):
    q = tmp_path / "source"
    for f in ("calendars", "instruments", "features/sz000001"):
        (q / f).mkdir(parents=True, exist_ok=True)
    (q / ".qlib-dolt-incremental.json").write_text(
        json.dumps({"sourceCommit": "a" * 32, "status": "validated", "targetDate": "2026-12-25"})
    )
    (q / "calendars/day.txt").write_text("2019-06-03\n2026-12-25\n")
    (q / "instruments/all.txt").write_text("SH000001\nSZ000001\n")
    for label in ("amount", "adjclose"):
        (q / f"features/sz000001/{label}.day.bin").write_bytes(struct.pack("<3f", 0, 3, 4))
    klass, cap, out = tmp_path / "label", tmp_path / "cap", tmp_path / "new"
    klass.write_text("published,code,industry\n2019-06-03,000001,06\n")
    cap.write_text("date,symbol,weight\n2019-06-03,000001.SZ,1\n")
    with pytest.raises(ValueError):
        freeze(q, klass, cap, "b" * 32, out)
    pin = freeze(q, klass, cap, "a" * 32, out)
    stocks = Stocks.read(out, pin)
    assert len(stocks.prices) == 1 and stocks.prices["000001"].price.tolist() == [3, 4]
    with pytest.raises(ValueError):
        Stocks.read(out, "a" * 64)
    (out / "symbols.txt").write_text("000010\n")
    with pytest.raises(ValueError):
        Stocks.read(out, pin)
    with pytest.raises(ValueError):
        freeze(q, klass, cap, "a" * 32, out)


def test_three_of_five_including_today_and_unknown_break():
    history: list[Row] = []
    for x in (True, False, True, False, True, True, False, True, None, True):
        history.append(confirm(history, dict(joint=x, lead=True, status="eligible")))
    assert history[3]["leader"] is None and history[4]["transition"] == "first"
    assert history[4]["leader"] and history[5]["streak"] == 2
    assert not history[6]["leader"] and history[6]["price"] and history[6]["transition"] == "lapse"
    assert history[7]["transition"] == "onset" and history[8]["transition"] == "interrupted"
    assert history[9]["price"] is None and not history[9]["common"]


def test_rank_is_stable_and_only_uses_common_pool():
    pool = [
        dict(code=c, common=i < 5, ret60=float(i > 2), price=i < 3, leader=i < 2, active=i == 1)
        for i, c in enumerate(CODES)
    ]
    r = ranks(pool[::-1])
    assert r["P"][:3] == r["D"][:3] == tuple(CODES[:3])
    assert r["V"][:2] == tuple(CODES[:2][::-1]) and r["R"][:2] == tuple(CODES[3:5])
    assert r["E"] == r["R"] and len(r["E"]) == 5
    with pytest.raises(ValueError):
        ranks([*pool, pool[0]])


def test_lag_alignment_missing_or_zero_volume_and_unknown_confirmation():
    band, panel = synthetic_band()
    market = band.market
    first, second = market.sessions[:2]
    s = band.before[first]
    assert s.basket("D")[0] == "159611" and "159611" not in s.basket("P")
    c = "159611"
    before = plan(s, first, True, None)
    with pytest.raises(ValueError):
        plan(s, s.day, True, None)
    del market.bars[first][c]
    obs = observe(market, panel)
    assert plan(obs[4], first, True, None) == before
    assert obs[5].rows[c]["status"] == "missing" and c not in obs[5].forced
    assert obs[6].rows[c]["status"] == "history" and c in obs[6].forced
    assert opening(market, c, first, second) is None
    prefix = [market.bars[d] for d in sorted(market.bars)[5:256]]
    prefix[-1][c] = replace(prefix[-2][c], volume=0)
    assert quote(c, prefix, set())["status"] == "halt"
    panel.lookup[first]["06"]["published"] = str(first)
    with pytest.raises(ValueError):
        observe(market, panel)


def test_same_budget_retries_partial_and_no_invented_execution():
    band, _ = synthetic_band()
    ds = band.market.sessions[:10]
    c = band.before[ds[0]].basket("D")[0]
    books = [Ledger(band, k, "standard", track=True) for k in BOOKS]
    half = Ledger(band, "D", "partial", track=True)
    late = Ledger(band, "D", "late", track=True)
    for b in [*books, half, late]:
        b.run_month(ds, {})
        assert 0.47 < b.daily[-1]["exposure"] < 0.55 or b is half
    assert books[0].daily[0]["slots"] == 3 and books[3].daily[0]["slots"] == 9
    assert half.daily[0]["exposure"] < 0.3 and half.shortfalls == 3 and not half.ceilings
    assert late.daily[0]["positions"] == {} and late.daily[1]["basket"] == books[0].daily[0]["basket"]
    assert late.daily[1]["decision"] == str(band.before[ds[0]].day)
    forced_day = ds[2]
    band.before[forced_day] = replace(band.before[forced_day], forced=(c,))
    saved = band.market.bars[forced_day].pop(c)
    forced = Ledger(band, "D", "standard", track=True)
    m = forced.run_month(ds, {})
    assert forced.daily[2]["ceilings"] == {c: 0} and c in forced.daily[2]["positions"]
    assert forced.daily[3]["mode"] == "retry" and c not in forced.held and len(forced.held) == 2
    assert not any(e["day"] == str(forced_day) for e in m["events"])
    band.market.bars[forced_day][c] = saved
    del band.market.bars[ds[0]][c]
    blocked = Ledger(band, "D", "standard", track=True)
    blocked.run_month(ds, {})
    assert c not in blocked.held and blocked.daily[0]["unpriced"] == 1 and blocked.shortfalls == 1


def test_thin_pool_cancels_all_rebuilds_and_late_branch_forces_exit():
    band, _ = synthetic_band()
    ds = band.market.sessions
    t = ds[20]
    sig = band.before[t]
    band.before[t] = replace(sig, ranked={k: v[:4] for k, v in sig.ranked.items()})
    assert not band.decisions()[20]["reselect"]
    for key in BOOKS:
        b = Ledger(band, key, "standard", track=True)
        for i in (0, 10, 20):
            b.run_month(ds[i : i + 10], {})
        assert b.daily[20]["skipped"] and b.daily[20]["positions"].keys() == b.daily[19]["positions"].keys()
    c = sig.basket("D")[0]
    band.before[t] = replace(band.before[t], forced=(c,))
    b = Ledger(band, "D", "late", track=True)
    for i in (0, 10, 20):
        b.run_month(ds[i : i + 10], {})
    assert c in b.daily[19]["positions"] and c not in b.daily[20]["positions"]
    assert b.daily[20]["mode"] == "forced_exit" and b.daily[21]["skipped"]


def test_no_promotion_even_when_positive_and_drawdown_is_a_separate_veto():
    cases: dict[str, Row] = {
        k: dict(
            economics={"spread": 2},
            stats={"D": {"drawdown": 0.14}, "P": {"drawdown": 0.14}},
            comparisons={"R": {"spread": -1}},
        )
        for k in CASES
    }
    assert evaluate(cases)["status"] == "insufficient"
    cases["late"]["stats"]["D"]["drawdown"] = 0.16
    cases["partial"]["stats"]["P"]["drawdown"] = 0.13
    assert evaluate(cases)["pause"] == ["late", "partial"]
    cases["standard"]["economics"]["spread"] = 0
    verdict = evaluate(cases)
    assert verdict["status"] == "stop" and verdict["pause"] and not verdict["promotion_allowed"]
    assert cell(" =1+1") == "' =1+1" and cell(("a", "b")) == '["a","b"]'


def test_synthetic_end_to_end_and_tamper_guards(monkeypatch, tmp_path):
    market = fixture()
    stocks = stock_fixture(market)
    monkeypatch.setitem(BANDS, "recent", ("2020-01-02", "2021-01-02"))
    monkeypatch.setitem(BANDS, "early", ("2020-01-02", "2020-12-11"))
    monkeypatch.setattr("qp.research.trend.economics.DRAWS", 80)
    result = build(market, {}, stocks)
    r = result.report["bands"]["recent"]
    assert r["sessions"] == 121 and len(r["cases"]["double"]["rolling"]) == 1
    assert r["cases"]["standard"]["economics"]["dropped_tail"] == 1
    assert r["cycles"][-1]["end"] is None and r["cycles"][0]["end"] == str(market.sessions[20])
    assert r["outcomes"][0]["stock_count"] >= 8 and r["outcomes"][-1]["ret"] is None
    assert contrast(r["outcomes"]) == r["contrasts"] and r["selected"] == 7
    assert r["cases"]["standard"]["withdrawals"]["D"]["all_paid"] == 0
    out = tmp_path / "report"
    name = write_report(result, out)
    assert name == f"industry-{sha(out / name)}.json.gz"
    assert json.loads(gzip.decompress((out / name).read_bytes()))["protocol"] == PROTOCOL
    for table, field, value in [
        ("daily", "nav", 1),
        ("receipts", "accounts", "b"),
        ("signals", "seal", "bad"),
        ("decisions", "forced", ("c",)),
        ("universe", "status", "bad"),
        ("industries", "n", -1),
    ]:
        row = result.tables[table][0]
        saved = row[field]
        row[field] = value
        with pytest.raises(ValueError):
            verify(result)
        row[field] = saved
    verify(result)
