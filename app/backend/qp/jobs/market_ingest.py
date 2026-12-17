"""Publish one reconciled legacy market generation or retain the previous generation.

The import runs in a savepoint inside the job transaction. On failed checks, only the
mismatch audit enters the outer transaction. The job reports stale=True and the cause.
Unavailable inputs have unknown counts (-1), distinct from a verified zero-row import.
Self-checks are logged on recovery as well, since /imports selects the latest per item.
"""

from __future__ import annotations

import datetime as dt
import json

from sqlalchemy import delete, func, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from qp.collect.market import INDEX_FILES, READER_CHECK, safe_update_status, snapshot_issues
from qp.jobs.gates import MAX_FUTURE_SKEW
from qp.jobs.inventory import set_inventory
from qp.jobs.market_common import RETAIN_DAYS, canon, d, open_days
from qp.jobs.market_fetch import board_of
from qp.jobs.registry import JobContext, job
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


def _m():
    from qp.jobs import market

    return market


# ---------------------------------------------------------------- read-only legacy ingest + reconciliation
SELF_CHECK = "core_market.payload_sha256_selfcheck"


def _summary_facts(data: dict) -> dict:
    return {key: value for key, value in data.items() if key != "source_revision"}


def _check(
    item: str, path: str, file_sha: str | None, legacy_rows: int, legacy_ck: str, db_rows: int, db_ck: str
) -> ImportLog:
    # Keep checks detached until we know which generation, if any, can be published.
    return ImportLog(
        item=item,
        legacy_path=path,
        legacy_file_sha256=file_sha,
        legacy_rows=legacy_rows,
        legacy_checksum=legacy_ck,
        db_rows=db_rows,
        db_checksum=db_ck,
        status="match" if (legacy_rows == db_rows and legacy_ck == db_ck) else "mismatch",
    )


def _mirror_days(s: Session, origin: str, source: str, dates: list[str]) -> None:
    s.execute(delete(TradingDay).where(TradingDay.origin == origin))
    for i in range(0, len(dates), 2000):
        s.execute(
            insert(TradingDay).values(
                [{"origin": origin, "date": d(x), "is_open": True, "source": source} for x in dates[i : i + 2000]]
            )
        )


def ingest(s: Session, snap: dict) -> list[dict]:
    issues = snapshot_issues(snap)
    # Serialize the watermark read with publication, including the first import
    # when there is no inventory row yet. A late reader may finish after its successor.
    s.execute(select(func.pg_advisory_xact_lock(20819, 1)))
    if not issues:
        collected = dt.datetime.fromisoformat(snap["collected_at"])
        # The wait for the publication lock may outlive the permitted clock skew.
        # clock_timestamp() reads wall time here, unlike transaction-scoped now().
        now: dt.datetime = s.execute(select(func.clock_timestamp())).scalar_one()
        published = s.scalar(select(Inventory.at).where(Inventory.kind == READER_CHECK))
        if collected > now + MAX_FUTURE_SKEW:
            issues.append({"item": READER_CHECK, "path": "snapshot", "reason": "future_collected_at"})
        elif published is not None and collected < published:
            issues.append({"item": READER_CHECK, "path": "snapshot", "reason": "older_than_published"})
    if issues:
        for issue in issues:
            # Preflight failed: a count of -1 means unavailable, never an empty dataset.
            s.add(
                ImportLog(
                    item=issue["item"],
                    legacy_path=issue["path"],
                    legacy_rows=-1,
                    legacy_checksum="",
                    db_rows=-1,
                    db_checksum="",
                    status="mismatch",
                )
            )
        return [dict(issue, status="mismatch") for issue in issues]

    # Mirror writes are speculative. A rollback of this savepoint leaves the caller's
    # transaction available for the failure audit, even if it commits immediately.
    with s.begin_nested() as stage:
        checks = _stage(s, snap)
        failures = [r for r in checks if r.status != "match"]
        if failures:
            stage.rollback()
    s.add_all(failures or checks)
    recon = []
    for r in checks:
        result = {"item": r.item, "legacy_rows": r.legacy_rows, "db_rows": r.db_rows, "status": r.status}
        # Audit recovery too, but keep the ten public dataset counts unchanged.
        if r.item in (SELF_CHECK, READER_CHECK) and r.status == "match":
            continue
        if r.item == SELF_CHECK:
            result["dates"] = [
                row["date"] for row in snap["core_market"]["rows"] if row["payload_sha256"] != row["computed_sha256"]
            ][:10]
        recon.append(result)
    return recon


def _stage(s: Session, snap: dict) -> list[ImportLog]:
    recon = []
    cal = snap.get("calendar") or {}
    if cal.get("ok"):
        _mirror_days(s, "legacy", "legacy:" + str(cal.get("source")), cal["dates"])
        s.flush()
        back = [x.isoformat() for x in open_days(s, "legacy")]
        recon.append(
            _check(
                "calendar", cal["path"], cal.get("file_sha256"), cal["rows"], cal["checksum"], len(back), canon(back)
            )
        )
    ic = snap.get("index_close") or {}
    if ic.get("ok") and ic["rows"]:
        vals = [
            {
                "origin": "legacy",
                "symbol": r["symbol"],
                "trade_date": d(r["trade_date"]),
                "close": r["close"],
                "source": r["source"],
                "fetched_at": dt.datetime.fromisoformat(ic["fetched_at"]) if ic.get("fetched_at") else None,
            }
            for r in ic["rows"]
        ]
        stmt = insert(IndexClose).values(vals)
        s.execute(
            stmt.on_conflict_do_update(
                index_elements=["origin", "symbol", "trade_date"],
                set_={
                    "close": stmt.excluded.close,
                    "source": stmt.excluded.source,
                    "fetched_at": stmt.excluded.fetched_at,
                    "updated_at": func.now(),
                },
            )
        )
        s.flush()
        keys = [(r["symbol"], d(r["trade_date"])) for r in ic["rows"]]
        closes = (
            s.execute(
                select(IndexClose)
                .where(IndexClose.origin == "legacy", tuple_(IndexClose.symbol, IndexClose.trade_date).in_(keys))
                .order_by(IndexClose.symbol, IndexClose.trade_date)
            )
            .scalars()
            .all()
        )
        recon.append(
            _check(
                "index_close",
                ic["path"],
                ic.get("file_sha256"),
                len(ic["rows"]),
                ic["checksum"],
                len(closes),
                canon(f"{b.symbol}|{b.trade_date}|{float(b.close):.4f}|{b.source}" for b in closes),
            )
        )
    q = snap.get("qlib") or {}
    if q.get("ok"):
        _mirror_days(s, "qlib", "qlib:calendars/day.txt", q["calendar"])
        s.flush()
        back = [x.isoformat() for x in open_days(s, "qlib")]
        recon.append(
            _check(
                "qlib_calendar",
                q["root"] + "/calendars/day.txt",
                q.get("calendar_sha256"),
                len(q["calendar"]),
                q["calendar_checksum"],
                len(back),
                canon(back),
            )
        )
        insts = q["instruments"]
        s.execute(update(Instrument).values(in_qlib=False).execution_options(synchronize_session=False))
        for i in range(0, len(insts), 2000):
            chunk = insts[i : i + 2000]
            stmt = insert(Instrument).values(
                [
                    {
                        "symbol": a,
                        "exchange": a[:2],
                        "board": board_of(a),
                        "qlib_start": d(b),
                        "qlib_end": d(c),
                        "in_qlib": True,
                    }
                    for a, b, c in chunk
                ]
            )
            s.execute(
                stmt.on_conflict_do_update(
                    index_elements=["symbol"],
                    set_={
                        "qlib_start": stmt.excluded.qlib_start,
                        "qlib_end": stmt.excluded.qlib_end,
                        "in_qlib": True,
                        "updated_at": func.now(),
                    },
                )
            )
        s.flush()
        instruments = s.execute(
            select(Instrument.symbol, Instrument.qlib_start, Instrument.qlib_end).where(Instrument.in_qlib)
        ).all()
        recon.append(
            _check(
                "qlib_instruments",
                q["root"] + "/instruments/all.txt",
                q.get("instruments_sha256"),
                len(insts),
                q["instruments_checksum"],
                len(instruments),
                canon(sorted(f"{a}|{b}|{c}" for a, b, c in instruments)),
            )
        )
        for idx in INDEX_FILES:
            m = q["members"][idx]
            s.execute(delete(IndexMember).where(IndexMember.index_code == idx))
            rows = m["rows"]  # unique (symbol, start, end) tuples from the reader
            for k in range(0, len(rows), 2000):
                s.execute(
                    insert(IndexMember).values(
                        [
                            {"index_code": idx, "symbol": a, "start_date": d(b), "end_date": d(c)}
                            for a, b, c in rows[k : k + 2000]
                        ]
                    )
                )
            s.flush()
            members = s.execute(
                select(IndexMember.symbol, IndexMember.start_date, IndexMember.end_date).where(
                    IndexMember.index_code == idx
                )
            ).all()
            recon.append(
                _check(
                    f"qlib_members:{idx}",
                    q["root"] + f"/instruments/{idx}.txt",
                    m.get("file_sha256"),
                    len(m["rows"]),
                    m["checksum"],
                    len(members),
                    canon(sorted(f"{idx}|{a}|{b}|{c}" for a, b, c in members)),
                )
            )
        s.add(
            QlibStatus(
                kind="catalog",
                data={
                    "tag": q.get("tag"),
                    "calendar_first": q["calendar"][0] if q["calendar"] else None,
                    "calendar_last": q["calendar"][-1] if q["calendar"] else None,
                    "calendar_days": len(q["calendar"]),
                    "instruments": len(insts),
                    "active_on_last": sum(1 for _, _, c in insts if q["calendar"] and c == q["calendar"][-1]),
                    "feature_dirs": q.get("feature_dirs"),
                    "update_status": safe_update_status(q.get("update_status", {})),
                    "reference_dates": q.get("reference_dates"),
                },
            )
        )
    core = snap.get("core_market") or {}
    if core.get("ok"):
        s.execute(delete(MarketSummary).where(MarketSummary.origin == "legacy"))
        for r in core["rows"]:
            s.add(
                MarketSummary(
                    origin="legacy",
                    trade_date=d(r["date"]),
                    data=r["qlib"],
                    payload_sha256=r["payload_sha256"],
                    generated_at=dt.datetime.fromisoformat(r["generated_at"]) if r.get("generated_at") else None,
                )
            )
        s.flush()
        summaries = s.execute(
            select(MarketSummary.trade_date, MarketSummary.payload_sha256)
            .where(MarketSummary.origin == "legacy")
            .order_by(MarketSummary.trade_date)
        ).all()
        recon.append(
            _check(
                "core_market",
                core["path"],
                None,
                len(core["rows"]),
                core["checksum"],
                len(summaries),
                canon(f"{a}|{b}" for a, b in summaries),
            )
        )
        recon.append(
            _check(
                SELF_CHECK,
                core["path"],
                None,
                len(core["rows"]),
                canon(f"{r['date']}|{r['payload_sha256']}" for r in core["rows"]),
                len(core["rows"]),
                canon(f"{r['date']}|{r['computed_sha256']}" for r in core["rows"]),
            )
        )
    sdb = snap.get("snapshot_db") or {}
    if sdb.get("ok"):
        s.execute(delete(LegacySnapshot))
        for r in sdb["rows"]:
            s.add(
                LegacySnapshot(
                    date=d(r["date"]),
                    generated_at=r.get("generated_at"),
                    payload_sha256=r["payload_sha256"],
                    payload_bytes=r["bytes"],
                    keys=r.get("keys") or [],
                )
            )
        s.flush()
        snapshots = s.execute(
            select(LegacySnapshot.date, LegacySnapshot.payload_sha256).order_by(LegacySnapshot.date)
        ).all()
        recon.append(
            _check(
                "snapshot_db",
                sdb["path"],
                None,
                len(sdb["rows"]),
                sdb["checksum"],
                len(snapshots),
                canon(f"{a}|{b}" for a, b in snapshots),
            )
        )
    for summ in snap.get("qlib_summary") or []:
        if summ.get("ok"):
            existing = s.get(MarketSummary, ("qp", d(summ["date"])))
            previous = existing.data if existing is not None else None
            # A later incremental manifest rewrite can omit manualRepair even though the
            # repaired tree bytes for this date are unchanged.  Keep the recorded revision
            # provenance while the recomputed summary facts are identical.
            if (
                "source_revision" not in summ
                and isinstance(previous, dict)
                and isinstance(previous.get("source_revision"), dict)
                and _summary_facts(previous) == _summary_facts(summ)
            ):
                summ = {**summ, "source_revision": previous["source_revision"]}
            stmt = insert(MarketSummary).values(
                origin="qp",
                trade_date=d(summ["date"]),
                data=summ,
                generated_at=dt.datetime.fromisoformat(snap["collected_at"]),
            )
            s.execute(
                stmt.on_conflict_do_update(
                    index_elements=["origin", "trade_date"],
                    set_={
                        "data": stmt.excluded.data,
                        "generated_at": stmt.excluded.generated_at,
                        "updated_at": func.now(),
                    },
                )
            )
    at = dt.datetime.fromisoformat(snap["collected_at"])
    set_inventory(s, "market.legacy_health", at, snap.get("health"))
    set_inventory(s, "market.cninfo_staging", at, snap.get("cninfo"))
    set_inventory(
        s,
        READER_CHECK,
        at,
        {"duration_s": snap.get("duration_s"), "summaries": [x.get("date") for x in snap.get("qlib_summary") or []]},
    )
    published = s.scalar(select(Inventory.at).where(Inventory.kind == READER_CHECK))
    recon.append(
        _check(
            READER_CHECK,
            "snapshot",
            None,
            1,
            canon([at.astimezone(dt.UTC).isoformat()]),
            int(published is not None),
            canon([published.astimezone(dt.UTC).isoformat()] if published is not None else []),
        )
    )
    return recon


@job(
    "market.ingest_legacy",
    "Read-only legacy market import/mirror with row-count + checksum reconciliation",
    schedule_hint="after qp-market-read (06:45, 17:00, 23:25 CST)",
)
def ingest_job(ctx: JobContext) -> dict:
    _m().mem_guard()
    error = None
    try:
        snap = json.loads(_m().MARKET_INBOX.read_text())
        if not isinstance(snap, dict):
            raise ValueError("invalid market snapshot")
    except (OSError, ValueError) as exc:
        error = "no market snapshot" if isinstance(exc, FileNotFoundError) else "unreadable market snapshot"
        snap = {}
    with Session(ctx.engine) as s:
        recon = ingest(s, snap)
        mism = [r for r in recon if r["status"] != "match"]
        if not mism:
            s.execute(delete(ImportLog).where(ImportLog.at < _m().utcnow() - dt.timedelta(days=RETAIN_DAYS)))
        s.commit()
    return {
        "ok": not mism,
        "stale": bool(mism),
        **({"error": error} if error else {}),
        "items": len(recon),
        "mismatch": mism,
        "collected_at": snap.get("collected_at"),
    }
