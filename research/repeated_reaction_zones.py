#!/usr/bin/env python3
"""Benchmark causal repeated-reaction memory zones."""

from __future__ import annotations

import argparse
import json
import math
import statistics
from collections import deque
from dataclasses import dataclass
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


FAMILY = "repeated_reaction_memory"


@dataclass(frozen=True)
class Reaction:
    direction: int
    origin_i: int
    confirmation_i: int
    price: float
    atr: float
    contract_run: int


def zone_from_cluster(
    bars: pd.DataFrame,
    symbol: str,
    direction: int,
    creation_i: int,
    pivot_prices: list[float],
    atr: float,
    width_atr: float,
) -> ZoneCandidate | None:
    if (
        direction not in (-1, 1)
        or not pivot_prices
        or not 0 <= creation_i < len(bars)
        or not atr > 0
        or not width_atr > 0
    ):
        return None
    centre = float(statistics.median(pivot_prices))
    width = atr * width_atr
    if direction == 1:
        top, bottom = centre + width, centre
    else:
        top, bottom = centre, centre - width
    creation_ts = bars.index[creation_i]
    return ZoneCandidate(
        zone_id=f"{symbol}|{FAMILY}|{direction}|{creation_ts.isoformat()}",
        family=FAMILY,
        direction=direction,
        creation_i=creation_i,
        top=top,
        bottom=bottom,
        origin_i=creation_i,
    )


def _atr_by_contract(bars: pd.DataFrame, length: int, contract_runs: pd.Series) -> pd.Series:
    previous_close = bars["close"].groupby(contract_runs).shift(1)
    true_range = pd.concat(
        [
            bars["high"] - bars["low"],
            (bars["high"] - previous_close).abs(),
            (bars["low"] - previous_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return true_range.groupby(contract_runs).transform(
        lambda values: values.rolling(length, min_periods=length).mean()
    )


def material_reactions(
    bars: pd.DataFrame, parameters: dict[str, Any]
) -> list[Reaction]:
    strength = int(parameters["pivot_strength"])
    horizon = int(parameters["response_horizon"])
    response_atr = float(parameters["response_atr"])
    contract_runs = bars["instrument_id"].ne(bars["instrument_id"].shift()).cumsum()
    atr = _atr_by_contract(bars, int(parameters["atr_length"]), contract_runs)
    ny_index = bars.index.tz_convert("America/New_York")
    minutes = ny_index.hour * 60 + ny_index.minute
    is_rth = (minutes >= 9 * 60 + 30) & (minutes < 16 * 60)
    reactions: list[Reaction] = []

    for run in contract_runs.drop_duplicates():
        positions = np.flatnonzero(contract_runs.to_numpy() == run)
        if len(positions) <= 2 * max(strength, horizon):
            continue
        start = int(positions[0])
        stop = int(positions[-1]) + 1
        run_low = bars["low"].iloc[start:stop]
        run_high = bars["high"].iloc[start:stop]
        window = 2 * strength + 1
        pivot_low = run_low.eq(run_low.rolling(window, center=True).min()).to_numpy()
        pivot_high = run_high.eq(run_high.rolling(window, center=True).max()).to_numpy()
        future_high = run_high.iloc[::-1].rolling(horizon).max().iloc[::-1].shift(-1)
        future_low = run_low.iloc[::-1].rolling(horizon).min().iloc[::-1].shift(-1)

        for local_i in np.flatnonzero(pivot_low | pivot_high):
            origin_i = start + int(local_i)
            confirmation_i = origin_i + max(strength, horizon)
            pivot_atr = float(atr.iat[origin_i])
            if (
                confirmation_i >= stop
                or not is_rth[origin_i]
                or not math.isfinite(pivot_atr)
                or pivot_atr <= 0
            ):
                continue
            if pivot_low[local_i]:
                excursion = float(future_high.iloc[local_i] - run_low.iloc[local_i])
                if excursion >= response_atr * pivot_atr:
                    reactions.append(
                        Reaction(1, origin_i, confirmation_i, float(run_low.iloc[local_i]), pivot_atr, int(run))
                    )
            if pivot_high[local_i]:
                excursion = float(run_high.iloc[local_i] - future_low.iloc[local_i])
                if excursion >= response_atr * pivot_atr:
                    reactions.append(
                        Reaction(-1, origin_i, confirmation_i, float(run_high.iloc[local_i]), pivot_atr, int(run))
                    )
    return sorted(reactions, key=lambda item: (item.confirmation_i, item.direction))


def detect_zones(
    bars: pd.DataFrame,
    symbol: str,
    parameters: dict[str, Any],
) -> list[ZoneCandidate]:
    history: dict[tuple[int, int], deque[Reaction]] = {}
    zones: list[ZoneCandidate] = []
    max_age = int(parameters["max_age_bars"])
    separation = int(parameters["min_separation_bars"])
    min_reactions = int(parameters["min_reactions"])
    tolerance_atr = float(parameters["cluster_tolerance_atr"])

    for reaction in material_reactions(bars, parameters):
        key = (reaction.contract_run, reaction.direction)
        prior = history.setdefault(key, deque())
        while prior and reaction.confirmation_i - prior[0].confirmation_i > max_age:
            prior.popleft()
        matches = [
            item
            for item in prior
            if item.confirmation_i < reaction.origin_i
            and reaction.origin_i - item.origin_i >= separation
            and abs(item.price - reaction.price) <= tolerance_atr * reaction.atr
        ]
        if len(matches) + 1 >= min_reactions:
            zone = zone_from_cluster(
                bars,
                symbol,
                reaction.direction,
                reaction.confirmation_i,
                [item.price for item in matches] + [reaction.price],
                reaction.atr,
                float(parameters["zone_width_atr"]),
            )
            if zone is not None:
                zones.append(zone)
        prior.append(reaction)
    return zones


def run_benchmark(config: dict[str, Any], symbol: str) -> list[dict[str, Any]]:
    window = config["splits"]["development"]
    bars = load_symbol(Path(config["data_root"]), symbol, window["start"], window["end"])
    contract = contract_from_config(config, symbol)
    results: list[dict[str, Any]] = []

    for trial in config["repeated_reaction_trials"]:
        parameters = config["repeated_reaction_detector"].copy()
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
            and summary["min_year_touches"] >= 200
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
    (args.output_dir / f"{stem}_repeated_reaction.json").write_text(
        json.dumps(payload, indent=2, allow_nan=True)
    )
    flat = [{key: value for key, value in row.items() if key != "yearly"} for row in results]
    pd.DataFrame(flat).to_csv(args.output_dir / f"{stem}_repeated_reaction.csv", index=False)


if __name__ == "__main__":
    main()
