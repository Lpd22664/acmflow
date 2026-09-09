#!/usr/bin/env python3
"""Benchmark pre-registered ACMFlow zone definitions on development data."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import pandas as pd

from zone_events import (
    DEFAULT_CONFIG,
    ContractSpec,
    build_event_frame,
    contract_from_config,
    detect_candidate_zones,
    load_symbol,
    read_config,
)


TOUCH_OUTCOMES = {"target", "stop", "time", "roll_time"}


def summarize_trial(
    events: pd.DataFrame,
    contract: ContractSpec,
    *,
    stress_slippage_ticks_per_side: float,
) -> dict[str, Any]:
    if events.empty:
        return {
            "touches": 0,
            "target_rate": 0.0,
            "mean_net_usd": 0.0,
            "stress_mean_net_usd": 0.0,
            "positive_years": 0,
            "min_year_touches": 0,
            "yearly": [],
        }
    touched = events[events["outcome"].isin(TOUCH_OUTCOMES)].copy()
    if "exit_ts" in touched:
        creation_year = pd.to_datetime(touched["creation_ts"], utc=True).dt.year
        exit_year = pd.to_datetime(touched["exit_ts"], utc=True).dt.year
        touched = touched[creation_year == exit_year].copy()
    if touched.empty:
        return {
            "touches": 0,
            "target_rate": 0.0,
            "mean_net_usd": 0.0,
            "stress_mean_net_usd": 0.0,
            "positive_years": 0,
            "min_year_touches": 0,
            "yearly": [],
        }

    extra_ticks_round_turn = 2.0 * (
        stress_slippage_ticks_per_side - contract.slippage_ticks_per_side
    )
    touched["stress_net_usd"] = touched["net_usd"] - (
        extra_ticks_round_turn * contract.tick_size * contract.point_value
    )
    touched["year"] = pd.to_datetime(touched["creation_ts"], utc=True).dt.year
    yearly = (
        touched.groupby("year")
        .agg(
            touches=("outcome", "size"),
            target_rate=("outcome", lambda values: (values == "target").mean()),
            mean_net_usd=("net_usd", "mean"),
            stress_mean_net_usd=("stress_net_usd", "mean"),
        )
        .reset_index()
    )
    return {
        "touches": int(len(touched)),
        "target_rate": float((touched["outcome"] == "target").mean()),
        "mean_net_usd": float(touched["net_usd"].mean()),
        "stress_mean_net_usd": float(touched["stress_net_usd"].mean()),
        "positive_years": int((yearly["mean_net_usd"] > 0).sum()),
        "min_year_touches": int(yearly["touches"].min()),
        "yearly": yearly.to_dict(orient="records"),
    }


def run_benchmark(config: dict[str, Any], symbol: str) -> list[dict[str, Any]]:
    window = config["splits"]["development"]
    contract = contract_from_config(config, symbol)
    bars = load_symbol(Path(config["data_root"]), symbol, window["start"], window["end"])
    results: list[dict[str, Any]] = []

    for trial in config["benchmark_trials"]:
        detector = config["detector"].copy()
        detector.update(trial["overrides"])
        zones = [
            zone
            for zone in detect_candidate_zones(bars, symbol, detector)
            if zone.family == trial["family"]
        ]
        events = build_event_frame(
            bars,
            zones,
            contract,
            config["evaluation"],
            "development",
        )
        summary = summarize_trial(
            events,
            contract,
            stress_slippage_ticks_per_side=float(
                config["execution"]["stress_slippage_ticks_per_side"]
            ),
        )
        summary.update(
            {
                "trial": trial["name"],
                "family": trial["family"],
                "symbol": symbol,
                "zones": len(zones),
                "overrides": trial["overrides"],
            }
        )
        summary["gate_pass"] = bool(
            summary["stress_mean_net_usd"] > 0
            and summary["positive_years"] >= 4
            and summary["min_year_touches"] >= 200
        )
        results.append(summary)
        print(
            f"{symbol} {trial['name']}: {summary['touches']} touches, "
            f"${summary['mean_net_usd']:.2f} baseline, "
            f"${summary['stress_mean_net_usd']:.2f} stress",
            flush=True,
        )
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--symbol", choices=["NQ.c.0", "MNQ.c.0"], required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()

    config = read_config(args.config)
    results = run_benchmark(config, args.symbol)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    stem = args.symbol.replace(".", "_")
    payload = {
        "research_contract_version": config["research_contract_version"],
        "symbol": args.symbol,
        "holdout_opened": False,
        "trials": results,
    }
    (args.output_dir / f"{stem}_benchmark.json").write_text(
        json.dumps(payload, indent=2, allow_nan=True)
    )
    flat = [{key: value for key, value in row.items() if key != "yearly"} for row in results]
    pd.DataFrame(flat).to_csv(args.output_dir / f"{stem}_benchmark.csv", index=False)


if __name__ == "__main__":
    main()
