from __future__ import annotations

import unittest
from dataclasses import dataclass
from pathlib import Path


PINE = Path(__file__).resolve().parents[2] / "ACMflow_v2_alpha.pine"


def detect_fvg(
    first_high: float,
    first_low: float,
    middle_open: float,
    middle_close: float,
    middle_high: float,
    middle_low: float,
    third_high: float,
    third_low: float,
    atr: float,
    minimum_atr: float,
    tick: float,
) -> tuple[int, float, float] | None:
    body = abs(middle_close - middle_open)
    candle_range = max(middle_high - middle_low, tick)
    displacement_quality = body >= atr * 0.60 and body / candle_range >= 0.60
    minimum_gap = max(tick * 2.0, atr * minimum_atr)
    if middle_close > middle_open and displacement_quality and third_low > first_high:
        return (1, third_low, first_high) if third_low - first_high >= minimum_gap else None
    if middle_close < middle_open and displacement_quality and third_high < first_low:
        return (-1, first_low, third_high) if first_low - third_high >= minimum_gap else None
    return None


@dataclass
class Gap:
    top: float
    bottom: float
    direction: int
    created_bar: int
    residual_top: float
    residual_bottom: float
    inverse: bool = False


def advance_gap(gap: Gap, bar: int, high: float, low: float, close: float, buffer: float) -> str:
    if bar <= gap.created_bar:
        return "unchanged"
    if gap.inverse:
        invalidated = close < gap.bottom - buffer if gap.direction == 1 else close > gap.top + buffer
        return "retired" if invalidated else "unchanged"
    converted = close < gap.bottom - buffer if gap.direction == 1 else close > gap.top + buffer
    if converted:
        gap.inverse = True
        gap.direction *= -1
        gap.residual_top = gap.top
        gap.residual_bottom = gap.bottom
        gap.created_bar = bar
        return "converted"
    if gap.direction == 1 and low < gap.residual_top:
        gap.residual_top = max(low, gap.bottom)
        return "retired" if low <= gap.bottom else "partial"
    if gap.direction == -1 and high > gap.residual_bottom:
        gap.residual_bottom = min(high, gap.top)
        return "retired" if high >= gap.top else "partial"
    return "unchanged"


def bands_overlap(first_top: float, first_bottom: float, second_top: float, second_bottom: float) -> bool:
    return first_top >= second_bottom and first_bottom <= second_top


class FvgLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.source = PINE.read_text(encoding="utf-8")

    def test_detection_requires_directionally_aligned_displacement(self) -> None:
        bullish = detect_fvg(100, 90, 98, 110, 112, 97, 120, 105, 10, 0.10, 0.25)
        self.assertEqual(bullish, (1, 105, 100))
        self.assertIsNone(detect_fvg(100, 90, 110, 98, 112, 97, 120, 105, 10, 0.10, 0.25))

        bearish = detect_fvg(110, 100, 102, 90, 103, 88, 95, 80, 10, 0.10, 0.25)
        self.assertEqual(bearish, (-1, 100, 95))
        self.assertIsNone(detect_fvg(110, 100, 90, 102, 103, 88, 95, 80, 10, 0.10, 0.25))

        self.assertIn("bool bullishDisplacement", self.source)
        self.assertIn("bool bearishDisplacement", self.source)
        self.assertIn("and bullishDisplacement", self.source)
        self.assertIn("and bearishDisplacement", self.source)

    def test_detection_rejects_boundary_touches_and_subthreshold_voids(self) -> None:
        self.assertIsNone(detect_fvg(100, 90, 98, 110, 112, 97, 120, 100, 10, 0.10, 0.25))
        self.assertIsNone(detect_fvg(100, 90, 98, 110, 112, 97, 120, 100.5, 10, 0.10, 0.25))

    def test_fvg_partial_fill_conversion_and_ifvg_failure_are_causal(self) -> None:
        gap = Gap(110, 100, 1, 10, 110, 100)
        self.assertEqual(advance_gap(gap, 10, 112, 105, 106, 0.5), "unchanged")
        self.assertEqual(advance_gap(gap, 11, 112, 106, 108, 0.5), "partial")
        self.assertEqual((gap.residual_top, gap.residual_bottom), (106, 100))
        self.assertEqual(advance_gap(gap, 12, 101, 98, 99, 0.5), "converted")
        self.assertTrue(gap.inverse)
        self.assertEqual(gap.direction, -1)
        self.assertEqual(gap.created_bar, 12)
        self.assertEqual(advance_gap(gap, 12, 112, 98, 111, 0.5), "unchanged")
        self.assertEqual(advance_gap(gap, 13, 112, 108, 111, 0.5), "retired")

    def test_bearish_fvg_uses_mirrored_residual_and_ifvg_rules(self) -> None:
        gap = Gap(100, 90, -1, 20, 100, 90)
        self.assertEqual(advance_gap(gap, 21, 95, 85, 92, 0.5), "partial")
        self.assertEqual((gap.residual_top, gap.residual_bottom), (100, 95))
        self.assertEqual(advance_gap(gap, 22, 102, 98, 101, 0.5), "converted")
        self.assertEqual((gap.inverse, gap.direction, gap.created_bar), (True, 1, 22))
        self.assertEqual(advance_gap(gap, 22, 102, 88, 89, 0.5), "unchanged")
        self.assertEqual(advance_gap(gap, 23, 92, 88, 89, 0.5), "retired")

    def test_full_mitigation_without_buffered_close_retires_fvg(self) -> None:
        gap = Gap(110, 100, 1, 30, 110, 100)
        self.assertEqual(advance_gap(gap, 31, 105, 99, 101, 0.5), "retired")
        self.assertFalse(gap.inverse)

    def test_any_band_intersection_suppresses_competing_fill(self) -> None:
        self.assertTrue(bands_overlap(110, 100, 102, 95))
        self.assertFalse(105 <= 102)  # The old centre-only test misses this overlap.
        self.assertIn("f_bandOverlapsReaction", self.source)
        renderer = self.source[
            self.source.index("Ranked FVG / IFVG context") : self.source.index("Opening gaps (NDOG / NWOG)")
        ]
        self.assertGreaterEqual(renderer.count("f_bandOverlapsReaction(bandTop, bandBottom)"), 2)
        self.assertNotIn("f_insideReactionZone(imbalance.center)", renderer)

    def test_partial_fills_update_existing_box_in_place(self) -> None:
        renderer = self.source[
            self.source.index("Ranked FVG / IFVG context") : self.source.index("Opening gaps (NDOG / NWOG)")
        ]
        self.assertIn("if na(imbalance.area)", renderer)
        self.assertNotIn("or imbalance.lastStateBar == bar_index", renderer)
        visible_branch = renderer[renderer.index("if shouldShowImbalance") : renderer.index("else\n            if not na(imbalance.area)")]
        self.assertNotIn("box.delete(imbalance.area)", visible_branch)
        self.assertIn("box.set_top(imbalance.area, bandTop)", visible_branch)
        self.assertIn("box.set_bottom(imbalance.area, bandBottom)", visible_branch)


if __name__ == "__main__":
    unittest.main()
