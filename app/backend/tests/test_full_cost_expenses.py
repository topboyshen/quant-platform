"""A complete month and a positive spread must both be proved independently."""

import json
import math

import pytest

from qp.research.full_cost.expenses import FIELDS, allocate, parse

FIRST = "2024-03-01"
LAST = "2024-03-31"
DAILY = [{"day": "2024-03-01", "nav": 300_000.0}, {"day": "2024-03-29", "nav": 330_000.0}]
MONTHS = [{"month": "2024-03", "through": "2024-03-29", "complete": True, "active": 10, "reference": -40}]
COVER = "end,2024-03-31,coverage,all,complete,,,"


def ledger(tmp_path, *rows, ai=False):
    file = tmp_path / "secret.csv"
    file.write_text(",".join(FIELDS) + "\n" + "\n".join(rows) + "\n")
    return parse(file, FIRST, LAST, ai=ai)


def test_time_cash_incidence_and_already_embedded_entries(tmp_path):
    entries = ledger(
        tmp_path,
        "one,2024-03-02,review,active,outside,20,30,100",
        "two,2024-03-01,commission,active,embedded,1000,0,",
        "three,2024-03-29,storage,common,outside,5,0,",
        "four,2024-03-31,power,benchmark,outside,10,0,",
        "five,2024-03-01,development,active,sunk,600,0,",
        COVER,
    )
    out = allocate(entries, "Mr", "L", MONTHS, DAILY)
    assert out["entries"][0]["priced_at"] == "2024-03-01"
    assert out["entries"][3]["priced_at"] == "2024-03-29"
    assert out["entries"][0]["factor"] == pytest.approx(1.1)
    assert out["summary"]["economic_profit"] == -65 and out["summary"]["cash_profit"] == -15
    assert out["summary"]["economic_edge"] == pytest.approx(50 - 70 * 1.1 + 10)
    assert out["summary"]["cash_edge"] == pytest.approx(50 - 20 * 1.1 + 10)
    assert out["summary"]["reference_profit"] == -55
    assert out["including_sunk"] == -665 and out["actual_net"] is None
    assert '"one"' not in json.dumps(out)


def test_unknown_not_zero_partial_coverage_and_inception(tmp_path):
    row = "row,2024-03-01,maintenance,common,outside,8,25,"
    for entries in ([], ledger(tmp_path, row), ledger(tmp_path, row, COVER)):
        x = allocate(entries, "Mr", "L", MONTHS, DAILY[1:])
        assert x["status"] == "unknown" and x["summary"]["economic_edge"] is None
        if entries:
            assert x["entries"][0]["priced_at"] == "initial"
            assert x["summary"]["listed_time"] is None
        assert (x["summary"]["cash_profit"] == 2) == (len(entries) == 2)
    zero = allocate(ledger(tmp_path, COVER), "Mr", "L", MONTHS, DAILY)
    assert zero["summary"]["economic_edge"] == 50 and zero["summary"]["economic_profit"] == 10
    with pytest.raises(ValueError, match="coverage"):
        allocate(ledger(tmp_path, COVER.replace("-31", "-29")), "Mr", "L", MONTHS, DAILY)
    with pytest.raises(ValueError, match="marks"):
        allocate([], "Mr", "L", MONTHS, [{"day": "2024-03-29", "nav": math.nan}])


def test_prior_month_weekend_cost_in_an_open_observation(tmp_path):
    entries = ledger(tmp_path, "w,2024-03-31,power,active,outside,20,0,", COVER)
    history = [
        {**MONTHS[0], "complete": False},
        {"month": "2024-04", "through": "2024-04-01", "complete": False, "active": 0, "reference": 0},
    ]
    result = allocate(entries, "A", "L", history, [*DAILY, {"day": "2024-04-01", "nav": 363000}])
    assert result["entries"][0]["priced_at"] == "2024-03-29"
    assert result["entries"][0]["factor"] == pytest.approx(1.1)
    assert result["months"][0]["economic_edge"] == 30
    assert result["summary"]["economic_edge"] is None


def test_ai_wins_increment_but_whole_project_fails(tmp_path):
    entries = ledger(
        tmp_path, "a,2024-03-29,inference,ai,outside,20,0,", "b,2024-03-29,data,active,outside,60,0,", COVER, ai=True
    )
    ag = allocate(entries, "A", "G", MONTHS, DAILY)
    al = allocate(entries, "A", "L", MONTHS, DAILY)
    assert ag["summary"]["economic_edge"] == 30
    assert al["summary"]["economic_edge"] == -30 and al["summary"]["economic_profit"] == -70


@pytest.mark.parametrize(
    "record",
    [
        "x,2024-03-02,commission,active,outside,12,0,",
        "x,2024-03-02,tax,active,embedded,0,20,1",
        "x,2024-03-02,subscription,common,embedded,12,0,",
        "x,2024-03-02,inference,ai,outside,1,0,",
        "x,2024-03-02,power,other,outside,2,0,",
        "x,2024-03-02,power,common,outside,12,-1,",
        "x,2024-03-02,power,common,outside,12,0,40",
        "x,2024-03-02,power,common,outside,NaN,0,",
        "x,2024-03-02,power,common,outside,1,60,inf",
        "x,2024-03-02,power,common,outside,-1,0,",
        "x,2024-04-02,power,common,outside,12,0,",
        "x,2024-03-02,review,active,outside,20,30,100\nx,2024-03-02,review,active,outside,20,30,100",
        "other,2024-03-31,coverage,all,complete,,,",
    ],
)
def test_refuse_invalid_or_duplicate_entries(tmp_path, record):
    with pytest.raises(ValueError):
        ledger(tmp_path, record, COVER)
