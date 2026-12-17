"""A1/A2: a failed legacy import must leave the last published generation intact."""

import datetime as dt
import json
import runpy
import struct
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Queue
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema, DropSchema

from qp.collect.market import DEFAULTS, INCREMENTAL, INDEX_FILES, REF_SYMS, canon, collect
from qp.jobs import market
from qp.jobs.registry import JobContext
from qp.models.market import (
    ImportLog,
    IndexClose,
    IndexMember,
    Instrument,
    LegacySnapshot,
    MarketSummary,
    QlibStatus,
    TradingDay,
)
from qp.models.ops import Inventory

PUBLISHED = (TradingDay, IndexClose, Instrument, IndexMember, QlibStatus, MarketSummary, LegacySnapshot, Inventory)


@pytest.fixture()
def mirror(engine, tmp_path, monkeypatch):
    # Use real commits and an independent reader without touching other tests' shared mirror.
    schema = "market_test_" + uuid4().hex
    isolated = engine.execution_options(schema_translate_map={"market": schema, "ops": schema})
    with isolated.begin() as conn:
        conn.execute(CreateSchema(schema))
        for model in (*PUBLISHED, ImportLog):
            model.__table__.create(conn)
    monkeypatch.setattr(market, "MARKET_INBOX", tmp_path / "inbox.json")
    monkeypatch.setattr(market, "mem_guard", lambda: None)
    try:
        yield isolated
    finally:
        with isolated.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))


def _sources(tmp_path, day, symbol):
    paths = {key: tmp_path / day / key for key in DEFAULTS}
    root = paths["qlib"]
    (root / "calendars").mkdir(parents=True)
    (root / "instruments").mkdir()
    (root.parent / ".tag").write_text(day)
    (root / "calendars/day.txt").write_text(f"2026-12-09\n{day}\n")
    for name in ("all", *INDEX_FILES):
        (root / f"instruments/{name}.txt").write_text(f"{symbol}\t2026-12-09\t{day}\n")
    paths["calendar"].write_text(json.dumps({"trading_dates": [day]}))
    paths["index_close"].write_text(json.dumps({"closes": [{"symbol": "sh000300", "trade_date": day, "close": 5}]}))
    return paths


def _snapshot(paths):
    snap = collect(paths)
    day = paths["qlib"].parent.name
    digest = canon([day])
    for name in ("core_market", "snapshot_db"):
        row = {"date": day, "payload_sha256": digest, "computed_sha256": digest, "qlib": {"date": day}, "bytes": 10}
        snap[name] = {"ok": True, "path": name, "rows": [row], "checksum": canon([f"{day}|{digest}"])}
    return snap


def _publish(engine, snap):
    market.MARKET_INBOX.write_text(json.dumps(snap))
    return market.ingest_job(JobContext(engine, 1, "market.ingest_legacy"))


@pytest.fixture()
def candidate(mirror, tmp_path):
    previous = _snapshot(_sources(tmp_path, "2026-12-10", "SH600000"))
    assert _publish(mirror, previous)["ok"]
    return _sources(tmp_path, "2026-12-11", "SZ000001")


def _published(reader):
    return {
        model.__tablename__: reader.execute(select(model.__table__).order_by(*model.__table__.primary_key)).all()
        for model in PUBLISHED
    }


def _assert_rejected(engine, snap, expected_item=None):
    with Session(engine) as reader:
        before = _published(reader)
        last_id = reader.scalar(select(func.max(ImportLog.id))) or 0
        result = _publish(engine, snap)
        after = _published(reader)
        changed = [name for name in before if before[name] != after[name]]
        assert (result["ok"], changed) == (False, [])
        logs = reader.scalars(select(ImportLog).where(ImportLog.id > last_id)).all()
        assert logs and {r.status for r in logs} == {"mismatch"}
        failures = {r.item for r in logs}
        assert result["stale"] and failures == {r["item"] for r in result["mismatch"]}
        if expected_item:
            assert expected_item in failures
            assert expected_item in {r["item"] for r in result["mismatch"]}


def test_all_sources_missing_is_not_success(mirror, tmp_path):
    _assert_rejected(mirror, collect({key: tmp_path / key for key in DEFAULTS}))


def test_calendar_only_cannot_clear_qlib(mirror, candidate):
    root = candidate["qlib"]
    for file in (root / "instruments").glob("*.txt"):
        file.unlink()
    snap = collect(candidate)
    _assert_rejected(mirror, snap)
    assert snap["qlib"]["ok"] is False


@pytest.mark.parametrize("file", ["all.txt", "csi300.txt"])
@pytest.mark.parametrize("fault", ["missing", "unreadable", "malformed"])
def test_incomplete_catalog_cannot_replace_published_data(mirror, candidate, file, fault):
    path = candidate["qlib"] / "instruments" / file
    if fault == "missing":
        path.unlink()
    elif fault == "unreadable":
        path.unlink()
        path.mkdir()
    else:
        path.write_text(path.read_text() + "truncated row\n")
    _assert_rejected(mirror, _snapshot(candidate))


def test_real_empty_member_file_can_publish_exits(mirror, candidate):
    (candidate["qlib"] / "instruments/csi300.txt").write_text("")
    with Session(mirror) as reader:
        assert reader.scalar(select(IndexMember.symbol).where(IndexMember.index_code == "csi300")) == "SH600000"
        assert _publish(mirror, _snapshot(candidate))["ok"]
        assert reader.scalar(select(IndexMember.symbol).where(IndexMember.index_code == "csi300")) is None
        assert reader.scalar(select(IndexMember.symbol).where(IndexMember.index_code == "csi500")) == "SZ000001"
        assert reader.scalars(select(Instrument.symbol).where(Instrument.in_qlib)).all() == ["SZ000001"]


@pytest.mark.parametrize("item", ["core_market.payload_sha256_selfcheck", "calendar", "snapshot_db"])
def test_bad_batch_rolls_back_all_tables_and_keeps_failure_audit(mirror, candidate, item):
    snap = _snapshot(candidate)
    if item == "core_market.payload_sha256_selfcheck":
        snap["core_market"]["rows"][0]["computed_sha256"] = "a" * 64
    else:
        snap[item]["checksum"] = "b" * 64
    _assert_rejected(mirror, snap, item)


@pytest.mark.parametrize("name", ["calendar", "index_close", "core_market", "snapshot_db"])
def test_unavailable_source_does_not_replace_other_datasets(mirror, candidate, name):
    snap = _snapshot(candidate)
    snap[name] = {"ok": False, "error": "unreadable"}
    _assert_rejected(mirror, snap, name)


def test_v1_missing_member_evidence_cannot_be_mistaken_for_an_exit(mirror, candidate):
    snap = _snapshot(candidate)
    snap["qlib"]["members"]["csi300"] = {"rows": [], "file_sha256": None, "checksum": canon([])}
    _assert_rejected(mirror, snap, "qlib_members:csi300")


def test_empty_universe_cannot_replace_published_data(mirror, candidate):
    (candidate["qlib"] / "instruments/all.txt").write_text("")
    _assert_rejected(mirror, _snapshot(candidate), "qlib_instruments")


def test_tree_change_during_collection_discards_summaries(mirror, candidate, monkeypatch):
    from qp.collect import market as reader

    def swap_tree(*args, **kwargs):
        (candidate["qlib"].parent / ".tag").write_text("changed")
        return {"ok": True, "date": "2026-12-11"}

    monkeypatch.setattr(reader, "qlib_summary", swap_tree)
    snap = collect(candidate, summary_dates=["2026-12-11"])
    assert snap["qlib"]["error"] == "catalog_changed_during_read"
    assert snap["qlib_summary"] == []
    _assert_rejected(mirror, snap, "qlib_calendar")


def test_reader_hands_off_diagnostic_snapshot_to_ingest(tmp_path, capsys):
    from qp.collect.market import main

    inbox = tmp_path / "inbox.json"
    args = ["--out", str(inbox)]
    for key in DEFAULTS:
        args.extend(["--" + key.replace("_", "-"), str(tmp_path / key)])
    # qp-market-read.service uses OnSuccess to launch the importer, including its audit.
    assert main(args) == 0
    assert json.loads(inbox.read_text())["qlib"]["ok"] is False
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] is False and report["issues"]


@pytest.mark.parametrize("contents", [None, "{"])
def test_missing_or_unreadable_inbox_is_audited(mirror, candidate, contents):
    if contents is None:
        market.MARKET_INBOX.unlink()
    else:
        market.MARKET_INBOX.write_text(contents)
    with Session(mirror) as reader:
        before = _published(reader)
        result = market.ingest_job(JobContext(mirror, 1, "market.ingest_legacy"))
        assert not result["ok"] and result["stale"] and result["error"]
        assert _published(reader) == before
        assert reader.scalar(select(ImportLog.id).where(ImportLog.status == "mismatch"))


def test_repaired_batch_publishes_atomically_and_clears_latest_failure(mirror, candidate, monkeypatch):
    from qp.jobs import market_ingest

    snap = _snapshot(candidate)
    row = snap["core_market"]["rows"][0]
    row["computed_sha256"] = "f" * 64
    _assert_rejected(mirror, snap, "core_market.payload_sha256_selfcheck")
    row["computed_sha256"] = row["payload_sha256"]
    with Session(mirror) as reader:
        before = _published(reader)
        set_inventory = market_ingest.set_inventory
        observations = []

        def observe(session, kind, *args):
            set_inventory(session, kind, *args)
            if kind == "market.reader":
                observations.append(_published(reader))

        monkeypatch.setattr(market_ingest, "set_inventory", observe)
        result = _publish(mirror, snap)
        assert result["ok"] and not result["stale"] and result["items"] == 10
        assert observations == [before]
        after = _published(reader)
        assert all(after[name] != before[name] for name in before)
        latest = reader.scalar(
            select(ImportLog)
            .where(ImportLog.item == "core_market.payload_sha256_selfcheck")
            .order_by(ImportLog.id.desc())
        )
        assert latest.status == "match"


def test_late_handoff_cannot_roll_back_a_newer_collection(mirror, candidate, tmp_path):
    late = _snapshot(candidate)
    newer = _snapshot(_sources(tmp_path, "2026-12-14", "SH600519"))
    assert _publish(mirror, newer)["ok"]
    _assert_rejected(mirror, late)
    # Retrying the very same good inbox after the late delivery is allowed.
    assert _publish(mirror, newer)["ok"]
    with Session(mirror) as reader:
        latest = reader.scalars(
            select(ImportLog).distinct(ImportLog.item).order_by(ImportLog.item, ImportLog.id.desc())
        )
        assert all(row.status == "match" for row in latest)


def test_first_publication_serializes_a_concurrent_older_writer(mirror, tmp_path):
    older = _snapshot(_sources(tmp_path, "2026-12-10", "SH600000"))
    newer = _snapshot(_sources(tmp_path, "2026-12-11", "SZ000001"))
    writer_pid = Queue()

    def write_older():
        with Session(mirror) as second, second.begin():
            writer_pid.put(second.scalar(select(func.pg_backend_pid())))
            return market.ingest(second, older)

    with ThreadPoolExecutor(max_workers=1) as pool:
        with Session(mirror) as first, first.begin():
            assert all(row["status"] == "match" for row in market.ingest(first, newer))
            first_pid = first.scalar(select(func.pg_backend_pid()))
            result = pool.submit(write_older)
            second_pid = writer_pid.get(timeout=5)
            # Observe an actual wait between the two transactions before committing.
            deadline = time.monotonic() + 5
            while first_pid not in first.scalar(select(func.pg_blocking_pids(second_pid))):
                assert time.monotonic() < deadline and not result.done()
                time.sleep(0.01)
        assert result.result(timeout=5)[0]["reason"] == "older_than_published"
    with Session(mirror) as reader:
        assert reader.scalars(select(Instrument.symbol).where(Instrument.in_qlib)).all() == ["SZ000001"]
        assert reader.scalar(select(func.count()).select_from(QlibStatus)) == 1


@pytest.mark.parametrize("value", ["NaN", 0, -1])
def test_invalid_index_price_cannot_pass_round_trip_reconciliation(mirror, candidate, value):
    path = candidate["index_close"]
    doc = json.loads(path.read_text())
    doc["closes"][0]["close"] = value
    path.write_text(json.dumps(doc))
    _assert_rejected(mirror, _snapshot(candidate), "index_close")


@pytest.mark.parametrize("item", ["calendar", "index_close", "snapshot_db", "core_market", "qlib_members:csi300"])
def test_well_formed_json_with_invalid_rows_is_audited(mirror, candidate, item):
    snap = _snapshot(candidate)
    if item == "calendar":
        snap[item]["dates"] = ["2026-02-30"]
    elif item == "index_close":
        snap[item]["rows"] *= 2
    elif item == "snapshot_db":
        del snap[item]["rows"][0]["bytes"]
    elif item == "core_market":
        del snap[item]["rows"][0]["computed_sha256"]
    else:
        snap["qlib"]["members"]["csi300"] = ["bad shape"]
    _assert_rejected(mirror, snap, item)


@pytest.mark.parametrize(
    "row",
    [
        "SH600519 2026-12-09 2026-12-11",  # active member absent from all.txt
        "SZA00001 2026-12-09 2026-12-11",  # alphabetic IDs only occur in closed history
        "SZ000001 2026-12-09 2026-12-14",  # end beyond the catalog
        "SZ000001 2026-12-09 2026-12-10\nSZ000001 2026-12-10 2026-12-11",
    ],
)
def test_consistent_checksums_do_not_prove_valid_membership(mirror, candidate, row):
    path = candidate["qlib"] / "instruments/csi300.txt"
    path.write_text(row + "\n")
    _assert_rejected(mirror, _snapshot(candidate), "qlib_members:csi300")


def test_closed_legacy_identifier_and_repeated_source_row_remain_supported(mirror, candidate):
    path = candidate["qlib"] / "instruments/csi300.txt"
    path.write_text("SZA00001 2026-12-09 2026-12-10\n" + path.read_text() * 2)
    assert _publish(mirror, _snapshot(candidate))["ok"]
    with Session(mirror) as reader:
        assert set(reader.scalars(select(IndexMember.symbol).where(IndexMember.index_code == "csi300"))) == {
            "SZA00001",
            "SZ000001",
        }


def test_incremental_generation_change_with_same_base_tag_is_rejected(mirror, candidate, monkeypatch):
    from qp.collect import market as reader

    _incremental(candidate)
    manifest = candidate["qlib"] / INCREMENTAL

    def replace_manifest(*args, **kwargs):
        manifest.write_text('{"generationId":"replacement"}')
        return {"ok": True, "date": "2026-12-11"}

    monkeypatch.setattr(reader, "qlib_summary", replace_manifest)
    snap = collect(candidate, summary_dates=["2026-12-11"])
    assert snap["qlib"].get("error") == "catalog_changed_during_read"
    assert not snap["qlib_summary"]
    _assert_rejected(mirror, snap, "qlib_calendar")


def test_truncated_optional_reference_cannot_prevent_handoff(mirror, candidate):
    path = candidate["qlib"] / "features/sz000001/close.day.bin"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"\x00\x01")
    snap = _snapshot(candidate)
    assert snap["qlib"]["reference_dates"]["sz000001"] is None
    assert _publish(mirror, snap)["ok"]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("collected_at", "yesterday"),
        ("collected_at", "2026-12-11"),
        ("schema", "unknown"),
        ("qlib", ["not a catalog"]),
        ("qlib_summary", ["not a summary"]),
    ],
)
def test_invalid_handoff_metadata_is_audited(mirror, candidate, field, value):
    snap = _snapshot(candidate)
    snap[field] = value
    _assert_rejected(mirror, snap)


@pytest.mark.parametrize("field", ["checksum", "file_sha256"])
def test_invalid_digest_cannot_break_the_failure_log(mirror, candidate, field):
    snap = _snapshot(candidate)
    snap["calendar"][field] = "a" * 65
    _assert_rejected(mirror, snap, "calendar")


@pytest.mark.parametrize("row", ["BAD 2026-12-09 2026-12-11", "SH600519 2026-12-09 2026-12-14"])
def test_invalid_extra_instrument_cannot_be_hidden_by_a_valid_one(mirror, candidate, row):
    path = candidate["qlib"] / "instruments/all.txt"
    path.write_text(path.read_text() + row + "\n")
    _assert_rejected(mirror, _snapshot(candidate), "qlib_instruments")


@pytest.mark.parametrize("contents", ["null", '{"status":{"detail":NaN}}'])
def test_bad_optional_update_status_cannot_block_the_catalog(mirror, candidate, contents):
    candidate["qlib_status"].write_text(contents)
    snap = _snapshot(candidate)
    assert _publish(mirror, snap)["ok"]
    assert snap["qlib"]["update_status"] == {"unreadable": True}


@pytest.mark.parametrize("item", ["snapshot_db", "core_market", "calendar"])
def test_invalid_database_values_do_not_lose_the_failure_audit(mirror, candidate, item):
    snap = _snapshot(candidate)
    if item == "snapshot_db":
        snap[item]["rows"][0]["generated_at"] = "x" * 41
    elif item == "core_market":
        snap[item]["rows"][0]["qlib"]["coverage"] = {"ratio": float("nan")}
    else:
        snap[item]["rows"] = True
    _assert_rejected(mirror, snap, item)


def test_optional_status_from_an_old_reader_cannot_break_publication(mirror, candidate):
    snap = _snapshot(candidate)
    snap["qlib"]["update_status"] = {"status": {"detail": float("nan")}}
    assert _publish(mirror, snap)["ok"]
    with Session(mirror) as reader:
        latest = reader.scalar(select(QlibStatus).order_by(QlibStatus.id.desc()))
        assert latest.data["update_status"] == {"unreadable": True}


@pytest.mark.parametrize("mode", ["full_release", "proven", "missing", "wrong_date", "wrong_commit", "wrong_target"])
def test_active_csi_member_with_historical_price_boundary(mirror, candidate, mode):
    root = candidate["qlib"]
    (root / "calendars/day.txt").write_text("2026-12-09\n2026-12-10\n2026-12-11\n")
    (root / "instruments/all.txt").write_text("SH600519 2026-12-09 2026-12-11\nSZ000001 2026-12-09 2026-12-09\n")
    if mode != "full_release":
        manifest = _incremental(candidate, legacy_symbol="SZ000002")
        claim = manifest["legacyUnquotedCSI"]
        if mode == "wrong_commit":
            claim["sourceCommit"] = "b" * 32
        elif mode == "wrong_date":
            claim["lastQuotedDates"]["SZ000002"] = "2026-12-10"
        elif mode == "wrong_target":
            manifest["targetDate"] = "2026-12-14"
        elif mode == "missing":
            manifest.pop("legacyUnquotedCSI")
        (root / INCREMENTAL).write_text(json.dumps(manifest))
    snap = _snapshot(candidate)
    if mode in ("full_release", "proven"):
        assert _publish(mirror, snap)["ok"]
    else:
        _assert_rejected(mirror, snap)


def _incremental(paths, *, legacy_symbol=None):
    """One added session with the full data_health manifest, including optional legacy CSI history."""
    root = paths["qlib"]
    base, target, commit = "2026-12-10", "2026-12-11", "a" * 32
    (root / "calendars/day.txt").write_text(f"2026-12-09\n{base}\n{target}\n")
    for tag in (root.parent / ".tag", root / ".qlib-release"):
        tag.write_text(base)
    # All four required, quoted references are in the market denominator. A
    # long-unquoted CSI member is an additional, distinct historical instrument.
    inventory = "".join(f"{symbol.upper()} 2026-12-09 {target}\n" for symbol in REF_SYMS)
    if legacy_symbol:
        inventory += f"{legacy_symbol} 2026-12-09 2026-12-09\n"
        for idx in INDEX_FILES:
            (root / f"instruments/{idx}.txt").write_text(f"{legacy_symbol} 2026-12-09 {target}\n")
    (root / "instruments/all.txt").write_text(inventory)
    (root / "instruments/csiall.txt").write_bytes((root / "instruments/csi300.txt").read_bytes())
    for symbol in REF_SYMS:
        folder = root / "features" / symbol
        folder.mkdir(parents=True)
        for field in ("close", "high", "low", "amount"):
            (folder / f"{field}.day.bin").write_bytes(struct.pack("<4f", 0, 10, 11, 12))

    daily = {
        "target_date": target,
        "status": "complete",
        "eligible": 4,
        "valid": 4,
        "invalid": 0,
        "coverage": 1,
        "invalid_symbols": [],
        "invalid_reasons": {},
        "first_day_listings_checked": 0,
        "reference_dates": {s.upper(): target for s in REF_SYMS},
    }
    index_names = (*INDEX_FILES, "csiall")
    old = [legacy_symbol] if legacy_symbol else []
    doc = {
        "schemaVersion": 1,
        "kind": "same_source_dolt_incremental",
        "status": "validated",
        "sourceRepository": "chenditc/investment_data",
        "sourceCommit": commit,
        "generationId": "e" * 32,
        "baseReleaseTag": base,
        "baseDate": base,
        "targetDate": target,
        "calendarAdded": [target],
        "sourceRowsSha256": "b" * 64,
        "historicalPrefixes": {"unchanged": True, "files": 16, "bytes": 192, "sha256": "c" * 64},
        "sourceAbsence": {"sourceCommit": commit, "dates": {}},
        "priceValidation": {
            **daily,
            "daily_coverage": [daily],
            "sourceAbsentDates": {},
            "lastQuotedDate": {},
            "historical_tail_gaps": {},
        },
        "legacyUnquotedCSI": {
            "sourceCommit": commit,
            "baseDate": base,
            "dates": {s: [target] for s in old},
            "lastQuotedDates": {s: "2026-12-09" for s in old},
        },
        "indexPriceValidation": {
            "status": "partial" if old else "complete",
            "targetDate": target,
            "uniqueMembers": 1,
            "uniqueMembersWithPrices": 1 - len(old),
            "usableDailyReturnMembers": 1 - len(old),
            "indexMemberCounts": dict.fromkeys(index_names, 1),
            "missingQuoteMembers": [],
            "missingPreviousCloseMembers": [],
            "firstListingDayMembers": [],
            "legacyUnquotedMembers": old,
            "sourceAbsenceSlotsVerified": 0,
            "legacyUnquotedMeaning": "unchanged_historical_feature_boundary_no_physical_target_quote",
            "legacyUnquotedBaseDate": base,
            "sourceAbsenceCommit": commit,
            "missingQuoteCountsByIndex": dict.fromkeys(index_names, 0),
            "missingPreviousCloseCountsByIndex": dict.fromkeys(index_names, 0),
            "legacyUnquotedCountsByIndex": dict.fromkeys(index_names, len(old)),
            "absenceMeaning": "source_absent_not_confirmed_suspension",
        },
    }
    (root / INCREMENTAL).write_text(json.dumps(doc))
    return doc


@pytest.mark.parametrize(
    "fault",
    [
        "sourceRepository",
        "generationId",
        "schemaVersion",
        "sourceRowsSha256",
        "historicalPrefixes",
        "sourceAbsence",
        "priceValidation",
        "indexPriceValidation",
        "missing_manifest",
        "duplicate_field",
        "short_reference",
    ],
)
def test_consumer_rejects_inconsistent_incremental_identity(mirror, candidate, fault):
    root = candidate["qlib"]
    manifest = root / INCREMENTAL
    doc = _incremental(candidate)
    if fault == "missing_manifest":
        manifest.unlink()
    elif fault == "duplicate_field":
        manifest.write_text('{"schemaVersion": 0,' + json.dumps(doc)[1:])
    elif fault == "short_reference":
        (root / "features/sh600000/close.day.bin").write_bytes(struct.pack("<3f", 0, 10, 11))
    else:
        if fault == "sourceRepository":
            doc[fault] = "someone/else"
        elif fault == "schemaVersion":
            doc[fault] = True
        elif fault == "historicalPrefixes":
            doc[fault]["unchanged"] = False
        elif fault == "sourceAbsence":
            doc[fault]["sourceCommit"] = "f" * 32
        elif fault == "priceValidation":
            doc[fault]["daily_coverage"][0]["valid"] = 0
        elif fault == "indexPriceValidation":
            doc[fault]["uniqueMembersWithPrices"] = 0
        else:
            doc[fault] = None
        manifest.write_text(json.dumps(doc))
    snap = _snapshot(candidate)
    _assert_rejected(mirror, snap, "qlib_calendar")
    assert snap["qlib"]["ok"] is False and not snap["qlib_summary"]


def test_incremental_handoff_keeps_and_rechecks_identity(mirror, candidate):
    doc = _incremental(candidate)
    snap = _snapshot(candidate)
    assert _publish(mirror, snap)["ok"]
    assert snap["qlib"]["incremental"] == doc
    snap["qlib"]["incremental"]["sourceRowsSha256"] = None
    _assert_rejected(mirror, snap, "qlib_calendar")
    # An older handoff can lose the entire manifest and still carry post-release references.
    del snap["qlib"]["incremental"]
    _assert_rejected(mirror, snap, "qlib_calendar")


def test_future_timestamp_must_not_block_next_publication(mirror, candidate, tmp_path):
    snap = _snapshot(candidate)
    with Session(mirror) as db:
        now = db.scalar(select(func.clock_timestamp()))
    snap["collected_at"] = (now + dt.timedelta(days=30)).isoformat()
    _assert_rejected(mirror, snap, "market.reader")
    good = _snapshot(_sources(tmp_path, "2026-12-14", "SH600519"))
    assert _publish(mirror, good)["ok"]
    with Session(mirror) as db:
        assert db.scalar(select(Inventory.at).where(Inventory.kind == "market.reader")) == dt.datetime.fromisoformat(
            good["collected_at"]
        )


@pytest.mark.parametrize("repeat", [False, True])
def test_csi_case_must_preserve_membership(mirror, candidate, repeat):
    import qp.api.main  # noqa: F401
    from qp.api.market import instruments

    path = candidate["qlib"] / "instruments/csi300.txt"
    original = path.read_text()
    path.write_text(original.lower() + (original if repeat else ""))
    snap = _snapshot(candidate)
    assert _publish(mirror, snap)["ok"]
    with Session(mirror) as db:
        detail = instruments(index="csi300", limit=20, offset=0, db=db)
        assert detail["indexes"]["csi300"] == detail["total"] == 1
        assert [row["symbol"] for row in detail["rows"]] == ["SZ000001"]
    assert snap["qlib"]["members"]["csi300"]["rows"] == [original.split()]


def test_noncanonical_member_from_old_handoff_cannot_break_index_join(mirror, candidate):
    snap = _snapshot(candidate)
    member = snap["qlib"]["members"]["csi300"]
    member["rows"][0][0] = "sz000001"
    member["checksum"] = canon(["csi300|" + "|".join(member["rows"][0])])
    _assert_rejected(mirror, snap, "qlib_members:csi300")


@pytest.mark.parametrize("old_reader", [False, True])
def test_optional_status_must_be_safe_for_jsonb(mirror, candidate, old_reader):
    status = {"error": {"message": ["non-utf8\x00stale"]}}
    candidate["qlib_status"].write_text(json.dumps(status))
    snap = _snapshot(candidate)
    if old_reader:
        snap["qlib"]["update_status"] = status
    assert _publish(mirror, snap)["ok"]
    with Session(mirror) as db:
        latest = db.scalar(select(QlibStatus).order_by(QlibStatus.id.desc()))
        assert latest.data["update_status"] == {"unreadable": True}
    if not old_reader:
        assert snap["qlib"]["update_status"] == {"unreadable": True}


@pytest.mark.assets
def test_incremental_catalog_agrees_with_producer_fixtures(monkeypatch):
    """Exercise production's complete, partial and advanced-calendar full-release fixtures."""
    from qp.collect.market import qlib_catalog
    from qp.collect.qlib_incremental import TAIL_POLICY_HASHES

    upstream = Path(__file__).resolve().parents[3] / "market-data/research-data"
    monkeypatch.syspath_prepend(str(upstream))
    fixture = runpy.run_path(str(upstream / "tests/test_qlib_incremental.py"))
    health = fixture["health"]
    assert TAIL_POLICY_HASHES == {k: health.canonical_hash(v) for k, v in health.QLIB_TAIL_GAP_EXCEPTIONS.items()}
    template = fixture["IncrementalQlibTests"]()
    try:
        template.setUp()
        root = template.root
        (root / "instruments").mkdir()
        codes = list(dict.fromkeys([s.upper() for s in REF_SYMS] + [f"SH{600000 + i}" for i in range(5000)]))[:5000]
        for key, rows in {
            "all": codes,
            "csi300": codes[:300],
            "csi500": codes[300:800],
            "csi800": codes[:800],
            "csi1000": codes[800:1800],
            "csiall": codes,
        }.items():
            (root / f"instruments/{key}.txt").write_text("".join(f"{s} 2026-09-03 2026-09-08\n" for s in rows))
        for doc in (template.document, template.partial(), template.partial(recovered=True)):
            template.write(doc)
            assert health.qlib_evidence(root)[1] == doc["targetDate"]
            assert qlib_catalog(root, root / "status.json")["ok"]
        for field, value in (
            ("sourceRepository", "someone/else"),
            ("generationId", None),
            ("schemaVersion", True),
            ("sourceRowsSha256", None),
            ("historicalPrefixes", dict(template.document["historicalPrefixes"], unchanged=False)),
        ):
            template.write({**template.document, field: value})
            with pytest.raises(health.EvidenceError):
                health.qlib_evidence(root)
            assert not qlib_catalog(root, root / "status.json")["ok"], field
        template.path.unlink()
        with pytest.raises(health.EvidenceError):
            health.qlib_evidence(root)
        assert not qlib_catalog(root, root / "status.json")["ok"]
        for symbol in health.REFERENCES:
            template.features(symbol, 2)
        assert health.qlib_evidence(root)[1] == "2026-09-04"
        assert qlib_catalog(root, root / "status.json")["ok"]
    finally:
        template.doCleanups()


@pytest.mark.parametrize("field", ["snapshot_db", "feature_dirs", "reference_dates"])
def test_invalid_required_jsonb_preserves_failure_audit(mirror, candidate, field):
    snap = _snapshot(candidate)
    if field == "snapshot_db":
        snap[field]["rows"][0]["keys"] = ["bad\x00key"]
    else:
        snap["qlib"][field] = {"bad\x00key": None}
    _assert_rejected(mirror, snap, "snapshot_db" if field == "snapshot_db" else "qlib_calendar")


def test_literal_nul_escape_in_optional_status_remains_readable(mirror, candidate):
    status = {"error": r"literal \u0000"}
    candidate["qlib_status"].write_text(json.dumps(status))
    snap = _snapshot(candidate)
    assert snap["qlib"]["update_status"] == status
    assert _publish(mirror, snap)["ok"]


def test_out_of_range_coverage_cannot_use_rounding_tolerance(mirror, candidate):
    doc = _incremental(candidate)
    price = doc["priceValidation"]
    price["coverage"] = price["daily_coverage"][0]["coverage"] = 1 + 1e-13
    (candidate["qlib"] / INCREMENTAL).write_text(json.dumps(doc))
    _assert_rejected(mirror, _snapshot(candidate), "qlib_calendar")


def test_database_clock_skew_tolerance_accepts_a_small_offset(mirror, candidate):
    snap = _snapshot(candidate)
    with Session(mirror) as db:
        now = db.scalar(select(func.clock_timestamp()))
    snap["collected_at"] = (now + dt.timedelta(seconds=30)).isoformat()
    assert _publish(mirror, snap)["ok"]


def test_release_and_tag_must_still_match_at_handoff(mirror, candidate):
    snap = _snapshot(candidate)
    snap["qlib"]["release"] = "2026-12-09"
    _assert_rejected(mirror, snap, "qlib_calendar")


def test_malformed_unicode_in_manifest_still_hands_off_a_diagnostic(candidate, tmp_path, capsys):
    from qp.collect.market import main

    doc = _incremental(candidate)
    doc["sourceRepository"] = "\ud800"
    (candidate["qlib"] / INCREMENTAL).write_text(json.dumps(doc))
    inbox = tmp_path / "diagnostic.json"
    args = ["--out", str(inbox)]
    for key, path in candidate.items():
        args.extend(["--" + key.replace("_", "-"), str(path)])
    assert main(args) == 0
    assert json.loads(inbox.read_text())["qlib"]["ok"] is False
    assert "qlib_calendar" in {issue["item"] for issue in json.loads(capsys.readouterr().out)["issues"]}


@pytest.mark.parametrize("fault", ["empty", "ended", "extra", "handoff", "legacy_count", "first_listing"])
def test_incremental_manifest_must_match_physical_memberships(mirror, candidate, fault):
    root = candidate["qlib"]
    index = root / "instruments/csi300.txt"
    doc = _incremental(candidate, legacy_symbol="SZ000002" if fault == "legacy_count" else None)
    if fault == "empty":
        index.write_bytes(b"")
    elif fault == "ended":
        index.write_text("SZ000001 2026-12-09 2026-12-10\n")
    elif fault == "extra":
        index.write_text(index.read_text() + "SH600519 2026-12-09 2026-12-11\n")
    elif fault == "legacy_count":
        doc["indexPriceValidation"]["legacyUnquotedCountsByIndex"]["csi300"] = 0
    elif fault == "first_listing":
        doc["indexPriceValidation"].update(firstListingDayMembers=["SZ000001"], usableDailyReturnMembers=0)
    (root / INCREMENTAL).write_text(json.dumps(doc))
    snap = _snapshot(candidate)
    if fault == "handoff":
        assert snap["qlib"]["ok"]
        snap["qlib"]["members"]["csi300"].update(rows=[], raw_rows=0, checksum=canon([]), file_sha256=canon([]))
    _assert_rejected(mirror, snap, "qlib_members:csi300")
    if fault != "handoff":
        assert not snap["qlib"]["ok"] and not snap["qlib_summary"]


@pytest.mark.parametrize(
    ("field", "prior", "current"),
    [("close", 0, 12), ("close", 11, 0), ("low", 11, 0), ("high", 11, 10), ("low", 11, 13), ("amount", 11, -1)],
)
def test_incremental_reference_price_must_be_usable(mirror, candidate, field, prior, current):
    _incremental(candidate)
    path = candidate["qlib"] / "features/sz000001" / f"{field}.day.bin"
    path.write_bytes(struct.pack("<4f", 0, 10, prior, current))
    snap = _snapshot(candidate)
    _assert_rejected(mirror, snap, "qlib_calendar")
    assert not snap["qlib"]["ok"] and not snap["qlib_summary"]


def test_zero_amount_and_past_members_are_not_false_incremental_mismatches(mirror, candidate):
    _incremental(candidate)
    root = candidate["qlib"]
    index = root / "instruments/csi300.txt"
    index.write_text(index.read_text() + "SZ000002 2026-12-09 2026-12-10\n")
    (root / "features/sz000001/amount.day.bin").write_bytes(struct.pack("<4f", 0, 10, 11, 0))
    assert _publish(mirror, _snapshot(candidate))["ok"]


def _revision_summary() -> dict:
    return {
        "ok": True,
        "date": "2026-12-11",
        "coverage": {"valid": 1, "eligible": 1, "invalid": 0, "ratio": 1.0},
        "invalid_symbols": [],
        "invalid_reasons": {},
        "breadth": {"up": 1, "down": 0, "flat": 0, "total": 1},
        "structure_errors": 0,
        "topGainers": [{"sym": "sz000001", "chg": 1.0}],
        "topLosers": [{"sym": "sz000001", "chg": 1.0}],
        "topAmount": [{"sym": "sz000001", "amount": 1.0}],
        "generation": {"tag": "2026-12-02"},
        "source_revision": {
            "completed_at": "2026-12-15T04:51:20.769509+08:00",
            "source_commit": "o65cl8m810l7p8g05e7vb9gal2mqvcku",
            "reason": "repair",
        },
    }


def test_ingest_preserves_recorded_source_revision_while_facts_are_unchanged(mirror, candidate):
    snap = _snapshot(candidate)
    snap["qlib_summary"] = [_revision_summary()]
    assert _publish(mirror, snap)["ok"]
    day = dt.date(2026, 12, 11)
    with Session(mirror) as reader:
        revision = reader.get(MarketSummary, ("qp", day)).data["source_revision"]
    assert revision["completed_at"] == "2026-12-15T04:51:20.769509+08:00"

    # A rewritten manifest may omit manualRepair; the identical recomputed facts keep the provenance.
    snap = _snapshot(candidate)
    reused = {key: value for key, value in _revision_summary().items() if key != "source_revision"}
    snap["qlib_summary"] = [reused]
    assert _publish(mirror, snap)["ok"]
    with Session(mirror) as reader:
        assert reader.get(MarketSummary, ("qp", day)).data["source_revision"] == revision

    # If the recomputed facts changed, stale revision provenance is dropped.
    snap = _snapshot(candidate)
    changed = {**reused, "breadth": {"up": 0, "down": 1, "flat": 0, "total": 1}}
    snap["qlib_summary"] = [changed]
    assert _publish(mirror, snap)["ok"]
    with Session(mirror) as reader:
        assert "source_revision" not in reader.get(MarketSummary, ("qp", day)).data


@pytest.mark.parametrize(("prior", "close"), [(0, 12), (11, 0)])
def test_bad_nonreference_close_cannot_produce_fictitious_breadth(candidate, prior, close):
    from qp.collect.market import qlib_summary

    root = candidate["qlib"]
    folder = root / "features/sz000002"
    folder.mkdir(parents=True)
    for field in ("close", "high", "low", "amount"):
        values = (prior, close) if field == "close" else (11, 12)
        (folder / f"{field}.day.bin").write_bytes(struct.pack("<3f", 0, *values))
    summary = qlib_summary(root, ["2026-12-09", "2026-12-11"], [["SZ000002", "2026-12-09", "2026-12-11"]], "2026-12-11")
    assert summary["coverage"] == {"valid": 0, "eligible": 1, "invalid": 1, "ratio": 0.0}
    assert summary["breadth"]["total"] == 0
