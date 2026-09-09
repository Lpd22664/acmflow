"""Pure zone-construction helpers retained from early ACMFlow experiments.

These functions deliberately contain no data loading, external service, or
execution behaviour. They are exercised by the fixture-based test suite.
"""

from __future__ import annotations

import pandas as pd

from zone_events import ZoneCandidate


def zone_from_signal(
    bars: pd.DataFrame,
    symbol: str,
    session: str,
    row: pd.Series,
    direction: int,
) -> ZoneCandidate | None:
    """Create an opening-inventory zone only after its 09:44 ET observation."""
    creation_ts = pd.Timestamp(f"{session} 09:44", tz="America/New_York").tz_convert("UTC")
    creation_i = int(bars.index.get_indexer([creation_ts])[0])
    if creation_i < 0:
        return None
    if direction == -1:
        top, bottom = float(row["rejection_high"]), float(row["nq_on_high"])
    elif direction == 1:
        top, bottom = float(row["nq_on_low"]), float(row["rejection_low"])
    else:
        return None
    if not top > bottom:
        return None
    return ZoneCandidate(
        zone_id=f"{symbol}|opening_inventory_rejection|{direction}|{creation_ts.isoformat()}",
        family="opening_inventory_rejection",
        direction=direction,
        creation_i=creation_i,
        top=top,
        bottom=bottom,
        origin_i=creation_i,
    )


def gap_zone_from_row(
    bars: pd.DataFrame,
    symbol: str,
    session: str,
    row: pd.Series,
) -> ZoneCandidate | None:
    """Create an opening-gap excess zone only after its 09:39 ET observation."""
    creation_ts = pd.Timestamp(f"{session} 09:39", tz="America/New_York").tz_convert("UTC")
    creation_i = int(bars.index.get_indexer([creation_ts])[0])
    if creation_i < 0:
        return None
    if row["gap_direction"] == 1:
        direction = -1
        top = float(row["first10_high"])
        bottom = max(float(row["first10_open"]), float(row["first10_close"]))
    elif row["gap_direction"] == -1:
        direction = 1
        top = min(float(row["first10_open"]), float(row["first10_close"]))
        bottom = float(row["first10_low"])
    else:
        return None
    if not top > bottom:
        return None
    return ZoneCandidate(
        zone_id=f"{symbol}|opening_gap_excess|{direction}|{creation_ts.isoformat()}",
        family="opening_gap_excess",
        direction=direction,
        creation_i=creation_i,
        top=top,
        bottom=bottom,
        origin_i=creation_i,
    )


def compression_zone_from_breakout(
    bars: pd.DataFrame,
    symbol: str,
    session: str,
    breakout_i: int,
    row: pd.Series,
    direction: int,
    width_fraction: float,
) -> ZoneCandidate | None:
    """Construct a causal cross-market compression-release zone."""
    if direction not in (-1, 1) or not 0 < width_fraction < 1:
        return None
    width = float(row["nq_box_range"]) * width_fraction
    if direction == 1:
        top = float(row["nq_box_high"])
        bottom = top - width
    else:
        bottom = float(row["nq_box_low"])
        top = bottom + width
    if not top > bottom or not 0 <= breakout_i < len(bars):
        return None
    creation_ts = bars.index[breakout_i]
    return ZoneCandidate(
        zone_id=f"{symbol}|cross_market_compression_release|{direction}|{creation_ts.isoformat()}",
        family="cross_market_compression_release",
        direction=direction,
        creation_i=breakout_i,
        top=top,
        bottom=bottom,
        origin_i=breakout_i,
    )
