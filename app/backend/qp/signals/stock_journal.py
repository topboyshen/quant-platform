"""Verify private, append-only Qlib snapshots before projecting a shared account."""

from __future__ import annotations

import datetime as dt
import fcntl
import math
import os
import re
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from qp.collect.qlib_incremental import checksum, parse_manifest
from qp.research.industry import BY_CODE
from qp.research.industry.members import dated, effective
from qp.research.leaders import MIN_MEMBERS, SEATS
from qp.signals.chain_base import CST

Row = dict[str, Any]
ROOT = Path("/var/lib/qp-decision/published")
HEAD = "stock.head"
GENESIS = b"0" * 64
REVISION = re.compile(r"[0-9a-v]{32}")


def generation_revision(value: Any, day: dt.date) -> bool:
    """An incremental Dolt commit hash, or a release tag published from this day on."""
    if not isinstance(value, str):
        return False
    if REVISION.fullmatch(value):
        return True
    try:
        return dated(value) >= day
    except ValueError:
        return False


def checked_panel(value: Row, day: dt.date, weight_ceiling: dt.date) -> Row:
    """Apply the same rank, coverage and date checks to today's view and history."""
    try:
        if (
            type(value["version"]) is not int
            or value["version"] != 1
            or value["day"] != str(day)
            or not generation_revision(value["revision"], day)
            or not isinstance(value["groups"], list)
            or len(value["groups"]) != len(BY_CODE)
        ):
            raise ValueError("invalid stock ranking")
        pub, stamp = (dated(value[k]) for k in ("published", "snapshot"))
        if effective(day, weight_ceiling, [pub], [stamp]) != (pub, stamp):
            raise ValueError("invalid stock ranking")
        groups: dict[str, Row] = {}
        codes: set[str] = set()
        for row in value["groups"]:
            code = row["code"]
            if code not in BY_CODE or code in groups:
                raise ValueError("invalid stock ranking")
            counts = {k: row[k] for k in ("above", "n", "members", "eligible")}
            if (
                not all(type(v) is int for v in counts.values())
                or not 0 <= row["above"] <= row["n"] <= row["members"] <= 40_000
                or not 0 <= row["eligible"] <= row["n"]
            ):
                raise ValueError("invalid stock ranking")
            share = row["breadth"]
            if (
                (share is None and row["eligible"])
                or share is not None
                and (
                    type(share) not in (int, float)
                    or row["n"] < MIN_MEMBERS
                    or 10 * row["n"] < 7 * row["members"]
                    or not math.isclose(share, row["above"] / row["n"])
                )
            ):
                raise ValueError("invalid stock ranking")
            seats = SEATS if row["eligible"] >= MIN_MEMBERS else 0
            if not isinstance(row["picks"], list) or len(row["picks"]) != seats:
                raise ValueError("invalid stock ranking")
            picks = []
            for pick in row["picks"]:
                symbol = pick["code"]
                if (
                    not re.fullmatch(r"(00|60)[0-9]{4}", symbol)
                    or symbol in codes
                    or not isinstance(pick["name"], str)
                    or not re.fullmatch(r"[\u3400-\u9fffA-Za-z0-9*·().-]{1,24}", pick["name"])
                    or pick["name"][0] in ".-"
                    or "ST" in pick["name"].upper()
                    or "退" in pick["name"]
                    or not all(
                        type(pick[k]) in (int, float) and math.isfinite(pick[k]) and pick[k] > -1
                        for k in ("early", "late")
                    )
                ):
                    raise ValueError("invalid stock ranking")
                codes.add(symbol)
                picks.append({k: pick[k] for k in ("name", "code", "early", "late")})
            if sorted(picks, key=lambda p: (-p["early"], p["code"])) != picks:
                raise ValueError("invalid stock ranking")
            groups[code] = dict(**counts, breadth=share, picks=picks)
        if groups.keys() != BY_CODE.keys():
            raise ValueError("invalid stock ranking")
        return {"published": str(pub), "snapshot": str(stamp), "groups": groups}
    except (TypeError, KeyError, OverflowError) as exc:
        raise ValueError("invalid stock ranking") from exc


def leaders(panel: Row | None) -> set[str]:
    return {g["picks"][0]["code"] for g in panel["groups"] if g["picks"]} if panel else set()


def action(bar: Row) -> bool:
    """Match the Qlib summary's tolerance for rounding of published adjusted closes."""
    error = 1.5 * (0.005 / bar["previous_adjusted"] + 0.005 / bar["adjusted"])
    return abs(bar["factor"] / bar["previous_factor"] - 1) > error


def valid_bar(bar: Row, previous: Row | None = None) -> bool:
    keys = ("open", "close", "previous", "factor", "previous_factor", "adjusted", "previous_adjusted")
    if not isinstance(bar, dict) or bar.keys() != {*keys, "status"}:
        return False
    if bar["status"] in ("missing", "invalid"):
        return all(bar[key] is None for key in keys)
    if not (
        all(type(bar[key]) is int and 0 < bar[key] < 1_000_000_000 and not bar[key] % 10 for key in keys[:3])
        and all(type(bar[key]) in (float, int) and 1e-12 < bar[key] < 1e12 for key in keys[3:])
        and bar["status"] == ("action" if action(bar) else "ok")
    ):
        return False
    # Qlib stores normalized prices as raw ticks * factor. The relation to
    # adjclose has a constant scale for a given security across both dates.
    if not math.isclose(
        bar["previous"] * bar["previous_factor"] / bar["previous_adjusted"],
        bar["close"] * bar["factor"] / bar["adjusted"],
        rel_tol=1e-5,
    ):
        return False
    if previous and previous["close"] is not None:
        return all(
            previous[x] == bar[y]
            for x, y in (("close", "previous"), ("factor", "previous_factor"), ("adjusted", "previous_adjusted"))
        )
    return True


def check_record(row: Row, now: dt.datetime, last: Row | None) -> None:
    day, previous, ceiling = (dated(row[k]) for k in ("day", "previous_day", "weight_ceiling"))
    at = dt.datetime.fromisoformat(row["at"])
    if (
        type(row["version"]) is not int
        or row["version"] != 1
        or at.tzinfo != CST
        or at.date() != day
        or at.time() < dt.time(15)
        or at > now
        or not ceiling < previous < day
        or row["prior"] != (checksum(last) if last else None)
        or (last and last["day"] > row["previous_day"])
        or not generation_revision(row["revision"], day)
    ):
        raise ValueError("invalid stock journal time or chain")
    panel = row["panel"]
    if panel is not None:
        checked_panel(panel, day, ceiling)
        if panel["revision"] != row["revision"]:
            raise ValueError("Qlib revisions differ")
    bars = row["bars"]
    expected = leaders(panel).union(last["bars"] if last else ())
    prior = last["bars"] if last and last["day"] == row["previous_day"] else {}
    if (
        not isinstance(bars, dict)
        or bars.keys() != expected
        or not all(valid_bar(bar, prior.get(code)) for code, bar in bars.items())
    ):
        raise ValueError("missing or invalid stock evidence")


@contextmanager
def journal_lock(root: Path, *, exclusive: bool = False) -> Iterator[int]:
    """Lock the private directory itself. Read-only consumers never create files."""
    fd = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        yield fd
    finally:
        os.close(fd)


def _read(fd: int, name: str, size: int) -> bytes:
    with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd), "rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= size or stat.S_IMODE(info.st_mode) != 0o640:
            raise ValueError("unsafe stock journal file")
        data = source.read(size + 1)
        if len(data) != info.st_size:
            raise ValueError("stock journal changed")
        return data


def read_locked(fd: int, now: dt.datetime) -> list[Row]:
    """Reject a torn append or missing tail rather than silently freeing used cash."""
    names = os.listdir(fd)
    files = sorted(name for name in names if name.startswith("stock-") and name.endswith(".json"))
    if HEAD not in names:
        raise ValueError("missing stock journal head")
    head = _read(fd, HEAD, 64)
    if not files and head == GENESIS:
        return []
    records: list[Row] = []
    try:
        for name in files:
            row = parse_manifest(_read(fd, name, 4_000_000))
            check_record(row, now, records[-1] if records else None)
            if name != f"stock-{row['day']}.json":
                raise ValueError("misdated stock journal entry")
            records.append(row)
        if not records or head != checksum(records[-1]).encode("ascii"):
            raise ValueError("stock journal head mismatch")
    except (TypeError, KeyError, RecursionError, OverflowError) as exc:
        raise ValueError("invalid stock journal") from exc
    return records


def read_journal(now: dt.datetime, root: Path = ROOT) -> list[Row]:
    """Empty only with an explicit genesis head. Missing archives must not reset cash."""
    if now.utcoffset() is None:
        raise ValueError("timezone required")
    with journal_lock(root) as fd:
        return read_locked(fd, now)
