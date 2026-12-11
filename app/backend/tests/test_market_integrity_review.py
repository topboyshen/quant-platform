"""Cross-check the incremental manifest against the actual tree before replacing a good mirror."""

import datetime as dt
import hashlib
import json
import struct

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_market_publish_p1 import _assert_rejected, _incremental, _publish, _snapshot, _sources
from test_market_publish_p1 import mirror as mirror

from qp.collect.market import INCREMENTAL, REF_SYMS, canon, collect
from qp.models.market import IndexMember, Instrument, MarketSummary

DAY = "2026-12-11"
EXTRA = "SH688123"


def _tree(tmp_path):
    paths = _sources(tmp_path, DAY, "SZ000001")
    root = paths["qlib"]
    doc = _incremental(paths)
    symbols = [s.upper() for s in REF_SYMS] + [EXTRA]
    (root / "instruments/all.txt").write_text("".join(f"{s} 2026-12-09 {DAY}\n" for s in symbols))
    folder = root / "features" / EXTRA.lower()
    folder.mkdir(parents=True)
    for field in ("close", "high", "low", "amount"):
        (folder / f"{field}.day.bin").write_bytes(struct.pack("<4f", 0, 10, 11, 14))
    price = doc["priceValidation"]
    for row in (price, *price["daily_coverage"]):
        row.update(eligible=len(symbols), valid=len(symbols))
    (root / INCREMENTAL).write_text(json.dumps(doc))
    return paths, doc


def _index_evidence(root, doc):
    codes = {
        "csi300": ["SH600000"],
        "csi500": ["SZ000001"],
        "csi800": ["SH600000", "SZ000001"],
        "csi1000": ["SH600519"],
        "csiall": ["SH600000", "SZ000001", "SH600519", "SZ300750"],
    }
    indices = {}
    for name, symbols in codes.items():
        raw = "".join(f"{s} 2026-12-09 {DAY}\n" for s in symbols).encode()
        (root / f"instruments/{name}.txt").write_bytes(raw)
        indices[name] = {"target_members": len(symbols), "sha256": hashlib.sha256(raw).hexdigest()}
    doc["indexPriceValidation"].update(
        uniqueMembers=4,
        uniqueMembersWithPrices=4,
        usableDailyReturnMembers=4,
        indexMemberCounts={name: len(rows) for name, rows in codes.items()},
    )
    doc["indexValidation"] = {
        "source_commit": doc["sourceCommit"],
        "base_date": doc["baseDate"],
        "target_date": DAY,
        "historical_membership_unchanged": True,
        "indices": indices,
    }
    (root / INCREMENTAL).write_text(json.dumps(doc))


def test_truncated_universe_cannot_shrink_the_coverage_denominator(mirror, tmp_path):
    paths, doc = _tree(tmp_path)
    baseline = _snapshot(paths)
    assert baseline["qlib_summary"][0]["coverage"]["valid"] == doc["priceValidation"]["eligible"] == 5
    assert _publish(mirror, baseline)["ok"]
    inventory = paths["qlib"] / "instruments/all.txt"
    inventory.write_text("".join(line for line in inventory.read_text().splitlines(True) if not line.startswith(EXTRA)))
    _assert_rejected(mirror, _snapshot(paths), "qlib_instruments")
    with Session(mirror) as reader:
        assert reader.get(Instrument, EXTRA).in_qlib
        assert reader.get(MarketSummary, ("qp", dt.date.fromisoformat(DAY))).data["coverage"]["eligible"] == 5


def test_index_union_cannot_exceed_manifest_despite_equal_counts(mirror, tmp_path):
    paths, doc = _tree(tmp_path)
    assert doc["indexPriceValidation"]["uniqueMembers"] == 1
    assert _publish(mirror, _snapshot(paths))["ok"]
    index = paths["qlib"] / "instruments/csi300.txt"
    index.write_text(index.read_text().replace("SZ000001", "SH600000"))
    _assert_rejected(mirror, _snapshot(paths))
    with Session(mirror) as reader:
        assert set(reader.scalars(select(IndexMember.symbol))) == {"SZ000001"}


def test_swapped_indices_are_rejected_even_with_matching_union_and_counts(mirror, tmp_path):
    paths, doc = _tree(tmp_path)
    root = paths["qlib"]
    _index_evidence(root, doc)
    assert _publish(mirror, _snapshot(paths))["ok"]
    a, b = root / "instruments/csi300.txt", root / "instruments/csi500.txt"
    first, second = a.read_bytes(), b.read_bytes()
    a.write_bytes(second)
    b.write_bytes(first)
    _assert_rejected(mirror, _snapshot(paths), "qlib_members:csi300")
    with Session(mirror) as reader:
        assert reader.scalar(select(IndexMember.symbol).where(IndexMember.index_code == "csi300")) == "SH600000"


def test_shifted_nonreference_amount_cannot_move_tomorrows_quote_into_today(mirror, tmp_path):
    paths, _ = _tree(tmp_path)
    baseline = _snapshot(paths)
    assert _publish(mirror, baseline)["ok"]
    expected = [{"sym": EXTRA.lower(), "amount": 14}]
    assert baseline["qlib_summary"][0]["topAmount"][:1] == expected
    amount = paths["qlib"] / "features" / EXTRA.lower() / "amount.day.bin"
    amount.write_bytes(struct.pack("<4f", 1, 10, 11, 9_999_999))
    _assert_rejected(mirror, _snapshot(paths))
    with Session(mirror) as reader:
        assert reader.get(MarketSummary, ("qp", dt.date.fromisoformat(DAY))).data["topAmount"][:1] == expected


def test_earlier_incremental_day_cannot_be_hidden_by_a_correct_target(mirror, tmp_path):
    paths, doc = _tree(tmp_path)
    root = paths["qlib"]
    first, base = doc["baseDate"], "2026-12-09"
    doc.update(baseDate=base, calendarAdded=[first, DAY])
    doc["legacyUnquotedCSI"]["baseDate"] = doc["indexPriceValidation"]["legacyUnquotedBaseDate"] = base
    days = doc["priceValidation"]["daily_coverage"]
    days.insert(0, dict(days[0], target_date=first, reference_dates={s.upper(): first for s in REF_SYMS}))
    (root / INCREMENTAL).write_text(json.dumps(doc))
    assert _publish(mirror, _snapshot(paths))["ok"]
    inventory = root / "instruments/all.txt"
    inventory.write_text(inventory.read_text().replace(f"{EXTRA} {base}", f"{EXTRA} {first}"))
    _assert_rejected(mirror, _snapshot(paths), "qlib_instruments")


def test_verified_first_day_listing_must_be_present_even_outside_denominator(mirror, tmp_path):
    paths, doc = _tree(tmp_path)
    root = paths["qlib"]
    inventory = root / "instruments/all.txt"
    inventory.write_text(inventory.read_text().replace(f"{EXTRA} 2026-12-09", f"{EXTRA} {DAY}"))
    for path in (root / "features" / EXTRA.lower()).glob("*.day.bin"):
        path.write_bytes(struct.pack("<2f", 2, 14))
    price = doc["priceValidation"]
    for row in (price, *price["daily_coverage"]):
        row.update(eligible=4, valid=4, first_day_listings_checked=1)
    (root / INCREMENTAL).write_text(json.dumps(doc))
    assert _publish(mirror, _snapshot(paths))["ok"]
    inventory.write_text("".join(line for line in inventory.read_text().splitlines(True) if not line.startswith(EXTRA)))
    _assert_rejected(mirror, _snapshot(paths), "qlib_instruments")


@pytest.mark.parametrize(
    ("field", "incorrect"),
    [
        ("source_commit", "f" * 32),
        ("base_date", "2026-12-09"),
        ("target_date", "2026-12-10"),
        ("historical_membership_unchanged", False),
        ("indices", None),
        ("target_members", True),
        ("sha256", "broken"),
    ],
)
def test_index_validator_must_describe_this_generation(mirror, tmp_path, field, incorrect):
    paths, doc = _tree(tmp_path)
    root = paths["qlib"]
    _index_evidence(root, doc)
    assert _publish(mirror, _snapshot(paths))["ok"]
    claim = doc["indexValidation"]
    if field in ("target_members", "sha256"):
        claim = claim["indices"]["csi500"]
    claim[field] = incorrect
    (root / INCREMENTAL).write_text(json.dumps(doc))
    _assert_rejected(mirror, _snapshot(paths), "qlib_calendar")


@pytest.mark.parametrize("fault", ["altered_csiall", "missing_csiall", "handoff_hash"])
def test_revalidate_constituent_evidence_at_publication(mirror, tmp_path, fault):
    paths, doc = _tree(tmp_path)
    root = paths["qlib"]
    _index_evidence(root, doc)
    snap = _snapshot(paths)
    assert _publish(mirror, snap)["ok"]
    if fault == "altered_csiall":
        index = root / "instruments/csiall.txt"
        index.write_text(index.read_text().replace("SZ300750", EXTRA))
        snap = _snapshot(paths)
    elif fault == "missing_csiall":
        snap["qlib"]["members"].pop("csiall", None)
    else:
        snap["qlib"]["members"]["csi300"]["file_sha256"] = "f" * 64
    _assert_rejected(mirror, snap)


@pytest.mark.parametrize("fault", ["odd_tail", "different_length", "different_start", "missing_summary", "count"])
def test_inconsistent_incremental_feature_or_handoff_is_rejected(mirror, tmp_path, fault):
    paths, _ = _tree(tmp_path)
    snap = _snapshot(paths)
    assert _publish(mirror, snap)["ok"]
    if fault == "missing_summary":
        snap["qlib_summary"] = []
    elif fault == "count":
        snap["qlib_summary"][0]["coverage"].update(eligible=4, valid=4)
    else:
        high = paths["qlib"] / "features" / EXTRA.lower() / "high.day.bin"
        high.write_bytes(
            {
                "odd_tail": high.read_bytes() + b"\0",
                "different_length": struct.pack("<5f", 0, 10, 11, 14, 15),
                "different_start": struct.pack("<4f", 1, 10, 11, 16),
            }[fault]
        )
        snap = _snapshot(paths)
    _assert_rejected(mirror, snap, "market.reader")


def _partial_tree(tmp_path, *, today=True, previous=False):
    paths, doc = _tree(tmp_path)
    root = paths["qlib"]
    dates, reasons = [], []
    if previous:
        dates.append(doc["baseDate"])
        reasons.append("prior_close_source_absent")
    if today:
        dates.append(DAY)
        reasons.append("source_absent_today")
    quoted = DAY if not today else ("2026-12-09" if previous else doc["baseDate"])
    doc["sourceAbsence"]["dates"] = {EXTRA: dates}
    price = doc["priceValidation"]
    price.update(sourceAbsentDates={EXTRA: dates}, lastQuotedDate={EXTRA: quoted})
    for row in (price, *price["daily_coverage"]):
        row.update(
            status="partial",
            valid=4,
            invalid=1,
            coverage=0.8,
            invalid_symbols=[EXTRA],
            invalid_reasons={EXTRA: reasons},
        )
    (root / INCREMENTAL).write_text(json.dumps(doc))
    for field in (root / "features" / EXTRA.lower()).glob("*.day.bin"):
        field.write_bytes(struct.pack("<4f", 0, 10, float("nan") if previous else 11, float("nan") if today else 14))
    return paths


@pytest.mark.parametrize(("today", "previous"), [(True, False), (True, True), (False, True)])
def test_partial_increment_requires_exactly_the_proven_absence(mirror, tmp_path, today, previous):
    paths = _partial_tree(tmp_path, today=today, previous=previous)
    snap = _snapshot(paths)
    assert _publish(mirror, snap)["ok"]
    assert snap["qlib_summary"][0]["coverage"] == {"eligible": 5, "valid": 4, "invalid": 1, "ratio": 0.8}
    snap["qlib_summary"][0]["invalid_symbols"] = ["SH600000"]
    _assert_rejected(mirror, snap, "market.reader")


def test_handoff_rows_cannot_drift_from_original_index_bytes(mirror, tmp_path):
    paths, doc = _tree(tmp_path)
    _index_evidence(paths["qlib"], doc)
    snap = _snapshot(paths)
    assert _publish(mirror, snap)["ok"]
    indices = snap["qlib"]["members"]
    a, b = indices["csi300"], indices["csi500"]
    a["rows"], b["rows"] = b["rows"], a["rows"]
    # A second producer may have normalized the wrong rows, retaining the
    # original raw digests and generating internally consistent row checksums.
    for idx in ("csi300", "csi500"):
        indices[idx]["checksum"] = canon([idx + "|" + "|".join(indices[idx]["rows"][0])])
    _assert_rejected(mirror, snap, "qlib_members:csi300")


def test_entire_nonreference_feature_range_must_fit_in_calendar(mirror, tmp_path):
    paths, _ = _tree(tmp_path)
    assert _publish(mirror, _snapshot(paths))["ok"]
    for field in (paths["qlib"] / "features" / EXTRA.lower()).glob("*.day.bin"):
        field.write_bytes(struct.pack("<4f", 1, 10, 11, 14))
    _assert_rejected(mirror, _snapshot(paths), "market.reader")


def test_diagnostic_dates_cannot_displace_incremental_target(tmp_path):
    paths, _ = _tree(tmp_path)
    snap = collect(paths, summary_dates=["2026-12-14", "2026-12-15", "2026-12-16"])
    assert len(snap["qlib_summary"]) == 3
    assert [row["date"] for row in snap["qlib_summary"] if row["ok"]] == [DAY]


def test_non_index_handoff_rows_are_bound_to_the_collected_inventory(mirror, tmp_path):
    paths, doc = _tree(tmp_path)
    _index_evidence(paths["qlib"], doc)
    snap = _snapshot(paths)
    assert _publish(mirror, snap)["ok"]
    q = snap["qlib"]
    next(row for row in q["instruments"] if row[0] == EXTRA)[0] = "SH688888"
    q["instruments_checksum"] = canon(sorted("|".join(row) for row in q["instruments"]))
    _assert_rejected(mirror, snap, "qlib_instruments")
    with Session(mirror) as reader:
        assert reader.get(Instrument, EXTRA).in_qlib
        assert reader.get(Instrument, "SH688888") is None
        assert (
            reader.get(MarketSummary, ("qp", dt.date.fromisoformat(DAY))).data["topAmount"][0]["sym"] == EXTRA.lower()
        )


@pytest.mark.parametrize("board", ["topAmount", "topGainers", "topLosers"])
def test_published_leaders_must_have_an_eligible_valid_quote(mirror, tmp_path, board):
    paths = _partial_tree(tmp_path)
    snap = _snapshot(paths)
    assert _publish(mirror, snap)["ok"]
    for invalid in (EXTRA.lower(), "sh688888"):
        snap["qlib_summary"][0][board][0]["sym"] = invalid
        _assert_rejected(mirror, snap, "market.reader")


@pytest.mark.parametrize(
    "fault", ["wrong_day", "partial_nan", "prior_corrupt", "prior_partial_nan", "recovery_corrupt"]
)
def test_absence_must_match_both_physical_days_for_the_same_symbol(mirror, tmp_path, fault):
    recovered = fault in ("prior_partial_nan", "recovery_corrupt")
    paths = _partial_tree(tmp_path, today=not recovered, previous=recovered)
    assert _publish(mirror, _snapshot(paths))["ok"]
    folder = paths["qlib"] / "features" / EXTRA.lower()
    nan = float("nan")
    if fault == "wrong_day":
        for field in folder.glob("*.day.bin"):
            field.write_bytes(struct.pack("<4f", 0, 10, nan, 14))
    else:
        field, prior, current = {
            "partial_nan": ("amount", 11, 14),
            "prior_corrupt": ("close", 0, nan),
            "prior_partial_nan": ("high", 11, 14),
            "recovery_corrupt": ("close", nan, 0),
        }[fault]
        (folder / f"{field}.day.bin").write_bytes(struct.pack("<4f", 0, 10, prior, current))
    _assert_rejected(mirror, _snapshot(paths), "market.reader")
