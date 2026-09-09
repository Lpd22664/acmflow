from __future__ import annotations

import unittest
from pathlib import Path


PINE = Path(__file__).resolve().parents[2] / "ACMflow_v2_alpha.pine"


def advance_transition(
    current_direction: int,
    internal_direction: int,
    break_direction: int,
    transition_break: bool,
) -> int:
    if transition_break:
        return break_direction
    if current_direction and (internal_direction == current_direction or break_direction == -current_direction):
        return 0
    return current_direction


def classify_bias(
    htf1_direction: int,
    htf2_direction: int,
    internal_direction: int,
    value_direction: int,
    move_direction: int,
    healthy_move: bool,
    directional_efficiency: float,
    transition_direction: int = 0,
) -> tuple[str, int, str]:
    primary_direction = htf2_direction or htf1_direction
    structure_conflict = (
        htf1_direction != 0
        and htf2_direction != 0
        and htf1_direction != htf2_direction
    ) or (
        primary_direction != 0
        and internal_direction != 0
        and internal_direction != primary_direction
    )
    state = "TRANSITION" if transition_direction or structure_conflict else "RANGE" if directional_efficiency < 0.25 else "CONTINUATION"
    direction = primary_direction if state == "CONTINUATION" else 0
    if direction == 0:
        return state, 0, "NEUTRAL"

    confirmations = int(htf1_direction == direction and htf2_direction != 0)
    confirmations += int(internal_direction == direction)
    confirmations += int(value_direction == direction)
    confirmations += int(healthy_move and move_direction == direction)
    opposition = int(value_direction == -direction)
    opposition += int(healthy_move and move_direction == -direction)
    alignment = "ALIGNED" if confirmations >= 2 and opposition == 0 else "MIXED"
    return state, direction, alignment


class BiasContextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.source = PINE.read_text(encoding="utf-8")

    def test_higher_timeframe_structure_controls_direction_without_vote_stacking(self) -> None:
        self.assertEqual(classify_bias(1, 1, 1, -1, -1, True, 0.60), ("CONTINUATION", 1, "MIXED"))
        self.assertEqual(classify_bias(-1, 1, 1, 1, 1, True, 0.60), ("TRANSITION", 0, "NEUTRAL"))

    def test_value_and_momentum_qualify_but_cannot_flip_structure(self) -> None:
        self.assertEqual(classify_bias(1, 1, 1, -1, -1, True, 0.60), ("CONTINUATION", 1, "MIXED"))
        self.assertEqual(classify_bias(-1, -1, -1, 1, 1, True, 0.60), ("CONTINUATION", -1, "MIXED"))

    def test_range_and_structural_disagreement_are_neutral(self) -> None:
        self.assertEqual(classify_bias(1, 1, 1, 1, 1, True, 0.20), ("RANGE", 0, "NEUTRAL"))
        self.assertEqual(classify_bias(1, 1, -1, 1, 1, True, 0.60), ("TRANSITION", 0, "NEUTRAL"))

    def test_structural_transition_persists_until_confirmation_or_invalidation(self) -> None:
        transition = advance_transition(0, -1, 1, True)
        self.assertEqual(transition, 1)
        self.assertEqual(advance_transition(transition, -1, 0, False), 1)
        self.assertEqual(advance_transition(transition, 1, 0, False), 0)
        self.assertEqual(advance_transition(transition, -1, -1, False), 0)

    def test_pine_uses_hierarchy_and_categorical_table_output(self) -> None:
        context = self.source[self.source.index("Context-only market state") : self.source.index("Magnet zones")]
        for required in (
            "primaryStructureDirection",
            "structureTransitionDirection",
            "structureConflict",
            "biasAlignmentState",
        ):
            self.assertIn(required, context)
        for removed in ("biasScore", "biasStrength", "BIAS_NEUTRAL_THRESHOLD"):
            self.assertNotIn(removed, context)
        self.assertIn('"BULL " + biasAlignmentState', self.source)
        self.assertIn('"BEAR " + biasAlignmentState', self.source)


if __name__ == "__main__":
    unittest.main()
