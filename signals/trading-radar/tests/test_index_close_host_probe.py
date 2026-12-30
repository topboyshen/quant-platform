from __future__ import annotations

import json
from datetime import datetime
from io import BytesIO
from zoneinfo import ZoneInfo

import pytest

from scripts import index_close_host_probe as probe
from scripts import update_index_close_cache as updater

TZ = ZoneInfo("Asia/Shanghai")
EXPECTED = "2026-11-17"


def _rows(close=3900.0):
    return [{"day": "2026-11-14", "close": str(close - 1)},
            {"day": EXPECTED, "close": str(close)}]


def test_collect_exact_four_symbols():
    out = probe.collect_closes(EXPECTED, fetch_rows=lambda _s: _rows())
    assert out["source"] == "sina" and out["expected_as_of"] == EXPECTED
    assert [x["symbol"] for x in out["closes"]] == list(probe.REQUIRED_SYMBOLS)
    assert all(x["trade_date"] == EXPECTED and x["source"] == "sina" for x in out["closes"])


def test_missing_exact_date_fails_closed():
    with pytest.raises(RuntimeError, match="unavailable"):
        probe.collect_closes(EXPECTED, fetch_rows=lambda _s: [{"day": "2026-11-14", "close": "1"}])


def test_updater_default_probe_is_host(monkeypatch, tmp_path):
    output = tmp_path / "index_closes_latest.json"
    monkeypatch.setattr(updater, "expected_market_as_of", lambda _now: EXPECTED)
    payload = probe.collect_closes(EXPECTED, fetch_rows=lambda _s: _rows())
    monkeypatch.setattr(updater, "_run_host_probe", lambda _expected: payload)
    monkeypatch.setattr(updater, "_backend_available", lambda: pytest.fail("unnecessary Docker check"))
    status = updater.refresh(output, now=datetime(2026, 11, 17, 17, 56, tzinfo=TZ))
    assert status["status"] == "ok" and status["source"] == "sina"
    assert json.loads(output.read_text())["trade_date"] == EXPECTED


def test_host_jsonp_uses_the_requested_day_even_with_a_later_row(monkeypatch):
    rows = [*_rows(), {"day": "2026-11-18", "close": "1"}]

    def respond(request, *, timeout):
        assert request.host == "quotes.sina.cn"
        assert timeout > 0
        return BytesIO(f"var result=({json.dumps(rows)});".encode())

    monkeypatch.setattr(probe.urllib.request, "urlopen", respond)
    result = probe.collect_closes(EXPECTED)
    assert [item["close"] for item in result["closes"]] == [3900.0] * 4


@pytest.mark.parametrize(
    "bad_close",
    [
        True, False, None, [], {}, "", "junk", "1_000", "3900元", " 3900 ", "-1", "0",
        "NaN", "Infinity", float("nan"), float("inf"), pytest.param(10**400, id="overflow"), "0.00001", 0.00001,
    ],
)
def test_bad_close_for_one_index_rejects_the_whole_batch(bad_close):
    def rows(symbol):
        if symbol == probe.REQUIRED_SYMBOLS[-1]:
            return [{"day": EXPECTED, "close": bad_close}]
        return _rows()

    with pytest.raises(ValueError, match="finite and positive"):
        probe.collect_closes(EXPECTED, fetch_rows=rows)


@pytest.mark.parametrize("close", [3900, 3900.00001, "3900.00001"])
def test_numeric_and_decimal_closes_round_to_four_places(close):
    result = probe.collect_closes(EXPECTED, fetch_rows=lambda _s: [{"day": EXPECTED, "close": close}])
    assert [row["close"] for row in result["closes"]] == [3900.0] * 4


@pytest.mark.parametrize("day", [EXPECTED + "junk", EXPECTED + " ", EXPECTED + "T00:00:00Z", 20261117, None])
def test_day_must_match_the_entire_daily_date(day):
    with pytest.raises(RuntimeError, match="unavailable"):
        probe.collect_closes(EXPECTED, fetch_rows=lambda _s: [{"day": day, "close": 1}])


def test_invalid_prefix_match_does_not_mask_the_exact_row():
    rows = [{"day": EXPECTED + "junk", "close": 1}, *_rows()]
    result = probe.collect_closes(EXPECTED, fetch_rows=lambda _s: rows)
    assert [row["close"] for row in result["closes"]] == [3900.0] * 4


def test_cli_rejects_noncanonical_target_before_fetch(monkeypatch):
    monkeypatch.setattr(probe, "_fetch_rows", lambda _s: pytest.fail("unexpected fetch"))
    with pytest.raises(ValueError, match="canonical ISO date"):
        probe.main(["20261117"])


@pytest.mark.parametrize(
    "day, close",
    [(EXPECTED, True), (EXPECTED, "0.00001"), (EXPECTED + "junk", "3900.01")],
)
def test_invalid_jsonp_row_cannot_publish_cache_or_receipt(monkeypatch, tmp_path, day, close):
    output = tmp_path / "index_closes_latest.json"
    body = json.dumps([{"day": day, "close": close}])
    monkeypatch.setattr(probe.urllib.request, "urlopen", lambda *_a, **_kw: BytesIO(f"var x=({body});".encode()))
    monkeypatch.setattr(updater, "_backend_available", lambda: False)
    monkeypatch.setattr(updater, "expected_market_as_of", lambda _now: EXPECTED)
    with pytest.raises((ValueError, RuntimeError)) as failure:
        updater.refresh(output, now=datetime(2026, 11, 17, 17, 56, tzinfo=TZ))
    assert failure.value.stage == "host_probe"
    assert not output.exists()
    assert not updater.contract.receipt_path(output).exists()
    assert not updater.contract.pending_path(output).exists()


def test_repair_uses_backend_only_after_host_failure(monkeypatch, tmp_path):
    output = tmp_path / "index_closes_latest.json"
    now = datetime(2026, 11, 17, 17, 56, tzinfo=TZ)
    events = []

    def missing_host(symbol):
        events.append(("host", symbol))
        raise RuntimeError("missing close")

    def backend(day):
        events.append(("backend", day))
        return probe.collect_closes(day, fetch_rows=lambda _s: _rows())

    monkeypatch.setattr(updater, "expected_market_as_of", lambda _now: EXPECTED)
    monkeypatch.setattr(probe, "_fetch_rows", missing_host)
    monkeypatch.setattr(updater, "_backend_available", lambda: True)
    monkeypatch.setattr(updater, "_run_backend_probe", backend)
    assert updater.repair_if_stale(output, now=now)["mode"] == "repair"
    assert updater.repair_if_stale(output, now=now)["mode"] == "repair_noop"
    assert events == [("host", probe.REQUIRED_SYMBOLS[0]), ("backend", EXPECTED)]


@pytest.mark.parametrize("has_backend", [False, True])
def test_failed_refresh_keeps_cache_and_receipt(monkeypatch, tmp_path, has_backend):
    output = tmp_path / "index_closes_latest.json"
    now = datetime(2026, 11, 17, 17, 56, tzinfo=TZ)
    monkeypatch.setattr(updater, "expected_market_as_of", lambda _now: EXPECTED)
    updater.refresh(output, now=now, probe=lambda day: probe.collect_closes(day, fetch_rows=lambda _s: _rows()))
    receipt = updater.contract.receipt_path(output)
    original = output.read_bytes(), receipt.read_bytes()

    def no_backend(day):
        assert has_backend and day == EXPECTED
        raise RuntimeError("backend unavailable")

    monkeypatch.setattr(probe, "_fetch_rows", lambda _s: _rows()[:1])
    monkeypatch.setattr(updater, "_backend_available", lambda: has_backend)
    monkeypatch.setattr(updater, "_run_backend_probe", no_backend)
    with pytest.raises(RuntimeError, match="unavailable") as failure:
        updater.refresh(output, now=now)
    assert failure.value.stage == ("backend_probe" if has_backend else "host_probe")
    assert (output.read_bytes(), receipt.read_bytes()) == original
    assert not updater.contract.pending_path(output).exists()
