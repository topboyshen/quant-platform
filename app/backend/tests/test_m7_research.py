"""M7.2 research read APIs: backtests, AI records, projects."""

from __future__ import annotations

import datetime as dt

from sqlalchemy import delete
from sqlalchemy.orm import Session

from qp.models.research import (
    AiMessage,
    AiSession,
    AiTask,
    BacktestEquity,
    BacktestRun,
    BacktestTrade,
    Branch,
    Project,
)

NOW = dt.datetime(2026, 11, 12, 15, 30)


def cleanup(engine) -> None:
    with Session(engine) as session:
        for model in (
            BacktestEquity,
            BacktestTrade,
            BacktestRun,
            AiMessage,
            AiSession,
            AiTask,
            Branch,
            Project,
        ):
            session.execute(delete(model))
        session.commit()


def seed(engine) -> None:
    with Session(engine) as session:
        session.add(
            BacktestRun(
                run_id=7,
                strategy_name="etf-trend",
                symbol="510300",
                timeframe="1d",
                status="success",
                market="cn",
                start_date="2025-01-01",
                end_date="2026-08-01",
                initial_capital=100000,
                created_at=NOW,
            )
        )
        session.add(BacktestEquity(run_id=7, point_index=0, point_time="2026-08-01", point_value=101000.0))
        session.add(
            BacktestTrade(
                run_id=7, trade_index=0, trade_time="2026-08-01", side="buy", price=4.1, amount=1000, profit=12.5
            )
        )
        session.add(Project(id=1, public_id="proj-1", name="etf-trend", status="active", revision=3, goal="improve"))
        session.add(Branch(id=1, public_id="branch-1", project_id=1, name="main", status="active", revision=2))
        session.add(
            AiTask(
                id=1,
                market="cn",
                symbol="510300",
                model="kimi-k3",
                status="completed",
                result_json={"decision": "buy", "confidence": 72},
                created_at=NOW,
            )
        )
        session.add(AiSession(id="sess-1", title="chat", market="cn", symbol="510300", created_at=NOW, updated_at=NOW))
        session.add(AiMessage(id=1, session_id="sess-1", role="user", content="hi", created_at=NOW))
        session.commit()


def _token(engine, name: str = "m7-research", scope: str = "research:read") -> str:
    from qp.auth.sessions import create_service_token

    with Session(engine) as s:
        tok = create_service_token(s, name, [scope])
        s.commit()
    return tok


def test_research_endpoints(engine, client):
    cleanup(engine)
    try:
        seed(engine)
        h = {"authorization": f"Bearer {_token(engine)}"}

        backtests = client.get("/api/research/backtests", headers=h).json()
        assert backtests["total"] == 1
        assert backtests["rows"][0]["run_id"] == 7

        detail = client.get("/api/research/backtests/7", headers=h).json()
        assert detail["counts"] == {"equity_points": 1, "trades": 1}
        assert detail["trades"][0]["profit"] == 12.5
        assert client.get("/api/research/backtests/999", headers=h).status_code == 404

        projects = client.get("/api/research/projects", headers=h).json()
        assert projects["rows"][0]["branches"][0]["name"] == "main"

        tasks = client.get("/api/research/ai/tasks", headers=h).json()
        assert tasks["rows"][0]["decision"] == "buy"
        sessions = client.get("/api/research/ai/sessions", headers=h).json()
        assert sessions["rows"][0]["id"] == "sess-1"
        messages = client.get("/api/research/ai/sessions/sess-1/messages", headers=h).json()
        assert messages["rows"][0]["content"] == "hi"
    finally:
        cleanup(engine)


def test_retired_profit_routes_are_unregistered():
    from qp.api.main import app

    paths = app.openapi()["paths"]
    assert "/api/research/backtests" in paths
    assert not any(path.startswith("/api/research/profit/") for path in paths)


def test_research_requires_auth(client):
    assert client.get("/api/research/backtests").status_code == 401


def test_backtest_trade_windows(engine, client):
    samples = {101: range(1, 502), 102: range(1, 4), 103: range(1, 501), 104: range(0), 105: range(3)}
    equity = [{"index": i, "time": f"2026-08-{i:02d}", "value": 100000.0 + i} for i in (1, 2, 3)]
    headers = {"authorization": f"Bearer {_token(engine, 'backtest-trade-windows')}"}
    try:
        with Session(engine) as session:
            for run_id, indices in samples.items():
                session.add(BacktestRun(run_id=run_id))
                session.add_all(
                    BacktestEquity(run_id=run_id, point_index=e["index"], point_time=e["time"], point_value=e["value"])
                    for e in reversed(equity)
                )
                session.add_all(
                    BacktestTrade(run_id=run_id, trade_index=i, profit=float(i), reason=f"run-{run_id}")
                    for i in indices
                )
            session.commit()

        for run_id, indices in samples.items():
            url = f"/api/research/backtests/{run_id}"
            for params, window in (({}, indices[:500]), ({"trades": "latest"}, indices[::-1][:500])):
                response = client.get(url, params=params, headers=headers)
                assert response.status_code == 200
                detail = response.json()
                assert detail["run"]["run_id"] == run_id
                assert detail["counts"] == {"equity_points": 3, "trades": len(indices)}
                assert detail["equity"] == equity
                assert [(t["index"], t["profit"], t["reason"]) for t in detail["trades"]] == [
                    (i, float(i), f"run-{run_id}") for i in window
                ]

        assert client.get("/api/research/backtests/101?trades=latest").status_code == 401
        other = {"authorization": f"Bearer {_token(engine, 'backtest-other-scope', 'market:read')}"}
        assert client.get("/api/research/backtests/101?trades=latest", headers=other).status_code == 403
        assert client.get("/api/research/backtests/999?trades=latest", headers=headers).status_code == 404
    finally:
        with Session(engine) as session:
            for model in (BacktestTrade, BacktestEquity, BacktestRun):
                session.execute(delete(model).where(model.run_id.in_(samples)))
            session.commit()
