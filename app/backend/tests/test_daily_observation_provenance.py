"""Historical schedule fallback stays bound to the original runs."""

import datetime as dt
import json
import runpy
import subprocess
from pathlib import Path

import pytest
from test_observation_journal import checkpoints

pytestmark = pytest.mark.assets
SCRIPT = Path(__file__).resolve().parents[2] / "deploy" / "observation" / "daily-check.py"
INVOCATION = "e" * 32
CASE = {
    "source": "verified_syslog_checkpoint",
    "job_id": 65053,
    "UNIT": "qp-job@research.freeze_daily.service",
    "started_at": "2026-12-23T18:15:01.774522+08:00",
    "finished_at": "2026-12-23T18:16:07.173143+08:00",
    "prior_receipt_sha256": "d" * 64,
    "invocation_id": INVOCATION,
}
RUN = {
    "id": 65053,
    "job_name": "research.freeze_daily",
    "started_at": dt.datetime.fromisoformat("2026-12-23T18:15:03.750979+08:00"),
    "finished_at": dt.datetime.fromisoformat("2026-12-23T18:16:06.944197+08:00"),
    "status": "succeeded",
    "trigger": "timer",
}
EVIDENCE = {"service_invocation_id": INVOCATION, "service_exec_start": "2026-12-23T18:15:01+08:00"}


@pytest.fixture
def observer(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPT.parents[2] / "backend"))
    ctx = runpy.run_path(str(SCRIPT))["proven"].__globals__
    ctx["day"] = dt.date(2026, 12, 30)
    ctx["now"] = ctx["at"](ctx["day"], "19:00")
    return ctx


def load(observer, *rows):
    events, native_days, historical = observer["load_events"](map(json.dumps, rows))
    observer.update(
        events=events,
        native_event_days=native_days,
        historical_events=historical,
        history_used={},
    )


def historical():
    scan, _, dual = checkpoints(b"prior")
    for row in (scan, dual):
        row["prior_receipt_sha256"] = CASE["prior_receipt_sha256"]
    return [scan, CASE, dual]


def native_message(observer, when, kind, invocation=INVOCATION):
    return {
        "UNIT": CASE["UNIT"],
        "__CURSOR": kind,
        "_BOOT_ID": "b" * 32,
        "INVOCATION_ID": invocation,
        "MESSAGE_ID": observer[kind],
        "__REALTIME_TIMESTAMP": str(int(dt.datetime.fromisoformat(when).timestamp() * 1e6)),
    }


def test_historical_fallback_keeps_original_invocation_and_timing_checks(observer):
    load(observer, *historical())
    assert observer["proven"](RUN, ["18:15"])
    assert not observer["history_used"]
    assert not observer["proven"](RUN, ["18:15"], dict(EVIDENCE, service_invocation_id="a" * 32))
    assert not observer["proven"](RUN, ["18:15"], dict(EVIDENCE, service_exec_start="2026-12-23T18:15:10+08:00"))
    assert not observer["proven"](dict(RUN, trigger="manual"), ["18:15"], EVIDENCE)
    assert not observer["proven"](
        dict(RUN, finished_at=RUN["finished_at"] + dt.timedelta(seconds=50)), ["18:15"], EVIDENCE
    )
    assert not observer["history_used"]
    assert observer["proven"](RUN, ["18:15"], EVIDENCE)
    assert observer["history_used"] == {65053: CASE}


def test_native_evidence_takes_precedence_and_a_partial_event_blocks_fallback(observer):
    begin = native_message(observer, CASE["started_at"], "START_MESSAGE", INVOCATION)
    finished = native_message(observer, CASE["finished_at"], "SUCCESS_MESSAGE", INVOCATION)
    load(observer, *historical(), begin)
    assert not observer["proven"](RUN, ["18:15"], EVIDENCE)
    load(observer, *historical(), begin, finished)
    assert observer["proven"](RUN, ["18:15"], EVIDENCE)
    assert not observer["history_used"]


@pytest.mark.parametrize(
    "invalid",
    [
        {"job_id": 1},
        {"UNIT": "qp-job@research.dual_engine.service"},
        {"started_at": "2026-12-30T18:15:01+08:00"},
        {"started_at": "2026-12-23T18:15:01"},
        {"invocation_id": None},
        {"prior_receipt_sha256": ""},
    ],
)
def test_historical_fallback_rejects_invalid_checkpoints(observer, invalid):
    with pytest.raises(ValueError, match="historical schedule checkpoint"):
        load(observer, CASE | invalid)


def test_historical_fallback_rejects_duplicate_checkpoint(observer):
    with pytest.raises(ValueError, match="duplicate historical schedule checkpoint"):
        load(observer, CASE, CASE)


@pytest.mark.parametrize("problem", ["boot", "service", "cursor", "duplicate", "future"])
def test_do_not_join_conflicting_native_events(observer, problem):
    begin = native_message(observer, CASE["started_at"], "START_MESSAGE")
    finish = native_message(observer, CASE["finished_at"], "SUCCESS_MESSAGE")
    finish.update(
        {
            "boot": {"_BOOT_ID": "a" * 32},
            "service": {"UNIT": "qp-job@research.dual_engine.service"},
            "cursor": {"__CURSOR": begin["__CURSOR"]},
            "duplicate": {"MESSAGE_ID": begin["MESSAGE_ID"]},
            "future": {
                "__REALTIME_TIMESTAMP": str(int(observer["at"](dt.date(2026, 12, 31), "18:15").timestamp()) * 1000000)
            },
        }[problem]
    )
    with pytest.raises(ValueError, match="journal"):
        load(observer, *historical(), begin, finish)


def test_tolerance_does_not_allow_reversed_intervals(observer):
    stamp = RUN["started_at"]
    later = stamp + dt.timedelta(milliseconds=100)
    match = observer["matches_job_times"]
    assert not match(stamp, later, later, stamp)
    assert not match(later, stamp, stamp, later)
    assert match(stamp, later, stamp, later)


def test_never_use_a_partial_or_mixed_checkpoint_set(observer):
    a, b, c = historical()
    for rows in [[a, b], [a, b, dict(c, prior_receipt_sha256="1" * 64)]]:
        with pytest.raises(ValueError, match="historical schedule checkpoint"):
            load(observer, *rows)


def test_native_proof_is_required_on_later_dates(observer):
    load(observer, *historical())
    tomorrow = dt.timedelta(days=1)
    run = dict(RUN, started_at=RUN["started_at"] + tomorrow, finished_at=RUN["finished_at"] + tomorrow)
    assert not observer["proven"](run, ["18:15"])


def rule_setup(ctx, day, inserted):
    receipt = dict(
        day=str(day),
        rule_version=ctx["V2_RULE"],
        ok=True,
        checked=40,
        expected=40,
        inserted=inserted,
        upstream_gate=dict(ok=True, eod_run_id=7, upstream_run_id=11),
    )
    began = ctx["at"](day, "15:37")
    job = dict(
        RUN,
        id=25,
        started_at=began,
        finished_at=began + dt.timedelta(seconds=27),
        job_name="signals.rule_shadow",
        result=receipt,
    )
    eod = dict(
        decision_date=day,
        data_date=day,
        status="success",
        target_count=40,
        evaluated_count=40,
        failed_count=0,
        job_ids=[11],
    )
    pair = [
        native_message(ctx, job[field].isoformat(), kind) | {"UNIT": "qp-job@signals.rule_shadow.service"}
        for field, kind in [("started_at", "START_MESSAGE"), ("finished_at", "SUCCESS_MESSAGE")]
    ]
    load(ctx, *pair)
    ctx.update(jobs=[job], eods={7: eod}, samples=[])
    return receipt


@pytest.mark.parametrize(
    "problem", ["missing", "other_job", "other_eod", "outside_pool", "type", "duplicate", "version", "invalid_count"]
)
def test_rule_scan_needs_the_exact_inserted_sample_set(observer, problem):
    d = observer["day"]
    p = rule_setup(observer, d, 1)
    row = dict(
        decision_date=d, code=observer["TARGETS"][0].code, job_id=25, eod_id=7, signal_type=observer["V2_SIGNAL_TYPE"]
    )
    observer["samples"] = [row]
    assert observer["rule_check"](d)["status"] == "ok"
    if problem == "missing":
        observer["samples"].clear()
    elif problem == "duplicate":
        observer["samples"].append(dict(row))
        p["inserted"] = 2
    elif problem == "version":
        del p["rule_version"]
    elif problem == "invalid_count":
        p["inserted"] = True
    else:
        row.update(
            {
                "other_job": {"job_id": 42},
                "other_eod": {"eod_id": 8},
                "outside_pool": {"code": "unlisted"},
                "type": {"signal_type": "other"},
            }[problem]
        )
    assert observer["rule_check"](d)["status"] == "failed"


@pytest.mark.parametrize("offset", [0, 1, 2])
def test_legacy_empty_rules_do_not_create_observations(observer, offset):
    d = observer["start"] + dt.timedelta(days=offset)
    receipt = rule_setup(observer, d, 0)
    del receipt["rule_version"]
    result = observer["rule_check"](d)
    assert result["samples"] == 0
    assert result["status"] == ("ok" if offset < 2 else "failed")
    receipt["rule_version"] = "unrelated"
    assert observer["rule_check"](d)["status"] == "failed"


@pytest.mark.parametrize(
    "bad", ["id", "late", "reassessment", "eod", "other_signal", "duplicate_send", "manual", "wrong_report"]
)
def test_acceptance_attests_to_exact_report_and_attempt(observer, bad):
    d = observer["day"]
    at = observer["at"]
    eod = dict(run_id=7, decision_date=d, finished_at=at(d, "15:35"))
    observer["eods"] = {7: eod}
    report = dict(status="ok", id=10, eod_id=7)
    delivery = dict(successful=1, source_job_run_id=10, execution_source="scheduled", send_execution_source="scheduled")
    check = dict(id="A1_run", status="PASS", metrics={"run_id": 7})
    result = dict(
        ok=True,
        natural_pass=True,
        formal_evaluation=True,
        run_quality="natural",
        date=str(d),
        verdict="PASS",
        checks=[check],
        delivery=delivery,
        evaluation_run_id=313,
        generated_at=at(d, "17:50:04").isoformat(),
    )
    acc = dict(
        RUN,
        id=313,
        job_name="signals.acceptance",
        started_at=at(d, "17:50"),
        finished_at=at(d, "17:50:05"),
        result=result,
    )
    assert observer["accepted_report"](acc, report)
    if bad == "id":
        result["evaluation_run_id"] = 333
    if bad == "late":
        result["generated_at"] = at(d, "19:00").isoformat()
    if bad == "reassessment":
        result["formal_evaluation"] = False
    if bad == "eod":
        check["metrics"]["run_id"] = 8
    if bad == "other_signal":
        delivery["source_job_run_id"] = 12
    if bad == "duplicate_send":
        delivery["successful"] = 2
    if bad == "manual":
        acc["trigger"] = "manual"
    if bad == "wrong_report":
        report["eod_id"] = 8
    assert not observer["accepted_report"](acc, report)


@pytest.mark.parametrize("field", ["nav", "benchmark_nav", "ew_nav", "rule_version", "daily_nav_return", "ew_return"])
def test_return_ratios_cannot_hide_wrong_absolute_values_or_rule(observer, field):
    today = observer["day"]
    yesterday = today - dt.timedelta(days=1)
    observer["calendar"] = {yesterday: True, today: True}
    observer["marks"] = [
        dict(trade_date=d, nav=v, benchmark_nav=v, ew_nav=v) for d, v in [(yesterday, 100), (today, 105)]
    ]
    rot = dict(
        trade_date=str(today),
        rule_version="qp-rotation.v1",
        baseline_date=str(yesterday),
        previous_trade_date=str(yesterday),
        nav=105,
        benchmark_nav=105,
        ew_nav=105,
    )
    for k in ("nav", "benchmark", "ew"):
        rot[k + "_return"] = rot["daily_" + k + "_return"] = 0.05
    assert observer["nav_proof"](rot)
    rot[field] = 999
    assert not observer["nav_proof"](rot)


@pytest.mark.parametrize(
    "args", [[""], ["2026-12-22"], ["2027-01-07"], ["2026-12-30", "extra"], ["2026-12-32"], ["2026-12-23"], []]
)
def test_wrapper_rejects_bad_dates_and_stops_before_worker_on_collection_error(tmp_path, args):
    # Exercise only an isolated copy. Stub both privileged commands, the clock,
    # and the release path so the test cannot touch host state.
    text = SCRIPT.with_name("observe").read_text().replace("/opt/qp", str(tmp_path)).replace("sudo -n", "standin -n")
    (tmp_path / "releases" / "sample").mkdir(parents=True)
    (tmp_path / "current").symlink_to(tmp_path / "releases" / "sample")
    script = tmp_path / "observe"
    script.write_text(
        'date() { if [[ $1 == +%F ]]; then echo 2026-12-30; else command date "$@"; fi; }\n'
        'standin() { echo "called $1" >>called; if [[ $1 == -nu ]]; then cat; return; fi; '
        'echo "$3"; [[ $3 != 2026-12-23 ]]; }\n' + text
    )
    result = subprocess.run(["bash", str(script), *args], cwd=tmp_path, text=True, capture_output=True, check=False)
    called = tmp_path / "releases" / "sample" / "called"
    if not args:
        assert result.returncode == 0 and result.stdout.strip() == "2026-12-30"
        assert called.read_text().splitlines() == ["called -n", "called -nu"]
        return
    assert result.returncode == 1
    record = json.loads(result.stdout)
    assert record["status"] == "failed"
    if args == ["2026-12-23"]:
        assert record["issues"] == ["journal_unavailable"] and called.read_text() == "called -n\n"
    else:
        assert record["issue"] == "as_of_out_of_range" and not called.exists()
