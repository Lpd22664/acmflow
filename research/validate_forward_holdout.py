#!/usr/bin/env python3
"""Run the frozen ACMFlow candidate on a genuinely unseen time window."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import pandas as pd

from benchmark_zones import summarize_trial
from downside_drive_zones import detect_zones
from zone_events import build_event_frame, contract_from_config, load_symbol, read_config


RESEARCHED_START = pd.Timestamp("2020-01-01", tz="UTC")
RESEARCHED_END = pd.Timestamp("2026-06-17", tz="UTC")


def non_overlapping_window(start: str, end: str) -> bool:
    start_ts = pd.Timestamp(start, tz="UTC")
    end_ts = pd.Timestamp(end, tz="UTC")
    return start_ts < end_ts and (end_ts <= RESEARCHED_START or start_ts >= RESEARCHED_END)


def holdout_symbols(start: str, end: str) -> tuple[str, ...]:
    """Use NQ alone before 2020 because MNQ only launched in May 2019."""
    end_ts = pd.Timestamp(end, tz="UTC")
    return ("NQ.c.0",) if end_ts <= RESEARCHED_START else ("NQ.c.0", "MNQ.c.0")


def run_holdout(
    config: dict[str, Any], data_root: Path, start: str, end: str
) -> dict[str, Any]:
    if not non_overlapping_window(start, end):
        raise ValueError("Holdout window overlaps researched 2020-01-01 to 2026-06-17 history")

    results: dict[str, Any] = {}
    required_symbols = holdout_symbols(start, end)
    for symbol in required_symbols:
        bars = load_symbol(data_root, symbol, start, end)
        contract = contract_from_config(config, symbol)
        zones = detect_zones(bars, symbol, config["downside_drive_zone_detector"])
        events = build_event_frame(
            bars, zones, contract, config["evaluation"], "locked_holdout"
        )
        summary = summarize_trial(
            events,
            contract,
            stress_slippage_ticks_per_side=float(
                config["execution"]["stress_slippage_ticks_per_side"]
            ),
        )
        summary["zones"] = len(zones)
        summary["gate_pass"] = bool(
            summary["touches"] >= 50
            and summary["stress_mean_net_usd"] > 0
            and summary["positive_years"] >= 4
        )
        results[symbol] = summary

    return {
        "window": {"start": start, "end": end},
        "required_symbols": list(required_symbols),
        "parameters": {
            "detector": config["downside_drive_zone_detector"],
            "evaluation": config["evaluation"],
            "execution": config["execution"],
        },
        "symbols": results,
        "admit_to_pine": all(row["gate_pass"] for row in results.values()),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("research_contract.json"))
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--start", required=True)
    parser.add_argument("--end", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    payload = run_holdout(read_config(args.config), args.data_root, args.start, args.end)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, allow_nan=False))
    print(json.dumps({"admit_to_pine": payload["admit_to_pine"]}))


if __name__ == "__main__":
    main()
