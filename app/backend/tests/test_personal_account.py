"""Offline personal accounts. Use synthetic quotes and invented receipts only."""

from __future__ import annotations

import csv
import datetime as dt
import gzip
import hashlib
import json
import math
import sys
from dataclasses import replace

import pytest
from _research_validation_support import build_c13_dataset

from qp.research.personal.__main__ import main
from qp.research.personal.ledger import INITIAL, MONTHLY, Account, Scenario, post_month
from qp.research.personal.market import CST, Action, Bar, Date, Market, _check_day, load_market, rank
from qp.research.personal.receipts import FIELDS, reconcile
from qp.research.personal.report import build, difference, encoded, read_deposits, totals, write_report

CODES = [str(510300 + i) for i in range(9)]
DAYS = [Date(2020, 1, 1) + dt.timedelta(days=i) for i in range(252)]


def market(*, blocked=False) -> Market:
    months = {f"2024-{m:02d}": [Date(2024, m, i) for i in range(1, 21)] for m in range(1, 13)}
    ds = [day for days in months.values() for day in days]
    names = {code: f"Test {code}" for code in CODES}
    bar = Bar(1, 1, 2, 2, 0 if blocked else 1e7, 1e7)
    signals = {d: (ds[i - 1] if i else Date(2023, 12, 29), CODES.copy()) for i, d in enumerate(ds)}
    return Market("a" * 64, names, ds, {day: dict.fromkeys(CODES, bar) for day in ds}, {}, signals, months)


def test_no_return_first_shortage_and_external_flows_are_not_income():
    m = market(blocked=True)
    for basis in ("raw", "legacy"):
        a = Account(m, Scenario("c13", 1, True, basis))
        rows = [a.run_month(ds, {}) for ds in m.complete_months.values()]
        assert [r["paid"] for r in rows] == [MONTHLY] * 10 + [0, 0]
        assert rows[10]["gap"] == MONTHLY
        assert all(r["net"] == r["drawdown"] == 0 and r["unit"] == 1 for r in rows)
        assert rows[-1]["asset_drawdown"] == 1 and rows[-1]["asset_drop"] == INITIAL
        a = Account(m, Scenario("ew20", 2, False, basis))
        r = a.run_month(m.sessions[:20], {m.sessions[0]: 10000, m.sessions[5]: 300000})
        assert r["deposit"] == 310000 and r["net"] == r["gap"] == r["paid"] == 0
        assert r["ending"] == r["available"] == 610000 and r["unit"] == 1


def test_price_basis_fee_slippage_rounding_and_sell_before_payment():
    m = market()
    for cost in (1, 2):
        a = Account(m, Scenario("c13", cost, True))
        row = a.run_month(m.sessions[:20], {})
        buys = [e for e in row["events"] if e["kind"] == "buy"]
        sells = [e for e in row["events"] if e["kind"] == "sell"]
        assert len(buys) == len(sells) == 8 and all(e["qty"] % 100 == 0 for e in buys + sells)
        assert all(e["price"] == 1 + 0.0005 * cost for e in buys)
        assert all(e["day"] == "2024-01-19" and e["fee"] == cost * 5.0 for e in sells)
        assert row["events"][-1]["kind"] == "withdrawal" and row["events"][-1]["day"] == "2024-01-20"
        fees = sum(max(cost * 5, e["price"] * e["qty"] * cost * 0.0003) for e in buys + sells)
        slip = sum(abs(e["price"] - 1) * e["qty"] for e in buys + sells)
        assert row["net"] == pytest.approx(-fees - slip + row["rounding"], abs=0.0002)
        assert row["cash"] + row["invested"] == pytest.approx(INITIAL + row["net"] - MONTHLY)
        assert row["drawdown"] > 0 and row["asset_drawdown"] > 0.1
        old = Account(m, Scenario("c13", cost, True, "legacy")).run_month(m.sessions[:20], {})
        assert old["events"][1]["price"] == 2 * (1 + 0.0005 * cost)
        assert {e["day"] for e in old["events"] if e["kind"] == "sell"} == {"2024-01-20"}
        diff = difference(row, old)
        assert diff["closing_delta"] == pytest.approx(diff["net_delta"] - diff["paid_delta"])


def test_missing_locked_and_halted_quotes_do_not_fill_or_fund():
    m = market()
    code = CODES[0]
    del m.bars[m.sessions[0]][code]
    for d in m.sessions[18:20]:
        for i, c in enumerate(CODES):
            if i == 1:
                del m.bars[d][c]
            else:
                m.bars[d][c] = replace(m.bars[d][c], locked=i % 2 == 1, volume=i % 2)
    r = Account(m, Scenario("c13", 1, True)).run_month(m.sessions[:20], {})
    assert code not in r["positions"]
    assert not any(e["kind"] == "sell" for e in r["events"])
    assert r["paid"] == MONTHLY  # one missing holding left a sufficient cash buffer
    assert any(i["kind"] == "stale_close" for i in r["issues"])
    m.bars[m.sessions[0]][code] = m.bars[m.sessions[1]][code]
    r = Account(m, Scenario("c13", 1, True)).run_month(m.sessions[:20], {})
    assert r["gap"] > 0 and r["available"] == 0
    assert {i["reason"] for i in r["issues"] if i["kind"] == "withdraw_unfilled"} == {"one_price", "missing", "halted"}


def test_split_estimate_only_at_close_and_dividend_not_spendable():
    m = market()
    c = CODES[0]
    day = m.sessions[20]
    m.actions[day] = [Action(c, "split_or_conversion", 1.555, "medium"), Action(c, "dividend", 0.03, "medium")]
    a = Account(m, Scenario("c13", 1, False))
    first = a.run_month(m.sessions[:20], {})
    before = first["positions"][c][0]
    second = a.run_month(m.sessions[20:40], {})
    assert second["positions"][c][0] == math.floor(before * 1.555)
    assert second["dividend"] == second["receivable"] == before * 0.03
    assert second["cash"] == second["available"]
    assert any(i.get("reason") == "conversion" for i in second["issues"])
    assert not any(e.get("code") == c and e["kind"] in {"buy", "sell"} for e in second["events"])
    third = a.run_month(m.sessions[40:60], {})
    assert third["positions"][c][0] % 100 == second["positions"][c][0] % 100
    assert third["receivable"] == second["receivable"]
    m.signals[m.sessions[60]] = (m.sessions[59], CODES[1:])
    exit_row = a.run_month(m.sessions[60:80], {})
    assert c not in exit_row["positions"]
    assert any(e["code"] == c and e["qty"] % 100 for e in exit_row["events"] if e["kind"] == "sell")
    assert exit_row["cash"] >= exit_row["available"]


def test_raw_sale_receipt_cash_unavailable_until_next_open_and_losses_in_cny():
    m = market()
    # Use a month with a last-day rebalance.
    days = [Date(2024, 1, i) for i in range(1, 22)]
    m.sessions = days
    m.complete_months = {"2024-01": days}
    m.bars[days[-1]] = {k: Bar(0.7, 0.7, 1.4, 1.4, 1, 1e7) for k in CODES}
    m.signals[days[-1]] = (days[-2], CODES[1:])
    r = Account(m, Scenario("c13", 1, False)).run_month(days, {})
    assert r["net"] < -80000 and r["asset_drop"] == r["drawdown_amount"] == -r["net"]
    assert r["available"] < r["cash"] and r["drawdown_to"] == "2024-01-21"


def test_window_group_shared_payment_uses_only_current_cash():
    m = market(blocked=True)
    group = [Account(m, Scenario(s, 1, True)) for s in ["c13", "ew20", "ew60"]]
    group[1].cash = group[1].balance = 123.4
    rows = post_month(group, m.sessions[:20], {}, complete=True)
    assert all(r["paid"] == 123.4 and r["net"] == 0 for r in rows)
    assert rows[0]["ending"] == INITIAL - 123.4 and rows[1]["ending"] == 0
    rows = post_month(group, m.sessions[20:40], {m.sessions[39]: 50}, complete=True)
    assert {r["paid"] for r in rows} == {50}


def test_signals_cannot_use_future_bars_duplicates_or_missing_history():
    bar = Bar(1, 1, 1, 1, 1e6, 6e6)
    prices = {d: dict.fromkeys(CODES, bar) for d in DAYS}
    prices[DAYS[-1]][CODES[0]] = replace(bar, adjusted_close=200)
    prices[DAYS[-2]][CODES[1]] = replace(bar, adjusted_close=2)
    prices[DAYS[0]][CODES[2]] = replace(bar, close=0.01)
    del prices[DAYS[70]][CODES[3]]
    signal, ranked = rank(DAYS, prices, 251)
    assert signal == DAYS[-2] and ranked[0] == CODES[1] and CODES[3] not in ranked
    for d in DAYS[-21:-1]:
        prices[d][CODES[2]] = replace(bar, amount=1)
    with pytest.raises(ValueError, match="fewer than eight"):
        rank(DAYS, prices, 251)
    with pytest.raises(ValueError, match="insufficient"):
        rank(DAYS[:-1] + [DAYS[-2]], prices, 251)
    with pytest.raises(ValueError, match="observation"):
        _check_day(DAYS[0], dt.datetime.combine(DAYS[1], dt.time(9), tzinfo=CST))


def test_repeated_skipped_partial_and_lookahead_dates_are_rejected():
    m = market()
    a = Account(m, Scenario("c13", 1, True))
    for bad in [[], m.sessions[:19], m.sessions[:20] + [m.sessions[19]], m.sessions[:21], m.sessions[1:20]]:
        with pytest.raises(ValueError):
            a.run_month(bad, {})
    a.run_month(m.sessions[:20], {})
    for bad in [m.sessions[:20], m.sessions[40:60]]:
        with pytest.raises(ValueError, match="repeated"):
            a.run_month(bad, {})
    m.signals[m.sessions[20]] = (m.sessions[20], CODES)
    with pytest.raises(ValueError, match="signal"):
        a.run_month(m.sessions[20:40], {})
    with pytest.raises(ValueError):
        Scenario("c13", 3, False)
    with pytest.raises(ValueError):
        Account(m, Scenario("c13", 1, False)).run_month(m.sessions[:20], {m.sessions[0]: float("nan")})


def test_real_freeze_reader_end_to_end_and_immutable_output(tmp_path, monkeypatch, capsys):
    source = build_c13_dataset(tmp_path, start=Date(2020, 1, 1), end=Date(2021, 1, 8), include_closed_days=True)
    digest = source["dataset"].manifest_sha256
    with pytest.raises(ValueError, match="unexpected frozen"):
        load_market(source["out_dir"], "0" * 64)
    out = tmp_path / "report"
    monkeypatch.setattr(
        sys,
        "argv",
        ["personal", "build", "--dataset", str(source["out_dir"]), "--manifest-sha256", digest, "--out", str(out)],
    )
    assert main() == 0
    result = json.loads(capsys.readouterr().out)
    data = json.loads(gzip.decompress((out / result["report"]).read_bytes()))
    assert data["starts"] == ["2020-01"] and len(data["cases"]) == 16
    assert data["simulation_only"] and not data["promotion_allowed"] and data["broker"] == "unverified"
    assert main() == 2
    assert "File" not in capsys.readouterr().err
    rows = data["cases"]["full/raw/1/draw"]["c13"]
    assert len(rows) == 13 and not rows[-1]["complete"] and rows[-1]["gap"] == rows[-1]["paid"] == 0
    assert sum(r["paid"] + r["gap"] for r in rows) == pytest.approx(360000)
    assert totals(rows)["net"] == pytest.approx(sum(r["net"] for r in rows))
    for books in data["cases"].values():
        for group in zip(*books.values(), strict=True):
            assert len({a["paired_paid"] for a in group}) == 1
            assert len({a["deposit"] for a in group}) == 1
        for book in books.values():
            last = INITIAL
            for row in book:
                assert last + row["paired_net"] + row["deposit"] - row["paired_paid"] == pytest.approx(
                    row["paired_ending"], abs=0.0002
                )
                last = row["paired_ending"]
    second = tmp_path / "repeat"
    assert write_report(build(load_market(source["out_dir"], digest), {}), second) == result["report"]
    assert (second / "SHA256SUMS").read_bytes() == (out / "SHA256SUMS").read_bytes()
    for line in (out / "SHA256SUMS").read_text().splitlines():
        h, name = line.split()
        assert hashlib.sha256((out / name).read_bytes()).hexdigest() == h
    for path in [out / result["report"], tmp_path / "bad.gz"]:
        monkeypatch.setattr(sys, "argv", ["personal", "reconcile", "--report", str(path), "--month", "2020-02"])
        if path.parent == out:
            assert main() == 1
            assert json.loads(capsys.readouterr().out)["status"] == "unverified"
        else:
            path.write_bytes(b"tampered")
            assert main() == 2
            assert str(tmp_path) not in capsys.readouterr().err


def test_synthetic_sparse_calendar_is_not_inferred(tmp_path):
    source = build_c13_dataset(tmp_path)
    with pytest.raises(ValueError, match="calendar"):
        load_market(source["out_dir"], source["dataset"].manifest_sha256)


@pytest.mark.parametrize(
    "bad",
    [
        "X,2024-01-01,1.00\nX,2024-01-01,1",
        "X,2024-01-31,20",
        "X,2024-01-03,-20",
        "X,2024-01-03,NaN",
        "X,2024-01-03,10.234",
        "X,2024-01-03,10,extra",
    ],
)
def test_local_deposit_format(bad, tmp_path):
    path = tmp_path / "transfers.csv"
    path.write_text("id,day,amount\n" + bad + "\n")
    with pytest.raises(ValueError):
        read_deposits(path, market())


def test_deposit_identity_excluded_from_reports(tmp_path):
    path = tmp_path / "transfers.csv"
    path.write_text("id,day,amount\nSENSITIVE1,2024-01-02,100.45\nSENSITIVE2,2024-01-02,10\n")
    m = market()
    deposits = read_deposits(path, m)
    data = build(m, deposits)
    assert b"SENSITIVE" not in encoded(data)
    assert all(r[0]["deposit"] == 110.45 for books in data["cases"].values() for r in books.values())


def test_local_receipts_matching_timing_missing_or_invalid(tmp_path):
    sessions = ["2024-01-02", "2024-01-03", "2024-01-04", "2024-02-01"]
    row = {
        "month": "2024-01",
        "through": sessions[2],
        "events": [
            {"day": sessions[0], "kind": "sell", "code": "510300", "qty": 100, "price": 2, "fee": 5},
            {"day": sessions[1], "kind": "withdrawal", "amount": 195},
            {"day": sessions[1], "kind": "receivable", "amount": 1},
        ],
    }
    path = tmp_path / "synthetic.csv"

    def check(lines):
        with path.open("w", newline="") as f:
            w = csv.writer(f)
            w.writerow(FIELDS)
            w.writerows(lines)
        return reconcile(row, path, sessions)

    receipt = ["PRIVATE1", sessions[0], "sell", "510300", "100", "2", "5", "195", sessions[1]]
    transfer = ["PRIVATE2", sessions[1], "withdrawal", "", "", "", "", "195", sessions[1]]
    assert reconcile(row, None, sessions)["status"] == "unverified"
    clean = check([transfer, receipt])
    assert clean["status"] == "matched_entries" and clean["matched"] == 2
    assert not clean["promotion_allowed"] and b"PRIVATE" not in encoded(clean)
    assert check([transfer])["status"] == "mismatch"
    assert check([transfer, receipt[:-1] + [""]])["status"] == "pending"
    assert check([transfer, receipt[:-1] + [sessions[-1]]])["status"] == "pending"
    assert check([transfer, receipt[:-1] + [sessions[2]]])["status"] == "mismatch"
    assert check([transfer, receipt[:6] + ["6", "194", sessions[1]]])["status"] == "mismatch"
    for bad in (
        [receipt, receipt],
        [transfer[:-1] + [sessions[0]]],
        [receipt[:7] + ["200", sessions[1]]],
        [transfer + ["account"]],
        [receipt[:2] + ["unknown"] + receipt[3:]],
        [receipt[:1] + [sessions[-1]] + receipt[2:]],
    ):
        with pytest.raises(ValueError):
            check(bad)


def test_invalid_gross_bridge_and_non_close_dates_are_rejected():
    m = market()
    current = Account(m, Scenario("c13", 1, True)).run_month(m.sessions[:20], {})
    broken = current | {"gross_ex_dividend": current["gross_ex_dividend"] + 1}
    with pytest.raises(ValueError, match="price bases"):
        difference(current, broken)
    with pytest.raises(ValueError, match="observation"):
        _check_day(DAYS[0], dt.datetime.combine(DAYS[0], dt.time(15, 0, 1), tzinfo=CST))
    a = Account(m, Scenario("c13", 1, True))
    with pytest.raises(ValueError, match="repeated account"):
        post_month([a, a], m.sessions[:20], {}, complete=True)


def test_synchronized_replay_is_cash_neutral_and_cannot_infer_permission():
    data = build(market(), {})
    books = data["cases"]["2024-01/raw/1/draw"]
    assert any(a["paid"] != b["paid"] for a, b in zip(books["c13"], books["ew20"], strict=True))
    assert any(r["paid"] != r["paired_paid"] for rows in books.values() for r in rows)
    for a, b, c in zip(*books.values(), strict=True):
        assert a["paired_paid"] == b["paired_paid"] == c["paired_paid"]
    assert data["broker"] == "unverified" and data["promotion_allowed"] is False


def test_receipts_cli_full_cash_reconciliation_and_safety(tmp_path, monkeypatch, capsys):
    out = tmp_path / "local"
    data = build(market(blocked=True), {})
    name = write_report(data, out)
    path = tmp_path / "synthetic.csv"
    path.write_text(",".join(FIELDS) + "\ndemo,2024-01-20,withdrawal,,,,,30000,2024-01-20\n")
    argv = [
        "personal",
        "reconcile",
        "--report",
        str(out / name),
        "--start",
        "2024-01",
        "--month",
        "2024-01",
        "--draw",
        "--receipts",
        str(path),
    ]
    monkeypatch.setattr(sys, "argv", argv)
    assert main() == 0
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "matched_entries" and result["promotion_allowed"] is False
    assert data["broker"] == "unverified"
    for damage in [
        data | {"promotion_allowed": True},
        data | {"broker": "verified"},
        data | {"simulation_only": False},
        data | {"sessions": data["sessions"][::-1]},
    ]:
        payload = gzip.compress(encoded(damage), mtime=0)
        invalid = tmp_path / ("personal-" + hashlib.sha256(payload).hexdigest() + ".json.gz")
        invalid.write_bytes(payload)
        argv[3] = str(invalid)
        assert main() == 2
        assert str(tmp_path) not in capsys.readouterr().err


def test_matched_buy_and_deposit_then_reject_tampered_receipt(tmp_path):
    path = tmp_path / "private.csv"
    path.write_text(
        ",".join(FIELDS)
        + "\ndep,2024-01-01,deposit,,,,,205,2024-01-01\nb,2024-01-01,buy,510300,100,2,5,205,2024-01-01\n"
    )
    row = {
        "month": "2024-01",
        "through": "2024-01-01",
        "events": [
            {"day": "2024-01-01", "kind": "deposit", "amount": 205},
            {"day": "2024-01-01", "kind": "buy", "code": "510300", "qty": 100, "price": 2.0, "fee": 5.0},
        ],
    }
    assert reconcile(row, path, ["2024-01-01"])["matched"] == 2
    path.write_text(path.read_text().replace("buy,510300", "buy,510500"))
    assert {x["reason"] for x in reconcile(row, path, ["2024-01-01"])["differences"]} == {"unexpected", "missing"}
    for change in [{"price": float("nan")}, {"kind": "unknown"}, {"day": "2024-01-02"}]:
        damaged = row | {"events": [row["events"][1] | change]}
        with pytest.raises(ValueError):
            reconcile(damaged, path, ["2024-01-01"])


def test_rolling_grid_uses_all_82_months_and_marks_only_affected_quote_windows():
    # Three synthetic sessions per month make this grid cheap. With 20-session
    # spacing, a missing first-day quote can only affect that month's start.
    m = market(blocked=True)
    m.sessions = [Date(2020 + i // 12, i % 12 + 1, day) for i in range(82) for day in (1, 2, 3)]
    m.complete_months = {str(m.sessions[i])[:7]: m.sessions[i : i + 3] for i in range(0, len(m.sessions), 3)}
    m.signals = {day: (m.sessions[i - 1] if i else Date(2019, 12, 31), CODES) for i, day in enumerate(m.sessions)}
    m.bars = {day: dict.fromkeys(CODES, Bar(1, 1, 1, 1, 0, 6e6)) for day in m.sessions}
    affected = [0, 9, 21, 50, 70]
    for i in affected:
        del m.bars[m.sessions[i * 3]][CODES[0]]
    d = build(m, {})
    assert len(d["starts"]) == 71 and len(d["cases"]) == 576
    for group in d["summary"].values():
        assert group["missing_quotes"] == [d["starts"][i] for i in affected]
        assert group["without_missing_quotes"]["windows"] == 66
        assert group["median_gap"] == 60000 and group["median_payments"] == 10
        assert group["preserved"] == group["all_paid"] == 0
