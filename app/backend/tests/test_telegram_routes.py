"""Local selector simulation. Never contact a production controller or use a bot token."""

import json
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from qp.collect import telegram_egress as tg

HK, JP, SG = tg.PRIMARY, "QP-TG-JP", "QP-TG-SG"
GOOD = {"ok": True, "status": 302, "ms": 100}
BAD = {"ok": False, "error": "curl_28", "ms": 6000}


@pytest.fixture
def sim(monkeypatch):
    state = SimpleNamespace(now=HK, writes=[], failed=set(), broken_entry=set(), clock=1000)

    def control(method="GET", target=None):
        if method == "PUT":
            state.writes.append(target)
            state.now = target
        return state.now

    def get(port):
        if port == tg.ENTRY:
            route = state.now
            if route in state.broken_entry:
                return BAD
        else:
            route = next(k for k, v in tg._expected_routes().items() if v == port)
        return BAD if route in state.failed else GOOD

    monkeypatch.setattr(tg, "_controller", control)
    monkeypatch.setattr(tg, "_get", get)
    monkeypatch.setattr(tg.time, "sleep", lambda _: None)
    monkeypatch.setattr(tg.time, "time", lambda: state.clock)
    return state


def test_failover_and_five_minute_continuous_recovery(sim):
    sim.failed.add(HK)
    result = tg.probe()
    assert result["switched"] == {"from": HK, "to": JP}
    assert result["ok"] and result["degraded"] and result["healthy_routes"] == 2
    assert not result["entry_before_switch"]["ok"]
    sim.failed.clear()
    prev = tg.probe({**result, "consecutive": True})
    for offset in [60, 120, 180, 240, 299, 300]:
        sim.clock = 1000 + offset
        prev = tg.probe({**prev, "consecutive": True})
        assert prev["selected"] == (HK if offset == 300 else JP)
    assert sim.writes == [JP, HK]


def test_gap_or_entry_only_failure_resets_hold_down(sim):
    sim.broken_entry.add(HK)
    prev = tg.probe({"consecutive": True, "primary_healthy_since": 1})
    assert prev["selected"] == JP and prev["primary_healthy_since"] is None
    sim.broken_entry.clear()
    assert tg.probe({"consecutive": False, "primary_healthy_since": 1})["selected"] == JP
    assert sim.writes == [JP]


def test_failed_verification_tries_next_candidate_or_rolls_back(sim):
    sim.failed.add(HK)
    sim.broken_entry.add(JP)
    assert tg.probe()["selected"] == SG
    assert sim.writes == [JP, SG]
    sim.now = HK
    sim.broken_entry.add(SG)
    result = tg.probe()
    assert not result["ok"] and result["selected"] == HK
    assert sim.writes[-3:] == [JP, SG, HK]
    assert result["control_error"] == "switch_verification_failed"


def test_all_down_no_blind_write(sim):
    sim.failed.update(tg._expected_routes())
    sample = tg.probe()
    assert not sample["ok"] and sample["healthy_routes"] == 0
    assert sample["attempts"] == 2 and not sim.writes


@pytest.mark.parametrize("failed", [[HK], [HK, JP, SG]])
def test_independent_route_preferred_and_survives_hk_outage(sim, monkeypatch, failed):
    monkeypatch.setenv("QP_TELEGRAM_INDEPENDENT_ENABLED", "1")
    sim.failed.update(failed)
    sample = tg.probe()
    assert sample["ok"] and sample["independent_ok"]
    assert sample["switched"] == {"from": HK, "to": tg.INDEPENDENT}
    assert [row["name"] for row in sample["routes"]] == [HK, tg.INDEPENDENT, JP, SG]


def test_missing_independent_route_blocks_writes_when_enabled(monkeypatch):
    monkeypatch.setenv("QP_TELEGRAM_INDEPENDENT_ENABLED", "1")
    conn = Mock()
    data = {"type": "Selector", "all": [HK, JP, SG], "now": HK}
    response = SimpleNamespace(status=200, read=lambda n: json.dumps(data))
    conn.getresponse.return_value = nullcontext(response)
    monkeypatch.setattr(tg.http.client, "HTTPConnection", lambda *args, **kw: conn)
    with pytest.raises(ValueError, match="configuration"):
        tg._controller()


def test_control_outage_keeps_real_measurement_and_disables_switches(sim, monkeypatch):
    control = Mock(side_effect=TimeoutError("sensitive"))
    monkeypatch.setattr(tg, "_controller", control)
    sample = tg.probe()
    assert sample["ok"] and sample["degraded"] and sample["selected"] is None
    assert sample["control_error"] == "TimeoutError" and "sensitive" not in str(sample)
    control.assert_called_once_with()


def test_racing_admin_change_does_not_trigger_rollback(sim, monkeypatch):
    sim.broken_entry.update(tg._expected_routes())
    control = Mock(side_effect=[HK, JP, JP])
    monkeypatch.setattr(tg, "_controller", control)
    result = tg.probe()
    assert not result["ok"] and result["selected"] == JP and not result["switched"]
    assert all(not call.args for call in control.call_args_list)


def test_ambiguous_put_checks_selected_route_before_reverting(sim, monkeypatch):
    sim.failed.add(HK)
    sim.broken_entry.add(JP)
    control = tg._controller

    def ambiguous(method="GET", target=None):
        result = control(method, target)
        if target == JP:
            raise TimeoutError
        return result

    monkeypatch.setattr(tg, "_controller", ambiguous)
    assert not tg.probe()["ok"]
    assert sim.writes == [JP, HK]


@pytest.mark.parametrize("rc,http,ok", [(0, "302", True), (0, "502", False), (60, "000", False), (28, "000", False)])
def test_no_follow_explicit_proxy_tls_no_token_and_retry_budget(monkeypatch, rc, http, ok):
    run = Mock(return_value=SimpleNamespace(returncode=rc, stdout=http))
    monkeypatch.setattr(tg.subprocess, "run", run)
    monkeypatch.setattr(tg.time, "sleep", lambda _: None)
    result = tg._measure(7890)
    assert result["ok"] == ok and run.call_count == (1 if ok or rc == 60 else 2)
    cmd = run.call_args.args[0]
    assert cmd[-1] == "https://api.telegram.org/" and "http://127.0.0.1:7890" in cmd
    assert cmd[1] == "--disable" and "--noproxy" in cmd and "--max-time" in cmd
    assert not {"-L", "--location", "--insecure", "-k"}.intersection(cmd)


@pytest.mark.parametrize("all_nodes", [[HK], [HK, SG, JP], [HK, JP, "DIRECT"]])
def test_selector_drift_blocks_routing_writes(monkeypatch, all_nodes):
    conn = Mock()

    data = {"type": "Selector", "all": all_nodes, "now": HK}
    conn.getresponse.return_value = nullcontext(SimpleNamespace(status=200, read=lambda n: json.dumps(data)))
    monkeypatch.setattr(tg.http.client, "HTTPConnection", lambda *args, **kw: conn)
    with pytest.raises(ValueError, match="configuration"):
        tg._controller()
    assert conn.request.call_args.args[:2] == ("GET", "/proxies/QP-Telegram")
