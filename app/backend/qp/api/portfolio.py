"""Session-only on-demand account valuations. Public quotes never receive account identifiers."""

from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from qp.auth.sessions import resolve_session
from qp.config import get_settings
from qp.db import get_engine
from qp.market.etf_quotes import read_etf_quotes
from qp.signals.chain_base import CST
from qp.signals.valuation import account_inputs, phase, value_account

router = APIRouter()


@router.get("/api/market/portfolio")
def portfolio(request: Request) -> JSONResponse:
    cookie = request.cookies.get(get_settings().cookie_name)
    if not cookie:
        raise HTTPException(401)
    with Session(get_engine(), autoflush=False) as db:
        db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        if resolve_session(db, cookie) is None:
            raise HTTPException(401)
        db.expunge_all()
        now = dt.datetime.now(CST)
        ledger, window = account_inputs(db, now)
    # Release the read transaction before reaching the market proxy. No API
    # parameters choose the provider, symbols, account or historical cutoff.
    if window is not None:
        active = phase(window, now) == "trading" and ledger["counts"]["holding"]
        stocks = any(row.get("asset") == "stock" and row["state"] == "holding" for row in ledger["rows"])
        quotes = read_etf_quotes(now=now) if active and not stocks else {}
        ledger["valuation"] = value_account(ledger, window, now=now, quotes=quotes)
    return JSONResponse(jsonable_encoder(ledger), headers={"Cache-Control": "private, no-store"})
