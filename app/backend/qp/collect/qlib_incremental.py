"""Validate the Qlib producer's serialized evidence at collection and again at publication.

The qp wheel and research-data/data_health.py ship separately. Keep this stdlib-only
and check it against the producer's fixtures in the repository asset tests. These
checks establish internal consistency of the claims, not authenticity of source rows.
"""

from __future__ import annotations

import hashlib
import json
import math
import re

REFERENCES = ("sh600000", "sz000001", "sh600519", "sz300750")
INDEX_SOURCES = {
    "csi300": "399300.SZ",
    "csi500": "000905.SH",
    "csi800": "000906.SH",
    "csi1000": "000852.SH",
    "csiall": "000985.SH",
}
SYMBOL = re.compile(r"(?:SH|SZ|BJ)[0-9]{6}")
# Canonical hashes of data_health.QLIB_TAIL_GAP_EXCEPTIONS, including the exact dates,
# exchange evidence and resumption row. A new policy must be reviewed before import.
TAIL_POLICY_HASHES = {
    "qlib-tail-gap-SZ301139-20260831-v1": "48bd42cac2347f9b496953164ca9cac42aa419ea8105950a52d7f7fdd6dd8336",
    "qlib-tail-gap-SZ002731-20260901-v1": "80dac71d35866d52aea27bb4aac62e427ac54b8e0b0b8d3c749959868772b925",
}


def _require(condition: object) -> None:
    if not condition:
        raise ValueError("inconsistent incremental evidence")


def parse_manifest(raw: bytes) -> dict:
    def unique(pairs):
        obj = dict(pairs)
        _require(len(obj) == len(pairs))
        return obj

    def finite(value):
        number = float(value)
        _require(math.isfinite(number))
        return number

    doc = json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_float=finite, parse_constant=finite)
    _require(isinstance(doc, dict))
    return doc


def checksum(doc: dict) -> str:
    encoded = json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def _count(value: object, *, minimum: int = 0) -> bool:
    return type(value) is int and value >= minimum


def _absence_dates(claim: dict, commit: str) -> dict:
    _require(set(claim) == {"sourceCommit", "dates"} and claim["sourceCommit"] == commit)
    _require(isinstance(claim["dates"], dict))
    return claim["dates"]


def _check_absences(doc: dict, calendar: list[str], start: int) -> dict:
    commit = doc["sourceCommit"]
    missing = _absence_dates(doc["sourceAbsence"], commit)
    price = doc["priceValidation"]
    quoted, gaps = price["lastQuotedDate"], price["historical_tail_gaps"]
    _require(price["sourceAbsentDates"] == missing and isinstance(quoted, dict) and set(quoted) == set(missing))
    stored = _absence_dates(doc["storedShortHistoryEvidence"], commit) if "storedShortHistoryEvidence" in doc else {}
    days = set(calendar)
    for group in (missing, gaps, stored):
        _require(isinstance(group, dict))
        for symbol, dates in group.items():
            _require(SYMBOL.fullmatch(symbol) and dates and dates == sorted(set(dates)) and set(dates) <= days)
    window = set(calendar[max(0, start - 9) : start + 1])
    for symbol, dates in stored.items():
        _require(set(dates) <= window.intersection(missing[symbol]))
    recent = set(calendar[max(0, start - 2) :])
    for symbol, dates in missing.items():
        _require(quoted[symbol] in days and quoted[symbol] not in dates)
        _require(set(dates) <= recent.union(gaps.get(symbol, []), stored.get(symbol, [])))

    exception = doc.get("historicalTailGapException")
    exempt = None
    if exception is not None:
        record = {k: v for k, v in exception.items() if k not in ("sourceCommit", "policyId")}
        _require(exception["sourceCommit"] == commit and checksum(record) == TAIL_POLICY_HASHES[exception["policyId"]])
        exempt, dates = record["symbol"], record["gapDates"]
        _require(gaps[exempt] == dates and set(dates) <= set(missing[exempt]) and dates[-1] == calendar[start])
        _require(record["resumeDate"] in doc["calendarAdded"] and quoted[exempt] >= record["resumeDate"])
    for symbol, dates in gaps.items():
        _require(dates[-1] <= calendar[start] and (len(dates) <= 10 or symbol == exempt))
    return missing


def _check_prices(doc: dict, missing: dict) -> str:
    price, added = doc["priceValidation"], doc["calendarAdded"]
    _require(price.get("source_commit", doc["sourceCommit"]) == doc["sourceCommit"])
    _require(price.get("base_date", doc["baseDate"]) == doc["baseDate"])
    rows = price["daily_coverage"]
    _require(isinstance(rows, list) and len(rows) == len(added))
    counts = {"eligible", "valid", "invalid", "first_day_listings_checked"}
    for row in [*rows, price]:
        _require(all(_count(row[k]) for k in counts) and type(row["coverage"]) in (float, int))
    previous = doc["baseDate"]
    for day, row in zip(added, rows, strict=True):
        _require(row["target_date"] == day and row["eligible"] > 0 and row["valid"] + row["invalid"] == row["eligible"])
        _require(0 <= row["coverage"] <= 1)
        _require(math.isclose(row["coverage"], row["valid"] / row["eligible"], rel_tol=0, abs_tol=1e-12))
        symbols, reasons, refs = row["invalid_symbols"], row["invalid_reasons"], row["reference_dates"]
        _require(isinstance(symbols, list) and len(symbols) == len(set(symbols)) == row["invalid"])
        _require(isinstance(reasons, dict) and set(symbols) == set(reasons) <= missing.keys())
        _require(row["status"] == ("partial" if symbols else "complete"))
        _require(isinstance(refs, dict) and {s.upper() for s in REFERENCES} <= refs.keys())
        _require(all(SYMBOL.fullmatch(s) and d == day and s not in reasons for s, d in refs.items()))
        # Derive all required reasons, including an absent previous close on the day of recovery.
        for symbol, dates in missing.items():
            required = set()
            if day in dates:
                required.add("source_absent_today")
            if previous in dates:
                required.add("prior_close_source_absent")
            codes = reasons.get(symbol, [])
            _require(isinstance(codes, list) and len(codes) == len(required) and set(codes) == required)
            _require(bool(required) == (symbol in reasons))
        previous = day
    flat = counts | {"target_date", "coverage", "invalid_symbols", "invalid_reasons", "reference_dates"}
    _require(all(price[k] == rows[-1][k] for k in flat))
    status = "partial" if any(row["invalid"] for row in rows) else "complete"
    _require(price["status"] == status)
    return status


def _check_indexes(doc: dict, calendar: list[str], missing: dict) -> str:
    claim, index = doc["legacyUnquotedCSI"], doc["indexPriceValidation"]
    _require(set(claim) == {"dates", "lastQuotedDates", "sourceCommit", "baseDate"})
    _require(claim["sourceCommit"] == index["sourceAbsenceCommit"] == doc["sourceCommit"])
    _require(claim["baseDate"] == index["legacyUnquotedBaseDate"] == doc["baseDate"])
    _require(
        index["targetDate"] == calendar[-1] and index["absenceMeaning"] == "source_absent_not_confirmed_suspension"
    )
    _require(index["legacyUnquotedMeaning"] == "unchanged_historical_feature_boundary_no_physical_target_quote")

    def members(key):
        values = index[key]
        _require(isinstance(values, list) and values == sorted(set(values)) and all(map(SYMBOL.fullmatch, values)))
        return set(values)

    old, first = members("legacyUnquotedMembers"), members("firstListingDayMembers")
    absent, prior = members("missingQuoteMembers"), members("missingPreviousCloseMembers")
    _require(isinstance(claim["dates"], dict) and isinstance(claim["lastQuotedDates"], dict))
    _require(old == set(claim["dates"]) == set(claim["lastQuotedDates"]) and old.isdisjoint(missing))
    _require(old.isdisjoint(first) and (old | first).isdisjoint(absent | prior))
    for symbol in old:
        end = claim["lastQuotedDates"][symbol]
        _require(end in calendar and end < doc["baseDate"] and claim["dates"][symbol] == doc["calendarAdded"])
    _require(all(calendar[-1] in missing[s] for s in absent) and all(calendar[-2] in missing[s] for s in prior))
    unique, slots = index["uniqueMembers"], index["sourceAbsenceSlotsVerified"]
    _require(_count(unique, minimum=1) and _count(slots))
    _require(sum(len(missing[s]) for s in absent | prior) <= slots <= sum(map(len, missing.values())))
    priced, usable = index["uniqueMembersWithPrices"], index["usableDailyReturnMembers"]
    _require(_count(priced) and priced == unique - len(old | absent))
    _require(_count(usable) and usable == unique - len(old | absent | prior | first))
    names = set(INDEX_SOURCES)
    inventory = index["indexMemberCounts"]
    _require(isinstance(inventory, dict) and set(inventory) == names)
    _require(
        all(_count(n, minimum=1) and n <= unique for n in inventory.values()) and sum(inventory.values()) >= unique
    )
    # Older v1 documents have counts only. Never downgrade a present
    # generation-bound producer proof to the older contract.
    if "indexValidation" in doc:
        proof = doc["indexValidation"]
        _require(proof["source_commit"] == doc["sourceCommit"] and proof["base_date"] == doc["baseDate"])
        _require(proof["target_date"] == calendar[-1] and proof["historical_membership_unchanged"] is True)
        _require(isinstance(proof["indices"], dict) and set(proof["indices"]) == names)
        for name, entry in proof["indices"].items():
            _require(entry.get("source_index", INDEX_SOURCES[name]) == INDEX_SOURCES[name])
            _require(_count(entry["target_members"]) and entry["target_members"] == inventory[name])
            _require(re.fullmatch("[0-9a-f]{64}", entry["sha256"]))
    for key, affected in (
        ("missingQuoteCountsByIndex", absent),
        ("missingPreviousCloseCountsByIndex", prior),
        ("legacyUnquotedCountsByIndex", old),
    ):
        counts = index[key]
        _require(isinstance(counts, dict) and set(counts) == names and sum(counts.values()) >= len(affected))
        _require(all(_count(n) and n <= min(inventory[name], len(affected)) for name, n in counts.items()))
    status = "partial" if old or absent or prior else "complete"
    _require(index["status"] == status)
    return status


def valid_generation(doc: dict, tag: str, calendar: list[str], digest: str) -> bool:
    """The caller validates the tag, actual sorted calendar and physical reference dates."""
    try:
        _require(isinstance(doc, dict) and checksum(doc) == digest)
        _require(type(doc["schemaVersion"]) is int and doc["schemaVersion"] == 1)
        _require(doc["kind"] == "same_source_dolt_incremental" and doc["status"] == "validated")
        _require(doc["sourceRepository"] == "chenditc/investment_data" and doc["baseReleaseTag"] == tag)
        _require(
            re.fullmatch("[0-9a-v]{32}", doc["sourceCommit"]) and re.fullmatch("[0-9a-f]{32}", doc["generationId"])
        )
        _require(re.fullmatch("[0-9a-f]{64}", doc["sourceRowsSha256"]))
        proof = doc["historicalPrefixes"]
        _require(proof["unchanged"] is True and re.fullmatch("[0-9a-f]{64}", proof["sha256"]))
        _require(_count(proof["files"], minimum=1) and _count(proof["bytes"], minimum=1))
        start = calendar.index(doc["baseDate"])
        _require(
            start < len(calendar) - 1
            and doc["targetDate"] == calendar[-1]
            and doc["calendarAdded"] == calendar[start + 1 :]
        )
        missing = _check_absences(doc, calendar, start)
        statuses = (_check_prices(doc, missing), _check_indexes(doc, calendar, missing))
        quality = "partial" if "partial" in statuses else "complete"
        return doc.get("dataQuality", quality) == quality
    except (KeyError, TypeError, ValueError, OverflowError, AttributeError, RecursionError):
        return False
