"""Chain-level checks for the existing observer. Only invented sessions and files."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import sys
from pathlib import Path

import pytest
from test_rotation_study import decision, make_plan, sample

from qp.research.personal.report import encoded
from qp.research.return_sources.forward import FEEDS, audit, main
from qp.research.rotation_snapshot import PROTOCOL, envelope
from qp.research.rotation_study import analyze
from qp.signals.rotation_shadow_data import CODES, _digest

D = dt.date(2027, 1, 4)


def save(path: Path, obj):
    data = encoded(obj)
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


@pytest.fixture()
def folder(tmp_path):
    baseline = tmp_path / "diagnostic"
    observer = tmp_path / "observer"
    protocol = tmp_path / "protocol.md"
    code = tmp_path / "frozen"
    for d in (baseline, observer, code, observer / "records", observer / "preflight"):
        d.mkdir()
    snap = envelope(sample(10, False))
    save(baseline / "inputs.json", snap)
    plan = {
        "sources": {"read.py": save(code / "read.py", "archived")},
        "watch_sha256": save(observer / "watch.py", "unused"),
        "protocol": PROTOCOL,
        "protocol_sha256": save(protocol, "fixture"),
        "start": str(D),
        "through": "2027-03-31",
        "time": "2026-12-30T17:00:00+08:00",
        "observed_baseline_excluded": True,
        "promotion_allowed": False,
        "live_writes": False,
        "baseline_result_sha256": save(baseline / "result.json", analyze(snap)),
        "baseline_input": snap["sha256"],
    }
    pin = save(observer / "registration.json", plan)
    save(observer / "preflight" / "2026-12-30.json", {"study_result": {"valid_score_periods": 12}})
    return observer, pin, code, protocol, baseline


def record(folder, day, ix, prior, **fields):
    observed = {
        "as_of": str(day),
        "registration_sha256": folder[1],
        "prior_record_sha256": prior,
        "source_time": f"{day}T18:05:01+08:00",
        "is_open": True,
        "db_read_only": True,
        "promotion_allowed": False,
        "errors": [],
        "preflight": False,
        "session_index": ix,
        **fields,
    }
    return save(folder[0] / "records" / f"{day}.json", observed)


def test_preflights_diagnostics_and_absent_receipts_do_not_count(folder):
    result = audit(*folder, D - dt.timedelta(days=1))
    assert result["records"] == result["valid_periods"] == 0 and result["first_review"] is None
    assert result["required_periods"] == 12 and result["sessions_per_period"] == 20
    assert not result["promotion_allowed"] and not result["window_can_cover_review"]
    assert result["diagnostic_excluded"]["sessions"] == 10
    after = audit(*folder, D)
    assert after["missing_weekdays"] == [str(D)] and after["disposition"] == "incomplete_records"
    record(folder, D, 18, None, is_open=False)
    assert audit(*folder, D)["open_sessions"] == 0
    (folder[2] / "extra.py").write_text("modified")
    with pytest.raises(ValueError, match="drift"):
        audit(*folder, D)


@pytest.mark.parametrize(
    "bad",
    [
        {"preflight": True},
        {"source_time": "2027-01-04T09:10:11+08:00"},
        {"db_read_only": False},
        {"promotion_allowed": True},
        {"registration_sha256": "0" * 64},
        {"study_result": {}},
        {"is_open": None},
        {"seal": {}},
        {"score_coverage": True, "scores": []},
    ],
)
def test_untrusted_observation_fails_closed(folder, bad):
    record(folder, D, 18, None, **bad)
    with pytest.raises(ValueError):
        audit(*folder, D)


def test_tampered_or_missing_seal_never_reconstructs_a_decision(folder):
    prior = record(folder, D, 18, None)
    tomorrow = D + dt.timedelta(days=1)
    record(folder, tomorrow, 19, None)
    with pytest.raises(ValueError, match="chain"):
        audit(*folder, tomorrow)
    record(folder, tomorrow, 19, prior)
    with pytest.raises(ValueError, match="missing or extra decision"):
        audit(*folder, tomorrow)
    record(folder, tomorrow, 19, prior, seal=decision(make_plan(tomorrow)))
    with pytest.raises(ValueError, match="previous-session"):
        audit(*folder, tomorrow)


@pytest.mark.parametrize("available", [True, False])
def test_first_sealed_period_is_reconciliation_only_and_fallback_keeps_cash_path(folder, available):
    start = D + dt.timedelta(days=1)
    seal = decision(make_plan(start), archive_sha256="4" * 64)
    score = seal["data"]["score"]
    if available:
        scores = [
            {
                "horizon": h,
                "cutoff": str(D),
                "version": FEEDS[h][0],
                "model_sha256": FEEDS[h][1],
                "generated": score["generated_at"],
                "imported": score["created_at"],
                "archive_generated": f"{D}T17:15:00+08:00",
                "eligible": 40,
                "rows": 40,
                "eligible_codes": score["order"],
                "run_id": score["id"],
                "receipts": [
                    {"id": 9, "finished": score["receipt"]["finished_at"]},
                    {"id": 10, "finished": f"{D}T17:25:00+08:00"},
                ],
                "scores_sha256": score["scores_sha256"],
                "archive_sha256": "4" * 64,
            }
            for h in (5, 20)
        ]
        record(
            folder,
            D,
            18,
            None,
            score_coverage=True,
            scores=[scores[0], {**scores[1], "receipts": scores[1]["receipts"][:1]}],
        )
        with pytest.raises(ValueError, match="archive clock"):
            audit(*folder, D)
        prior = record(folder, D, 18, None, score_coverage=True, scores=scores)
        bad = {**score, "receipt": {**score["receipt"], "finished_at": f"{D}T16:59:00+08:00"}}
        record(folder, start, 19, prior, seal=envelope({**seal["data"], "score": bad}))
        with pytest.raises(ValueError, match="unbound previous-session"):
            audit(*folder, start)
    else:
        prior = record(folder, D, 18, None, score_coverage=False, errors=["score_20d_ValueError"])
        seal = envelope({**seal["data"], "score": {"reason": "unverified_archive"}})
    prior = record(folder, start, 19, prior, seal=seal)
    template = sample(20)
    days = [start + dt.timedelta(days=i) for i in range(29) if (start + dt.timedelta(days=i)).weekday() < 5]
    for i, day in enumerate(days):
        row = template["days"][i]
        row["day"] = str(day)
        row["input_sha256"] = _digest([[c, str(day), *row["prices"][c]] for c in sorted(CODES)])
        if not i:
            continue
        if i == 1:
            row["execution"].update(plan=seal["data"]["plan"], seal=seal)
        snapshot = envelope({**template, "days": template["days"][: i + 1], "sessions": list(map(str, days[: i + 1]))})
        study = analyze(snapshot)
        next_seal = {"seal": decision(make_plan(day), reason="unverified_archive")} if i == 20 else {}
        prior = record(folder, day, 19 + i, prior, study=snapshot, study_result=study, **next_seal)
        if i == 19:
            result = audit(*folder, day)
            assert result["valid_periods"] == 0 and result["partial_sessions"] == 19
    result = audit(*folder, days[-1])
    assert result["valid_periods"] == int(available) and result["complete_fallbacks"] == int(not available)
    assert result["complete_periods"] == 1 and result["first_review"] is None
    assert not result["promotion_allowed"] and result["disposition"] == "insufficient"
    last = folder[0] / "records" / f"{days[-1]}.json"
    tampered = json.loads(last.read_bytes())
    tampered["study_result"]["valid_score_periods"] = 12
    save(last, tampered)
    with pytest.raises(ValueError, match="replay mismatch"):
        audit(*folder, days[-1])


def test_cli_refuses_wrong_digest_without_printing_inputs(folder, monkeypatch, capsys):
    observer, _, code, protocol, baseline = folder
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "audit",
            "--observations",
            str(observer),
            "--source",
            str(code),
            "--protocol",
            str(protocol),
            "--baseline",
            str(baseline),
            "--registration-sha256",
            "bad",
            "--as-of",
            str(D),
        ],
    )
    assert main() == 2
    assert json.loads(capsys.readouterr().out) == {
        "disposition": "invalid_evidence",
        "promotion_allowed": False,
        "first_review": None,
    }
