#!/usr/bin/env python3
"""Benchmark downside-drive pullback supply zones."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from benchmark_zones import summarize_trial
from zone_events import (
    DEFAULT_CONFIG,
    ZoneCandidate,
    build_event_frame,
    contract_from_config,
    load_symbol,
    read_config,
)


FAMILY = "downside_drive_pullback_supply"


def zone_from_drive(
    bars: pd.DataFrame,
    symbol: str,
    creation_i: int,
    close_1100: float,
    width: float,
) -> ZoneCandidate | None:
    if not 0 <= creation_i < len(bars) or not width > 0:
        return None
    creation_ts = bars.index[creation_i]
    return ZoneCandidate(
        zone_id=f"{symbol}|{FAMILY}|-1|{creation_ts.isoformat()}",
        family=FAMILY,
        direction=-1,
        creation_i=creation_i,
        top=close_1100 + width,
        bottom=close_1100,
        origin_i=creation_i,
    )


def _rth_frame(bars: pd.DataFrame) -> pd.DataFrame:
    out = bars[["open", "high", "low", "close", "instrument_id"]].copy()
    out.index = out.index.tz_convert("America/New_York")
    out = out.between_time("09:30", "16:00", inclusive="both")
    out["session"] = pd.Index(out.index.date).astype(str)
    return out


def _daily_atr(rth: pd.DataFrame, length: int) -> pd.Series:
    daily = rth.groupby("session").agg(
        high=("high", "max"),
        low=("low", "min"),
        close=("close", "last"),
        instrument_id=("instrument_id", "last"),
    )
    contract_run = daily["instrument_id"].ne(daily["instrument_id"].shift()).cumsum()
    previous_close = daily["close"].groupby(contract_run).shift(1)
    true_range = pd.concat(
        [
            daily["high"] - daily["low"],
            (daily["high"] - previous_close).abs(),
            (daily["low"] - previous_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return true_range.groupby(contract_run).transform(
        lambda values: values.rolling(length, min_periods=length).mean().shift(1)
    )


def detect_zones(
    bars: pd.DataFrame,
    symbol: str,
    parameters: dict[str, Any],
) -> list[ZoneCandidate]:
    rth = _rth_frame(bars)
    atr = _daily_atr(rth, int(parameters["daily_atr_length"]))
    zones: list[ZoneCandidate] = []

    for session, day in rth.groupby("session", sort=True):
        if session not in atr.index or pd.isna(atr.loc[session]):
            continue
        ts_0930 = pd.Timestamp(f"{session} 09:30", tz="America/New_York")
        ts_1100 = pd.Timestamp(f"{session} 11:00", tz="America/New_York")
        if ts_0930 not in day.index or ts_1100 not in day.index:
            continue
        through_1100 = day[day.index <= ts_1100]
        close_1100 = float(day.loc[ts_1100, "close"])
        move = close_1100 - float(day.loc[ts_0930, "open"])
        range_so_far = float(through_1100["high"].max() - through_1100["low"].min())
        if (
            move > float(parameters["move_threshold"])
            or range_so_far < float(parameters["range_threshold"])
        ):
            continue
        creation_ts = ts_1100.tz_convert("UTC")
        creation_i = int(bars.index.get_indexer([creation_ts])[0])
        if creation_i < 0:
            continue
        width = float(
            np.clip(
                float(atr.loc[session]) * float(parameters["zone_width_atr"]),
                float(parameters["min_width_points"]),
                float(parameters["max_width_points"]),
            )
        )
        zone = zone_from_drive(bars, symbol, creation_i, close_1100, width)
        if zone is not None:
            zones.append(zone)
    return zones


def run_benchmark(config: dict[str, Any], symbol: str) -> list[dict[str, Any]]:
    window = config["splits"]["development"]
    bars = load_symbol(Path(config["data_root"]), symbol, window["start"], window["end"])
    contract = contract_from_config(config, symbol)
    results: list[dict[str, Any]] = []

    for trial in config["downside_drive_zone_trials"]:
        parameters = config["downside_drive_zone_detector"].copy()
        parameters.update(trial["overrides"])
        zones = detect_zones(bars, symbol, parameters)
        events = build_event_frame(bars, zones, contract, config["evaluation"], "development")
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
                "family": FAMILY,
                "symbol": symbol,
                "zones": len(zones),
                "touch_rate": summary["touches"] / len(zones) if zones else 0.0,
                "overrides": trial["overrides"],
            }
        )
        summary["gate_pass"] = bool(
            summary["stress_mean_net_usd"] > 0
            and summary["positive_years"] >= 4
            and summary["min_year_touches"] >= 10
        )
        results.append(summary)
        print(
            f"{symbol} {trial['name']}: {len(zones)} zones, {summary['touches']} touches, "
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
        "historical_holdout_eligible": False,
        "trials": results,
    }
    (args.output_dir / f"{stem}_downside_drive_zone.json").write_text(
        json.dumps(payload, indent=2, allow_nan=True)
    )
    flat = [{key: value for key, value in row.items() if key != "yearly"} for row in results]
    pd.DataFrame(flat).to_csv(args.output_dir / f"{stem}_downside_drive_zone.csv", index=False)


if __name__ == "__main__":
    main()
