from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

import pandas as pd


RESEARCH_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RESEARCH_DIR))

from zone_events import ContractSpec, ZoneCandidate, evaluate_zone  # noqa: E402
from benchmark_zones import summarize_trial  # noqa: E402
from zone_helpers import (  # noqa: E402
    compression_zone_from_breakout,
    gap_zone_from_row,
    zone_from_signal,
)
from repeated_reaction_zones import zone_from_cluster  # noqa: E402
from downside_drive_zones import _daily_atr, zone_from_drive  # noqa: E402
from optimize_downside_drive import select_training_candidate  # noqa: E402
from validate_forward_holdout import holdout_symbols, non_overlapping_window  # noqa: E402


NQ = ContractSpec(
    symbol="NQ.c.0",
    tick_size=0.25,
    point_value=20.0,
    commission_round_turn=4.50,
    slippage_ticks_per_side=2.0,
)


def bars(rows: list[tuple[float, float, float, float]]) -> pd.DataFrame:
    return pd.DataFrame(
        rows,
        columns=["open", "high", "low", "close"],
        index=pd.date_range("2025-01-02 14:30", periods=len(rows), freq="1min", tz="UTC"),
    )


def demand_zone() -> ZoneCandidate:
    return ZoneCandidate(
        zone_id="test-demand",
        family="displacement_origin",
        direction=1,
        creation_i=0,
        top=100.00,
        bottom=99.50,
    )


class ZoneEvaluationTests(unittest.TestCase):
    def test_same_bar_target_and_stop_resolves_to_stop_after_costs(self) -> None:
        data = bars(
            [
                (101.00, 101.25, 99.75, 100.75),
                (100.50, 101.00, 99.00, 100.25),
            ]
        )

        event = evaluate_zone(data, demand_zone(), NQ, max_horizon_bars=1)

        self.assertEqual(event.outcome, "stop")
        self.assertEqual(event.touch_i, 1)
        self.assertEqual(event.exit_i, 1)
        self.assertAlmostEqual(event.entry_fill, 100.50)
        self.assertAlmostEqual(event.exit_fill, 98.75)
        self.assertAlmostEqual(event.net_usd, -39.50)

    def test_favourable_target_is_not_credited_on_first_touch_bar(self) -> None:
        data = bars(
            [
                (101.00, 101.25, 100.50, 100.75),
                (100.60, 101.00, 99.80, 100.40),
                (100.40, 101.00, 100.10, 100.80),
            ]
        )

        event = evaluate_zone(data, demand_zone(), NQ, max_horizon_bars=2)

        self.assertEqual(event.outcome, "target")
        self.assertEqual(event.touch_i, 1)
        self.assertEqual(event.exit_i, 2)

    def test_zone_is_not_eligible_on_its_creation_bar(self) -> None:
        data = bars(
            [
                (100.50, 100.75, 99.75, 100.25),
                (101.00, 101.25, 100.50, 101.00),
            ]
        )

        event = evaluate_zone(data, demand_zone(), NQ, max_horizon_bars=1)

        self.assertEqual(event.outcome, "untouched")
        self.assertIsNone(event.touch_i)

    def test_deeper_entry_waits_for_configured_penetration(self) -> None:
        data = bars(
            [
                (101.00, 101.25, 100.50, 100.75),
                (100.60, 100.80, 99.80, 100.40),
                (100.00, 100.20, 99.70, 100.00),
            ]
        )

        event = evaluate_zone(
            data,
            demand_zone(),
            NQ,
            max_horizon_bars=2,
            entry_penetration_fraction=0.5,
        )

        self.assertAlmostEqual(event.entry, 99.75)
        self.assertEqual(event.touch_i, 2)

    def test_first_touch_bar_does_not_inflate_favourable_excursion(self) -> None:
        data = bars(
            [
                (101.00, 101.25, 100.50, 100.75),
                (100.60, 102.00, 99.80, 100.40),
                (100.10, 100.20, 99.90, 100.10),
            ]
        )

        event = evaluate_zone(data, demand_zone(), NQ, max_horizon_bars=2, target_r=10.0)

        self.assertEqual(event.outcome, "time")
        self.assertAlmostEqual(event.mfe_points, 0.20)

    def test_zone_expires_before_front_contract_roll(self) -> None:
        data = bars(
            [
                (101.00, 101.25, 100.50, 100.75),
                (100.50, 101.00, 99.00, 100.25),
            ]
        )
        data["instrument_id"] = [111, 222]

        event = evaluate_zone(data, demand_zone(), NQ, max_horizon_bars=1)

        self.assertEqual(event.outcome, "roll_expired")
        self.assertIsNone(event.touch_i)

    def test_later_ambiguous_bar_does_not_credit_favourable_excursion(self) -> None:
        data = bars(
            [
                (101.00, 101.25, 100.50, 100.75),
                (100.40, 100.50, 99.80, 100.10),
                (100.10, 101.00, 99.00, 100.20),
            ]
        )

        event = evaluate_zone(data, demand_zone(), NQ, max_horizon_bars=2)

        self.assertEqual(event.outcome, "stop")
        self.assertEqual(event.exit_i, 2)
        self.assertAlmostEqual(event.mfe_points, 0.0)


class BenchmarkSummaryTests(unittest.TestCase):
    def test_empty_trial_returns_zero_counts(self) -> None:
        summary = summarize_trial(
            pd.DataFrame(), NQ, stress_slippage_ticks_per_side=4.0
        )

        self.assertEqual(summary["touches"], 0)
        self.assertEqual(summary["positive_years"], 0)
        self.assertEqual(summary["yearly"], [])
        json.dumps(summary, allow_nan=False)

    def test_summary_counts_years_and_applies_stress_slippage(self) -> None:
        events = pd.DataFrame(
            {
                "creation_ts": pd.to_datetime(
                    ["2020-01-02", "2020-02-03", "2021-01-04"], utc=True
                ),
                "outcome": ["target", "stop", "target"],
                "net_usd": [30.0, -10.0, 20.0],
            }
        )

        summary = summarize_trial(events, NQ, stress_slippage_ticks_per_side=4.0)

        self.assertEqual(summary["touches"], 3)
        self.assertAlmostEqual(summary["target_rate"], 2 / 3)
        self.assertAlmostEqual(summary["mean_net_usd"], 40 / 3)
        self.assertAlmostEqual(summary["stress_mean_net_usd"], -20 / 3)
        self.assertEqual(summary["positive_years"], 2)


class OpeningInventoryZoneTests(unittest.TestCase):
    def test_upward_inventory_rejection_creates_supply_interval_after_0944(self) -> None:
        index = pd.date_range("2024-01-02 14:30", periods=15, freq="1min", tz="UTC")
        data = pd.DataFrame(
            {"open": 100.0, "high": 100.5, "low": 99.5, "close": 100.0},
            index=index,
        )
        row = pd.Series({"nq_on_high": 101.0, "rejection_high": 102.0})

        zone = zone_from_signal(data, "NQ.c.0", "2024-01-02", row, direction=-1)

        self.assertIsNotNone(zone)
        self.assertEqual(zone.family, "opening_inventory_rejection")
        self.assertEqual(zone.direction, -1)
        self.assertEqual(zone.creation_i, 14)
        self.assertAlmostEqual(zone.top, 102.0)
        self.assertAlmostEqual(zone.bottom, 101.0)

    def test_positive_opening_gap_rejection_creates_supply_zone_after_0939(self) -> None:
        index = pd.date_range("2024-01-02 14:30", periods=10, freq="1min", tz="UTC")
        data = pd.DataFrame(
            {"open": 102.0, "high": 103.0, "low": 101.5, "close": 102.5},
            index=index,
        )
        row = pd.Series(
            {
                "gap_direction": 1,
                "first10_high": 105.0,
                "first10_open": 102.0,
                "first10_close": 102.5,
            }
        )

        zone = gap_zone_from_row(data, "NQ.c.0", "2024-01-02", row)

        self.assertIsNotNone(zone)
        self.assertEqual(zone.family, "opening_gap_excess")
        self.assertEqual(zone.direction, -1)
        self.assertEqual(zone.creation_i, 9)
        self.assertAlmostEqual(zone.top, 105.0)
        self.assertAlmostEqual(zone.bottom, 102.5)


class CrossMarketZoneTests(unittest.TestCase):
    def test_bullish_compression_breakout_creates_demand_at_box_high(self) -> None:
        data = bars(
            [
                (99.0, 100.0, 98.0, 99.5),
                (99.5, 100.5, 99.0, 100.0),
                (100.0, 102.0, 99.8, 101.5),
            ]
        )
        row = pd.Series({"nq_box_high": 100.0, "nq_box_low": 90.0, "nq_box_range": 10.0})

        zone = compression_zone_from_breakout(
            data,
            "NQ.c.0",
            "2025-01-02",
            breakout_i=2,
            row=row,
            direction=1,
            width_fraction=0.1,
        )

        self.assertEqual(zone.family, "cross_market_compression_release")
        self.assertEqual(zone.direction, 1)
        self.assertEqual(zone.creation_i, 2)
        self.assertAlmostEqual(zone.top, 100.0)
        self.assertAlmostEqual(zone.bottom, 99.0)


class RepeatedReactionZoneTests(unittest.TestCase):
    def test_confirmed_low_cluster_creates_demand_only_at_response_end(self) -> None:
        data = bars([(100.0, 101.0, 99.0, 100.0)] * 30)

        zone = zone_from_cluster(
            data,
            "NQ.c.0",
            direction=1,
            creation_i=25,
            pivot_prices=[99.0, 99.2],
            atr=2.0,
            width_atr=0.2,
        )

        self.assertIsNotNone(zone)
        self.assertEqual(zone.family, "repeated_reaction_memory")
        self.assertEqual(zone.direction, 1)
        self.assertEqual(zone.creation_i, 25)
        self.assertAlmostEqual(zone.bottom, 99.1)
        self.assertAlmostEqual(zone.top, 99.5)


class DownsideDriveZoneTests(unittest.TestCase):
    def test_daily_atr_restarts_after_contract_roll(self) -> None:
        sessions = pd.date_range("2024-01-02", periods=6, freq="D")
        rth = pd.DataFrame(
            {
                "session": sessions.strftime("%Y-%m-%d"),
                "high": [11.0, 12.0, 13.0, 21.0, 22.0, 23.0],
                "low": [9.0, 10.0, 11.0, 19.0, 20.0, 21.0],
                "close": [10.0, 11.0, 12.0, 20.0, 21.0, 22.0],
                "instrument_id": [1, 1, 1, 2, 2, 2],
            }
        )

        atr = _daily_atr(rth, length=2)

        self.assertTrue(pd.isna(atr.iloc[3]))
        self.assertTrue(pd.isna(atr.iloc[4]))
        self.assertAlmostEqual(atr.iloc[5], 2.0)

    def test_confirmed_1100_close_creates_supply_pullback_band(self) -> None:
        data = bars([(100.0, 101.0, 99.0, 100.0)] * 30)

        zone = zone_from_drive(data, "NQ.c.0", creation_i=20, close_1100=100.0, width=12.0)

        self.assertIsNotNone(zone)
        self.assertEqual(zone.family, "downside_drive_pullback_supply")
        self.assertEqual(zone.direction, -1)
        self.assertEqual(zone.creation_i, 20)
        self.assertAlmostEqual(zone.bottom, 100.0)
        self.assertAlmostEqual(zone.top, 112.0)

    def test_nested_selector_uses_training_stress_score_and_touch_floor(self) -> None:
        candidates = pd.DataFrame(
            {
                "candidate": ["too_sparse", "stable", "weaker"],
                "touches": [39, 80, 90],
                "stress_mean_net_r": [0.50, 0.20, 0.10],
            }
        )

        selected = select_training_candidate(candidates, minimum_touches=40)

        self.assertEqual(selected, "stable")

    def test_holdout_window_cannot_overlap_researched_history(self) -> None:
        self.assertTrue(non_overlapping_window("2015-01-01", "2020-01-01"))
        self.assertTrue(non_overlapping_window("2026-06-17", "2027-01-01"))
        self.assertFalse(non_overlapping_window("2024-01-01", "2025-01-01"))

    def test_historical_holdout_does_not_require_prelaunch_mnq(self) -> None:
        self.assertEqual(
            holdout_symbols("2015-01-01", "2020-01-01"),
            ("NQ.c.0",),
        )
        self.assertEqual(
            holdout_symbols("2026-06-17", "2027-01-01"),
            ("NQ.c.0", "MNQ.c.0"),
        )


if __name__ == "__main__":
    unittest.main()
