"""A sealed replay, an excluded diagnostic and adverse clock cases."""

import datetime as dt
import hashlib
import json
import sys

import pytest
from test_return_sources_forward import D, record, save
from test_return_sources_forward import folder as observer_files
from test_rotation_study import decision, make_plan, sample

from qp.market.kline import DailyBar
from qp.research.full_cost.observer import compile_observation, main
from qp.research.full_cost.replica import replay, validate_gate
from qp.research.personal.report import encoded
from qp.research.rotation_snapshot import envelope
from qp.research.rotation_study import analyze
from qp.signals.rotation_shadow_data import CODES, _digest, parameters
from qp.signals.rotation_shadow_replay import _trade

base_folder = observer_files


def plan_for(day, blocked=True):
    plan = make_plan(day)
    risk = {
        **plan["risk"],
        "observed_at": f"{day}T15:25:00+08:00",
        "created_at": f"{day}T15:24:00+08:00",
        "status": "fresh",
        "level": "critical" if blocked else "ok",
        "snapshot_isolation": "repeatable read",
        "observation_id": 5,
        "used_previous_ok": False,
    }
    return {
        **plan,
        "risk": risk,
        "blocked": sorted(CODES) if blocked else [],
        "plan_id": 3,
        "ew_matches_pool": True,
        "input_sha256": "1" * 64,
        "parameters_sha256": _digest(parameters()),
    }


def snapshot(day=D, n=3, *, sealed=True, blocked=True, available=True):
    data = sample(n, False)
    plan = plan_for(day, blocked)
    cash, shares = 1_000_000.0, {}
    for i, row in enumerate(data["days"]):
        d = day + dt.timedelta(days=i)
        row.update(day=str(d), session=19 + i)
        row["input_sha256"] = _digest([[c, str(d), *row["prices"][c]] for c in sorted(CODES)])
        if not i:
            continue
        if i == 1:
            prices = {c: DailyBar(d, *v) for c, v in row["prices"].items()}
            cash, fills, traded, before = _trade(
                cash, shares, dict.fromkeys(plan["ranked"][:8], 1 / 8), prices, increase_blocked=set(plan["blocked"])
            )
            row["execution"].update(
                plan=plan,
                fills=fills,
                before=before,
                after=round(cash + sum(shares.values()) * 10, 4),
                turnover=round(traded / before, 4),
            )
            if sealed:
                seal = decision(plan)
                row["execution"]["seal"] = (
                    seal if available else envelope({**seal["data"], "score": {"reason": "unverified_archive"}})
                )
        row.update(cash=cash, shares=shares.copy(), nav=round(cash + sum(shares.values()) * 10, 4))
    data["sessions"] = [r["day"] for r in data["days"]]
    return envelope(data)


def test_same_plan_cash_replica_with_action_coverage_and_no_scaled_quantities(tmp_path):
    s = snapshot(blocked=False)
    old = encoded(s)
    result = analyze(s)
    x = replay(s, result, diagnostic=False)
    book = x["costs"]["standard"]["price_only"]["books"]["G"]
    assert x["costs"]["standard"]["with_actions"] is None
    assert book["stats"]["fills"] == 8 and book["stats"]["net"] < 0
    assert x["scaled_nonlots"] > 0 and x["added_periods"] == 0
    assert all(n[0] % 100 == 0 for n in book["daily"][0]["positions"].values())
    assert old == encoded(s)
    path = tmp_path / "events.json"
    ds = s["data"]["sessions"][1:]
    code = s["data"]["days"][1]["execution"]["plan"]["ranked"][0]
    obj = {
        "input_sha256": s["sha256"],
        "sessions": ds,
        "codes": sorted(CODES),
        "complete": True,
        "events": [{"day": ds[1], "code": code, "kind": "dividend", "value": 0.1}],
    }
    pin = save(path, obj)
    x = replay(s, result, diagnostic=False, actions=(path, pin))
    adjusted = x["costs"]["standard"]["with_actions"]["books"]["G"]
    assert adjusted["stats"]["receivable"] > 0
    assert adjusted["stats"]["price_net"] == book["stats"]["net"]
    assert adjusted["stats"]["cash"] == book["stats"]["cash"]
    with pytest.raises(ValueError, match="digest"):
        replay(s, result, diagnostic=False, actions=(path, "0" * 64))
    with pytest.raises(ValueError, match="coverage"):
        replay(s, result, diagnostic=False, actions=(path, save(path, {**obj, "complete": False})))
    with pytest.raises(ValueError, match="invalid action"):
        replay(s, result, diagnostic=False, actions=(path, save(path, {**obj, "events": obj["events"] * 2})))


def test_original_diagnostic_cannot_credit_ai_or_open_through_gate():
    s = snapshot(sealed=False)
    r = analyze(s)
    out = replay(s, r, diagnostic=True)
    books = out["costs"]["standard"]["price_only"]["books"]
    assert set(books) == {"G", "L"}
    assert books["G"]["stats"]["end"] == 300000
    assert len(books["G"]["checks"][0]["restricted"]) == 8
    assert len(books["L"]["checks"][0]["restricted"]) == 40
    with pytest.raises(ValueError, match="boundary"):
        replay(s, r, diagnostic=False)
    with pytest.raises(ValueError, match="drift"):
        replay(s, {**r, "valid_score_periods": 11}, diagnostic=True)


@pytest.mark.parametrize(
    "mutate", ["late_receipt", "seal_after_execution", "risk_after_plan", "replaced_gate", "absent_risk"]
)
def test_clocks_and_gate_are_mandatory(mutate):
    snap = snapshot()
    result = analyze(snap)
    ex = snap["data"]["days"][1]["execution"]
    seal = ex["seal"]["data"]
    if mutate == "late_receipt":
        seal["score"]["receipt"]["finished_at"] = f"{D}T15:51:00+08:00"
    elif mutate == "seal_after_execution":
        seal["sealed_at"] = f"{D + dt.timedelta(days=1)}T10:00:00+08:00"
    elif mutate == "risk_after_plan":
        ex["plan"]["risk"]["observed_at"] = f"{D}T16:00:00+08:00"
    elif mutate == "replaced_gate":
        ex["plan"]["blocked"] = []
    else:
        del ex["plan"]["risk"]["snapshot_isolation"]
    ex["seal"] = envelope(seal)
    changed = envelope(snap["data"])
    with pytest.raises(ValueError):
        replay(changed, {**result, "input_sha256": changed["sha256"]}, diagnostic=False)


def test_risk_unknown_never_uses_yesterday():
    plan = plan_for(D)
    plan["risk"].update(status="assessment_pending", level=None, observation_id=None, observed_at=None, created_at=None)
    assert validate_gate(plan) == set(CODES)
    plan["risk"].update(used_previous_ok=True)
    with pytest.raises(ValueError, match="binding"):
        validate_gate(plan)


@pytest.fixture()
def folder(base_folder):
    observer, _, source, protocol, diagnostic = base_folder
    snap = snapshot(dt.date(2026, 12, 11), 10, sealed=False)
    save(diagnostic / "inputs.json", snap)
    pin = save(diagnostic / "result.json", analyze(snap))
    p = observer / "registration.json"
    digest = save(p, {**json.loads(p.read_bytes()), "baseline_input": snap["sha256"], "baseline_result_sha256": pin})
    return observer, digest, source, protocol, diagnostic


def test_immutable_chain_wait_then_consume_first_sealed_fallback_and_no_replacement(folder, tmp_path, monkeypatch):
    before = compile_observation(*folder, D - dt.timedelta(days=1))
    assert before["replica"] is None and before["audit"]["records"] == 0
    with pytest.raises(ValueError, match="missing"):
        compile_observation(*folder, D)
    prior = record(folder, D, 18, None, score_coverage=False, errors=["missing_score"])
    next_day = D + dt.timedelta(days=1)
    s = snapshot(next_day, 1, available=False)
    prior = record(folder, next_day, 19, prior, seal=s["data"]["days"][1]["execution"]["seal"])
    assert compile_observation(*folder, next_day)["replica"] is None
    last = next_day + dt.timedelta(days=1)
    digest = record(folder, last, 20, prior, study=s, study_result=analyze(s))
    out = compile_observation(*folder, last)
    assert out["replica"]["costs"]["standard"]["price_only"]["comparisons"]["A-G"]["spread"] == 0
    assert out["audit"]["valid_periods"] == 0 and not out["promotion_allowed"]
    path = tmp_path / "audit.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "observer",
            "--observations",
            str(folder[0]),
            "--registration-sha256",
            folder[1],
            "--source",
            str(folder[2]),
            "--protocol",
            str(folder[3]),
            "--baseline",
            str(folder[4]),
            "--as-of",
            str(last),
            "--out",
            str(path),
        ],
    )
    assert main() == 0 and json.loads(path.read_bytes()) == out
    assert main() == 2
    assert hashlib.sha256((folder[0] / "records" / f"{last}.json").read_bytes()).hexdigest() == digest
    file = folder[0] / "records" / f"{next_day}.json"
    file.write_bytes(file.read_bytes() + b" ")
    with pytest.raises(ValueError, match="chain"):
        compile_observation(*folder, last)
