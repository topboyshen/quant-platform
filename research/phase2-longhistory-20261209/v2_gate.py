#!/usr/bin/env python3
"""Evaluate the v2 sensitivity gate (PROTOCOL-v2.md) on the frozen v1 data.

Read-only: imports the frozen v1 engine (`replay.py`), reruns the five locked
variants, and reports whether the decision inputs are stable. It does not modify
PROTOCOL.md, replay.py, or any v1 output.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import replay as R  # noqa: E402

VARIANTS = {
    "baseline": ("adj", 280, "prior_close"),
    "w250": ("adj", 250, "prior_close"),
    "w320": ("adj", 320, "prior_close"),
    "raw": ("raw", 280, "prior_close"),
    "oil_open": ("adj", 280, "day_open"),
}
REL_TOLERANCE = 0.10


def decision_from(e_median: float, years_ge6: int) -> str:
    if e_median >= 12 and years_ge6 >= 4:
        return "v1_sufficient"
    if 4 <= e_median < 12:
        return "v2_candidate"
    return "structurally_rare"


def metrics_for(
    *,
    cache: Path,
    snapshot: Path,
    start,
    end,
    basis: str,
    window: int,
    oil_proxy: str,
) -> dict:
    calendar = R.load_calendar(cache / "calendar_qp.csv")
    decision_dates = [day for day in calendar if start <= day <= end]
    macro = {
        "vix": R.load_macro(cache / "macro" / "yahoo_vix.csv"),
        "us_10y": R.load_macro(cache / "macro" / "yahoo_us_10y.csv"),
        "crude_oil": R.load_macro(cache / "macro" / "yahoo_crude_oil.csv"),
    }
    bars = R.load_snapshot_bars(snapshot, basis)
    first_eligible = R.first_eligible_dates(bars)
    risk = R.build_risk_days(decision_dates, macro, oil_proxy)
    signals, stats = R.replay_window(decision_dates, bars, risk, window)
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
        window=window,
        oil_proxy=oil_proxy,
    )
    years = sorted(summary["by_year"])
    e_by_year = {year: summary["by_year"][year]["events_allowed_any"] for year in years}
    w_by_year = {year: summary["by_year"][year]["allowed_weeks"] for year in years}
    p_by_year = {year: summary["by_year"][year]["allowed_episodes"] for year in years}
    e_median = statistics.median(e_by_year.values())
    w_median = statistics.median(w_by_year.values())
    p_median = statistics.median(p_by_year.values())
    years_ge6 = sum(1 for value in e_by_year.values() if value >= 6)
    allowed = {(event["code"], event["data_date"]) for event in events if event["allowed_any"]}
    return {
        "basis": basis,
        "window": window,
        "oil_proxy": oil_proxy,
        "E_by_year": e_by_year,
        "W_by_year": w_by_year,
        "P_by_year": p_by_year,
        "median_E": e_median,
        "median_W": w_median,
        "median_P": p_median,
        "years_E_ge_6": years_ge6,
        "decision": decision_from(e_median, years_ge6),
        "window_rare": w_median < 4,
        "events_total": len(events),
        "allowed_events": len(allowed),
        "_allowed_set": allowed,
    }


def relative_diff(value: float, baseline: float) -> float:
    return abs(value - baseline) / max(1.0, abs(baseline))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate PROTOCOL-v2 sensitivity gate")
    parser.add_argument("--cache", default=R.DEFAULT_CACHE)
    parser.add_argument("--snapshot", default=R.DEFAULT_SNAPSHOT)
    parser.add_argument("--start", default=R.DEFAULT_START)
    parser.add_argument("--end", default=R.DEFAULT_END)
    parser.add_argument("--out", default="")
    args = parser.parse_args(argv)

    cache = Path(args.cache)
    snapshot = Path(args.snapshot)
    start = R.parse_date(args.start)
    end = R.parse_date(args.end)

    results: dict[str, dict] = {}
    for name, (basis, window, oil_proxy) in VARIANTS.items():
        R.log(f"v2 variant {name}: basis={basis} window={window} oil={oil_proxy}")
        result = metrics_for(
            cache=cache,
            snapshot=snapshot,
            start=start,
            end=end,
            basis=basis,
            window=window,
            oil_proxy=oil_proxy,
        )
        results[name] = result
        R.log(
            f"  medianE={result['median_E']} medianW={result['median_W']} "
            f"medianP={result['median_P']} years>=6={result['years_E_ge_6']} "
            f"decision={result['decision']}"
        )

    baseline = results["baseline"]
    output = {
        "frozen_at": R.dt.datetime.now(R.CST).isoformat(timespec="seconds"),
        "variants": {},
        "gate": {
            "relative_tolerance": REL_TOLERANCE,
            "S1_median_E": True,
            "S2_years_ge6": True,
            "S3_median_W": True,
            "S4_median_P": True,
            "S5_branch": True,
            "event_identity": "reported_not_gating",
        },
        "gate_pass": True,
        "baseline_decision": baseline["decision"],
        "baseline_window_rare": baseline["window_rare"],
    }

    for name, result in results.items():
        row = {key: value for key, value in result.items() if not key.startswith("_")}
        if name == "baseline":
            output["variants"][name] = row
            continue
        checks = {
            "S1_median_E": relative_diff(result["median_E"], baseline["median_E"]) <= REL_TOLERANCE,
            "S2_years_ge6": result["years_E_ge_6"] == baseline["years_E_ge_6"],
            "S3_median_W": relative_diff(result["median_W"], baseline["median_W"]) <= REL_TOLERANCE,
            "S4_median_P": relative_diff(result["median_P"], baseline["median_P"]) <= REL_TOLERANCE,
            "S5_branch": (
                result["decision"] == baseline["decision"]
                and result["window_rare"] == baseline["window_rare"]
            ),
        }
        added = result["_allowed_set"] - baseline["_allowed_set"]
        removed = baseline["_allowed_set"] - result["_allowed_set"]
        row.update(
            {
                "relative_diff": {
                    "median_E": round(relative_diff(result["median_E"], baseline["median_E"]), 6),
                    "median_W": round(relative_diff(result["median_W"], baseline["median_W"]), 6),
                    "median_P": round(relative_diff(result["median_P"], baseline["median_P"]), 6),
                },
                "gate_checks": checks,
                "gate_pass": all(checks.values()),
                "identity_symdiff": {
                    "added": len(added),
                    "removed": len(removed),
                    "total": len(added) + len(removed),
                },
            }
        )
        output["variants"][name] = row
        for key, passed in checks.items():
            if not passed:
                output["gate"][key] = False
                output["gate_pass"] = False
        R.log(
            f"  gate={'PASS' if row['gate_pass'] else 'FAIL'} "
            f"relE={row['relative_diff']['median_E']:.2%} "
            f"relW={row['relative_diff']['median_W']:.2%} "
            f"relP={row['relative_diff']['median_P']:.2%} "
            f"identity_symdiff={row['identity_symdiff']['total']}"
        )

    out_path = Path(args.out) if args.out else cache / "v2_gate.json"
    R.write_json(out_path, output)
    R.log(f"v2 gate {'PASS' if output['gate_pass'] else 'FAIL'} -> {out_path}")
    R.log(f"baseline decision: {output['baseline_decision']} (window_rare={output['baseline_window_rare']})")
    return 0 if output["gate_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
