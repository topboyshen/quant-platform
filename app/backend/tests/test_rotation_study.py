"""No production calendar, score file, or live account required."""

import datetime as dt
from types import SimpleNamespace

import pytest

from qp.research import rotation_snapshot as snap
from qp.research.etf_score import _scores_sha256
from qp.research.rotation_study import _blend, analyze
from qp.signals.eod import CST
from qp.signals.rotation_shadow_data import CODES, REBALANCE, TOP_K, DataIssue, parameters

DAY = dt.date(2026, 12, 11)
POOL = list(CODES)
SCORED = list(CODES[4:]) + list(CODES[:4])


def make_plan(day=DAY):
    return {
        "signal": str(day),
        "ranked": POOL,
        "universe": len(POOL),
        "ranking_sha256": snap._digest(POOL),
        "blocked": POOL,
        "previous": str(day - dt.timedelta(days=1)),
        "risk": {"decided_at": f"{day}T15:50:00+08:00"},
    }


def decision(plan, **changes):
    previous = plan["previous"]
    order = changes.get("order", SCORED)
    rows = [
        dict(code=c, eligible=True, score=1 / i, rank=i, name=c, reason="")
        for i, c in enumerate(order if len(set(order)) == len(POOL) else SCORED, 1)
    ]
    digest = _scores_sha256(rows)
    scores = {
        "version": snap.MODEL,
        "model_sha256": snap.MODEL_HASH,
        "cutoff": previous,
        "order": SCORED,
        "created_at": f"{previous}T16:55:00+08:00",
        "generated_at": f"{previous}T16:45:00+08:00",
        "reason": "available",
        "id": 5,
        "scores_sha256": digest,
        "rows": rows,
        "receipt": {"job_id": 9, "content_sha256": digest, "finished_at": f"{previous}T16:57:00+08:00"},
        **changes,
    }
    return snap.envelope(
        {"protocol": snap.PROTOCOL, "sealed_at": plan["signal"] + "T17:00:00+08:00", "score": scores, "plan": plan}
    )


def sample(n=1, use_scores=True):
    days = []
    for i in range(n + 1):
        day = DAY + dt.timedelta(days=i)
        row = {
            "day": str(day),
            "cash": 1000000.0,
            "nav": 1000000.0,
            "shares": {},
            "exposure": 0,
            "prices": {code: [10.0, 11.0, 9.0, 10.0, 100000.0] for code in CODES},
        }
        row["session"] = REBALANCE - 1 + i
        row["input_sha256"] = snap._digest([[c, str(day), *row["prices"][c]] for c in sorted(CODES)])
        if i and (i - 1) % REBALANCE == 0:
            plan = make_plan(day - dt.timedelta(days=1))
            row["execution"] = {"plan": plan, "before": row["cash"], "after": row["nav"], "fills": [], "turnover": 0}
            if use_scores:
                row["execution"]["seal"] = decision(plan)
        days.append(row)
    return {"protocol": snap.PROTOCOL, "parameters": parameters(), "days": days, "sessions": [r["day"] for r in days]}


def test_historical_never_uses_later_prediction_and_cost_stress_is_separate():
    r = analyze(snap.envelope(sample(1, False)))
    g = r["standard"]
    assert g["returns"]["G"] == g["returns"]["A"] == 0
    assert r["stress"]["returns"]["M"] < g["returns"]["M"] < 0
    assert g["periods"][0]["score_status"] == "historical_unbound"
    assert r["valid_score_periods"] == 0 and r["fallback_periods"] == 0
    assert r["historical_unbound_periods"] == 1 and g["spreads"]["A-G"] is None
    assert g["spreads"]["G-E"] == pytest.approx(g["spreads"]["M-E"] + g["spreads"]["G-M"])
    assert not r["promotion_allowed"]


def test_paired_months_keep_book_and_skip_incomplete_period():
    raw = sample(REBALANCE + 1)
    r = analyze(snap.envelope(raw))
    p, q = r["standard"]["periods"]
    assert p["complete"] and not q["complete"]
    assert r["valid_score_periods"] == 1
    assert not q["trades"]["M"]["fills"] or q["trades"]["M"]["turnover"] < 0.1
    assert p["trades"]["A"]["targets"] == SCORED[:TOP_K]
    assert p["trades"]["A"]["fills"] == []  # the day blocks all increases even for new AI picks
    assert p["trades"]["M"]["targets"] == POOL[:TOP_K]
    assert len(p["trades"]["E"]["targets"]) == len(POOL)


def test_score_effect_isolates_membership_and_fallback_never_resets_positions():
    raw = sample(REBALANCE + 1)
    first = raw["days"][1]["execution"]
    first["plan"]["blocked"] = []
    first["seal"] = decision(first["plan"])
    # Build a real expected G ledger using the original execution function.
    from qp.market.kline import DailyBar
    from qp.signals.rotation_shadow_replay import _trade

    positions = {}
    bars = {c: DailyBar(DAY, 10, 11, 9, 10, 100000.0) for c in POOL}
    cash, fills, traded, value = _trade(1000000, positions, dict.fromkeys(POOL[:8], 1 / 8), bars)
    nav = round(cash + 10 * sum(positions.values()), 4)
    first.update(fills=fills, turnover=round(traded / value, 4), after=nav)
    for row in raw["days"][1:]:
        row.update(cash=cash, shares=positions, nav=nav, exposure=round(1 - cash / nav, 4))
    last = raw["days"][-1]["execution"]
    last.update(before=nav, after=nav, seal=decision(last["plan"], reason="missing_previous_session"))
    r = analyze(snap.envelope(raw))
    assert r["fallback_periods"] == 1
    fallback = r["standard"]["periods"][-1]["trades"]
    assert fallback["A"]["targets"] == fallback["G"]["targets"]
    assert fallback["A"]["fills"] and not fallback["G"]["fills"]
    assert r["standard"]["ending_accounts"]["G"] != r["standard"]["ending_accounts"]["A"]


def test_blend_tie_and_incomplete_scores():
    plan = make_plan()
    assert _blend(plan, decision(plan, order=POOL[::-1]))[0] == POOL[:TOP_K]
    for reason in ("invalid_scores", "unverified_archive"):
        assert _blend(plan, decision(plan, reason=reason)) == (POOL[:TOP_K], reason)


@pytest.mark.parametrize(
    "bad",
    [
        {"cutoff": "2026-12-11"},
        {"model_sha256": "0" * 64},
        {"scores_sha256": "a" * 64},
        {"id": None},
        {"created_at": "2026-12-11T16:02:00+08:00"},
        {"receipt": {"job_id": 3, "finished_at": "2026-12-11T16:10:00+08:00"}},
        {"version": "another-model"},
        {"order": SCORED[:-1]},
        {"order": [SCORED[0]] * len(POOL)},
        {"created_at": "2026-12-11T19:00:00+08:00"},
        {"generated_at": "2026-12-11T10:30:00+08:00"},
    ],
)
def test_tampered_research_decision_rejected(bad):
    plan = make_plan()
    with pytest.raises(DataIssue):
        _blend(plan, decision(plan, **bad))


@pytest.mark.parametrize("bad", ["nav", "cash", "day", "fills", "open", "volume", "seal", "execution", "clock", "bar"])
def test_mismatch_never_produces_research_result(bad):
    raw = sample()
    row = raw["days"][1]
    if bad in ("nav", "cash"):
        row[bad] += 0.001
    elif bad == "day":
        row["day"] = str(DAY)
    elif bad == "fills":
        row["execution"]["fills"] = [{}]
    elif bad in ("open", "volume"):
        row["prices"][POOL[0]][0 if bad == "open" else -1] = 0
    elif bad == "seal":
        row["execution"]["seal"]["data"]["sealed_at"] = "2026-12-12T19:30:00+08:00"
    elif bad == "execution":
        del row["execution"]
    elif bad == "clock":
        row["execution"]["plan"]["signal"] = "2026-12-12"
    else:
        del row["prices"][POOL[0]]
    with pytest.raises(DataIssue):
        analyze(snap.envelope(raw))


def test_scores_require_a_real_frozen_version_and_complete_visible_pool(monkeypatch):
    monkeypatch.setattr(snap, "_receipt", lambda *args: {"job_id": 123})
    prior = DAY - dt.timedelta(days=1)
    stamp = dt.datetime.combine(prior, dt.time(17), tzinfo=CST)
    source = SimpleNamespace(
        id=42, model_sha256=snap.MODEL_HASH, generated_at=stamp, created_at=stamp, label_horizon=20
    )
    rows = [
        SimpleNamespace(code=c, name=c, reason="", eligible=True, score=1 / i, rank=i) for i, c in enumerate(POOL, 1)
    ]
    s = SimpleNamespace(scalar=lambda _: source, scalars=lambda _: rows)

    def read():
        return snap._scores(s, prior, stamp + dt.timedelta(days=1), POOL)

    assert read()["order"] == POOL
    source.generated_at = stamp + dt.timedelta(days=2)
    assert read()["reason"] == "invalid_score_clock"
    source.generated_at = stamp
    rows.pop()
    assert read()["reason"] == "invalid_scores"


def test_rehashed_changes_do_not_create_another_period_or_change_unheld_asset():
    raw = sample(2, False)
    rows = raw["days"]
    rows[-1]["prices"][CODES[-1]][3] = 10.5
    with pytest.raises(DataIssue, match="day digest"):
        analyze(snap.envelope(raw))
    raw = sample(2, False)
    raw["days"][-1]["session"] += 1
    with pytest.raises(DataIssue, match="index mismatch"):
        analyze(snap.envelope(raw))
    raw = sample(2, False)
    raw["days"][1]["execution"]["plan"]["ranked"] = POOL[:-1]
    with pytest.raises(DataIssue, match="ranking changed"):
        analyze(snap.envelope(raw))
    with pytest.raises(DataIssue, match="registered snapshot"):
        analyze(snap.envelope(raw), "0" * 64)


def test_cannot_relabel_a_later_order_or_score_value():
    plan = make_plan()
    for change in ("order", "score"):
        sealed = decision(plan)["data"]
        if change == "order":
            sealed["score"]["order"] = POOL
        else:
            sealed["score"]["rows"][0]["score"] = 0.0
        with pytest.raises(DataIssue):
            _blend(plan, snap.envelope(sealed))


def test_unsealed_days_are_not_accepted_in_forward_chain():
    raw = sample(REBALANCE + 1)
    del raw["days"][-1]["execution"]["seal"]
    with pytest.raises(DataIssue, match="mix historical"):
        analyze(snap.envelope(raw))


def test_rehashed_ohlc_inconsistency_and_missing_score_receipt():
    raw = sample()
    row = raw["days"][-1]
    row["prices"][POOL[-1]][0] = 20.0
    row["input_sha256"] = snap._digest([[c, row["day"], *row["prices"][c]] for c in sorted(CODES)])
    with pytest.raises(DataIssue, match="price or volume"):
        analyze(snap.envelope(raw))
    plan = make_plan()
    with pytest.raises(DataIssue, match="score identity"):
        _blend(plan, decision(plan, receipt=None))


@pytest.mark.parametrize(
    ("gap", "stress", "expected"),
    [
        (0.01, 0.01, "requires_independent_review"),
        (-0.01, -0.01, "stop_candidate"),
        (0.0, 0.0, "observe"),
        (0.01, -0.01, "observe"),
    ],
)
def test_first_review_keeps_fallback_and_freezes_the_only_look(gap, stress, expected):
    from qp.research.rotation_study import _first_review

    def path(edge, length):
        periods = []
        days = [{"day": "00", "accounts": {"A": {"nav": 1.0}, "G": {"nav": 1.0}}}]
        for i in range(1, length + 1):
            day = f"{i:02d}"
            score = "available" if i != 2 else "missing_previous_session"
            change = edge if i <= 13 else -0.9
            periods.append(dict(complete=True, score_status=score, through=day, returns={"A": change, "G": 0}))
            nav = days[-1]["accounts"]["A"]["nav"] * (1 + change)
            days.append({"day": day, "accounts": {"A": {"nav": nav}, "G": {"nav": 1.0}}})
        return {"days": days, "periods": periods}

    assert _first_review(path(gap, 12), path(stress, 12)) == {"disposition": "insufficient"}
    result = _first_review(path(gap, 13), path(stress, 13))
    assert result["disposition"] == expected
    assert result["first_review"]["fallback_periods"] == 1
    assert result["first_review"]["all_periods"] == 13
    assert result["first_review"]["net_A_minus_G"] == pytest.approx((1 + gap) ** 13 - 1)
    assert result == _first_review(path(gap, 14), path(stress, 14))
    if expected == "requires_independent_review":
        weak = path(gap, 13)
        weak["days"][4]["accounts"]["A"]["nav"] = 0.9
        assert _first_review(weak, path(stress, 13))["disposition"] == "observe"
