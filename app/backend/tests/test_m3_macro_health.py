"""Macro input availability is a data-quality alert, not a market-risk level."""

from __future__ import annotations

import datetime as dt

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from qp.jobs.market_health import health
from qp.models.signals import EodRun, RiskSnapshot

CST = dt.timezone(dt.timedelta(hours=8))
NOW = dt.datetime(2026, 12, 8, 17, 20, tzinfo=CST)
FUTURE_DAY = dt.date(2099, 1, 1)
FUTURE_AT = dt.datetime(2099, 1, 1, 0, 0, tzinfo=dt.UTC)


def _clean(engine) -> None:
    with Session(engine) as s:
        ids = list(s.scalars(select(EodRun.run_id).where(EodRun.decision_date == FUTURE_DAY)))
        if ids:
            s.execute(delete(RiskSnapshot).where(RiskSnapshot.run_id.in_(ids)))
            s.execute(delete(EodRun).where(EodRun.run_id.in_(ids)))
        s.commit()


def _seed(engine, *, level: str, missing: list[str], message: str = "") -> None:
    _clean(engine)
    with Session(engine) as s:
        run = EodRun(
            decision_date=FUTURE_DAY,
            attempt_no=1,
            status="success",
            details={"risk_state": {"level": level, "message": message}},
        )
        s.add(run)
        s.flush()
        s.add(
            RiskSnapshot(
                run_id=run.run_id,
                decision_at=FUTURE_AT,
                level=level,
                values={},
                sources={},
                observed_at={},
                available_at={},
                missing_fields=list(missing),
            )
        )
        s.commit()


def _macro_check(engine):
    with Session(engine) as s:
        rows = {c: (st, summary, detail) for c, st, summary, detail in health(s, now=NOW)}
    return rows["macro.data"]


def test_macro_data_without_snapshot_is_unknown(engine):
    _clean(engine)
    st, summary, detail = _macro_check(engine)
    assert st == "unknown"
    assert "no risk snapshot" in summary
    assert detail == {}


def test_macro_data_all_missing_is_non_market_warning(engine):
    _seed(engine, level="warning", missing=["vix", "us_10y", "crude_oil"], message="DATA_UNAVAILABLE")
    st, summary, detail = _macro_check(engine)
    assert st == "warning"
    assert "全缺" in summary and "非市场风险" in summary
    assert detail["decision_date"] == FUTURE_DAY.isoformat()
    assert detail["level"] == "warning"
    assert detail["missing_fields"] == ["vix", "us_10y", "crude_oil"]


def test_macro_data_partial_missing_is_non_market_warning(engine):
    _seed(engine, level="warning", missing=["vix"], message="DATA_PARTIAL: vix")
    st, summary, detail = _macro_check(engine)
    assert st == "warning"
    assert "部分缺失" in summary and "非市场风险" in summary
    assert detail["missing_fields"] == ["vix"]


def test_macro_data_unavailable_state_is_non_market_warning(engine):
    _seed(engine, level="unavailable", missing=[], message="RISK_REFRESH_FAILED: TimeoutError")
    st, summary, detail = _macro_check(engine)
    assert st == "warning"
    assert "不可用" in summary and "非市场风险" in summary
    assert "RISK_REFRESH_FAILED" in summary


def test_macro_data_complete_with_market_risk_is_ok(engine):
    _seed(engine, level="critical", missing=[], message="CRITICAL_WARNING: VIX=23.26 > 17.5")
    st, summary, detail = _macro_check(engine)
    assert st == "ok"
    assert "市场风险" in summary
    assert detail["level"] == "critical"
    assert detail["missing_fields"] == []
