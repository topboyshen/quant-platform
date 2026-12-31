"""Authenticated portfolio refresh, isolated from the collector and write path."""

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, text
from sqlalchemy.orm import Session
from test_account_ledger import book, reminder
from test_valuation import TUE, _at, _quote, _window

from qp.api import portfolio
from qp.auth.sessions import create_session
from qp.config import get_settings
from qp.models.core import Session as Login
from qp.models.core import User

URL = "/api/market/portfolio"


@pytest.fixture()
def signed_in(client, engine):
    with Session(engine) as s:
        user = User(
            username="p3_" + uuid.uuid4().hex,
            password_hash="disabled",
            hash_scheme="argon2",
            role="admin",
            source="test",
        )
        s.add(user)
        s.flush()
        uid = user.id
        token = create_session(s, user, 1, None, None)
        s.commit()
    client.cookies.set(get_settings().cookie_name, token)
    try:
        yield client
    finally:
        with Session(engine) as s:
            s.execute(delete(Login).where(Login.user_id == uid))
            s.execute(delete(User).where(User.id == uid))
            s.commit()


def test_cookie_required_before_any_account_or_quote_access(client, monkeypatch):
    monkeypatch.setattr(portfolio, "account_inputs", lambda *args: pytest.fail("read without login"))
    monkeypatch.setattr(portfolio, "read_etf_quotes", lambda **kwargs: pytest.fail("quote without login"))
    assert client.get(URL).status_code == 401
    assert client.get(URL, headers={"Authorization": "Bearer invalid"}).status_code == 401
    client.cookies.set(get_settings().cookie_name, "invalid")
    assert client.get(URL).status_code == 401
    assert client.post(URL).status_code == 405


@pytest.mark.parametrize("hour,want", [(10, "live"), (12, "close"), (16, "close")])
def test_refresh_is_read_only_and_releases_database_before_network(signed_in, monkeypatch, hour, want):
    cutoff = _at(TUE, hour)
    calls = []
    sessions = []

    def inputs(db, now):
        assert now == cutoff
        assert db.scalar(text("show transaction_read_only")) == "on"
        assert db.scalar(text("show transaction_isolation")) == "repeatable read"
        assert not db.dirty
        sessions.append(db)
        return book(reminder(), now=now), _window(now)

    def quotes(*, now):
        assert now == cutoff and not sessions[-1].in_transaction()
        calls.append(now)
        return _quote(now)

    monkeypatch.setattr(portfolio, "dt", SimpleNamespace(datetime=SimpleNamespace(now=lambda tz: cutoff)))
    monkeypatch.setattr(portfolio, "account_inputs", inputs)
    monkeypatch.setattr(portfolio, "read_etf_quotes", quotes)
    response = signed_in.get(URL + "?code=000000&at=2099-01-01")
    assert response.status_code == 200 and "no-store" in response.headers["cache-control"]
    data = response.json()
    assert calls == ([cutoff] if want == "live" else [])
    assert data["valuation"]["mode"] == want
    assert data["as_of"] == data["valuation"]["as_of"] == cutoff.isoformat()
    assert data["valuation"]["positions"][0]["event_id"] == data["rows"][0]["event_id"]


def test_source_unavailable_still_returns_funded_ledger(signed_in, monkeypatch):
    monkeypatch.setattr(portfolio, "account_inputs", lambda db, now: (book(reminder(), now=now), None))
    monkeypatch.setattr(portfolio, "read_etf_quotes", lambda **kwargs: pytest.fail("no calendar"))
    data = signed_in.get(URL).json()
    assert data.get("valuation") is None and data["counts"]["holding"] == 1


def test_stock_positions_never_send_a_ticker_or_mix_live_etf_quotes(signed_in, monkeypatch):
    from test_stock_account import leader

    cutoff = _at(TUE, 10)
    stock = leader(entry_date=TUE, expected_exit=None)
    ledger = book(stock, now=cutoff)
    assert ledger["counts"]["holding"] == 1
    monkeypatch.setattr(portfolio, "dt", SimpleNamespace(datetime=SimpleNamespace(now=lambda tz: cutoff)))
    monkeypatch.setattr(portfolio, "account_inputs", lambda db, now: (ledger, _window(now)))
    monkeypatch.setattr(portfolio, "read_etf_quotes", lambda **kwargs: pytest.fail("mixed marks"))
    response = signed_in.get(URL)
    assert response.status_code == 200 and response.json()["valuation"]["mode"] == "unavailable"
