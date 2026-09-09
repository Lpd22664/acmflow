#!/usr/bin/env python3
"""Nested chronological optimization for the downside-drive supply zone."""

from __future__ import annotations

import argparse
import itertools
import json
from pathlib import Path
from typing import Any

import pandas as pd

from downside_drive_zones import detect_zones
from zone_events import (
    DEFAULT_CONFIG,
    build_event_frame,
    contract_from_config,
    load_symbol,
    read_config,
)


TOUCH_OUTCOMES = {"target", "stop", "time", "roll_time"}


def select_training_candidate(candidates: pd.DataFrame, minimum_touches: int) -> str:
    eligible = candidates[
        (candidates["touches"] >= minimum_touches)
        & candidates["stress_mean_net_r"].notna()
    ].copy()
    if eligible.empty:
        raise ValueError("No candidate satisfies the training touch floor")
    eligible = eligible.sort_values(
        ["stress_mean_net_r", "touches", "candidate"],
        ascending=[False, False, True],
    )
    return str(eligible.iloc[0]["candidate"])


def _candidate_id(parameters: dict[str, Any]) -> str:
    return (
        f"w{parameters['zone_width_atr']}_m{parameters['max_width_points']}_"
        f"e{parameters['entry_penetration_fraction']}_t{parameters['target_r']}_"
        f"s{parameters['stop_buffer_ticks']}_h{parameters['max_horizon_bars']}"
    )


def parameter_grid(config: dict[str, Any]) -> list[dict[str, Any]]:
    grid = config["downside_drive_optimization"]
    keys = [
        "zone_width_atr",
        "max_width_points",
        "entry_penetration_fraction",
        "target_r",
        "stop_buffer_ticks",
        "max_horizon_bars",
    ]
    return [
        dict(zip(keys, values, strict=True))
        for values in itertools.product(*(grid[key] for key in keys))
    ]


def _scored_events(
    events: pd.DataFrame,
    point_value: float,
    baseline_slippage: float,
    stress_slippage: float,
    tick_size: float,
) -> pd.DataFrame:
    touched = events[events["outcome"].isin(TOUCH_OUTCOMES)].copy()
    if touched.empty:
        return touched
    touched["year"] = pd.to_datetime(touched["creation_ts"], utc=True).dt.year
    exit_year = pd.to_datetime(touched["exit_ts"], utc=True).dt.year
    touched = touched[touched["year"] == exit_year].copy()
    extra_cost = 2.0 * (stress_slippage - baseline_slippage) * tick_size * point_value
    touched["stress_net_usd"] = touched["net_usd"] - extra_cost
    touched["risk_usd"] = (touched["entry"] - touched["stop"]).abs() * point_value
    touched["net_r"] = touched["net_usd"] / touched["risk_usd"]
    touched["stress_net_r"] = touched["stress_net_usd"] / touched["risk_usd"]
    return touched


def _summary(events: pd.DataFrame) -> dict[str, Any]:
    if events.empty:
        return {
            "touches": 0,
            "target_rate": 0.0,
            "mean_net_usd": None,
            "stress_mean_net_usd": None,
            "mean_net_r": None,
            "stress_mean_net_r": None,
        }
    return {
        "touches": int(len(events)),
        "target_rate": float((events["outcome"] == "target").mean()),
        "mean_net_usd": float(events["net_usd"].mean()),
        "stress_mean_net_usd": float(events["stress_net_usd"].mean()),
        "mean_net_r": float(events["net_r"].mean()),
        "stress_mean_net_r": float(events["stress_net_r"].mean()),
    }


def build_candidate_events(
    config: dict[str, Any], symbols: list[str]
) -> tuple[dict[str, dict[str, pd.DataFrame]], dict[str, dict[str, Any]]]:
    window = config["splits"]["development"]
    execution = config["execution"]
    candidates = parameter_grid(config)
    parameters_by_id = {_candidate_id(item): item for item in candidates}
    events_by_symbol: dict[str, dict[str, pd.DataFrame]] = {}

    for symbol in symbols:
        bars = load_symbol(Path(config["data_root"]), symbol, window["start"], window["end"])
        contract = contract_from_config(config, symbol)
        symbol_events: dict[str, pd.DataFrame] = {}
        zone_cache: dict[tuple[float, float], list] = {}
        for number, parameters in enumerate(candidates, start=1):
            zone_key = (
                float(parameters["zone_width_atr"]),
                float(parameters["max_width_points"]),
            )
            if zone_key not in zone_cache:
                detector = config["downside_drive_zone_detector"].copy()
                detector.update(
                    {
                        "zone_width_atr": zone_key[0],
                        "max_width_points": zone_key[1],
                    }
                )
                zone_cache[zone_key] = detect_zones(bars, symbol, detector)
            evaluation = {
                "max_horizon_bars": int(parameters["max_horizon_bars"]),
                "target_r": float(parameters["target_r"]),
                "stop_buffer_ticks": float(parameters["stop_buffer_ticks"]),
            }
            events = build_event_frame(
                bars,
                zone_cache[zone_key],
                contract,
                evaluation,
                "development",
                entry_penetration_fraction=float(
                    parameters["entry_penetration_fraction"]
                ),
            )
            symbol_events[_candidate_id(parameters)] = _scored_events(
                events,
                contract.point_value,
                float(execution["baseline_slippage_ticks_per_side"]),
                float(execution["stress_slippage_ticks_per_side"]),
                contract.tick_size,
            )
            if number % 24 == 0:
                print(f"{symbol}: evaluated {number}/{len(candidates)} candidates", flush=True)
        events_by_symbol[symbol] = symbol_events
    return events_by_symbol, parameters_by_id


def run_nested(config: dict[str, Any]) -> dict[str, Any]:
    symbols = ["NQ.c.0", "MNQ.c.0"]
    events_by_symbol, parameters_by_id = build_candidate_events(config, symbols)
    optimization = config["downside_drive_optimization"]
    validation_years = [int(year) for year in optimization["validation_years"]]
    minimum_touches = int(optimization["minimum_combined_training_touches"])
    folds: list[dict[str, Any]] = []
    selected_validation: dict[str, list[pd.DataFrame]] = {symbol: [] for symbol in symbols}

    for validation_year in validation_years:
        training_rows: list[dict[str, Any]] = []
        for candidate in parameters_by_id:
            combined = pd.concat(
                [events_by_symbol[symbol][candidate] for symbol in symbols],
                ignore_index=True,
            )
            training = combined[combined["year"] < validation_year]
            summary = _summary(training)
            training_rows.append(
                {
                    "candidate": candidate,
                    "touches": summary["touches"],
                    "stress_mean_net_r": summary["stress_mean_net_r"],
                }
            )
        selected = select_training_candidate(pd.DataFrame(training_rows), minimum_touches)
        fold = {
            "validation_year": validation_year,
            "selected_candidate": selected,
            "parameters": parameters_by_id[selected],
            "symbols": {},
        }
        for symbol in symbols:
            validation = events_by_symbol[symbol][selected]
            validation = validation[validation["year"] == validation_year].copy()
            selected_validation[symbol].append(validation)
            fold["symbols"][symbol] = _summary(validation)
        folds.append(fold)
        print(
            f"validation {validation_year}: selected {selected}; "
            + ", ".join(
                f"{symbol} {fold['symbols'][symbol]['touches']} touches "
                f"{fold['symbols'][symbol]['stress_mean_net_r']:.3f}R"
                for symbol in symbols
            ),
            flush=True,
        )

    aggregate: dict[str, Any] = {}
    for symbol in symbols:
        combined = pd.concat(selected_validation[symbol], ignore_index=True)
        aggregate[symbol] = _summary(combined)
        yearly = []
        for year, year_events in combined.groupby("year", sort=True):
            row = {"year": int(year)}
            row.update(_summary(year_events))
            yearly.append(row)
        aggregate[symbol]["yearly"] = yearly

    all_training_rows: list[dict[str, Any]] = []
    for candidate in parameters_by_id:
        combined = pd.concat(
            [events_by_symbol[symbol][candidate] for symbol in symbols],
            ignore_index=True,
        )
        summary = _summary(combined)
        all_training_rows.append(
            {
                "candidate": candidate,
                "touches": summary["touches"],
                "stress_mean_net_r": summary["stress_mean_net_r"],
            }
        )
    final_candidate = select_training_candidate(
        pd.DataFrame(all_training_rows), minimum_touches
    )

    baseline_parameters = {
        "zone_width_atr": 0.1,
        "max_width_points": 30.0,
        "entry_penetration_fraction": 0.0,
        "target_r": 1.0,
        "stop_buffer_ticks": 1.0,
        "max_horizon_bars": 240,
    }
    baseline_id = _candidate_id(baseline_parameters)
    baseline_validation = {
        symbol: _summary(
            events_by_symbol[symbol][baseline_id][
                events_by_symbol[symbol][baseline_id]["year"].isin(validation_years)
            ]
        )
        for symbol in symbols
    }
    return {
        "historical_holdout_eligible": False,
        "selection_metric": "combined NQ/MNQ training stress mean net R",
        "folds": folds,
        "nested_validation": aggregate,
        "fixed_baseline_validation": baseline_validation,
        "development_selected_candidate": final_candidate,
        "development_selected_parameters": parameters_by_id[final_candidate],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    config = read_config(args.config)
    payload = run_nested(config)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
