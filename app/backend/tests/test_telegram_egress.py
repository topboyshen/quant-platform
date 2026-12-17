"""Exercise urllib's real proxy, redirect and HTTP error handlers without a network."""

import io
import ssl
import urllib.error
import urllib.request
import urllib.response

import pytest

from qp.collect import legacy
from qp.jobs.inventory import evaluate, recovery_evidence

API = "https://api.telegram.org/"
DOCS = "https://core.telegram.org/bots"
KEY = "egress:telegram_api"


@pytest.fixture
def probe(monkeypatch):
    calls = []
    delays = []
    monkeypatch.setattr(legacy, "PROXY", "http://proxy.test:7890")
    monkeypatch.setattr(urllib.request, "proxy_bypass", lambda host: False)
    monkeypatch.setattr(legacy.time, "sleep", delays.append)

    def run(*outcomes, target="telegram_api", proxy=True):
        monkeypatch.setattr(legacy, "EGRESS_TARGETS", [(target, API, proxy)])
        replies = iter(outcomes)

        def https_open(self, req):
            calls.append((req.full_url, req.host, req.get_method(), req.timeout))
            reply = next(replies)
            if isinstance(reply, Exception):
                raise reply
            headers = {"location": DOCS} if reply == 302 else {}
            response = urllib.response.addinfourl(io.BytesIO(), headers, req.full_url, reply)
            response.msg = "test"
            return response

        monkeypatch.setattr(urllib.request.HTTPSHandler, "https_open", https_open)
        return legacy.egress()[0]

    return run, calls, delays


@pytest.mark.parametrize("proxy", [True, False])
def test_telegram_redirect_is_a_healthy_api_response_even_if_docs_are_down(probe, proxy):
    run, calls, delays = probe
    row = run(302, 503, target="telegram_api" if proxy else "telegram_direct", proxy=proxy)
    assert calls == [(API, "proxy.test:7890" if proxy else "api.telegram.org", "GET", 15 if proxy else 4)]
    assert row["ok"] and row["status"] == 302 and not delays
    if proxy:
        assert recovery_evidence({"egress": [row]}, [], 0, {KEY}) == {KEY}


def test_other_targets_still_follow_redirects(probe):
    run, calls, delays = probe
    row = run(302, 503, target="dolthub")
    assert [call[0] for call in calls] == [API, DOCS]
    assert not row["ok"] and row["status"] == 503 and not delays


def test_transient_proxy_error_gets_one_fresh_get_on_the_same_route(probe):
    run, calls, delays = probe
    row = run(urllib.error.URLError(TimeoutError("private detail")), 302)
    assert calls == [(API, "proxy.test:7890", "GET", 15)] * 2
    assert len(delays) == 1 and 0 < delays[0] <= 3
    assert row["ok"] and row["status"] == 302 and "error" not in row
    assert row["attempts"] == 2 and row["first_error"] == "TimeoutError"
    assert "private detail" not in str(row)
    assert evaluate({"egress": [row]}, [], 0) == []


def test_persistent_proxy_failure_still_fires_and_cannot_resolve(probe):
    run, calls, delays = probe
    row = run(ssl.SSLEOFError(), ConnectionResetError(), 302)
    assert len(calls) == 2 and len(delays) == 1
    assert not row["ok"] and row["error"] == "ConnectionResetError"
    assert row["first_error"] == "SSLEOFError" and "status" not in row
    snap = {"egress": [row]}
    assert [alert[0] for alert in evaluate(snap, [], 0)] == [KEY]
    assert recovery_evidence(snap, [], 0, {KEY}) == set()


@pytest.mark.parametrize(
    "target,proxy,outcome",
    [
        ("telegram_direct", False, TimeoutError()),
        ("gstatic_204", True, TimeoutError()),
        ("telegram_api", True, urllib.error.URLError(ssl.SSLCertVerificationError())),
        ("telegram_api", True, 503),
    ],
)
def test_retry_is_limited_to_telegram_proxy_transport_errors(probe, target, proxy, outcome):
    run, calls, delays = probe
    row = run(outcome, 200, target=target, proxy=proxy)
    assert len(calls) == 1 and not delays
    assert not row["ok"]
