"""Exercise the installed shell entry points on disposable, socket-only PG clusters."""

import datetime as dt
import hashlib
import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path
from zoneinfo import ZoneInfo

import pgserver
import pytest
from pgserver.postgres_server import POSTGRES_BIN_PATH
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from test_m4_acceptance import _job, seed_calendar, seed_day, seed_index

from qp.models.notify import DeliveryAttempt, Outbox
from qp.models.signals import EodRun, TargetDecision
from qp.signals import acceptance, chain

pytestmark = pytest.mark.assets
APP = Path(__file__).resolve().parents[2]
SCRIPT = APP / "deploy/bin/qp-restore-drill"
CST = ZoneInfo("Asia/Shanghai")


def executable(path, body):
    path.write_text("#!/bin/bash\nset -eu\n" + body + "\n")
    path.chmod(0o700)


@pytest.fixture(scope="module")
def clusters():
    # Short absolute paths keep the socket names within the Unix limit.
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        live, scratch = root / "source", root / "target"
        with pgserver.get_server(live, "delete") as source, pgserver.get_server(scratch, "delete") as target:
            source.psql("CREATE DATABASE qp")
            target.psql("CREATE ROLE qp LOGIN")
            (root / "alias").symlink_to(live)
            (root / "backend").symlink_to(APP / "backend")
            tools = root / "venv/bin"
            tools.mkdir(parents=True)
            # Only user switching is simulated. No OS accounts or services are touched.
            executable(tools / "id", '[[ "$1" == -u ]] && echo 0')
            executable(tools / "sudo", '[[ "$1" == -u ]] || exit 1\nshift 2\necho "$*" >> "$TRACE"\nexec "$@"')
            executable(tools / "chown", "exit 0")
            executable(tools / "qp", f'exec {shlex.quote(sys.executable)} -m qp.cli "$@"')
            executable(tools / "python", f'exec {shlex.quote(sys.executable)} "$@"')
            env = {
                "PATH": f"{tools}:{POSTGRES_BIN_PATH}:{os.environ['PATH']}",
                "TRACE": str(root / "trace"),
                "QP_DRILL_LIVE_HOST": str(live),
                "QP_DRILL_LIVE_PORT": "5432",
                "QP_DRILL_SCRATCH_HOST": str(scratch),
                "QP_DRILL_SCRATCH_PORT": "5432",
                "QP_NOTIFY_KILL_SWITCH": "1",
                "QP_BACKUP_DIR": str(root),
            }
            yield root, env, source, target


def drill(root, env, *options):
    (root / "trace").write_text("")
    report = root / "result"
    command = ["bash", SCRIPT, "--release", root, "--out", report, *options]
    proc = subprocess.run(command, env=env, capture_output=True, text=True, timeout=90)
    fields = dict(line.split("=", 1) for line in report.read_text().splitlines())
    return proc, fields, (root / "trace").read_text()


@pytest.mark.parametrize("path", ["source", "alias", "missing", ""])
def test_refuse_before_create(clusters, path):
    root, env, source, _ = clusters
    dump = root / "empty.dump"
    dump.write_bytes(b"never restored")
    opts = dict(env, QP_DRILL_SCRATCH_HOST=str(root / path) if path else "")
    proc, fields, trace = drill(root, opts, "--dump", dump, "--skip-acceptance")
    assert proc.returncode != 0 and fields["verdict"] == "FAIL"
    assert fields["cluster_isolation"] == ("same_cluster" if path in {"source", "alias"} else "unverified")
    assert fields["restore_status"] == "not_run"
    assert all(
        token not in trace for token in ("create database", "drop database", "pg_terminate_backend", "pg_restore")
    )
    assert "qp_restore_drill" not in source.psql("SELECT datname FROM pg_database")


def seed_evidence(engine, snapshot):
    day = snapshot.date() - dt.timedelta(days=1)
    slot = dt.datetime.combine(day, dt.time(17, 50), tzinfo=CST)
    delivered = slot - dt.timedelta(minutes=9)
    seed_calendar(engine, [day - dt.timedelta(days=i) for i in range(-1, 40)])
    seed_index(engine, day)
    key = seed_day(engine, day=day)
    with Session(engine) as session:
        run = session.get(EodRun, key)
        run.started_at = slot - dt.timedelta(minutes=130)
        run.finished_at = run.started_at + dt.timedelta(seconds=30)
        run.details = {"batch_source": "timer"}
        rows = session.execute(select(TargetDecision.__table__).where(TargetDecision.run_id == key)).mappings()
        chain.register_run(
            session,
            run=run,
            decisions=[dict(row) for row in rows],
            run_status=run.status,
            source="timer",
            now=run.finished_at,
        )
        producer = _job(session, "signals.watchdog", "timer", delivered)
        sender = _job(session, "notify.send", "timer", delivered)
        notice = Outbox(
            channel="telegram",
            recipient="signals",
            dedup_key=f"watchdog:{day}:daily",
            body=json.dumps({"trade_date": str(day), "attempts": {"latest": {"run_id": key}}}),
            mode="live",
            status="sent",
            source_job_run_id=producer.id,
            created_at=delivered,
        )
        session.add(notice)
        session.flush()
        session.add(
            DeliveryAttempt(
                outbox_id=notice.id,
                mode="live",
                at=delivered,
                ok=True,
                detail={"attempt": 1, "send_job_run_id": sender.id, "message_id": 501},
            )
        )
        receipt = _job(session, "signals.acceptance", "timer", slot)
        outcome = acceptance.evaluate(session, day, today=day, evaluation_run_id=receipt.id)
        assert outcome["verdict"] == "PASS", outcome
        receipt.result = dict(outcome, generated_at=slot.isoformat(), ok=True)
        session.commit()


def test_daily_drill_on_independent_cluster(clusters, monkeypatch, tmp_path):
    root, env, source, target = clusters
    live = env["QP_DRILL_LIVE_HOST"]
    url = f"postgresql+psycopg://postgres@/qp?host={live}"
    subprocess.run(["qp", "db", "upgrade"], cwd=APP / "backend", env=dict(env, QP_DATABASE_URL=url), check=True)
    engine = create_engine(url)
    now = dt.datetime.now(CST)
    snapshot = now.replace(hour=3, minute=50, second=0, microsecond=0)
    if snapshot > now:
        snapshot -= dt.timedelta(days=1)
    # Synthetic proof rows only. The subprocess still runs in shadow mode.
    monkeypatch.setenv("QP_NOTIFY_KILL_SWITCH", "1")
    monkeypatch.setenv("QP_SIGNALS_NOTIFY_MODE", "live")
    monkeypatch.setenv("QP_RECORD_CHAIN", "1")
    seed_evidence(engine, snapshot)
    dump = root / snapshot.strftime("qp-%Y%m%dT%H%M%S.dump")
    subprocess.run(
        ["pg_dump", "-h", live, "-U", "postgres", "-Fc", "--no-owner", "-f", dump, "qp"], env=env, check=True
    )
    with Session(engine) as session:
        receipt = _job(session, "ops.backup", "timer", snapshot)
        receipt.result = dict(
            file=dump.name, bytes=dump.stat().st_size, sha256=hashlib.sha256(dump.read_bytes()).hexdigest()
        )
        session.commit()
    engine.dispose()
    # Rotate a service alias after CREATE. Every subsequent reconnect must
    # continue to use the original socket, never the comparison cluster.
    alias = root / "scratch-alias"
    alias.symlink_to(env["QP_DRILL_SCRATCH_HOST"])
    executable(
        tmp_path / "pg_restore",
        'ln -sfn "$QP_DRILL_LIVE_HOST" "$QP_DRILL_SCRATCH_HOST"\n'
        f'exec {shlex.quote(str(POSTGRES_BIN_PATH / "pg_restore"))} "$@"',
    )
    opts = dict(env, PATH=f"{tmp_path}:{env['PATH']}", QP_DRILL_SCRATCH_HOST=str(alias))
    proc, fields, trace = drill(root, opts)
    assert alias.resolve() == Path(live)
    assert int(fields["scratch_database_oid"]) > 0
    assert proc.returncode == 0, (proc.stdout, proc.stderr, fields)
    assert fields["cluster_isolation"] == "verified"
    assert fields["live_system_identifier"] != fields["scratch_system_identifier"]
    assert fields["restore_status"] == fields["upgrade_status"] == fields["cleanup"] == "ok"
    assert fields["verdict"] == "PASS" and fields["recorded_acceptance"] == "verified"
    assert fields["formal_daily_backup"] == "WARN"  # zero matured samples and shadow notifications
    assert json.loads(fields["acceptance_detail"])["a8_evidence"] == "verified"
    queries = [line for line in trace.splitlines() if f"-h {live} " in line]
    assert queries and all("default_transaction_read_only=on" in line for line in queries)
    for server in (source, target):
        assert "qp_restore_drill" not in server.psql("SELECT datname FROM pg_database")


def test_same_named_replacement_survives_cleanup(clusters, tmp_path):
    root, env, _, target = clusters
    real_psql = shlex.quote(str(POSTGRES_BIN_PATH / "psql"))
    # Replace the new database with a different one of the same name, on
    # the same isolated cluster, after psql has returned the original OID.
    executable(
        tmp_path / "psql",
        f"""real={real_psql}
"$real" "$@"
if [[ "$*" == *"create database drill_swapped owner qp"* ]]; then
  "$real" -U postgres -h "$QP_DRILL_SCRATCH_HOST" -p "$QP_DRILL_SCRATCH_PORT" -d postgres -q -v ON_ERROR_STOP=1 \
    -c 'ALTER DATABASE drill_swapped RENAME TO drill_displaced' -c 'CREATE DATABASE drill_swapped OWNER qp'
fi""",
    )
    dump = root / "replacement.dump"
    dump.write_bytes(b"never restored")
    opts = dict(env, PATH=f"{tmp_path}:{env['PATH']}")
    proc, fields, trace = drill(root, opts, "--db", "drill_swapped", "--dump", dump, "--skip-acceptance")
    assert proc.returncode == 1 and fields["cluster_isolation"] == "changed"
    assert fields["restore_status"] == "not_run" and fields["cleanup"] == "failed"
    assert "pg_restore" not in trace
    names = target.psql("SELECT datname FROM pg_database")
    assert "drill_displaced" in names and "drill_swapped" in names


def test_existing_scratch_refused(clusters):
    root, env, _, target = clusters
    dump = root / "preserve.dump"
    dump.write_bytes(b"never restored")
    target.psql("CREATE DATABASE drill_existing")
    proc, fields, trace = drill(root, env, "--db", "drill_existing", "--dump", dump, "--skip-acceptance")
    assert proc.returncode == 1 and fields["cluster_isolation"] == "verified"
    assert "already exists" in fields["error"] and fields["restore_status"] == "not_run"
    assert "drop database" not in trace and "pg_terminate_backend" not in trace
    assert "drill_existing" in target.psql("SELECT datname FROM pg_database")
