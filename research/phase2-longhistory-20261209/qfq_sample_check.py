#!/usr/bin/env python3
"""Same-sample qfq vs adj check on the available Eastmoney qfq codes.

Eastmoney is IP-blocked from this host (2026-12-10), so a 40/40 qfq set cannot
be completed here. This script measures the adjustment-basis effect on the 23
codes that do have Eastmoney qfq: it replays the frozen v1 engine on the same
codes with snapshot `adj` and with Eastmoney `qfq`, then compares the v2
decision inputs (E_y / W_y / P_y) and the allowed-event sets.
"""

from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import replay as R  # noqa: E402


def metrics_for(cache: Path, snapshot: Path, codes: list[str], basis: str, start, end) -> dict:
    calendar = R.load_calendar(cache / "calendar_qp.csv")
    decision_dates = [day for day in calendar if start <= day <= end]
    macro = {
        "vix": R.load_macro(cache / "macro" / "yahoo_vix.csv"),
        "us_10y": R.load_macro(cache / "macro" / "yahoo_us_10y.csv"),
        "crude_oil": R.load_macro(cache / "macro" / "yahoo_crude_oil.csv"),
    }
    if basis == "adj":
        all_bars = R.load_snapshot_bars(snapshot, "adj")
        bars = {code: all_bars[code] for code in codes if code in all_bars}
    elif basis == "qfq":
        bars = {code: R.load_csv_bars(cache / "bars_qfq" / f"{code}.csv") for code in codes}
    else:
        raise ValueError(basis)
    first_eligible = R.first_eligible_dates(bars)
    risk = R.build_risk_days(decision_dates, macro, "prior_close")
    signals, stats = R.replay_window(decision_dates, bars, risk, R.WINDOW_BARS)
    events = R.aggregate_events(signals)
    summary = R.summarize(
        decision_dates=decision_dates,
        risk_by_date=risk,
        signal_days=signals,
        events=events,
        counterfactual=[],
        data_stats=stats,
        first_eligible=first_eligible,
        start=start,
        end=end,
        window=R.WINDOW_BARS,
        oil_proxy="prior_close",
    )
    years = sorted(summary["by_year"])
    e_by_year = {year: summary["by_year"][year]["events_allowed_any"] for year in years}
    w_by_year = {year: summary["by_year"][year]["allowed_weeks"] for year in years}
    p_by_year = {year: summary["by_year"][year]["allowed_episodes"] for year in years}
    e_median = statistics.median(e_by_year.values())
    years_ge6 = sum(1 for value in e_by_year.values() if value >= 6)
    decision = (
        "v1_sufficient"
        if e_median >= 12 and years_ge6 >= 4
        else ("v2_candidate" if 4 <= e_median < 12 else "structurally_rare")
    )
    allowed = {(event["code"], event["data_date"]) for event in events if event["allowed_any"]}
    return {
        "basis": basis,
        "codes": len(bars),
        "events_total": len(events),
        "allowed_events": len(allowed),
        "E_by_year": e_by_year,
        "W_by_year": w_by_year,
        "P_by_year": p_by_year,
        "median_E": e_median,
        "median_W": statistics.median(w_by_year.values()),
        "median_P": statistics.median(p_by_year.values()),
        "years_E_ge_6": years_ge6,
        "decision": decision,
        "_allowed": allowed,
    }


def main() -> int:
    cache = Path(R.DEFAULT_CACHE)
    snapshot = Path(R.DEFAULT_SNAPSHOT)
    start = R.parse_date(R.DEFAULT_START)
    end = R.parse_date(R.DEFAULT_END)
    codes = sorted(path.stem for path in (cache / "bars_qfq").glob("*.csv"))
    if not codes:
        R.log("no Eastmoney qfq files")
        return 2

    adj = metrics_for(cache, snapshot, codes, "adj", start, end)
    qfq = metrics_for(cache, snapshot, codes, "qfq", start, end)
    output = {
        "codes": codes,
        "window": {"start": start.isoformat(), "end": end.isoformat(), "window_bars": R.WINDOW_BARS},
        "adj": {key: value for key, value in adj.items() if not key.startswith("_")},
        "qfq": {key: value for key, value in qfq.items() if not key.startswith("_")},
        "comparison": {
            "allowed_only_adj": sorted(f"{c}@{d}" for c, d in adj["_allowed"] - qfq["_allowed"]),
            "allowed_only_qfq": sorted(f"{c}@{d}" for c, d in qfq["_allowed"] - adj["_allowed"]),
            "identity_symdiff": len(adj["_allowed"] ^ qfq["_allowed"]),
            "median_E_rel": abs(qfq["median_E"] - adj["median_E"]) / max(1, adj["median_E"]),
            "median_W_rel": abs(qfq["median_W"] - adj["median_W"]) / max(1, adj["median_W"]),
            "median_P_rel": abs(qfq["median_P"] - adj["median_P"]) / max(1, adj["median_P"]),
            "years_ge6_same": qfq["years_E_ge_6"] == adj["years_E_ge_6"],
            "decision_same": qfq["decision"] == adj["decision"],
        },
    }
    out_path = cache / "qfq_sample_check.json"
    R.write_json(out_path, output)
    R.log(
        f"same-sample qfq check: codes={len(codes)} "
        f"adj_allowed={adj['allowed_events']} qfq_allowed={qfq['allowed_events']} "
        f"medianE adj={adj['median_E']} qfq={qfq['median_E']} "
        f"medianW adj={adj['median_W']} qfq={qfq['median_W']} "
        f"medianP adj={adj['median_P']} qfq={qfq['median_P']} "
        f"symdiff={output['comparison']['identity_symdiff']} "
        f"decision_same={output['comparison']['decision_same']}"
    )
    R.log(f"-> {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
