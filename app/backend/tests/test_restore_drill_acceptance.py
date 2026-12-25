"""Exercise qp-restore-drill's embedded recovery gate offline with synthetic data."""

import datetime as dt
import json
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest

pytestmark = pytest.mark.assets

SCRIPT = Path(__file__).resolve().parents[2] / "deploy" / "bin" / "qp-restore-drill"
CST = ZoneInfo("Asia/Shanghai")
DAY = dt.date(2026, 12, 22)
NOW = dt.datetime(2026, 12, 23, 15, tzinfo=CST)
FILE = "qp-20261223T035002.dump"
SHA = "a" * 64
RECEIPT = dict(
    id=100,
    job="ops.backup",
    trigger="timer",
    status="succeeded",
    started_at="2026-12-23T03:50:02+08:00",
    finished_at="2026-12-23T03:51:00+08:00",
    file=FILE,
    bytes=20,
    sha256=SHA,
)


def gate_source() -> str:
    script = SCRIPT.read_text(encoding="utf-8")
    return script.split("<<'PY_RECOVERY'\n", 1)[1].split("\nPY_RECOVERY", 1)[0]


def load_gate() -> dict:
    namespace = {"__name__": "offline_probe"}
    exec(compile(gate_source(), "qp-restore-drill", "exec"), namespace)
    return namespace


def at(hour: int, minute: int, second: int = 0) -> dt.datetime:
    return dt.datetime(2026, 12, 22, hour, minute, second, tzinfo=CST)


DAYS = [DAY + dt.timedelta(days=i) for i in range(-50, 2) if (DAY + dt.timedelta(days=i)).weekday() < 5]


def report(actual: int = 1, expected: int = 1) -> dict:
    ok = actual == expected
    status = "PASS" if ok else "FAIL"
    check = dict(id="A7_outcomes", status=status, metrics=dict(actual=actual, expected=expected))
    return dict(verdict=status, failed=[] if ok else ["A7_outcomes"], warned=[], checks=[check])


class FakeSession:
    """Synthetic inputs for the real acceptance.evaluate and delivery_summary."""

    def __init__(self, gate: dict):
        self.gate = gate
        self.run = NS(
            run_id=7,
            decision_date=DAY,
            attempt_no=1,
            status="success",
            decision_outcome="normal",
            finished_at=at(15, 31),
            target_count=40,
            evaluated_count=40,
            failed_count=0,
            signal_count=0,
            allowed_signal_count=0,
            blocked_signal_count=0,
        )
        self.decisions = [
            NS(code=target.code, data_status="ok", decision_state="no_trigger", raw_trigger_count=0)
            for target in gate["acceptance"].TARGETS
        ]
        self.proof = NS(
            id=30,
            job_name="signals.acceptance",
            trigger="timer",
            status="succeeded",
            started_at=at(17, 50, 1),
            finished_at=at(17, 50, 5),
            result={},
        )
        self.sent = NS(
            id=21,
            created_at=at(17, 40),
            mode="live",
            status="sent",
            source_job_run_id=11,
            dedup_key="daily-combined:" + DAY.isoformat(),
            body=json.dumps({"attempts": {"latest": {"run_id": 7}}, "trade_date": DAY.isoformat()}),
        )
        self.attempts = [NS(ok=True, at=at(17, 41), detail={"message_id": 17, "send_job_run_id": 12, "attempt": 1})]
        self.mode = "shadow"
        self.outcomes = [(DAYS[-4], 1, 1)]
        self.allowed = [(DAYS[-4], 1)]
        self.jobs = {
            11: NS(job_name="research.etf_shadow_report", trigger="timer"),
            12: NS(job_name="notify.send", trigger="timer"),
            30: self.proof,
        }
        self.acceptance_jobs = [self.proof]

    def scalar(self, stmt):
        target = stmt.column_descriptions[0].get("entity")
        if target is self.gate["acceptance"].JobRun or target is self.gate["JobRun"]:
            return self.proof
        if target is self.gate["acceptance"].RiskSnapshot:
            return NS(level="low")
        if target is self.gate["acceptance"].IndexClose:
            return 4
        if target is self.gate["acceptance"].TradingDay or "FROM market.trading_day" in str(stmt):
            return 1
        if target is None:
            return 1
        raise AssertionError(str(stmt))

    def scalars(self, stmt):
        target = stmt.column_descriptions[0].get("entity")
        if target is self.gate["JobRun"] or target is self.gate["acceptance"].JobRun:
            return self.acceptance_jobs
        if target is self.gate["acceptance"].TargetDecision:
            return [] if " JOIN " in str(stmt) else self.decisions
        if target is self.gate["acceptance"].TrendSignal:
            return []
        if target is self.gate["Outbox"] or target is self.gate["acceptance"].Outbox:
            return [self.sent]
        if target is self.gate["acceptance"].DeliveryAttempt:
            return self.attempts
        if target is self.gate["acceptance"].EodRun:
            return [self.run]
        raise AssertionError(str(stmt))

    def execute(self, stmt):
        target = stmt.column_descriptions[0].get("name")
        if target == "code":
            return NS(all=lambda: [])
        if target == "decision_date":
            return NS(all=lambda: self.outcomes if len(stmt.column_descriptions) == 3 else self.allowed)
        raise AssertionError(str(stmt))

    def get(self, cls, ident):
        return self.jobs.get(ident)


@pytest.fixture()
def gate(monkeypatch):
    g = load_gate()
    session = FakeSession(g)

    monkeypatch.setitem(g, "scheduled_run", lambda s, day: s.run)
    monkeypatch.setattr(g["acceptance"], "scheduled_run", lambda s, day: s.run)
    monkeypatch.setattr(g["acceptance"], "_open_days", lambda s, today: [d for d in DAYS if d <= today])
    monkeypatch.setattr(g["acceptance"], "_strategy_summary", lambda s, today: {})
    monkeypatch.setitem(
        g, "list_open_days", lambda s, *, end, limit, descending: [d for d in DAYS[::-1] if d <= end][:limit]
    )
    monkeypatch.setitem(g, "weekday_gaps", lambda *a, **k: [])
    monkeypatch.setattr(
        g["acceptance"],
        "get_settings",
        lambda: NS(notify_max_attempts=5, signals_notify_mode=session.mode),
    )

    def rebuild_recorded(live: bool = True):
        old = session.mode
        session.mode = "live" if live else "shadow"
        recorded = g["acceptance"].evaluate(session, DAY, today=DAY, evaluation_run_id=30)
        recorded.update(generated_at=at(17, 50, 3).isoformat(), ok=True)
        session.proof.result = recorded
        session.mode = old
        assert g["acceptance"].accepted_timer_run(session.run, session.proof)

    rebuild_recorded()

    def run_daily(**overrides):
        kwargs = dict(receipt=RECEIPT, now=NOW, file=FILE, size=20, sha=SHA)
        result = overrides.pop("result", {})
        kwargs.update(overrides)
        g["evaluate"](
            session,
            DAY,
            DAY.isoformat(),
            kwargs["receipt"],
            kwargs["file"],
            kwargs["size"],
            kwargs["sha"],
            kwargs["now"],
            result,
        )
        return result

    def run_manual(now=NOW, day=DAY, result=None):
        result = {} if result is None else result
        g["evaluate_recovery"](session, day, day.isoformat(), now, result)
        return result

    return NS(g=g, session=session, run_daily=run_daily, run_manual=run_manual, rebuild_recorded=rebuild_recorded)


def find_check(gate_result: dict, check_id: str) -> dict:
    return next(item for item in gate_result["checks"] if item.get("id") == check_id)


def test_script_declares_modes_and_report_dimensions():
    text = SCRIPT.read_text(encoding="utf-8")
    for token in (
        "--backup-receipt",
        "--skip-acceptance",
        "STRUCTURE_ONLY",
        "daily_backup_acceptance=",
        "formal_daily_backup=",
        "backup_receipt=",
        "freshness=",
        "structure=",
        "dump_mode=",
        "acceptance_detail=",
        "recorded_acceptance=",
        "restore_status=",
        "upgrade_status=",
        "cleanup=",
        "order by started_at desc, id desc",
        "drop database if exists $DB",
        "drop database $DB",
    ):
        assert token in text, token


def test_two_independent_clocks(gate):
    result = gate.run_daily()
    assert result["diagnostic"]["a7"]["actual"] == 1
    assert result["diagnostic"]["a7"]["expected"] == 2
    assert result["diagnostic"]["verdict"] == "FAIL"
    assert result["recovery"]["a7"]["actual"] == 1
    assert result["recovery"]["a7"]["expected"] == 1
    assert result["verdict"] == "WARN"
    assert result["recorded_acceptance"] == "verified"


def test_a7_strict_ratio_missing_detail_duplicate_and_types(gate):
    g, s = gate.g, gate.session
    find_check(s.proof.result, "A7_outcomes")["metrics"]["ratio"] = 0.1
    with pytest.raises(ValueError):
        gate.run_daily()
    s.proof.result = g["acceptance"].evaluate(s, DAY, today=DAY, evaluation_run_id=30)
    s.proof.result.update(generated_at=at(17, 50, 3).isoformat(), ok=True)
    find_check(s.proof.result, "A7_outcomes")["metrics"].pop("short_days")
    with pytest.raises(ValueError):
        gate.run_daily()
    gate.rebuild_recorded()
    find_check(s.proof.result, "A7_outcomes")["metrics"]["actual"] = "1"
    with pytest.raises(ValueError):
        gate.run_daily()
    gate.rebuild_recorded()
    s.proof.result["checks"].append(dict(find_check(s.proof.result, "A7_outcomes")))
    with pytest.raises(ValueError):
        gate.run_daily()
    s.proof.result = g["acceptance"].evaluate(s, DAY, today=DAY, evaluation_run_id=30)
    s.proof.result.update(generated_at=at(17, 50, 3).isoformat(), ok=True)
    with pytest.raises(ValueError):
        gate.run_manual()


def test_a7_zero_sample_is_disclosed_as_warn(gate):
    g, s = gate.g, gate.session
    s.allowed = []
    s.outcomes = []
    gate.rebuild_recorded()
    result = gate.run_daily()
    assert result["coverage"] == "no_matured_A7_samples"
    assert result["verdict"] == "WARN"
    assert result["recovery"]["a7"] == {"actual": 0, "expected": 0, "status": "PASS", "short_days": []}
    bad = report(0, 0)
    bad["checks"][0]["metrics"]["ratio"] = 0.0
    with pytest.raises(ValueError):
        g["a7"](bad)


def test_recovery_debt_and_other_failures_block(gate):
    g, s = gate.g, gate.session
    s.outcomes = []
    result = {}
    with pytest.raises(ValueError):
        gate.run_daily(result=result)
    assert result["recorded_acceptance"] == "verified"
    s.outcomes = [(DAYS[-4], 1, 1)]
    bad_point = dict(g["acceptance"].evaluate(s, DAY, today=DAY, evaluation_run_id=30))
    bad_point["warned"] = ["A8_notify", "A9_duplicates"]
    bad_point["checks"] = list(bad_point["checks"])
    original = g["acceptance"].evaluate

    def fake_eval(session, day, *, today=None, evaluation_run_id=None):
        if today == DAY:
            return bad_point
        return original(session, day, today=today, evaluation_run_id=evaluation_run_id)

    g["acceptance"].evaluate = fake_eval
    try:
        with pytest.raises(ValueError):
            gate.run_daily()
    finally:
        g["acceptance"].evaluate = original


def test_proof_classification_missing_failed_duplicate_invalid_and_future(gate):
    g, s = gate.g, gate.session
    s.acceptance_jobs = []
    result = {}
    with pytest.raises(ValueError):
        gate.run_daily(result=result)
    assert result["recorded_acceptance"] == "missing"
    result = {}
    gate.run_manual(result=result)
    assert result["recorded_acceptance"] == "missing"
    assert result["verdict"] == "WARN"
    s.acceptance_jobs = [s.proof]
    s.proof.status = "failed"
    result = {}
    with pytest.raises(ValueError):
        gate.run_daily(result=result)
    assert result["recorded_acceptance"] == "failed"
    result = {}
    with pytest.raises(ValueError):
        gate.run_manual(result=result)
    assert result["recorded_acceptance"] == "failed"
    s.proof.status = "succeeded"
    copy = NS(**{**s.proof.__dict__})
    copy.id = 31
    s.acceptance_jobs = [s.proof, copy]
    result = {}
    with pytest.raises(ValueError):
        gate.run_manual(result=result)
    assert result["recorded_acceptance"] == "duplicate"
    s.acceptance_jobs = [
        NS(
            id=32,
            job_name="signals.acceptance",
            trigger="timer",
            status="succeeded",
            started_at=at(18, 10),
            finished_at=at(18, 10, 2),
            result={},
        )
    ]
    result = {}
    with pytest.raises(ValueError):
        gate.run_manual(result=result)
    assert result["recorded_acceptance"] == "invalid"
    s.acceptance_jobs = [s.proof]
    s.proof.result["checks"] = [c for c in s.proof.result["checks"] if c.get("id") != "A7_outcomes"]
    result = {}
    with pytest.raises(ValueError):
        gate.run_manual(result=result)
    assert result["recorded_acceptance"] == "invalid"
    s.proof.result = g["acceptance"].evaluate(s, DAY, today=DAY, evaluation_run_id=30)
    s.proof.result.update(generated_at=at(17, 50, 3).isoformat(), ok=True)
    result = {}
    with pytest.raises(ValueError):
        gate.run_manual(day=dt.date(2026, 12, 24), result=result)
    assert result["recorded_acceptance"] == "invalid"


def test_proof_late_after_snapshot_and_future_rejected(gate):
    s = gate.session
    s.proof.finished_at = dt.datetime(2026, 12, 23, 3, 51, tzinfo=CST)
    result = {}
    with pytest.raises(ValueError):
        gate.run_daily(result=result)
    assert result["recorded_acceptance"] == "late"
    s.proof.finished_at = dt.datetime(2026, 12, 23, 20, 0, tzinfo=CST)
    result = {}
    with pytest.raises(ValueError):
        gate.run_manual(result=result)
    assert result["recorded_acceptance"] == "future"
    s.proof.finished_at = at(17, 50, 5)
    with pytest.raises(ValueError):
        gate.run_manual(now=at(14, 0))


def test_a8_evidence_missing_wrong_eod_late_and_bad_formal_receipt(gate):
    s = gate.session
    s.attempts = []
    result = {}
    with pytest.raises(ValueError):
        gate.run_daily(result=result)
    assert result["recorded_acceptance"] == "invalid"
    s.attempts = [NS(ok=True, at=at(17, 41), detail={"message_id": 17, "send_job_run_id": 12, "attempt": 1})]
    orig_body = s.sent.body
    s.sent.body = json.dumps({"attempts": {"latest": {"run_id": 1001}}, "trade_date": DAY.isoformat()})
    with pytest.raises(ValueError):
        gate.run_daily()
    s.sent.body = orig_body
    s.attempts[0].at = at(19, 45)
    with pytest.raises(ValueError):
        gate.run_daily()
    s.attempts[0].at = at(17, 41)
    gate.rebuild_recorded()
    find_check(s.proof.result, "A8_notify")["status"] = "FAIL"
    with pytest.raises(ValueError):
        gate.run_manual()
    gate.rebuild_recorded()
    s.proof.result["checks"] = [c for c in s.proof.result["checks"] if c.get("id") != "A8_notify"]
    with pytest.raises(ValueError):
        gate.run_manual()
    gate.rebuild_recorded()
    s.mode = "live"
    s.sent.body = json.dumps({"attempts": {"latest": {"run_id": 1001}}, "trade_date": DAY.isoformat()})
    with pytest.raises(ValueError):
        gate.run_daily()
    with pytest.raises(ValueError):
        gate.run_manual()


def test_backup_time_canonical_name_and_interval():
    g = load_gate()
    backup_time = g["backup_time"]
    assert backup_time(RECEIPT, FILE, 20, SHA, NOW).hour == 3
    invalid_names = [
        "manual-test.dump",
        ".qp-temp.partial",
        "qp-pre-0.3.167-20261223T1316.dump",
        "../qp-20261223T035002.dump",
    ]
    for name in invalid_names:
        receipt = dict(RECEIPT, file=name)
        with pytest.raises(ValueError):
            backup_time(receipt, name, 20, SHA, NOW)
    cross_weekend = dict(RECEIPT)
    cross_weekend["file"] = "qp-20261219T035002.dump"
    with pytest.raises(ValueError):
        backup_time(cross_weekend, cross_weekend["file"], 20, SHA, NOW)


def test_backup_time_rejects_untrusted_receipts():
    g = load_gate()
    missing_start = {key: value for key, value in RECEIPT.items() if key != "started_at"}
    invalid = [
        None,
        [],
        {},
        dict(RECEIPT, job="ops.backup.extra"),
        dict(RECEIPT, trigger="manual"),
        dict(RECEIPT, status="failed"),
        dict(RECEIPT, status="running"),
        dict(RECEIPT, id=0),
        dict(RECEIPT, id=-1),
        dict(RECEIPT, id=True),
        dict(RECEIPT, id="12"),
        dict(RECEIPT, file="other.dump"),
        dict(RECEIPT, bytes=21),
        dict(RECEIPT, bytes=True),
        dict(RECEIPT, bytes="20"),
        dict(RECEIPT, sha256="changed"),
        dict(RECEIPT, started_at="2026-12-23T03:50:02.189145"),
        dict(RECEIPT, finished_at="2026-12-23T03:50:04.267805"),
        missing_start,
        dict(RECEIPT, started_at="2026-12-23T03:50:04+08:00", finished_at="2026-12-23T03:50:02+08:00"),
        dict(RECEIPT, started_at="2026-12-24T03:50:02+08:00", finished_at="2026-12-24T03:50:04+08:00"),
        dict(RECEIPT, started_at="2026-12-23T13:16:00+08:00", finished_at="2026-12-23T13:16:03+08:00"),
    ]
    for receipt in invalid:
        with pytest.raises(ValueError):
            g["backup_time"](receipt, FILE, 20, SHA, NOW)


def test_backup_time_rejects_exactly_24_hours_future_and_naive_now():
    g = load_gate()
    start = dt.datetime.fromisoformat(RECEIPT["started_at"])
    with pytest.raises(ValueError):
        g["backup_time"](RECEIPT, FILE, 20, SHA, start + dt.timedelta(days=1))
    assert g["backup_time"](RECEIPT, FILE, 20, SHA, start + dt.timedelta(days=1) - dt.timedelta(seconds=1))
    with pytest.raises(ValueError):
        g["backup_time"](RECEIPT, FILE, 20, SHA, start - dt.timedelta(seconds=1))
    with pytest.raises(ValueError):
        g["backup_time"](RECEIPT, FILE, 20, SHA, NOW.replace(tzinfo=None))
    local_utc = dict(
        RECEIPT,
        started_at="2026-12-22T19:50:02+00:00",
        finished_at="2026-12-22T19:51:00+00:00",
    )
    assert g["backup_time"](local_utc, FILE, 20, SHA, NOW).second == 2


def freeze_gate_clock(g, moment):
    class ClockType(type):
        def __instancecheck__(cls, obj):
            return isinstance(obj, dt.datetime)

    class Frozen(dt.datetime, metaclass=ClockType):
        @classmethod
        def now(cls, tz=None):
            return moment.astimezone(tz)

    g["dt"] = NS(datetime=Frozen, timedelta=dt.timedelta, time=dt.time, date=dt.date, UTC=dt.UTC)


def test_preflight_reports_receipt_dimensions(capsys, monkeypatch):
    g = load_gate()
    import sys

    freeze_gate_clock(g, NOW)
    monkeypatch.setattr(sys, "stdin", __import__("io").StringIO(json.dumps(RECEIPT)))
    assert g["preflight"](FILE, 20, SHA) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True and out["receipt_status"] == "verified" and out["freshness"] == "fresh"
    bad = dict(RECEIPT, sha256="wrong")
    monkeypatch.setattr(sys, "stdin", __import__("io").StringIO(json.dumps(bad)))
    assert g["preflight"](FILE, 20, SHA) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False and out["receipt_status"] == "mismatch"


def test_actual_cli_date_is_not_the_maturity_clock(monkeypatch):
    from contextlib import nullcontext

    from qp import cli, db
    from qp.signals import acceptance

    monkeypatch.setattr(db, "session_scope", lambda: nullcontext(None))
    probe = Mock(return_value=report())
    monkeypatch.setattr(acceptance, "evaluate", probe)
    args = NS(date=DAY.isoformat(), today=NOW.date().isoformat(), out=None)
    assert cli.cmd_signals_acceptance(args) == 0
    probe.assert_called_once_with(None, DAY, today=NOW.date())


@pytest.mark.parametrize("body", ["{}", json.dumps({"trade_date": "2026-12-21"})])
@pytest.mark.parametrize("name", ["run_daily", "run_manual"])
def test_empty_or_other_date_notification_payload_rejected(gate, body, name):
    gate.session.sent.body = body
    with pytest.raises(ValueError):
        getattr(gate, name)()


def test_formal_receipt_contradictions_rejected(gate):
    receipt = gate.session.proof.result
    receipt["failed"] = ["A2_universe"]
    next(c for c in receipt["checks"] if c["id"] == "A2_universe")["status"] = "FAIL"
    with pytest.raises(ValueError):
        gate.run_daily()


def test_formal_receipt_top_delivery_contradiction_rejected(gate):
    receipt = gate.session.proof.result
    receipt["delivery"] = dict(receipt["delivery"], successful=0, message_id=43)
    with pytest.raises(ValueError):
        gate.run_daily()


def test_missing_formal_proof_late_delivery_rejected(gate):
    gate.session.acceptance_jobs = []
    gate.session.attempts[0].at = at(19, 45)
    with pytest.raises(ValueError):
        gate.run_manual()


def test_same_instant_utc_delivery_accepted(gate):
    gate.session.attempts[0].at = at(17, 41).astimezone(dt.UTC)
    assert gate.run_daily()["a8_evidence"] == "verified"


@pytest.mark.parametrize("case", ["missing_checks", "wrong_check", "float_id", "bool_count", "conflicting_budget"])
def test_formal_receipt_requires_complete_consistent_evidence(gate, case):
    proof = json.loads(json.dumps(gate.session.proof.result))
    if case == "missing_checks":
        proof["checks"] = [c for c in proof["checks"] if c["id"] in {"A1_run", "A7_outcomes", "A8_notify"}]
    elif case == "wrong_check":
        find_check(proof, "A10_inputs")["id"] = "unknown"
    elif case == "float_id":
        proof["evaluation_run_id"] = float(proof["evaluation_run_id"])
    elif case == "bool_count":
        proof["delivery"]["successful"] = True
    else:
        proof["delivery"]["max_auto_attempts"] = 99
    gate.session.proof.result = proof
    with pytest.raises(ValueError, match="formal acceptance receipt invalid"):
        gate.run_daily()


@pytest.mark.parametrize("case", ["before_eod", "before_outbox", "unrelated_timer"])
def test_daily_delivery_requires_producer_and_chronological_evidence(gate, case):
    session = gate.session
    if case == "before_eod":
        session.sent.created_at = at(15, 0)
        session.attempts[0].at = at(15, 1)
    elif case == "before_outbox":
        session.attempts[0].at = at(17, 39)
    else:
        session.jobs[11].job_name = "ops.backup"
    gate.rebuild_recorded()
    with pytest.raises(ValueError, match="invalid A8 notification evidence"):
        gate.run_daily()
