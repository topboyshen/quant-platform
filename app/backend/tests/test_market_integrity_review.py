"""Cross-check the incremental manifest against the actual tree before replacing a good mirror."""

import datetime as dt
import hashlib
import json
import struct

from sqlalchemy import select
from sqlalchemy.orm import Session
from test_market_publish_p1 import _assert_rejected, _incremental, _publish, _snapshot, _sources
from test_market_publish_p1 import mirror as mirror

from qp.collect.market import INCREMENTAL, REF_SYMS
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
