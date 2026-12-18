"""Local selector simulation. Never contact a production controller or use a bot token."""

import json
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import quote

import pytest

from qp.collect import telegram_egress as tg

HK, JP, SG = tg.PRIMARY, "QP-TG-JP", "QP-TG-SG"
GOOD = {"ok": True, "status": 302, "ms": 100}
BAD = {"ok": False, "error": "curl_28", "ms": 6000}


@pytest.fixture
def sim(monkeypatch):
    state = SimpleNamespace(
        now=HK,
        default=HK,
        relay=HK,
        preferred=True,
        extra_ok=True,
        writes=[],
        failed=set(),
        broken_entry=set(),
        clock=1000,
    )

    def control(method="GET", target=None):
        if method == "PUT":
            state.writes.append(target)
            state.now = target
        return state.now, state.default

    def get(port):
        if port == tg.ENTRY:
            route = state.relay if state.now == tg.SHARED else state.now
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


@pytest.fixture
def shared(sim, monkeypatch):
    monkeypatch.setenv("QP_TELEGRAM_INDEPENDENT_ENABLED", "1")
    sim.now = sim.default = tg.SHARED
    sim.network = Mock(return_value=True)
    monkeypatch.setattr(tg, "_shared_route", lambda: (sim.relay, sim.preferred))
    monkeypatch.setattr(tg, "_extra_telegram_ok", lambda name: sim.extra_ok)
    monkeypatch.setattr(tg, "_network_ok", sim.network)
    return sim


def test_shared_failover_and_failback_follow_mihomo_without_writes(shared):
    shared.failed.update([HK, JP, SG])
    shared.relay = tg.INDEPENDENT
    outage = tg.probe()
    assert outage["ok"] and outage["healthy_routes"] == 1 and outage["independent_ok"]
    assert outage["effective_route"] == tg.INDEPENDENT
    assert [r["name"] for r in outage["routes"]] == [HK, tg.INDEPENDENT, JP, SG]

    shared.failed.clear()
    shared.relay = HK
    shared.clock += 1
    recovery = tg.probe({**outage, "consecutive": True})
    assert recovery["ok"] and recovery["healthy_routes"] == 4
    assert recovery["effective_route"] == HK
    for sample in (outage, recovery):
        assert sample["selected"] == tg.SHARED and sample["switched"] is None
    assert not shared.writes


def test_common_outage_during_native_detection_does_not_pin_jd(shared):
    shared.failed.update([HK, JP, SG])
    shared.network.return_value = False
    sample = tg.probe()
    assert not sample["ok"] and sample["independent_ok"]
    assert sample["selected"] == tg.SHARED and not shared.writes


def test_native_failover_during_recheck_reports_new_carrier_without_override(shared):
    shared.failed.update([HK, JP, SG])

    def failover():
        shared.relay = tg.INDEPENDENT
        return True

    shared.network.side_effect = failover
    sample = tg.probe()
    assert sample["ok"] and sample["selected"] == tg.SHARED
    assert sample["effective_route"] == tg.INDEPENDENT
    assert not shared.writes


def test_telegram_only_failure_holds_override_then_returns_to_shared(shared):
    shared.failed.add(HK)
    outage = tg.probe()
    assert outage["switched"] == {"from": tg.SHARED, "to": tg.INDEPENDENT}
    assert outage["ok"] and outage["effective_route"] == tg.INDEPENDENT
    shared.failed.clear()
    prev = tg.probe({**outage, "consecutive": True})
    for offset in (60, 120, 180, 240, 299, 300):
        shared.clock = 1000 + offset
        prev = tg.probe({**prev, "consecutive": True})
        assert prev["selected"] == (tg.SHARED if offset == 300 else tg.INDEPENDENT)
    assert prev["ok"] and prev["effective_route"] == HK
    assert shared.writes == [tg.INDEPENDENT, tg.SHARED]


def test_telegram_only_failure_on_jd_can_use_fixed_hk(shared):
    shared.relay = tg.INDEPENDENT
    shared.failed.add(tg.INDEPENDENT)
    sample = tg.probe()
    assert sample["ok"] and sample["effective_route"] == HK
    assert sample["switched"] == {"from": tg.SHARED, "to": HK}
    assert shared.writes == [HK]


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


@pytest.mark.parametrize("enabled, shared", [(False, False), (True, False), (True, True)])
def test_selector_default_matches_deployed_membership(monkeypatch, enabled, shared):
    monkeypatch.setenv("QP_TELEGRAM_INDEPENDENT_ENABLED", str(int(enabled)))
    members = [HK, JP, SG]
    if enabled:
        members.insert(1, tg.INDEPENDENT)
    if shared:
        members.insert(0, tg.SHARED)
    conn = Mock()
    data = {"type": "Selector", "all": members, "now": JP}
    conn.getresponse.return_value = nullcontext(SimpleNamespace(status=200, read=lambda n: json.dumps(data)))
    monkeypatch.setattr(tg.http.client, "HTTPConnection", lambda *args, **kw: conn)
    assert tg._controller() == (JP, members[0])


@pytest.mark.parametrize("drift", ["wrong_order", "unexpected_member", "bad_selection"])
def test_shared_selector_rejects_drift(monkeypatch, drift):
    monkeypatch.setenv("QP_TELEGRAM_INDEPENDENT_ENABLED", "1")
    members = [tg.SHARED, HK, tg.INDEPENDENT, JP, SG]
    data = {"type": "Selector", "all": members, "now": tg.SHARED}
    if drift == "wrong_order":
        members[:2] = [HK, tg.SHARED]
    elif drift == "unexpected_member":
        members.append("DIRECT")
    else:
        data["now"] = "DIRECT"
    conn = Mock()
    conn.getresponse.return_value = nullcontext(SimpleNamespace(status=200, read=lambda n: json.dumps(data)))
    monkeypatch.setattr(tg.http.client, "HTTPConnection", lambda *args, **kw: conn)
    with pytest.raises(ValueError):
        tg._controller()
    assert conn.request.call_args.args[0] == "GET"


@pytest.mark.parametrize("relay,expected", [("hk04", (HK, True)), ("jd-telegram", (tg.INDEPENDENT, False))])
def test_shared_route_reads_actual_relay_and_rejects_manual_pins(monkeypatch, relay, expected):
    conn = Mock()
    group = {"type": "Fallback", "all": ["hk04", "jd-telegram"], "now": relay, "fixed": ""}
    data = {"proxies": {HK: {"all": ["hk04"]}, tg.SHARED: group}}
    conn.getresponse.return_value = nullcontext(SimpleNamespace(status=200, read=lambda n: json.dumps(data)))
    monkeypatch.setattr(tg.http.client, "HTTPConnection", lambda *args, **kw: conn)
    assert tg._shared_route() == expected
    group["fixed"] = "hk02-retired"
    with pytest.raises(ValueError):
        tg._shared_route()


DMIT = ("DMIT-LAX-REALITY", "DMIT-LAX-Hy2")


def shared_route_data(relay, members=None, nodes=None):
    members = list(members or [*DMIT, "hk04", "jd-telegram"])
    proxies = {
        HK: {"all": ["hk04"]},
        tg.SHARED: {"type": "Fallback", "all": members, "now": relay, "fixed": ""},
    }
    if nodes is None:
        nodes = {name: {"type": "Vless" if name == DMIT[0] else "Hysteria2", "alive": True} for name in DMIT}
    proxies.update(nodes)
    return {"proxies": proxies}


def mock_controller(monkeypatch, data):
    conn = Mock()
    conn.getresponse.return_value = nullcontext(SimpleNamespace(status=200, read=lambda n: json.dumps(data)))
    monkeypatch.setattr(tg.http.client, "HTTPConnection", lambda *args, **kw: conn)
    return conn


@pytest.mark.parametrize(
    "relay,expected",
    [
        (DMIT[0], (DMIT[0], True)),
        (DMIT[1], (DMIT[1], False)),
        ("hk04", (HK, False)),
        ("jd-telegram", (tg.INDEPENDENT, False)),
    ],
)
def test_shared_route_accepts_extra_primary_relays(monkeypatch, relay, expected):
    mock_controller(monkeypatch, shared_route_data(relay))
    assert tg._shared_route() == expected


@pytest.mark.parametrize("drift", ["duplicate", "group_entry", "missing_alive", "qp_node", "reordered_tail"])
def test_shared_route_rejects_unexpected_extra_members(monkeypatch, drift):
    members = [*DMIT, "hk04", "jd-telegram"]
    nodes = {name: {"type": "Vless", "alive": True} for name in DMIT}
    if drift == "duplicate":
        members.insert(1, DMIT[0])
    elif drift == "group_entry":
        nodes[DMIT[0]] = {"all": [DMIT[1]], "now": DMIT[1]}
    elif drift == "missing_alive":
        del nodes[DMIT[0]]["alive"]
    elif drift == "qp_node":
        members.insert(0, JP)
        nodes[JP] = {"type": "Shadowsocks", "alive": True}
    else:
        members[-2:] = ["jd-telegram", "hk04"]
    mock_controller(monkeypatch, shared_route_data(DMIT[0], members, nodes))
    with pytest.raises(ValueError):
        tg._shared_route()


@pytest.mark.parametrize(
    "status,payload,expected",
    [(200, {"delay": 123}, True), (200, {"delay": 0}, False), (504, {"message": "Timeout"}, False), (200, {}, False)],
)
def test_extra_telegram_probe_reads_controller_delay(monkeypatch, status, payload, expected):
    conn = Mock()
    conn.getresponse.return_value = nullcontext(SimpleNamespace(status=status, read=lambda n: json.dumps(payload)))
    monkeypatch.setattr(tg.http.client, "HTTPConnection", lambda *args, **kw: conn)
    assert tg._extra_telegram_ok(DMIT[0]) is expected
    assert conn.request.call_args.args[0] == "GET"
    assert quote(DMIT[0], safe="") in conn.request.call_args.args[1]


def test_extra_primary_relay_is_not_degraded(shared):
    shared.relay = DMIT[0]
    shared.preferred = True
    sample = tg.probe()
    assert sample["ok"] and not sample["degraded"]
    assert sample["shared_route"] == sample["effective_route"] == DMIT[0]
    assert not shared.writes


def test_extra_primary_fallback_to_hk_is_degraded(shared):
    shared.relay = HK
    shared.preferred = False
    sample = tg.probe()
    assert sample["ok"] and sample["degraded"]
    assert sample["shared_route"] == sample["effective_route"] == HK
    assert not shared.writes


def test_extra_primary_telegram_failure_pins_hk_and_fails_back_after_hold(shared):
    shared.relay = DMIT[0]
    shared.broken_entry.add(DMIT[0])
    outage = tg.probe()
    assert outage["switched"] == {"from": tg.SHARED, "to": HK}
    assert outage["ok"] and outage["degraded"] and outage["selected"] == HK
    assert shared.writes == [HK]

    shared.broken_entry.clear()
    shared.extra_ok = False
    pinned = tg.probe({**outage, "consecutive": True})
    assert pinned["selected"] == HK and pinned["primary_healthy_since"] is None
    assert shared.writes == [HK]

    shared.extra_ok = True
    prev = tg.probe({**pinned, "consecutive": True})
    for offset in (60, 120, 180, 240, 299, 300):
        shared.clock = 1000 + offset
        prev = tg.probe({**prev, "consecutive": True})
        assert prev["selected"] == (tg.SHARED if offset == 300 else HK)
    assert prev["ok"] and prev["effective_route"] == DMIT[0]
    assert shared.writes == [HK, tg.SHARED]


def test_control_outage_keeps_real_measurement_and_disables_switches(sim, monkeypatch):
    control = Mock(side_effect=TimeoutError("sensitive"))
    monkeypatch.setattr(tg, "_controller", control)
    sample = tg.probe()
    assert sample["ok"] and sample["degraded"] and sample["selected"] is None
    assert sample["control_error"] == "TimeoutError" and "sensitive" not in str(sample)
    control.assert_called_once_with()


def test_racing_admin_change_does_not_trigger_rollback(sim, monkeypatch):
    sim.broken_entry.update(tg._expected_routes())
    control = Mock(side_effect=[(HK, HK), (JP, HK), (JP, HK)])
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
