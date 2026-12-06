import hashlib
import io
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import bcrypt
import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

PW = "correct horse battery staple"


def test_schemas(engine):
    with engine.connect() as c:
        got = {r[0] for r in c.execute(text("select schema_name from information_schema.schemata"))}
    for s in ("core", "market", "research", "signals", "execution", "reports", "ops", "notify", "archive"):
        assert s in got


def test_passwords():
    from qp.auth.passwords import (
        hash_password,
        needs_rehash,
        scheme_of,
        verify_password,
    )

    h = hash_password(PW)
    assert scheme_of(h) == "argon2" and verify_password(PW, h) and not verify_password("x", h)
    assert not needs_rehash(h)
    b = bcrypt.hashpw(PW.encode(), bcrypt.gensalt(rounds=4)).decode()
    assert scheme_of(b) == "legacy_bcrypt" and verify_password(PW, b) and needs_rehash(b)
    import hashlib

    legacy = "sha256$abc$" + hashlib.sha256((PW + "abc").encode()).hexdigest()
    assert verify_password(PW, legacy) and not verify_password("y", legacy)
    assert not verify_password(PW, "garbage")


@pytest.fixture()
def seeded(engine, monkeypatch):
    from qp.cli import main

    b = bcrypt.hashpw(PW.encode(), bcrypt.gensalt(rounds=4)).decode()
    monkeypatch.setattr(sys, "stdin", io.StringIO(f"admin\t{b}\n"))
    assert main(["user", "import-legacy", "--stdin", "--force"]) == 0
    return "admin"


@pytest.fixture()
def client(engine):  # noqa: F811
    from fastapi.testclient import TestClient

    from qp.api.main import app

    return TestClient(app, base_url="https://testserver")


def test_health_public(client):
    r = client.get("/api/health")
    body = r.json()
    assert r.status_code == 200 and body["db"] is True
    assert body["version"]
    assert body["package_version"]


def test_unauth_401(client):
    for p in ("/api/auth/me", "/api/ops/job-runs", "/api/ops/health", "/api/ops/jobs", "/api/ops/deliveries"):
        assert client.get(p).status_code == 401


def test_login_rehash_logout(seeded, client, engine):
    from qp.models.core import User

    r = client.post("/api/auth/login", json={"username": "admin", "password": PW})
    assert r.status_code == 200, r.text
    sc = r.headers["set-cookie"].lower()
    for attr in ("httponly", "secure", "samesite=lax", "path=/next/"):
        assert attr in sc
    with Session(engine) as s:
        u = s.execute(select(User).where(User.username == "admin")).scalar_one()
        assert u.hash_scheme == "argon2" and u.password_hash.startswith("$argon2")
    # TestClient sends cookie only for matching path; call with explicit cookie
    tok = r.cookies.get("qp_session")
    assert client.get("/api/auth/me", cookies={"qp_session": tok}).status_code == 200
    assert client.get("/api/ops/jobs", cookies={"qp_session": tok}).status_code == 200
    assert client.post("/api/auth/logout", cookies={"qp_session": tok}).status_code == 200
    assert client.get("/api/auth/me", cookies={"qp_session": tok}).status_code == 401
    # argon2 login works afterwards too
    assert client.post("/api/auth/login", json={"username": "admin", "password": PW}).status_code == 200


def test_cross_origin_login_rejected(seeded, client):
    r = client.post(
        "/api/auth/login", json={"username": "admin", "password": PW}, headers={"origin": "https://evil.example"}
    )
    assert r.status_code == 403


def test_lockout(engine, client):
    for _ in range(5):
        assert client.post("/api/auth/login", json={"username": "nobody", "password": "x"}).status_code == 401
    assert client.post("/api/auth/login", json={"username": "nobody", "password": "x"}).status_code == 429


def test_service_token(engine, client):
    from qp.auth.sessions import create_service_token

    with Session(engine) as s:
        tok = create_service_token(s, "test-svc", ["ops:read"])
        s.commit()
    assert client.get("/api/ops/job-runs", headers={"authorization": f"Bearer {tok}"}).status_code == 200
    assert client.get("/api/ops/job-runs", headers={"authorization": "Bearer qpst_wrong"}).status_code == 401


def test_healthcheck_failure_goes_to_shadow_outbox(engine, monkeypatch):
    from qp.jobs import builtin, run_job

    monkeypatch.setattr(builtin, "API_PROBE_ATTEMPTS", 1)
    monkeypatch.setattr(builtin, "API_PROBE_DELAY_SEC", 0)
    from qp.models.notify import DeliveryAttempt, Outbox

    run = run_job(engine, "ops.healthcheck", trigger="test")
    assert run.status == "failed"  # api url unreachable in tests
    assert run.result["checks"]["db"]["ok"] is True
    with Session(engine) as s:
        assert s.execute(select(Outbox).where(Outbox.status == "pending")).scalars().first() is not None
    sent = run_job(engine, "notify.send", trigger="test")
    assert sent.status == "succeeded" and sent.result["sent"] == 0 and sent.result["shadowed"] >= 1
    with Session(engine) as s:
        rows = s.execute(select(Outbox)).scalars().all()
        assert all(o.status == "shadowed" and o.mode == "shadow" for o in rows)
        assert s.execute(select(DeliveryAttempt)).scalars().first().mode == "shadow"
    # dedup of outbox within the hour
    run_job(engine, "ops.healthcheck", trigger="test")
    with Session(engine) as s:
        assert s.execute(select(Outbox).where(Outbox.status == "pending")).scalars().first() is None


def test_login_commits_session_before_returning(engine):
    """The SPA calls /api/auth/me right after login; the session row must already be visible."""
    from qp.api.main import LoginIn, login
    from qp.auth.passwords import hash_password
    from qp.models.core import AuditEvent, User
    from qp.models.core import Session as DbSession

    class Req:
        headers: dict = {}
        cookies: dict = {}
        client = type("Client", (), {"host": "127.0.0.1"})()

    class Resp:
        def set_cookie(self, *args, **kwargs):
            pass

    with Session(engine) as s:
        s.execute(delete(DbSession).where(DbSession.user_id.in_(select(User.id).where(User.username == "commitprobe"))))
        s.execute(delete(AuditEvent).where(AuditEvent.actor == "commitprobe"))
        s.execute(delete(User).where(User.username == "commitprobe"))
        s.add(
            User(
                username="commitprobe",
                password_hash=hash_password(PW),
                hash_scheme="argon2",
                role="admin",
                source="test",
            )
        )
        s.commit()
    try:
        with Session(engine) as s:
            login(LoginIn(username="commitprobe", password=PW), Req(), Resp(), db=s)
            # no commit here: another connection must already see the session row
            with engine.connect() as c:
                count = c.execute(
                    text(
                        "select count(*) from core.session s join core.user u on u.id = s.user_id "
                        "where u.username = 'commitprobe'"
                    )
                ).scalar()
            assert count == 1
    finally:
        with Session(engine) as s:
            s.execute(
                delete(DbSession).where(DbSession.user_id.in_(select(User.id).where(User.username == "commitprobe")))
            )
            s.execute(delete(AuditEvent).where(AuditEvent.actor == "commitprobe"))
            s.execute(delete(User).where(User.username == "commitprobe"))
            s.commit()


@pytest.fixture
def backup_dir(monkeypatch, tmp_path, engine):
    from pgserver.postgres_server import POSTGRES_BIN_PATH

    directory = tmp_path / "backups"
    directory.mkdir()
    monkeypatch.setenv("PATH", f"{POSTGRES_BIN_PATH}:{os.environ['PATH']}")
    monkeypatch.setenv("QP_BACKUP_DIR", str(directory))
    return directory


def test_healthcheck_backup_freshness(engine, monkeypatch, backup_dir):
    from qp.jobs import builtin, run_job

    monkeypatch.setattr(builtin, "API_PROBE_ATTEMPTS", 1)
    monkeypatch.setattr(builtin, "API_PROBE_DELAY_SEC", 0)

    run = run_job(engine, "ops.healthcheck", trigger="test")
    assert run.result["checks"]["backup_age_hours"]["ok"] is False  # no dump yet

    backup = run_job(engine, "ops.backup", dedup_key="freshness")
    assert backup.status == "succeeded", backup.error
    dump = (backup_dir / backup.result["file"]).rename(backup_dir / "qp-pre-release.dump")
    (backup_dir / "qp-truncated.dump").write_bytes(dump.read_bytes()[:-2048])
    run = run_job(engine, "ops.healthcheck", trigger="test")
    assert run.result["checks"]["backup_age_hours"]["ok"] is True

    old = time.time() - (24 * 3600 + 60)
    os.utime(dump, (old, old))
    run = run_job(engine, "ops.healthcheck", trigger="test")
    assert run.result["checks"]["backup_age_hours"]["ok"] is False


def test_dedup_and_lock(engine):
    from qp.jobs.registry import JOBS, _lock_key, job, run_job

    @job("test.noop", "noop")
    def _noop(ctx):
        return {"ok": True}

    a = run_job(engine, "test.noop", dedup_key="k1")
    b = run_job(engine, "test.noop", dedup_key="k1")
    assert a.status == "succeeded" and b.status == "skipped_dup"
    with engine.connect() as holder:
        holder.execute(text("SELECT pg_advisory_lock(20816, :k)"), {"k": _lock_key("test.noop")})
        c = run_job(engine, "test.noop", dedup_key="k2")
        assert c.status == "skipped_locked"
        holder.execute(text("SELECT pg_advisory_unlock(20816, :k)"), {"k": _lock_key("test.noop")})
    assert run_job(engine, "test.noop", dedup_key="k2").status == "succeeded"
    JOBS.pop("test.noop")


def test_unknown_job(engine):
    from qp.jobs import run_job

    with pytest.raises(KeyError):
        run_job(engine, "nope")


@pytest.mark.parametrize(
    ("action", "error"), [("exit 7", "pg_dump exit 7"), ("exec sleep 30", "TimeoutExpired"), ("exit 0", "pg_restore")]
)
def test_backup_discards_partial(engine, backup_dir, tmp_path, monkeypatch, action, error):
    from qp.jobs import builtin, run_job

    previous = run_job(engine, "ops.backup", dedup_key=f"previous:{action}")
    assert previous.status == "succeeded", previous.error
    dump = (backup_dir / previous.result["file"]).rename(backup_dir / "qp-previous.dump")
    old = time.time() - 49 * 3600
    os.utime(dump, (old, old))

    fake_dump = tmp_path / "pg_dump"
    fake_dump.write_text(
        '#!/bin/sh\nwhile [ "$1" != "-f" ]; do shift; done\nprintf x > "$2"\n'
        'case "$2" in *.dump) exit 98;; esac\n' + action + "\n"
    )
    fake_dump.chmod(0o700)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setattr(builtin, "BACKUP_TIMEOUT", 1)
    failed = run_job(engine, "ops.backup", dedup_key=f"failure:{action}")
    assert failed.status == "failed" and error in failed.error
    assert list(backup_dir.iterdir()) == [dump]
    assert builtin._backup_age_hours(str(backup_dir)) == pytest.approx(49, abs=0.05)


def test_offsite_selects_readable_copies(engine, backup_dir, tmp_path, monkeypatch):
    from qp.jobs import run_job

    r = run_job(engine, "ops.backup", dedup_key="offsite")
    assert r.status == "succeeded", r.error
    dump = backup_dir / r.result["file"]
    pre = backup_dir / "qp-pre-release.dump"
    pre.write_bytes(dump.read_bytes())
    (backup_dir / "qp-partial.dump").write_bytes(b"x")
    (backup_dir / ".qp-test.partial").write_bytes(b"x")
    fake_sync = tmp_path / "rsync"
    fake_sync.write_text('#!/bin/bash\nfor arg; do [[ $arg != --delete ]] || exit 99; done\nls -A "${@: -2:1}"\n')
    fake_sync.chmod(0o700)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setenv("QP_OFFSITE_KEEP", "2")
    monkeypatch.setenv("QP_OFFSITE_DEST", str(tmp_path / "destination"))
    script = Path(__file__).resolve().parents[2] / "deploy/bin/qp-offsite-push"
    result = subprocess.run(["bash", str(script)], capture_output=True, text=True, check=True)
    assert result.stdout.splitlines() == sorted([dump.name, pre.name]) + ["pushed 2 verified dumps to Quant-Server"]
    assert not list(backup_dir.glob(".offsite-*"))


def test_backup(engine, backup_dir):
    import pgserver

    from qp.jobs import run_job

    r = run_job(engine, "ops.backup", trigger="test", dedup_key="test-day")
    assert r.status == "succeeded", r.error
    assert r.result["bytes"] > 0 and len(r.result["sha256"]) == 64
    dump = backup_dir / r.result["file"]
    assert hashlib.sha256(dump.read_bytes()).hexdigest() == r.result["sha256"]
    assert dump.stat().st_mode & 0o777 == 0o600
    socket = engine.url.query["host"]
    scratch = f"restore_{uuid.uuid4().hex}"
    server = pgserver.get_server(socket, cleanup_mode=None)
    server.psql(f"CREATE DATABASE {scratch}")
    try:
        connection = ["-h", socket, "-U", "postgres", "-d", scratch]
        subprocess.run(["pg_restore", "--exit-on-error", "--no-owner", *connection, dump], check=True)
        revision = subprocess.check_output(
            ["psql", *connection, "-Atc", "select version_num from ops.alembic_version"], text=True
        ).strip()
        with engine.connect() as conn:
            assert revision == conn.scalar(text("select version_num from ops.alembic_version"))
    finally:
        server.psql(f"DROP DATABASE {scratch}")
    assert run_job(engine, "ops.backup", trigger="test", dedup_key="test-day").status == "skipped_dup"


def test_single_account_guard(seeded, monkeypatch):
    from qp.cli import main

    monkeypatch.setattr(
        sys, "stdin", io.StringIO("someoneelse\t$2b$04$abcdefghijklmnopqrstuuabcdefghijklmnopqrstuvwxyzABCDE\n")
    )
    assert main(["user", "import-legacy", "--stdin"]) == 3


def test_probe_api_retries_a_deploy_restart(monkeypatch):
    import urllib.error

    from qp.jobs import builtin

    calls = {"n": 0}

    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake_urlopen(url, timeout=5):
        calls["n"] += 1
        if calls["n"] < 3:
            raise urllib.error.URLError("connection refused")
        return Response()

    monkeypatch.setattr(builtin, "API_PROBE_ATTEMPTS", 3)
    monkeypatch.setattr(builtin, "API_PROBE_DELAY_SEC", 0)
    monkeypatch.setattr(builtin.urllib.request, "urlopen", fake_urlopen)
    ok, detail = builtin._probe_api("http://127.0.0.1:9/api/health")
    assert ok is True and detail == {"status": 200, "attempts": 3}
    assert calls["n"] == 3
