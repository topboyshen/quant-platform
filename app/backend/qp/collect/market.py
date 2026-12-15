"""Read-only legacy market-data reader (runs as ubuntu; stdlib only; no network; no writes except --out).

Reads the legacy outputs and the legacy Qlib directory and writes one JSON snapshot for the qp
ingest job. Opens SQLite databases with mode=ro. Never modifies, locks or touches legacy files.
Also computes a shadow Qlib market summary (breadth/coverage/top lists; same rules as
research-data qlib_summary.qlib_market) by seeking into *.day.bin files (no copy of Qlib data).

The v1 mirror consumes calendar/index JSON, core and snapshot SQLite rows, and six Qlib
files (day, all and the four INDEX_FILES). Each must have rows except for a genuinely
empty index file, whose file digest distinguishes an exit from an unavailable file.
Incremental trees also supply csiall as validation evidence for the five-index union.
Only the original four indices are mirrored.
Stopping a legacy producer leaves its frozen files in this contract (M9 phase 2, §12).
Removing a source requires changing the manifest and reconciliation together. We do
not require equal as-of dates across independent sources. Health, CNINFO, Qlib update
status and optional shadow summaries do not replace any of the ten reconciliations.
The incremental target summary also corroborates the claimed price coverage.

The CLI exits successfully once it atomically hands off even an incomplete snapshot.
qp-market-read.service runs the importer via OnSuccess so failures reach the job log.
"""

from __future__ import annotations

import argparse
import datetime as dt
import glob
import hashlib
import json
import math
import os
import re
import sqlite3
import struct
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, TypeGuard

if TYPE_CHECKING or __package__:
    from . import qlib_incremental
else:  # Support direct invocation of the stdlib reader as well as python -m qp.collect.market.
    import qlib_incremental

HOME = Path("/home/ubuntu")
DEFAULTS = {
    "calendar": HOME / "trading-radar/data/trading_calendar.json",
    "index_close": HOME / "trading-radar/data/index_closes_latest.json",
    "qlib": HOME / "qlib/data/cn_data",
    "qlib_status": HOME / "qlib/logs/update-status.json",
    "core_db": HOME / "research-data/core-market.db",
    "snapshot_db": HOME / "research-data/snapshot.db",
    "health": Path("/var/lib/research-data-health/last.json"),
    "core_last_run": HOME / ".local/state/research-data/core-market/last-run.json",
    "cninfo_staging": HOME / "AStock_AI_System/work",
}
INDEX_FILES = ("csi300", "csi500", "csi800", "csi1000")
REF_SYMS = qlib_incremental.REFERENCES
REF_FIELDS = ("close", "high", "low", "amount")
SNAPSHOT_SCHEMA = "qp.market-legacy.v1"
READER_CHECK = "market.reader"
INCREMENTAL = ".qlib-dolt-incremental.json"


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def canon(lines) -> str:
    return sha256_bytes("\n".join(lines).encode())


def _read(path: Path, limit: int = 50_000_000) -> bytes | None:
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
            return None
        return path.read_bytes()
    except OSError:
        return None


def legacy_calendar(path: Path) -> dict:
    raw = _read(path)
    if raw is None:
        return {"ok": False, "path": str(path)}
    d = json.loads(raw)
    dates = sorted({str(x)[:10] for x in d.get("trading_dates") or []})
    return {
        "ok": True,
        "path": str(path),
        "file_sha256": sha256_bytes(raw),
        "generated_at": d.get("generated_at"),
        "source": d.get("source"),
        "dates": dates,
        "rows": len(dates),
        "checksum": canon(dates),
    }


def legacy_index_close(path: Path) -> dict:
    raw = _read(path)
    if raw is None:
        return {"ok": False, "path": str(path)}
    d = json.loads(raw)
    rows = [
        {
            "symbol": c["symbol"],
            "trade_date": c["trade_date"],
            "close": round(float(c["close"]), 4),
            "source": c.get("source") or "",
        }
        for c in d.get("closes") or []
    ]
    rows.sort(key=lambda r: (r["symbol"], r["trade_date"]))
    return {
        "ok": True,
        "path": str(path),
        "file_sha256": sha256_bytes(raw),
        "fetched_at": d.get("fetched_at"),
        "trade_date": d.get("trade_date"),
        "stale": d.get("stale"),
        "rows": rows,
        "checksum": canon(f"{r['symbol']}|{r['trade_date']}|{r['close']:.4f}|{r['source']}" for r in rows),
    }


def _catalog_stamp(root: Path) -> tuple:
    """Include the directory inode: incremental updates can exchange trees without changing .tag."""
    paths = [root, root.parent / ".tag", root / ".qlib-release", root / INCREMENTAL]
    paths.append(root / "calendars/day.txt")
    paths.extend(root / "features" / symbol / f"{field}.day.bin" for symbol in REF_SYMS for field in REF_FIELDS)
    paths.extend(root / f"instruments/{idx}.txt" for idx in ("all", *qlib_incremental.INDEX_SOURCES))
    stamp: list[tuple[int, int, int, int, int] | None] = []
    for path in paths:
        try:
            st = path.stat()
            stamp.append((st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns))
        except OSError:
            stamp.append(None)
    return tuple(stamp)


def _catalog_text(path: Path) -> tuple[str, str | None, str | None]:
    raw = _read(path)
    if raw is None:
        return "", None, "missing" if not path.exists() else "unreadable"
    try:
        return raw.decode(), sha256_bytes(raw), None
    except UnicodeError:
        return "", None, "unreadable"


def _member_rows(text: str) -> list[list[str]]:
    return [line.upper().split() for line in text.splitlines() if line.strip()]


def _valid_day(day: object) -> TypeGuard[str]:
    if not isinstance(day, str):
        return False
    try:
        return dt.date.fromisoformat(day).isoformat() == day
    except ValueError:
        return False


def _object(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _digest(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None


def _intervals_valid(rows: list, last: str | None, *, universe: set[str] | None = None) -> bool:
    """Match the producer's inclusive periods, including ended legacy CSI identifiers."""
    periods: dict[str, list[tuple[str, str]]] = {}
    for row in rows:
        if not isinstance(row, list) or len(row) != 3:
            return False
        symbol, start, end = row
        if not isinstance(symbol, str) or not _valid_day(start) or not _valid_day(end) or start > end:
            return False
        if last and end > last:
            return False
        # Serialized member rows must already use the same key as Instrument.symbol.
        if universe is not None and end == last and symbol not in universe:
            return False
        if not re.fullmatch(r"(SH|SZ|BJ)[0-9]{6}", symbol) and not (
            universe is not None and last and end < last and re.fullmatch(r"(SH|SZ|BJ)[A-Z][0-9]{5}", symbol)
        ):
            return False
        periods.setdefault(symbol, []).append((start, end))
    if universe is None:
        return len(periods) == len(rows) and (not last or any(end == last for _, _, end in rows))
    for intervals in periods.values():
        intervals.sort()
        if any(a[1] >= b[0] for a, b in zip(intervals, intervals[1:], strict=False)):
            return False
    return True


def _generation_valid(q: dict, cal: list[str]) -> bool:
    tag = q.get("tag")
    refs, feature_dirs = q.get("reference_dates", {}), q.get("feature_dirs")
    if not _valid_day(tag) or q.get("release", tag) != tag:
        return False
    if not isinstance(refs, dict) or not refs.keys() <= set(REF_SYMS):
        return False
    if feature_dirs is not None and (type(feature_dirs) is not int or feature_dirs < 0):
        return False
    if "incremental" not in q:
        # A release's calendar can lead its actual data. Only allow that ambiguity
        # if every reference confirms a common complete session within the release.
        if "incremental_checksum" in q:
            return False
        if cal[-1] <= tag:
            return all(day is None or day in cal for day in refs.values())
        complete = refs.get(REF_SYMS[0])
        return complete in cal and complete <= tag and all(refs.get(s) == complete for s in REF_SYMS)
    checksum = q.get("incremental_checksum")
    return (
        q.get("release") == tag
        and isinstance(checksum, str)
        and all(refs.get(s) == cal[-1] for s in REF_SYMS)
        and qlib_incremental.valid_generation(q["incremental"], tag, cal, checksum)
    )


def _inventory_matches_incremental(q: dict) -> bool:
    """Match the producer's per-session denominator, counting first-day listings separately."""
    raw = q.get("instruments_text")
    if (
        not isinstance(raw, str)
        or not _valid_json(raw)
        or sha256_bytes(raw.encode()) != q["instruments_sha256"]
        or [line.split() for line in raw.splitlines() if line.strip()] != q["instruments"]
        or canon(sorted("|".join(row) for row in q["instruments"])) != q["instruments_checksum"]
    ):
        return False
    for report in q["incremental"]["priceValidation"]["daily_coverage"]:
        day = report["target_date"]
        eligible = {symbol for symbol, start, end in q["instruments"] if start < day <= end}
        listings = sum(start == day for _, start, _ in q["instruments"])
        if (
            len(eligible) != report["eligible"]
            or listings != report["first_day_listings_checked"]
            or not eligible.issuperset(report["reference_dates"])
            or not eligible.issuperset(report["invalid_symbols"])
        ):
            return False
    return True


def _incremental_universe(q: dict) -> set[str]:
    """The validated legacy claim binds the older boundary to this commit and every added session."""
    quotes = q["incremental"]["legacyUnquotedCSI"]["lastQuotedDates"]
    last = q["calendar"][-1]
    return {a for a, _, end in q["instruments"] if end == quotes.get(a, last)}


def _members_match_incremental(q: dict, idx: str, rows: list) -> bool:
    """Bind the validated inventory claims to actual target-day members, excluding ended intervals."""
    doc = q["incremental"]
    member = q["members"][idx]
    if "indexValidation" in doc and doc["indexValidation"]["indices"][idx]["sha256"] != member["file_sha256"]:
        return False
    # A digest over producer bytes and a checksum over normalized rows are
    # independent claims until we reconstruct one from the other at handoff.
    raw = member.get("source_text")
    if not isinstance(raw, str) or not _valid_json(raw) or sha256_bytes(raw.encode()) != member["file_sha256"]:
        return False
    report = doc["indexPriceValidation"]
    target = report["targetDate"]
    active = {symbol for symbol, _, end in rows if end == target}
    listings = {symbol for symbol, start, _ in q["instruments"] if start == target}
    if (
        member.get("raw_rows") != len(rows)
        or sorted(_member_rows(raw)) != rows
        or member["checksum"] != canon(sorted(f"{idx}|{'|'.join(row)}" for row in rows))
        or len(active) != report["indexMemberCounts"][idx]
        or active.intersection(report["firstListingDayMembers"]) != active & listings
    ):
        return False
    return all(
        len(active.intersection(report[category + "Members"])) == report[category + "CountsByIndex"][idx]
        for category in ("missingQuote", "missingPreviousClose", "legacyUnquoted")
    )


def _member_union_matches_incremental(q: dict) -> bool:
    report = q["incremental"]["indexPriceValidation"]
    union = {
        symbol
        for name in qlib_incremental.INDEX_SOURCES
        for symbol, _, end in q["members"][name]["rows"]
        if end == report["targetDate"]
    }
    return len(union) == report["uniqueMembers"] and all(
        union.issuperset(report[category + "Members"])
        for category in ("missingQuote", "missingPreviousClose", "legacyUnquoted", "firstListingDay")
    )


def _catalog_issues(q: dict) -> list[dict]:
    """Recheck the serialized catalog too: older readers marked calendar-only snapshots OK."""
    issues = []
    errors = _object(q.get("errors"))
    cal = q.get("calendar") or []
    insts = q.get("instruments") or []
    valid_calendar = isinstance(cal, list) and bool(cal) and all(map(_valid_day, cal)) and cal == sorted(set(cal))
    last = cal[-1] if valid_calendar else None
    if (
        not valid_calendar
        or not _digest(q.get("calendar_sha256"))
        or not _digest(q.get("calendar_checksum"))
        or q.get("error")
    ):
        issues.append(("qlib_calendar", "calendars/day.txt", q.get("error") or "missing_or_invalid_calendar"))
    elif not _generation_valid(q, cal):
        issues.append(("qlib_calendar", INCREMENTAL, "invalid_qlib_generation"))
    universe = set()
    if (
        not insts
        or not isinstance(insts, list)
        or not _digest(q.get("instruments_sha256"))
        or not _digest(q.get("instruments_checksum"))
        or not _intervals_valid(insts, last)
    ):
        issues.append(("qlib_instruments", "instruments/all.txt", "missing_or_invalid_universe"))
    elif "incremental" in q and not issues:
        universe = _incremental_universe(q)
        if not _inventory_matches_incremental(q):
            issues.append(("qlib_instruments", "instruments/all.txt", "incremental_inventory_mismatch"))
    else:
        # Original full releases can include long-unquoted CSI members without an incremental claim.
        universe = {a for a, _, _ in insts}
    check_claims = "incremental" in q and not issues
    members = _object(q.get("members"))
    for idx in qlib_incremental.INDEX_SOURCES if check_claims else INDEX_FILES:
        member = _object(members.get(idx))
        rows = member.get("rows")
        if (
            not _digest(member.get("file_sha256"))
            or not _digest(member.get("checksum"))
            or not isinstance(rows, list)
            or not _intervals_valid(rows, last, universe=universe)
            or (not rows and member["file_sha256"] != sha256_bytes(b""))
            or (check_claims and not _members_match_incremental(q, idx, rows))
        ):
            # csiall is part of the generation check, with no separate mirror or audit item.
            item = f"qlib_members:{idx}" if idx in INDEX_FILES else "qlib_calendar"
            issues.append((item, f"instruments/{idx}.txt", "missing_or_invalid_members"))
    if check_claims and not issues and not _member_union_matches_incremental(q):
        issues.append(("qlib_calendar", INCREMENTAL, "incremental_index_union_mismatch"))
    return [
        {"item": item, "path": f"{q.get('root', '')}/{path}", "reason": errors.get(path, reason)}
        for item, path, reason in issues
    ]


def _valid_time(value: object, *, aware: bool = False) -> bool:
    if value is None:
        return not aware
    if not isinstance(value, str):
        return False
    try:
        parsed = dt.datetime.fromisoformat(value)
    except ValueError:
        return False
    return not aware or parsed.tzinfo is not None


def _text(value: object, limit: int) -> bool:
    return isinstance(value, str) and len(value) <= limit and "\x00" not in value


def _valid_json(value: object) -> bool:
    # Check decoded keys and values. A literal backslash followed by u0000 is safe,
    # whereas PostgreSQL JSONB cannot represent NUL, lone surrogates or nonfinite numbers.
    if isinstance(value, str):
        return re.search(r"[\x00\ud800-\udfff]", value) is None
    if isinstance(value, dict):
        return all(isinstance(k, str) and _valid_json(k) and _valid_json(v) for k, v in value.items())
    if isinstance(value, list):
        return all(_valid_json(v) for v in value)
    if isinstance(value, float):
        return math.isfinite(value)
    return value is None or isinstance(value, int)


def safe_update_status(value: object) -> dict:
    return value if isinstance(value, dict) and _valid_json(value) else {"unreadable": True}


def _valid_source(name: str, source: dict, rows: list) -> bool:
    if not isinstance(source.get("path"), str) or not _digest(source.get("checksum")):
        return False
    if name in ("calendar", "index_close") and not _digest(source.get("file_sha256")):
        return False
    if name == "calendar":
        return (
            all(map(_valid_day, rows))
            and rows == sorted(set(rows))
            and type(source.get("rows")) is int
            and source.get("rows") == len(rows)
            and _text("legacy:" + str(source.get("source")), 64)
        )
    if name == "index_close" and not _valid_time(source.get("fetched_at")):
        return False
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            return False
        day = row.get("trade_date" if name == "index_close" else "date")
        if not _valid_day(day):
            return False
        if name == "index_close":
            price, symbol = row.get("close"), row.get("symbol")
            if (
                not symbol
                or not _text(symbol, 16)
                or not _text(row.get("source"), 32)
                or not isinstance(price, (float, int))
                or isinstance(price, bool)
                or not 0 < price < 10**10
            ):
                return False
        else:
            if not _digest(row.get("payload_sha256")):
                return False
            if name == "core_market":
                if (
                    not _digest(row.get("computed_sha256"))
                    or not isinstance(row.get("qlib"), dict)
                    or not _valid_json(row["qlib"])
                    or not _valid_time(row.get("generated_at"))
                ):
                    return False
            elif (
                type(row.get("bytes")) is not int
                or not 0 <= row["bytes"] < 2**31
                or (row.get("generated_at") is not None and not _text(row["generated_at"], 40))
                or not isinstance(row.get("keys", []), list)
                or not all(isinstance(key, str) and _valid_json(key) for key in row.get("keys", []))
            ):
                return False
        key = (day, row.get("symbol") if name == "index_close" else None)
        if key in seen:
            return False
        seen.add(key)
    return True


def _valid_leaders(summary: dict, eligible: set[str]) -> bool:
    """All three lists can only draw from this day's usable observations."""
    for name in ("topAmount", "topGainers", "topLosers"):
        entries = summary.get(name)
        if not isinstance(entries, list) or len(entries) != min(10, len(eligible)):
            return False
        symbols = [_object(entry).get("sym") for entry in entries]
        if not all(isinstance(symbol, str) and symbol in eligible for symbol in symbols):
            return False
        if len(set(symbols)) != len(entries):
            return False
    return True


def _summaries_match_incremental(q: dict, summaries: list[dict]) -> bool:
    """The target must be observed. Any other added sessions we publish need the same checks."""
    doc = q["incremental"]
    reports = {row["target_date"]: row for row in doc["priceValidation"]["daily_coverage"]}
    observed = set()
    for summary in summaries:
        day = summary.get("date")
        if not isinstance(day, str) or day not in reports:
            continue
        report = reports[day]
        counts = _object(summary.get("coverage"))
        reasons = {sym: sorted(codes) for sym, codes in report["invalid_reasons"].items()}
        valid = {s.lower() for s, start, end in q["instruments"] if start < day <= end and s not in reasons}
        if (
            day in observed
            or summary.get("ok") is not True
            or summary.get("structure_errors") != 0
            or summary.get("invalid_symbols") != sorted(report["invalid_symbols"])
            or summary.get("invalid_reasons") != reasons
            or not _valid_leaders(summary, valid)
            or any(
                type(counts.get(key)) is not int or counts[key] != report[key]
                for key in ("eligible", "valid", "invalid")
            )
            or counts.get("ratio") != round(report["valid"] / report["eligible"], 6)
        ):
            return False
        observed.add(day)
    return doc["targetDate"] in observed


def snapshot_issues(snap: dict) -> list[dict]:
    """The v1 mirror has ten reconciliations. Frozen historical rows remain valid inputs."""
    issues = []
    summaries = snap.get("qlib_summary", [])
    if (
        snap.get("schema") != SNAPSHOT_SCHEMA
        or not _valid_time(snap.get("collected_at"), aware=True)
        or not isinstance(summaries, list)
        or any(not isinstance(x, dict) or (x.get("ok") and not _valid_day(x.get("date"))) for x in summaries)
        or not _valid_json([summaries, snap.get("cninfo"), snap.get("health"), snap.get("duration_s")])
    ):
        issues.append({"item": READER_CHECK, "path": "snapshot", "reason": "invalid_handoff"})
    for name in ("calendar", "index_close", "core_market", "snapshot_db"):
        source = _object(snap.get(name))
        rows = source.get("dates" if name == "calendar" else "rows")
        if source.get("ok") is not True or not isinstance(rows, list) or not rows:
            reason = source.get("error") or ("empty" if rows == [] else "unavailable")
        elif not _valid_source(name, source, rows):
            reason = "invalid_source"
        else:
            continue
        issues.append({"item": name, "path": str(source.get("path") or name), "reason": reason})
    q = _object(snap.get("qlib"))
    catalog_issues = _catalog_issues(q)
    if (q.get("ok") is not True or not isinstance(q.get("root"), str)) and not catalog_issues:
        catalog_issues.append({"item": "qlib_calendar", "path": str(q.get("root") or "qlib"), "reason": "unavailable"})
    if not issues and not catalog_issues and "incremental" in q and not _summaries_match_incremental(q, summaries):
        issues.append({"item": READER_CHECK, "path": "qlib_summary", "reason": "incremental_coverage_mismatch"})
    return issues + catalog_issues


def qlib_catalog(root: Path, status_path: Path) -> dict:
    errors = {}

    def read_text(path: str) -> tuple[str, str | None]:
        text, sha, error = _catalog_text(root / path)
        if error:
            errors[path] = error
        return text, sha

    calendar_text, cal_sha = read_text("calendars/day.txt")
    cal = [line.strip() for line in calendar_text.splitlines() if line.strip()]
    inventory_text, inst_sha = read_text("instruments/all.txt")
    insts = [line.split() for line in inventory_text.splitlines() if line.strip()]
    members = {}
    manifest = root / INCREMENTAL
    incremental = manifest.exists() or manifest.is_symlink()
    for idx in qlib_incremental.INDEX_SOURCES if incremental else INDEX_FILES:
        text, sha = read_text(f"instruments/{idx}.txt")
        # Fold before deduplication and checksumming. The file hash still covers the original bytes.
        raw_rows = _member_rows(text)
        rows = [list(r) for r in sorted(set(map(tuple, raw_rows)))]
        members[idx] = {
            "file_sha256": sha,
            "rows": rows,
            "raw_rows": len(raw_rows),
            "checksum": canon(sorted(f"{idx}|{'|'.join(row)}" for row in rows)),
        }
        if incremental:
            members[idx]["source_text"] = text
    try:
        feature_dirs = sum(1 for _ in os.scandir(root / "features"))
    except OSError:
        feature_dirs = None
    status = {}
    raw = _read(status_path, 2_000_000)
    if raw:
        try:
            s = json.loads(raw)
            if not isinstance(s, dict):
                raise ValueError("invalid update status")
            status = {
                k: s.get(k)
                for k in ("status", "mode", "plannedDate", "targetDate", "time", "failureStage", "error")
                if k in s
            }
            if isinstance(error := status.get("error"), str):
                status["error"] = error[:200]
        except ValueError:
            status = {"unreadable": True}
    tag = (_read(root.parent / ".tag", 128) or b"").decode().strip()
    catalog = {
        "errors": errors,
        "root": str(root),
        "calendar": cal,
        "calendar_sha256": cal_sha,
        "calendar_checksum": canon(cal),
        "instruments": insts,
        "instruments_sha256": inst_sha,
        "instruments_checksum": canon(sorted("|".join(row) for row in insts)),
        "members": members,
        "feature_dirs": feature_dirs,
        "update_status": safe_update_status(status),
        "tag": tag,
    }
    release = root / ".qlib-release"
    if release.exists() or release.is_symlink():
        catalog["release"] = (_read(release, 128) or b"").decode().strip()
        if catalog["release"] != tag:
            catalog["error"] = "release_tag_mismatch"
    if incremental:
        catalog["instruments_text"] = inventory_text
        try:
            doc = qlib_incremental.parse_manifest(_read(manifest, 65_536) or b"")
            # Do not attach an unencodable document to the diagnostic handoff.
            catalog["incremental_checksum"] = qlib_incremental.checksum(doc)
            catalog["incremental"] = doc
        except (ValueError, RecursionError):
            catalog["error"] = "invalid_incremental_manifest"
    catalog["reference_dates"] = {
        s: _reference_date(root, cal, s, incremental="incremental" in catalog) for s in REF_SYMS
    }
    catalog["ok"] = not _catalog_issues(catalog)
    return catalog


# ---- shadow Qlib market summary (mirrors qlib_summary.qlib_market breadth/coverage/top lists) ----
def _f32(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", x))[0]


class _Bin:
    def __init__(self, root: Path, sym: str, field: str):
        self.path = root / "features" / sym / f"{field}.day.bin"
        with open(self.path, "rb") as fh:
            hdr = fh.read(4)
        if len(hdr) != 4:
            raise ValueError("short header")
        start = struct.unpack("<f", hdr)[0]
        if not math.isfinite(start) or not start.is_integer() or start < 0:
            raise ValueError("bad header")
        self.start = int(start)
        self.length, remainder = divmod(self.path.stat().st_size - 4, 4)
        if remainder or self.length < 1:
            raise ValueError("incomplete field")

    def at(self, i: int) -> float:
        with open(self.path, "rb") as fh:
            fh.seek(4 + 4 * i)
            return struct.unpack("<f", fh.read(4))[0]


def _usable_current(close: float, high: float, low: float, amount: float) -> bool:
    # Match the producer's price constraints on the fields in the reader contract.
    return 0 < low <= close <= high < math.inf and 0 <= amount < math.inf


def _usable_quote(prior: float, close: float, high: float, low: float, amount: float) -> bool:
    return 0 < prior < math.inf and _usable_current(close, high, low, amount)


def _absence_reasons(prior: float, current: tuple[float, ...], others: list[_Bin], offset: int) -> list[str]:
    """Only all-NaN slots after listing are evidence of a missing source day.

    A recovery still requires a usable current quote. A partial or corrupt
    slot cannot corroborate either absence, even if the symbol count agrees.
    """
    reasons = []
    if all(map(math.isnan, current)):
        reasons.append("source_absent_today")
    elif not _usable_current(*current):
        return []
    if math.isnan(prior) and offset > 1 and all(math.isnan(field.at(offset - 1)) for field in others):
        reasons.append("prior_close_source_absent")
    elif not 0 < prior < math.inf:
        return []
    return sorted(reasons)


def _reference_date(root: Path, cal: list[str], sym: str, *, incremental: bool = False) -> str | None:
    try:
        fields = {}
        starts = set()
        for field in REF_FIELDS:
            raw = _read(root / "features" / sym / f"{field}.day.bin", 4 * 1024 * 1024)
            if not raw or len(raw) < 8 or len(raw) % 4:
                return None
            start = struct.unpack_from("<f", raw)[0]
            if not math.isfinite(start) or not start.is_integer() or start < 0:
                return None
            starts.add(int(start))
            fields[field] = raw
        if len(starts) != 1 or len({len(data) for data in fields.values()}) != 1:
            return None
        start = starts.pop()
        length = len(fields["close"]) // 4 - 1
        if incremental and start + length != len(cal):
            return None
        for i in range(min(length, len(cal) - start) - 1, 0, -1):
            prior = struct.unpack_from("<f", fields["close"], i * 4)[0]
            quote = {name: struct.unpack_from("<f", data, (i + 1) * 4)[0] for name, data in fields.items()}
            if _usable_quote(prior, **quote):
                return cal[start + i]
    except (ValueError, struct.error):
        return None
    return None


def source_revisions(incremental: object) -> dict[str, dict[str, str | None]]:
    """Return recorded historical revisions keyed by the affected summary date.

    A manual repair rewrites old feature bytes after the sealed legacy snapshot was
    produced, so that snapshot is no longer reproducible from the current tree.
    Only date-specific, timezone-aware repair records from the incremental manifest
    count; malformed metadata is ignored and never weakens the comparison.
    """
    if not isinstance(incremental, dict):
        return {}
    repair = incremental.get("manualRepair")
    if not isinstance(repair, dict):
        return {}
    out: dict[str, dict[str, str | None]] = {}

    def add(day: object, completed: object, commit: object, reason: object) -> None:
        if not _valid_day(day) or not isinstance(completed, str):
            return
        try:
            when = dt.datetime.fromisoformat(completed)
        except ValueError:
            return
        if when.tzinfo is None:
            return
        previous = out.get(day)
        if previous is not None:
            try:
                if dt.datetime.fromisoformat(str(previous["completed_at"])) >= when:
                    return
            except ValueError:
                pass
        out[day] = {
            "completed_at": when.isoformat(),
            "source_commit": commit if isinstance(commit, str) else None,
            "reason": reason if isinstance(reason, str) else None,
        }

    completed = repair.get("completedAt") or repair.get("followupAt")
    commit = repair.get("sourceCommit")
    reason = repair.get("reason")
    add(repair.get("date"), completed, commit, reason)
    later = repair.get("laterDateRepairs")
    if isinstance(later, list):
        for item in later:
            if isinstance(item, dict):
                add(
                    item.get("date"),
                    item.get("at") or completed,
                    item.get("sourceCommit") or commit,
                    item.get("reason") or reason,
                )
    carried = repair.get("carriedFactorSlots")
    if isinstance(carried, list):
        for item in carried:
            if isinstance(item, dict):
                add(item.get("date"), completed, commit, reason)
    return out


def qlib_summary(
    root: Path,
    cal: list[str],
    insts: list[list[str]],
    date: str,
    tag: str | None = None,
    source_revision: dict | None = None,
) -> dict:
    if date not in cal:
        return {"ok": False, "date": date, "error": "date_not_in_calendar"}
    di = cal.index(date)
    up = down = flat = eligible = 0
    invalid = []
    reasons = {}
    rows = []
    errors = 0
    for sym, sd, ed in insts:
        if not (sd < date <= ed):
            continue
        eligible += 1
        s = sym.lower()
        try:
            c = _Bin(root, s, "close")
            others = [_Bin(root, s, f) for f in ("high", "low", "amount")]
        except (OSError, ValueError):
            errors += 1
            invalid.append(sym)
            continue
        li = di - c.start
        # A common row number is meaningful only on the same field timeline.
        if (
            not 1 <= li < c.length
            or c.start + c.length > len(cal)
            or any((b.start, b.length) != (c.start, c.length) for b in others)
        ):
            errors += 1
            invalid.append(sym)
            continue
        c0, c1 = c.at(li - 1), c.at(li)
        h, lo, am = (b.at(li) for b in others)
        if not _usable_quote(c0, c1, h, lo, am):
            invalid.append(sym)
            reasons[sym] = _absence_reasons(c0, (c1, h, lo, am), others, li)
            continue
        chg = _f32(_f32(c1 / c0) - 1.0)
        if chg > 1e-4:
            up += 1
        elif chg < -1e-4:
            down += 1
        else:
            flat += 1
        rows.append((s, chg, am))
    coverage = len(rows) / eligible if eligible else 0.0
    rows.sort(key=lambda r: -r[1])
    out = {
        "ok": True,
        "date": date,
        "coverage": {"valid": len(rows), "eligible": eligible, "invalid": len(invalid), "ratio": round(coverage, 6)},
        "invalid_symbols": sorted(invalid),
        "invalid_reasons": reasons,
        "breadth": {"up": up, "down": down, "flat": flat, "total": up + down + flat},
        "structure_errors": errors,
        "topGainers": [{"sym": r[0], "chg": round(r[1] * 100, 2)} for r in rows[:10]],
        "topLosers": [{"sym": r[0], "chg": round(r[1] * 100, 2)} for r in rows[-10:][::-1]],
        "topAmount": [{"sym": r[0], "amount": round(r[2], 0)} for r in sorted(rows, key=lambda r: -r[2])[:10]],
    }
    # The Qlib release tag lets consumers tell two vintages of the same tree apart.  A
    # deliberate tree replacement revises the instrument universe of old dates, so a
    # recomputed historical summary is only fully comparable with a same-tag record.
    if tag:
        out["generation"] = {"tag": tag}
    if source_revision:
        out["source_revision"] = source_revision
    return out


def legacy_core(path: Path) -> dict:
    if not path.is_file():
        return {"ok": False, "path": str(path)}
    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        rows = []
        for date, schema, payload, psha in c.execute(
            "SELECT date, schema, payload, payload_sha256 FROM core_market ORDER BY date"
        ):
            p = json.loads(payload)
            q = p.get("qlib") or {}
            rows.append(
                {
                    "date": date,
                    "schema": schema,
                    "payload_sha256": psha,
                    "computed_sha256": sha256_bytes(payload.encode() if isinstance(payload, str) else payload),
                    "generated_at": p.get("generatedAt"),
                    "qlib": {
                        k: q.get(k)
                        for k in (
                            "date",
                            "coverage",
                            "breadth",
                            "limitUpCount",
                            "limitDownCount",
                            "topGainers",
                            "topLosers",
                            "topAmount",
                            "generation",
                        )
                    },
                }
            )
    finally:
        c.close()
    return {
        "ok": True,
        "path": str(path),
        "rows": rows,
        "checksum": canon(f"{r['date']}|{r['payload_sha256']}" for r in rows),
    }


def legacy_snapshot_index(path: Path) -> dict:
    if not path.is_file():
        return {"ok": False, "path": str(path)}
    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        rows = []
        for date, gen, payload in c.execute("SELECT date, generated_at, payload FROM snapshot ORDER BY date"):
            b = payload.encode() if isinstance(payload, str) else payload
            try:
                keys = sorted(json.loads(b))[:60]
            except ValueError:
                keys = []
            rows.append(
                {"date": date, "generated_at": gen, "payload_sha256": sha256_bytes(b), "bytes": len(b), "keys": keys}
            )
    finally:
        c.close()
    return {
        "ok": True,
        "path": str(path),
        "rows": rows,
        "checksum": canon(f"{r['date']}|{r['payload_sha256']}" for r in rows),
    }


def legacy_health(path: Path, last_run: Path) -> dict:
    out: dict = {"ok": False, "path": str(path)}
    raw = _read(path, 5_000_000)
    if raw:
        d = json.loads(raw)
        issues = d.get("issues") or []
        out = {
            "ok": True,
            "path": str(path),
            "file_sha256": sha256_bytes(raw),
            **{
                k: d.get(k)
                for k in (
                    "status",
                    "generatedAt",
                    "effectiveTradeDate",
                    "businessMode",
                    "independentExpectedMarketDate",
                    "independentCalendarStatus",
                    "activeContract",
                )
            },
            "issues": [
                {
                    "code": (i.get("code") or i.get("kind") or i.get("check")) if isinstance(i, dict) else str(i)[:80],
                    "severity": i.get("severity") if isinstance(i, dict) else None,
                }
                for i in issues
            ][:30],
            "qlib": {
                k: (d.get("qlib") or {}).get(k)
                for k in ("status", "latestDate", "tag", "calendarLast", "marketDate")
                if k in (d.get("qlib") or {})
            },
        }
    raw = _read(last_run, 2_000_000)
    if raw:
        d = json.loads(raw)
        out["core_last_run"] = {k: d.get(k) for k in ("status", "target", "reason", "timestamp", "errorType")}
    return out


def cninfo_staging(work: Path) -> dict:
    files = []
    for p in sorted(glob.glob(str(work / "*cninfo*" / "*.json")))[-15:]:
        try:
            st = os.stat(p)
            files.append(
                {
                    "name": os.path.basename(p),
                    "bytes": st.st_size,
                    "mtime": dt.datetime.fromtimestamp(st.st_mtime, dt.UTC).isoformat(),
                }
            )
        except OSError:
            pass
    return {"ok": True, "files": files}


def collect(paths: dict, summary_dates: list[str] | None = None) -> dict:
    t0 = time.monotonic()
    stamp = _catalog_stamp(paths["qlib"])
    snap: dict = {"schema": SNAPSHOT_SCHEMA, "collected_at": dt.datetime.now(dt.UTC).isoformat()}
    for name, fn in (
        ("calendar", lambda: legacy_calendar(paths["calendar"])),
        ("index_close", lambda: legacy_index_close(paths["index_close"])),
        ("qlib", lambda: qlib_catalog(paths["qlib"], paths["qlib_status"])),
        ("core_market", lambda: legacy_core(paths["core_db"])),
        ("snapshot_db", lambda: legacy_snapshot_index(paths["snapshot_db"])),
        ("health", lambda: legacy_health(paths["health"], paths["core_last_run"])),
        ("cninfo", lambda: cninfo_staging(paths["cninfo_staging"])),
    ):
        try:
            snap[name] = fn()
        except Exception as e:  # noqa: BLE001 - record type only
            snap[name] = {"ok": False, "error": type(e).__name__}
    q = snap.get("qlib") or {}
    sums = []
    if q.get("ok"):
        cal, insts = q["calendar"], q["instruments"]
        dates = set(summary_dates or [])
        refs = q["reference_dates"]
        common_date = next(iter(refs.values()), None)
        if common_date is not None and all(day == common_date for day in refs.values()):
            dates.add(common_date)
        core_rows = (snap.get("core_market") or {}).get("rows") or []
        if core_rows:
            dates.add(core_rows[-1]["date"])
        # Extra diagnostic dates must not crowd out the incremental target.
        if "incremental" in q:
            target = q["incremental"]["targetDate"]
            dates = set(sorted(dates - {target})[-2:]) | {target}
        revisions = source_revisions(q.get("incremental"))
        for d in sorted(dates)[-3:]:
            try:
                sums.append(
                    qlib_summary(paths["qlib"], cal, insts, d, tag=q.get("tag"), source_revision=revisions.get(d))
                )
            except Exception as e:  # noqa: BLE001
                sums.append({"ok": False, "date": d, "error": type(e).__name__})
    if stamp != _catalog_stamp(paths["qlib"]):
        q.update(ok=False, error="catalog_changed_during_read")
        sums = []
    snap["qlib_summary"] = sums
    snap["duration_s"] = round(time.monotonic() - t0, 2)
    return snap


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--summary-date", action="append", default=[])
    for k, v in DEFAULTS.items():
        ap.add_argument(f"--{k.replace('_', '-')}", default=str(v))
    a = ap.parse_args(argv)
    try:
        with open("/proc/meminfo") as fh:
            avail = next(int(ln.split()[1]) // 1024 for ln in fh if ln.startswith("MemAvailable:"))
        if avail < int(os.getenv("QP_MIN_MEM_MB", "600")):
            print(json.dumps({"ok": False, "skipped": "low_memory", "mem_available_mb": avail}))
            return 75
    except (OSError, StopIteration):
        pass
    paths = {k: Path(getattr(a, k)) for k in DEFAULTS}
    snap = collect(paths, a.summary_date)
    out = Path(a.out)
    tmp = out.with_name(f".{out.name}.tmp")
    tmp.write_text(json.dumps(snap, ensure_ascii=False, separators=(",", ":")))
    os.chmod(tmp, 0o640)
    tmp.replace(out)
    # OnSuccess hands diagnostic snapshots to ingest too, so the failed attempt is audited.
    issues = snapshot_issues(snap)
    print(
        json.dumps({"ok": not issues, "issues": issues, "duration_s": snap["duration_s"], "bytes": out.stat().st_size})
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
