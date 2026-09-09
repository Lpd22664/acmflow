#!/usr/bin/env python3
"""Build causal ACMFlow reaction-zone events from local one-minute OHLCV data.

The simulated fills exist only to label zone quality after costs. This module
does not place orders and is not the TradingView indicator implementation.
"""

from __future__ import annotations

import argparse
import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import pandas as pd


HERE = Path(__file__).resolve().parent
DEFAULT_CONFIG = HERE / "research_contract.json"


@dataclass(frozen=True)
class ContractSpec:
    symbol: str
    tick_size: float
    point_value: float
    commission_round_turn: float
    slippage_ticks_per_side: float


@dataclass(frozen=True)
class ZoneCandidate:
    zone_id: str
    family: str
    direction: int
    creation_i: int
    top: float
    bottom: float
    origin_i: int | None = None


@dataclass(frozen=True)
class ZoneEvent:
    outcome: str
    touch_i: int | None
    exit_i: int | None
    entry: float
    stop: float
    target: float
    entry_fill: float
    exit_fill: float
    gross_points: float
    net_usd: float
    mfe_points: float
    mae_points: float
    penetration_fraction: float


def _empty_event(zone: ZoneCandidate, outcome: str, entry: float | None = None) -> ZoneEvent:
    if entry is None:
        entry = zone.top if zone.direction == 1 else zone.bottom
    return ZoneEvent(
        outcome=outcome,
        touch_i=None,
        exit_i=None,
        entry=entry,
        stop=math.nan,
        target=math.nan,
        entry_fill=math.nan,
        exit_fill=math.nan,
        gross_points=math.nan,
        net_usd=math.nan,
        mfe_points=math.nan,
        mae_points=math.nan,
        penetration_fraction=math.nan,
    )


def evaluate_zone(
    bars: pd.DataFrame,
    zone: ZoneCandidate,
    contract: ContractSpec,
    *,
    max_horizon_bars: int,
    target_r: float = 1.0,
    stop_buffer_ticks: float = 1.0,
    entry_penetration_fraction: float = 0.0,
) -> ZoneEvent:
    """Label the first post-creation touch using deliberately adverse ordering.

    A zone becomes eligible on the bar after it is created. A stop is credited
    before a target whenever both occur in one bar. A target on the first-touch
    bar is ignored because its high/low may have occurred before the entry.
    """

    if zone.direction not in (-1, 1):
        raise ValueError("zone.direction must be -1 or 1")
    if not zone.top > zone.bottom:
        raise ValueError("zone.top must be greater than zone.bottom")
    if not 0 <= zone.creation_i < len(bars):
        raise IndexError("zone.creation_i is outside bars")
    if max_horizon_bars < 1:
        raise ValueError("max_horizon_bars must be positive")
    if not 0 <= entry_penetration_fraction <= 1:
        raise ValueError("entry_penetration_fraction must be between 0 and 1")

    high = bars["high"].to_numpy(float)
    low = bars["low"].to_numpy(float)
    close = bars["close"].to_numpy(float)
    zone_width = zone.top - zone.bottom
    entry = (
        zone.top - zone_width * entry_penetration_fraction
        if zone.direction == 1
        else zone.bottom + zone_width * entry_penetration_fraction
    )
    stop = (
        zone.bottom - contract.tick_size * stop_buffer_ticks
        if zone.direction == 1
        else zone.top + contract.tick_size * stop_buffer_ticks
    )
    risk = abs(entry - stop)
    target = entry + zone.direction * risk * target_r
    horizon_end_i = min(len(bars) - 1, zone.creation_i + max_horizon_bars)
    last_i = horizon_end_i
    roll_truncated = False
    if "roll_end_i" in bars.columns:
        roll_end_i = int(bars["roll_end_i"].iat[zone.creation_i])
        roll_truncated = roll_end_i < last_i
        last_i = min(last_i, roll_end_i)
        if last_i <= zone.creation_i:
            return _empty_event(zone, "roll_expired", entry)
    elif "instrument_id" in bars.columns:
        creation_contract = bars["instrument_id"].iat[zone.creation_i]
        for i in range(zone.creation_i + 1, last_i + 1):
            if bars["instrument_id"].iat[i] != creation_contract:
                last_i = i - 1
                roll_truncated = True
                break
        if last_i <= zone.creation_i:
            return _empty_event(zone, "roll_expired", entry)
    touch_i: int | None = None

    for i in range(zone.creation_i + 1, last_i + 1):
        overlaps = (
            low[i] <= entry and high[i] >= zone.bottom
            if zone.direction == 1
            else high[i] >= entry and low[i] <= zone.top
        )
        if overlaps:
            touch_i = i
            break

        passed_distal = low[i] <= stop if zone.direction == 1 else high[i] >= stop
        if passed_distal:
            return _empty_event(zone, "invalidated_untouched", entry)

    if touch_i is None:
        return _empty_event(
            zone, "roll_expired" if roll_truncated else "untouched", entry
        )

    exit_i = last_i
    exit_price = float(close[last_i])
    outcome = "roll_time" if roll_truncated else "time"
    path_high = entry
    path_low = entry

    for i in range(touch_i, last_i + 1):
        stop_hit = low[i] <= stop if zone.direction == 1 else high[i] >= stop
        if i == touch_i:
            # The favourable extreme may have printed before price reached the
            # zone, while the adverse extreme can conservatively follow entry.
            if zone.direction == 1:
                path_low = min(path_low, low[i])
            else:
                path_high = max(path_high, high[i])
        elif stop_hit:
            # Stop-first also applies to excursion labels: the favourable
            # extreme on an ambiguous bar may have printed after the stop.
            if zone.direction == 1:
                path_low = min(path_low, low[i])
            else:
                path_high = max(path_high, high[i])
        else:
            path_high = max(path_high, high[i])
            path_low = min(path_low, low[i])
        if stop_hit:
            exit_i = i
            exit_price = stop
            outcome = "stop"
            break

        target_hit = high[i] >= target if zone.direction == 1 else low[i] <= target
        if i > touch_i and target_hit:
            exit_i = i
            exit_price = target
            outcome = "target"
            break

    slippage_points = contract.tick_size * contract.slippage_ticks_per_side
    entry_fill = entry + zone.direction * slippage_points
    exit_fill = exit_price - zone.direction * slippage_points
    gross_points = zone.direction * (exit_fill - entry_fill)
    net_usd = gross_points * contract.point_value - contract.commission_round_turn
    mfe = path_high - entry if zone.direction == 1 else entry - path_low
    mae = entry - path_low if zone.direction == 1 else path_high - entry
    penetration = mae / zone_width if zone_width else math.nan

    return ZoneEvent(
        outcome=outcome,
        touch_i=touch_i,
        exit_i=exit_i,
        entry=entry,
        stop=stop,
        target=target,
        entry_fill=entry_fill,
        exit_fill=exit_fill,
        gross_points=gross_points,
        net_usd=net_usd,
        mfe_points=max(0.0, mfe),
        mae_points=max(0.0, mae),
        penetration_fraction=max(0.0, penetration),
    )


def add_causal_features(bars: pd.DataFrame, atr_length: int, lookback: int) -> pd.DataFrame:
    out = bars.copy().sort_index()
    prev_close = out["close"].shift(1)
    true_range = pd.concat(
        [
            out["high"] - out["low"],
            (out["high"] - prev_close).abs(),
            (out["low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    if "instrument_id" in out.columns:
        out["true_range"] = true_range
        grouped = out.groupby("instrument_id", sort=False)
        out["atr"] = grouped["true_range"].transform(
            lambda values: values.rolling(atr_length, min_periods=atr_length).mean()
        )
        out["prior_high"] = grouped["high"].transform(
            lambda values: values.shift(1).rolling(lookback, min_periods=lookback).max()
        )
        out["prior_low"] = grouped["low"].transform(
            lambda values: values.shift(1).rolling(lookback, min_periods=lookback).min()
        )
        out.drop(columns="true_range", inplace=True)
    else:
        out["atr"] = true_range.rolling(atr_length, min_periods=atr_length).mean()
        out["prior_high"] = out["high"].shift(1).rolling(lookback, min_periods=lookback).max()
        out["prior_low"] = out["low"].shift(1).rolling(lookback, min_periods=lookback).min()
    return out


def detect_candidate_zones(
    bars: pd.DataFrame,
    symbol: str,
    detector: dict[str, Any],
) -> list[ZoneCandidate]:
    """Generate two causal, price-action-first zone families.

    Families are deliberately hypotheses, not assumed edges:
    displacement_origin and failed_auction. Both are created only after the
    confirming bar closes and are first eligible on the following bar.
    """

    atr_length = int(detector["atr_length"])
    lookback = int(detector["structure_lookback"])
    data = add_causal_features(bars, atr_length, lookback)
    open_ = data["open"].to_numpy(float)
    high = data["high"].to_numpy(float)
    low = data["low"].to_numpy(float)
    close = data["close"].to_numpy(float)
    atr = data["atr"].to_numpy(float)
    prior_high = data["prior_high"].to_numpy(float)
    prior_low = data["prior_low"].to_numpy(float)
    timestamps = data.index
    zones: list[ZoneCandidate] = []

    min_body_atr = float(detector["displacement_min_body_atr"])
    close_extreme = float(detector["displacement_close_extreme_fraction"])
    origin_lookback = int(detector["origin_lookback_bars"])
    max_width_atr = float(detector["max_zone_width_atr"])
    min_wick_atr = float(detector["failed_auction_min_wick_atr"])

    def append_zone(family: str, direction: int, creation_i: int, top: float, bottom: float, origin_i: int) -> None:
        width = top - bottom
        if width <= 0 or width > atr[creation_i] * max_width_atr:
            return
        stamp = timestamps[creation_i].isoformat()
        zones.append(
            ZoneCandidate(
                zone_id=f"{symbol}|{family}|{direction}|{stamp}",
                family=family,
                direction=direction,
                creation_i=creation_i,
                top=float(top),
                bottom=float(bottom),
                origin_i=origin_i,
            )
        )

    for i in range(max(atr_length, lookback), len(data)):
        if not math.isfinite(atr[i]) or atr[i] <= 0:
            continue
        candle_range = high[i] - low[i]
        if candle_range <= 0:
            continue
        body = abs(close[i] - open_[i])
        close_location = (close[i] - low[i]) / candle_range

        bull_displacement = (
            close[i] > open_[i]
            and body >= atr[i] * min_body_atr
            and close[i] > prior_high[i]
            and close_location >= close_extreme
        )
        bear_displacement = (
            close[i] < open_[i]
            and body >= atr[i] * min_body_atr
            and close[i] < prior_low[i]
            and close_location <= 1.0 - close_extreme
        )
        if bull_displacement:
            for j in range(i - 1, max(-1, i - origin_lookback - 1), -1):
                if close[j] < open_[j]:
                    append_zone("displacement_origin", 1, i, max(open_[j], close[j]), low[j], j)
                    break
        if bear_displacement:
            for j in range(i - 1, max(-1, i - origin_lookback - 1), -1):
                if close[j] > open_[j]:
                    append_zone("displacement_origin", -1, i, high[j], min(open_[j], close[j]), j)
                    break

        lower_wick = min(open_[i], close[i]) - low[i]
        upper_wick = high[i] - max(open_[i], close[i])
        if low[i] < prior_low[i] and close[i] > prior_low[i] and lower_wick >= atr[i] * min_wick_atr:
            append_zone("failed_auction", 1, i, prior_low[i], low[i], i)
        if high[i] > prior_high[i] and close[i] < prior_high[i] and upper_wick >= atr[i] * min_wick_atr:
            append_zone("failed_auction", -1, i, high[i], prior_high[i], i)

    return zones


def load_symbol(data_root: Path, symbol: str, start: str, end: str) -> pd.DataFrame:
    frames: list[pd.DataFrame] = []
    start_ts = pd.Timestamp(start, tz="UTC")
    end_ts = pd.Timestamp(end, tz="UTC")
    for path in sorted((data_root / "parquet").glob("*.parquet")):
        frame = pd.read_parquet(
            path,
            columns=["open", "high", "low", "close", "volume", "symbol", "instrument_id"],
        )
        frame.index = pd.to_datetime(frame.index, utc=True)
        frame = frame[(frame["symbol"] == symbol) & (frame.index >= start_ts) & (frame.index < end_ts)]
        if not frame.empty:
            frames.append(frame)
    if not frames:
        raise FileNotFoundError(f"No {symbol} rows found under {data_root} for {start} to {end}")
    out = pd.concat(frames).sort_index().loc[lambda x: ~x.index.duplicated(keep="last")].copy()
    contract_run = out["instrument_id"].ne(out["instrument_id"].shift()).cumsum()
    positions = pd.Series(range(len(out)), index=out.index)
    out["roll_end_i"] = positions.groupby(contract_run).transform("max").astype(int)
    return out


def _session_name(ts: pd.Timestamp) -> str:
    ny = ts.tz_convert("America/New_York")
    minutes = ny.hour * 60 + ny.minute
    return "RTH" if 9 * 60 + 30 <= minutes < 16 * 60 else "ETH"


def build_event_frame(
    bars: pd.DataFrame,
    zones: list[ZoneCandidate],
    contract: ContractSpec,
    evaluation: dict[str, Any],
    split_name: str,
    entry_penetration_fraction: float = 0.0,
) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    horizon = int(evaluation["max_horizon_bars"])
    target_r = float(evaluation["target_r"])
    stop_buffer = float(evaluation["stop_buffer_ticks"])
    for zone in zones:
        event = evaluate_zone(
            bars,
            zone,
            contract,
            max_horizon_bars=horizon,
            target_r=target_r,
            stop_buffer_ticks=stop_buffer,
            entry_penetration_fraction=entry_penetration_fraction,
        )
        creation_ts = bars.index[zone.creation_i]
        row: dict[str, Any] = {
            "zone_id": zone.zone_id,
            "symbol": contract.symbol,
            "split": split_name,
            "family": zone.family,
            "direction": "long" if zone.direction == 1 else "short",
            "creation_ts": creation_ts,
            "eligible_ts": bars.index[zone.creation_i + 1] if zone.creation_i + 1 < len(bars) else pd.NaT,
            "origin_ts": bars.index[zone.origin_i] if zone.origin_i is not None else pd.NaT,
            "session": _session_name(creation_ts),
            "top": zone.top,
            "bottom": zone.bottom,
            "width_points": zone.top - zone.bottom,
            "touch_ts": bars.index[event.touch_i] if event.touch_i is not None else pd.NaT,
            "exit_ts": bars.index[event.exit_i] if event.exit_i is not None else pd.NaT,
            "age_to_touch_bars": event.touch_i - zone.creation_i if event.touch_i is not None else math.nan,
        }
        row.update(asdict(event))
        row.pop("touch_i")
        row.pop("exit_i")
        rows.append(row)
    return pd.DataFrame(rows)


def summarize(events: pd.DataFrame, contract: ContractSpec, version: str) -> dict[str, Any]:
    touched = events[events["outcome"].isin(["target", "stop", "time", "roll_time"])]
    outcomes = events["outcome"].value_counts().to_dict()
    return {
        "research_contract_version": version,
        "symbol": contract.symbol,
        "zones": int(len(events)),
        "touched_zones": int(len(touched)),
        "touch_rate": float(len(touched) / len(events)) if len(events) else 0.0,
        "outcomes": {str(k): int(v) for k, v in outcomes.items()},
        "mean_net_usd_per_touch": float(touched["net_usd"].mean()) if len(touched) else math.nan,
        "median_net_usd_per_touch": float(touched["net_usd"].median()) if len(touched) else math.nan,
        "contract": asdict(contract),
        "same_bar_policy": "stop_first; no target credit on first-touch bar",
    }


def read_config(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text())


def contract_from_config(config: dict[str, Any], symbol: str) -> ContractSpec:
    values = config["contracts"][symbol]
    return ContractSpec(
        symbol=symbol,
        tick_size=float(values["tick_size"]),
        point_value=float(values["point_value"]),
        commission_round_turn=float(values["commission_round_turn"]),
        slippage_ticks_per_side=float(config["execution"]["baseline_slippage_ticks_per_side"]),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--symbol", choices=["NQ.c.0", "MNQ.c.0"], required=True)
    parser.add_argument("--split", choices=["development", "holdout"], default="development")
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()

    config = read_config(args.config)
    window = config["splits"][args.split]
    contract = contract_from_config(config, args.symbol)
    bars = load_symbol(Path(config["data_root"]), args.symbol, window["start"], window["end"])
    zones = detect_candidate_zones(bars, args.symbol, config["detector"])
    events = build_event_frame(bars, zones, contract, config["evaluation"], args.split)
    summary = summarize(events, contract, config["research_contract_version"])
    summary.update(
        {
            "source_rows": int(len(bars)),
            "source_start": bars.index.min().isoformat(),
            "source_end": bars.index.max().isoformat(),
            "split": args.split,
        }
    )

    args.output_dir.mkdir(parents=True, exist_ok=True)
    stem = args.symbol.replace(".", "_")
    events.to_parquet(args.output_dir / f"{stem}_zone_events.parquet", index=False)
    (args.output_dir / f"{stem}_summary.json").write_text(json.dumps(summary, indent=2, allow_nan=True))
    print(json.dumps(summary, indent=2, allow_nan=True))


if __name__ == "__main__":
    main()
