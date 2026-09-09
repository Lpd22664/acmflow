from __future__ import annotations

import unittest
from pathlib import Path


PINE = Path(__file__).resolve().parents[2] / "ACMflow_v2_alpha.pine"


def evidence_class(family: int) -> int:
    return 2 if family in (2, 3, 4) else {0: 0, 1: 1, 5: 3, 6: 4, 7: 5}[family]


def contributor_direction(directional_weight: float, total_weight: float) -> int:
    ratio = directional_weight / total_weight
    return 1 if ratio >= 0.20 else -1 if ratio <= -0.20 else 0


def fixed_anchor_groups(
    candidates: list[tuple[int, float, int, float, int, float]], neighborhood: float
) -> list[tuple[int, tuple[float, ...], int]]:
    remaining = set(range(len(candidates)))
    groups: list[tuple[int, tuple[float, ...], int]] = []
    while remaining:
        anchor = min(
            remaining,
            key=lambda index: (
                -candidates[index][2],
                -candidates[index][3],
                -candidates[index][4],
                candidates[index][5],
                candidates[index][1],
            ),
        )
        direction, center, *_ = candidates[anchor]
        members = tuple(
            sorted(
                candidates[index][1]
                for index in remaining
                if candidates[index][0] == direction
                and abs(candidates[index][1] - center) <= neighborhood
            )
        )
        strength = max(
            candidates[index][4]
            for index in remaining
            if candidates[index][0] == direction
            and abs(candidates[index][1] - center) <= neighborhood
        )
        remaining = {
            index
            for index in remaining
            if not (
                candidates[index][0] == direction
                and abs(candidates[index][1] - center) <= neighborhood
            )
        }
        groups.append((direction, members, strength))
    return groups


def zones_should_merge(
    first: tuple[int, float, float, float],
    second: tuple[int, float, float, float],
    zone_neighborhood: float,
    cluster_tolerance: float,
) -> bool:
    first_direction, first_bottom, first_top, first_center = first
    second_direction, second_bottom, second_top, second_center = second
    directions_match = (
        first_direction == second_direction
        or first_direction == 0
        or second_direction == 0
    )
    band_gap = max(0.0, max(first_bottom, second_bottom) - min(first_top, second_top))
    return directions_match and (
        abs(first_center - second_center) <= zone_neighborhood
        or band_gap <= cluster_tolerance
    )


class PineAlphaContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.source = PINE.read_text(encoding="utf-8")

    def test_reaction_map_replaces_the_trigger_and_trade_setup_engine(self) -> None:
        for forbidden in (
            "failed_excursion",
            "initiative_ledge",
            "opening_repair",
            "confirmed_entry",
            "targetLine",
            "entryLine",
        ):
            self.assertNotIn(forbidden, self.source)
        self.assertIn("weighted level clustering", self.source)

    def test_adaptive_higher_timeframes_support_every_chart_timeframe(self) -> None:
        self.assertIn("autoHtf1", self.source)
        self.assertIn("autoHtf2", self.source)
        self.assertIn("manualHtf1", self.source)
        self.assertIn("manualHtf2", self.source)
        self.assertIn("timeframe.in_seconds(htf1) < chartSeconds", self.source)
        self.assertIn("timeframe.in_seconds(htf2) < chartSeconds", self.source)
        self.assertIn('runtime.error("Manual HTFs must be equal to or higher', self.source)
        self.assertNotIn("timeframe.isintraday", self.source)
        self.assertNotIn("USE ≤ 60M", self.source)

    def test_every_requested_market_mode_is_exposed(self) -> None:
        for mode in (
            "Equity Index Futures",
            "Other Futures",
            "Index ETF",
            "Large Cap",
            "Small Cap",
            "Crypto",
            "Manual",
        ):
            self.assertIn(f'"{mode}"', self.source)

    def test_independent_evidence_classes_are_deduplicated_before_scoring(self) -> None:
        for required in (
            "FAMILY_COUNT",
            "EVIDENCE_CLASS_COUNT",
            "f_evidenceClass",
            "evidenceBest",
            "minFamilies",
            "minClusterWeight",
            "f_addLevel",
            "f_profile",
            "profilePoc",
            "profileVah",
            "profileVal",
        ):
            self.assertIn(required, self.source)

    def test_correlated_value_proxies_share_one_admission_class(self) -> None:
        self.assertEqual({evidence_class(family) for family in (2, 3, 4)}, {2})
        self.assertEqual(len({evidence_class(family) for family in (2, 3, 4)}), 1)
        self.assertEqual(len({evidence_class(family) for family in (0, 2, 5)}), 3)
        self.assertIn("FAM_ANCHORED_VALUE or family == FAM_PROFILE or family == FAM_MOVING_AVERAGE", self.source)

    def test_cluster_polarity_does_not_flip_when_price_crosses_unchanged_evidence(self) -> None:
        self.assertEqual(contributor_direction(4.0, 10.0), 1)
        self.assertEqual(contributor_direction(-4.0, 10.0), -1)
        self.assertEqual(contributor_direction(1.0, 10.0), 0)
        clustering = self.source[
            self.source.index("Evidence-class-deduplicated clustering") : self.source.index("Persistent zone lifecycle")
        ]
        self.assertIn("int direction = directionalBias", clustering)
        self.assertNotIn("center < close", clustering)
        self.assertNotIn("center > close", clustering)

    def test_strength_does_not_reward_breadth_twice(self) -> None:
        clustering = self.source[
            self.source.index("Evidence-class-deduplicated clustering") : self.source.index("Persistent zone lifecycle")
        ]
        self.assertIn("float rawStrength = totalWeight / 30.0 * 100.0", clustering)
        self.assertNotIn("evidenceCount *", clustering)
        self.assertNotIn("familyCount *", clustering)

    def test_market_specific_auction_references_stay_in_one_family(self) -> None:
        for required in (
            "cashSession",
            "overnightSession",
            "priorCashHigh",
            "priorCashLow",
            "priorCashClose",
            "initialBalanceHigh",
            "initialBalanceLow",
        ):
            self.assertIn(required, self.source)
        self.assertIn("FAM_PRIOR_AUCTION", self.source)

    def test_event_vwap_uses_confirmed_earnings_or_exceptional_repricing(self) -> None:
        for required in (
            "request.earnings",
            "barmerge.lookahead_off",
            "exceptionalRepricing",
            "eventVwap",
            "FAM_ANCHORED_VALUE",
        ):
            self.assertIn(required, self.source)

    def test_participation_and_regime_are_modifiers_not_level_families(self) -> None:
        for required in (
            "exchangeMinute",
            "participationBaseline",
            "timeAdjustedParticipation",
            "regimeQuality",
            "rawStrength * regimeQuality",
        ):
            self.assertIn(required, self.source)

    def test_profile_proxy_is_cached_and_recomputed_only_on_confirmed_bars(self) -> None:
        for required in (
            "f_profile(array<float> bins",
            "var array<float> profileBins",
            "var float profilePoc = na",
            "if barstate.isconfirmed and useVolumeProfile",
            "array.fill(bins, 0.0)",
            "f_profile(profileBins, profileLookback, profileRows, profileValueArea)",
        ):
            self.assertIn(required, self.source)
        profile_call = self.source.index("f_profile(profileBins, profileLookback")
        profile_guard = self.source.rfind("if barstate.isconfirmed and useVolumeProfile", 0, profile_call)
        self.assertGreater(profile_guard, -1)
        self.assertLess(profile_guard, profile_call)
        self.assertNotIn(
            "[profilePoc, profileVah, profileVal] = f_profile(profileLookback",
            self.source,
        )

    def test_clustering_reuses_fixed_size_evidence_scratch_arrays(self) -> None:
        clustering = self.source[
            self.source.index("Evidence-class-deduplicated clustering") : self.source.index("Persistent zone lifecycle")
        ]
        for required in (
            "var array<float> evidenceBest",
            "var array<float> evidencePrice",
            "var array<int> evidenceDirection",
            "array.fill(evidenceBest, 0.0)",
            "array.fill(evidencePrice, na)",
            "array.fill(evidenceDirection, 0)",
            "int levelCount = array.size(levelPrices)",
        ):
            self.assertIn(required, clustering)
        self.assertNotIn("        array<float> evidenceBest = array.new_float", clustering)

    def test_round_number_order_clusters_are_weak_and_family_capped(self) -> None:
        for required in (
            "FAM_ORDER_CLUSTER",
            "const int FAMILY_COUNT = 8",
            "f_niceStep",
            "roundStep",
            "1.5, 0, FAM_ORDER_CLUSTER",
        ):
            self.assertIn(required, self.source)

    def test_untouched_imbalances_remain_as_bounded_interior_candidates(self) -> None:
        for required in (
            "type ActiveImbalance",
            "activeImbalances",
            "MAX_ACTIVE_IMBALANCES = 12",
            "bar_index > imbalance.createdBar",
            "for imbalance in activeImbalances",
        ):
            self.assertIn(required, self.source)
        self.assertNotIn("var float bullImbalanceCenter", self.source)

    def test_universal_build_does_not_require_footprint_entitlement(self) -> None:
        for forbidden in (
            "request.footprint(",
            "useNativeFootprint",
            "footprintTicksPerRow",
            "footprintAbsorption",
        ):
            self.assertNotIn(forbidden, self.source)

    def test_confirmed_bar_and_confirmed_htf_contract_is_explicit(self) -> None:
        self.assertIn("bar_index > zone.createdBar", self.source)
        self.assertIn("barstate.isconfirmed", self.source)
        self.assertIn("barmerge.lookahead_off", self.source)
        self.assertGreaterEqual(self.source.count("lookahead = barmerge.lookahead_on"), 5)
        self.assertIn("f_lastSwingHigh(pivotStrength)[1]", self.source)
        self.assertIn("f_lastSwingLow(pivotStrength)[1]", self.source)
        self.assertIn('timeframe.change("D")', self.source)
        self.assertIn("ta.pivothigh", self.source)
        self.assertIn("ta.pivotlow", self.source)
        for forbidden in ("barstate.isrealtime", "strategy("):
            self.assertNotIn(forbidden, self.source)

    def test_interactions_change_strength_and_line_thickness(self) -> None:
        for required in (
            "zone.touches",
            "zone.strength",
            "zone.lastSupportBar",
            "f_lineWidth",
            "line.set_width",
        ):
            self.assertIn(required, self.source)

    def test_existing_zones_form_a_causal_strength_weighted_centroid(self) -> None:
        for required in (
            "centerDistance <= zoneNeighborhood",
            "clusterDirectionCompatible",
            "directionCompatible",
            "bandGap",
            "bandGap <= clusterTolerance",
            "survivor.direction == 0 ? absorbed.direction",
            "survivor.compositeWeight",
            "compositeCenter",
            "compositeTop",
            "compositeBottom",
            "math.max(survivor.strength, absorbed.strength)",
            "absorbedIndex := array.size(zones)",
            "f_deleteZone(survivor)",
            "f_deleteZone(absorbed)",
            "pendingNewAlert",
        ):
            self.assertIn(required, self.source)
        self.assertNotIn("mergedSpan <= atr * maxWidthAtr", self.source)

    def test_zone_data_is_consolidated_and_capped_before_materialization_or_alerts(self) -> None:
        lifecycle = self.source[
            self.source.index("Persistent zone lifecycle") : self.source.index("Ranked FVG / IFVG context")
        ]
        unmatched = lifecycle.index("if array.size(clusterCenters) > 0")
        consolidation = lifecycle.index("Consolidate nearby anchored zones")
        cap = lifecycle.index("while array.size(zones) > maxActiveZones")
        materialization = lifecycle.index("Materialize only final survivors")
        self.assertLess(unmatched, consolidation)
        self.assertLess(consolidation, cap)
        self.assertLess(cap, materialization)
        pre_materialization = lifecycle[unmatched:materialization]
        self.assertNotIn("box.new(", pre_materialization)
        self.assertNotIn("line.new(", pre_materialization)
        self.assertNotIn('f_emit("new_zone"', pre_materialization)
        final_survivors = lifecycle[materialization:]
        self.assertIn("zone.area := box.new(", final_survivors)
        self.assertIn("zone.centerLine := line.new(", final_survivors)
        self.assertIn('f_emit("new_zone"', final_survivors)
        self.assertIn("zone.pendingNewAlert := false", final_survivors)

    def test_overlapping_same_direction_bands_merge_without_crossing_sides(self) -> None:
        self.assertTrue(
            zones_should_merge((1, 100.0, 102.0, 101.0), (1, 101.8, 103.8, 102.8), 1.0, 0.1)
        )
        self.assertTrue(
            zones_should_merge((1, 100.0, 101.0, 100.5), (1, 101.05, 102.05, 101.55), 1.0, 0.1)
        )
        self.assertFalse(
            zones_should_merge((1, 100.0, 102.0, 101.0), (-1, 101.0, 103.0, 102.0), 1.0, 0.1)
        )
        self.assertFalse(
            zones_should_merge((1, 100.0, 101.0, 100.5), (1, 101.5, 102.5, 102.0), 1.0, 0.1)
        )

    def test_nearby_clusters_form_a_strength_weighted_centroid(self) -> None:
        for required in (
            "manualZoneSeparationAtr",
            "zoneSeparationAtr",
            "zoneNeighborhood = math.max(clusterTolerance, atr * zoneSeparationAtr)",
            "candidateCenters",
            "candidateUsed",
            "anchorCenter",
            "clusterMasses",
            "combinedMass",
            "weightedCenter / combinedMass",
            "math.max(clusterStrength, memberStrength)",
        ):
            self.assertIn(required, self.source)
        self.assertGreaterEqual(self.source.count("<= zoneNeighborhood"), 2)
        self.assertNotIn("distance <= clusterTolerance and distance < bestDistance", self.source)

    def test_candidate_clustering_is_permutation_invariant_and_non_transitive(self) -> None:
        # direction, center, evidence classes, weight, strength, span
        candidates = [
            (1, 100.0, 4, 18.0, 60, 0.2),
            (1, 100.7, 3, 15.0, 55, 0.3),
            (1, 101.4, 3, 14.0, 50, 0.4),
            (-1, 100.2, 5, 20.0, 70, 0.2),
            (0, 100.1, 5, 19.0, 65, 0.2),
        ]
        expected = fixed_anchor_groups(candidates, 0.8)
        permuted = fixed_anchor_groups(list(reversed(candidates)), 0.8)
        self.assertEqual(expected, permuted)
        demand_groups = [members for direction, members, _ in expected if direction == 1]
        self.assertIn((100.0, 100.7), demand_groups)
        self.assertIn((101.4,), demand_groups)
        self.assertIn((-1, (100.2,), 70), expected)
        self.assertIn((0, (100.1,), 65), expected)

        clustering = self.source[
            self.source.index("Evidence-class-deduplicated clustering") : self.source.index("Persistent zone lifecycle")
        ]
        self.assertIn("memberDirection == anchorDirection", clustering)
        self.assertIn("math.abs(memberCenter - anchorCenter) <= zoneNeighborhood", clustering)
        self.assertIn("weight == currentBest and candidatePrice < currentPrice", clustering)
        self.assertNotIn("clusterCenters, existing", clustering)

    def test_overlay_stays_bounded_minimal_and_has_no_trade_levels(self) -> None:
        self.assertIn("max_boxes_count = 50", self.source)
        self.assertIn("max_lines_count = 50", self.source)
        self.assertIn("max_labels_count = 20", self.source)
        self.assertNotIn('"ENTRY', self.source)
        self.assertNotIn('"TP', self.source)
        self.assertNotIn('"SL', self.source)
        self.assertIn("maxActiveZones", self.source)
        self.assertIn("while array.size(zones) > maxActiveZones", self.source)

    def test_display_controls_are_isolated_from_lifecycle_and_alerts(self) -> None:
        self.assertIn('const string GRP_ALERTS = "Alerts"', self.source)
        self.assertIn('input.int(10, "Maximum active reaction zones"', self.source)
        self.assertIn('maxval = 20, group = GRP_ENGINE', self.source)
        self.assertIn('input.bool(true, "Status panel", group = GRP_DISPLAY)', self.source)
        self.assertIn('input.bool(true, "Context alerts", group = GRP_ALERTS)', self.source)

    def test_market_state_uses_confirmed_structure_and_observed_move_health(self) -> None:
        for required in (
            "Context-only market state",
            "internalSwingHighPivot",
            "internalSwingLowPivot",
            "protectedHigh",
            "protectedLow",
            "structureBuffer",
            "breakDirection",
            "transitionBreak",
            "structureTransitionDirection",
            "structureConflict",
            "directionalEfficiency",
            "moveHealth",
            "marketState",
            "barstate.isconfirmed",
        ):
            self.assertIn(required, self.source)

    def test_bias_is_hierarchical_hysteretic_context_only_and_downstream_of_zone_logic(self) -> None:
        for required in (
            "primaryStructureDirection",
            "candidateBiasDirection",
            "biasDirection",
            "biasPendingBars",
            "biasAlignmentState",
        ):
            self.assertIn(required, self.source)
        for removed in ("BIAS_NEUTRAL_THRESHOLD", "biasScore", "biasStrength"):
            self.assertNotIn(removed, self.source)
        context_start = self.source.index("Context-only market state")
        clustering_start = self.source.index("Evidence-class-deduplicated clustering")
        lifecycle_start = self.source.index("Persistent zone lifecycle")
        self.assertGreater(context_start, clustering_start)
        self.assertGreater(context_start, lifecycle_start)
        zone_logic = self.source[clustering_start:context_start]
        for forbidden in ("primaryStructureDirection", "biasDirection", "moveHealth"):
            self.assertNotIn(forbidden, zone_logic)

    def test_market_state_is_panel_only_and_has_no_raw_chart_objects(self) -> None:
        for required in (
            '"BIAS"',
            '"STATE"',
            '"HEALTH"',
        ):
            self.assertIn(required, self.source)
        for removed in ("protectedHighPlot", "protectedLowPlot", "latestBreakLine"):
            self.assertNotIn(removed, self.source)

    def test_fvg_book_tracks_quality_residual_bounds_and_causal_ifvg_conversion(self) -> None:
        for required in (
            "originalTop",
            "originalBottom",
            "residualTop",
            "residualBottom",
            "isInverse",
            "lastStateBar",
            "minimumGapSize",
            "displacementBody >= atr[1] * 0.60",
            "displacementBody / displacementRange >= 0.60",
            "ifvgBuffer",
            "imbalance.isInverse := true",
            "imbalance.direction *= -1",
            "bar_index > imbalance.createdBar",
            "not imbalance.isInverse or bar_index > imbalance.createdBar",
        ):
            self.assertIn(required, self.source)

    def test_ifvg_is_visual_only_while_fvg_remains_one_weak_family_vote(self) -> None:
        self.assertIn("if not imbalance.isInverse", self.source)
        self.assertIn("2.0, imbalance.direction, FAM_IMBALANCE", self.source)
        imbalance_levels = self.source[
            self.source.index("if useImbalances") : self.source.index("if usePeriodOpens")
        ]
        self.assertIn("if not imbalance.isInverse", imbalance_levels)
        self.assertEqual(imbalance_levels.count("f_addLevel("), 1)

    def test_fvg_and_ifvg_rendering_is_ranked_and_bounded(self) -> None:
        for required in (
            "MAX_VISIBLE_IMBALANCES_PER_DIRECTION = 2",
            "zoneOverlapPriority",
            "distancePriority",
            "visibleImbalances",
            "box.new(imbalance.createdBar",
            "box.set_top",
            "box.set_bottom",
            'imbalance.isInverse ? "IFVG" : "FVG"',
            "label.set_xy(imbalance.tag",
            "line.style_dashed",
            "line.style_solid",
        ):
            self.assertIn(required, self.source)
        self.assertIn("f_bandOverlapsReaction(bandTop, bandBottom)", self.source)

    def test_single_adaptive_view_removes_raw_context_and_structure_drawings(self) -> None:
        for removed in (
            "contextDisplay",
            "contextRails",
            "contextPrices",
            "protectedHighPlot",
            "protectedLowPlot",
            "latestBreakLine",
            "showMarketState",
            "showImbalances",
            "showOpeningGaps",
            "showMagnetZones",
            "showVisualKey",
        ):
            self.assertNotIn(removed, self.source)
        for retained in (
            "dayVwap",
            "profilePoc",
            "ema20",
            "protectedHigh",
            "protectedLow",
            "primaryStructureDirection",
            "marketState",
            "moveHealth",
        ):
            self.assertIn(retained, self.source)

    def test_market_context_remains_downstream_and_cannot_change_zones(self) -> None:
        lifecycle_start = self.source.index("Persistent zone lifecycle")
        visual_only_start = self.source.index("Ranked FVG / IFVG context")
        market_state_start = self.source.index("Context-only market state")
        self.assertGreater(market_state_start, visual_only_start)
        zone_logic = self.source[lifecycle_start:visual_only_start]
        for forbidden in (
            "primaryStructureDirection",
            "biasDirection",
            "marketState",
            "moveHealth",
            "activeMagnet",
        ):
            self.assertNotIn(forbidden, zone_logic)

    def test_reaction_zone_bands_adapt_to_strength_and_atr_distance(self) -> None:
        for required in (
            "f_zoneBandVisible",
            "zone.strength >= 80",
            "zone.strength >= 60 and distanceAtr <= 8.0",
            "zone.strength < 60 and distanceAtr <= 4.0",
            "showBand ? f_zoneTransparency(zone.strength) : 100",
            "box.set_border_color(zone.area, color.new(zoneColor, showBand ? 58 : 100))",
        ):
            self.assertIn(required, self.source)

    def test_ndog_nwog_use_confirmed_session_boundaries_and_skip_crypto(self) -> None:
        for required in (
            "type OpeningGap",
            "activeOpeningGaps",
            "prevDayClose",
            "prevWeekClose",
            'timeframe.change("D")',
            'timeframe.change("W")',
            'activeMode != "Crypto"',
            "minimumOpeningGapSize",
            "barstate.isconfirmed",
        ):
            self.assertIn(required, self.source)

    def test_opening_gaps_route_cash_equities_and_exchange_session_feeds(self) -> None:
        gap_logic = self.source[
            self.source.index("Opening gaps (NDOG / NWOG)") : self.source.index("Context-only market state")
        ]
        for required in (
            "equityCashGapMode",
            "cashWeekStart",
            "cashSessionStart",
            "priorCashClose",
            "cashOpen",
            "chartSeconds <= 86400",
            "sessionGapOpen",
            "sessionGapClose",
        ):
            self.assertIn(required, gap_logic)

    def test_opening_gaps_keep_frozen_bounds_and_draw_only_the_residual(self) -> None:
        for required in (
            "gap.originalTop",
            "gap.originalBottom",
            "gap.residualTop",
            "gap.residualBottom",
            "gap.direction == 1 and low < gap.residualTop",
            "gap.direction == -1 and high > gap.residualBottom",
            "MAX_ACTIVE_OPENING_GAPS = 8",
            "MAX_VISIBLE_OPENING_GAPS_PER_KIND = 1",
            "Opening gaps (NDOG / NWOG)",
        ):
            self.assertIn(required, self.source)

    def test_opening_gaps_are_bounded_visual_only_context(self) -> None:
        gap_start = self.source.index("Opening gaps (NDOG / NWOG)")
        context_start = self.source.index("Context-only market state")
        gap_logic = self.source[gap_start:context_start]
        for required in (
            "visibleOpeningGaps",
            "box.new(gap.createdBar",
            'gap.isWeekly ? "NWOG" : "NDOG"',
            "label.set_xy(gap.tag",
            "line.style_dashed",
            "line.style_solid",
        ):
            self.assertIn(required, gap_logic)
        self.assertNotIn("f_addLevel(", gap_logic)

    def test_magnets_are_a_separate_downstream_destination_layer(self) -> None:
        for required in (
            "type MagnetZone",
            "activeMagnet",
            "Magnet zones (destination map)",
            "MAGNET_BALANCE",
            "MAGNET_LIQUIDITY",
        ):
            self.assertIn(required, self.source)
        market_state_start = self.source.index("Context-only market state")
        magnet_start = self.source.index("Magnet zones (destination map)")
        self.assertGreater(magnet_start, market_state_start)
        zone_logic = self.source[self.source.index("Evidence-class-deduplicated clustering") : market_state_start]
        self.assertNotIn("activeMagnet", zone_logic)
        self.assertNotIn("magnetAgreement", zone_logic)

    def test_magnet_candidates_are_regime_specific_and_family_capped(self) -> None:
        for required in (
            "f_addMagnetCandidate",
            'marketState == "RANGE"',
            'marketState == "CONTINUATION"',
            "profilePoc",
            "dayVwap",
            "weekVwap",
            "htf1SwingHigh",
            "htf1SwingLow",
            "prevDayHighSwept",
            "prevDayLowSwept",
            "priorCashHigh",
            "priorCashLow",
            "overnightHigh",
            "overnightLow",
            "initialBalanceHigh",
            "initialBalanceLow",
            "trackedOvernightHigh",
            "trackedInitialBalanceHigh",
            "priorCashHighSwept",
            "overnightHighSwept",
            "initialBalanceHighSwept",
            "candidateDirection == biasDirection",
        ):
            self.assertIn(required, self.source)

    def test_magnet_agreement_uses_path_obstruction_and_atr_reachability(self) -> None:
        for required in (
            'input.int(65, "Minimum magnet agreement"',
            "destinationLegitimacy",
            "stateAlignment",
            "pathClearance",
            "participationConfirmation",
            "freshnessReachability",
            "f_magnetPathClearance",
            "opposingZoneBeforeTarget",
            "distanceAtr >= 0.25",
            "distanceAtr > 4.0",
        ):
            self.assertIn(required, self.source)

    def test_magnet_lifecycle_freezes_geometry_and_resolves_pessimistically(self) -> None:
        for required in (
            "magnetInvalidated",
            "magnetReached",
            "bar_index > activeMagnet.createdBar",
            "f_deleteMagnet",
            "MagnetZone.new(candidateTop, candidateBottom, bestMagnetPrice",
            "line.style_dotted",
            'text = "MAGNET"',
            "label.set_xy(activeMagnet.tag",
        ):
            self.assertIn(required, self.source)
        magnet_logic = self.source[
            self.source.index("Magnet zones (destination map)") : self.source.index("Minimal diagnostics")
        ]
        self.assertLess(magnet_logic.index("magnetInvalidated"), magnet_logic.index("magnetReached"))

    def test_compact_panel_replaces_the_visual_key(self) -> None:
        for required in (
            'input.bool(true, "Status panel"',
            'table.new(position.top_right, 2, 5',
            '"BIAS"',
            '"STATE"',
            '"HEALTH"',
            '"DESTINATION"',
        ):
            self.assertIn(required, self.source)
        for removed in ('"REACTION"', '"IMBALANCE"', '"OPEN GAP"', '"LIVE CONTEXT"'):
            self.assertNotIn(removed, self.source)

    def test_semantic_tags_use_staggered_right_edge_columns(self) -> None:
        for required in (
            "label.set_xy(imbalance.tag, bar_index + 2",
            "label.set_xy(gap.tag, bar_index + 8",
            "label.set_xy(activeMagnet.tag, bar_index + 14",
        ):
            self.assertIn(required, self.source)

    def test_reference_overlays_are_opt_in_clean_and_visual_only(self) -> None:
        for required in (
            'const string GRP_OVERLAYS = "Reference overlays"',
            'input.bool(false, "VWAP"',
            'input.string("Session", "Anchor", options = ["Session", "Week", "Month"]',
            'input.bool(false, "EMAs"',
            'input.int(20, "Fast"',
            'input.int(50, "Slow"',
            'input.bool(false, "SMAs"',
            'input.int(50, "Fast"',
            'input.int(200, "Slow"',
            'input.bool(false, "Bollinger Bands"',
            'input.int(20, "Length"',
            'input.float(2.0, "Deviation"',
            'overlayVwapAnchor == "Week" ? weekVwap',
            'overlayVwapAnchor == "Month" ? monthVwap',
            'ta.ema(close, overlayEmaFastLength)',
            'ta.ema(close, overlayEmaSlowLength)',
            'ta.sma(close, overlaySmaFastLength)',
            'ta.sma(close, overlaySmaSlowLength)',
            'ta.sma(close, overlayBbLength)',
            'ta.stdev(close, overlayBbLength) * overlayBbDeviation',
            'plot(showVwap ? overlayVwap : na, "VWAP"',
            'plot(showEmas ? overlayEmaFast : na, "EMA Fast"',
            'plot(showEmas ? overlayEmaSlow : na, "EMA Slow"',
            'plot(showSmas ? overlaySmaFast : na, "SMA Fast"',
            'plot(showSmas ? overlaySmaSlow : na, "SMA Slow"',
            'plot(showBollingerBands ? bbUpper : na, "BB Upper"',
            'plot(showBollingerBands ? bbLower : na, "BB Lower"',
        ):
            self.assertIn(required, self.source)

        overlay_logic = self.source[
            self.source.index("Optional reference overlays") : self.source.index("float minimumGapSize")
        ]
        self.assertNotIn("fill(", overlay_logic)
        self.assertNotIn("label.new", overlay_logic)
        self.assertNotIn("box.new", overlay_logic)

        zone_inputs = self.source[
            self.source.index("array<float> levelPrices") : self.source.index("Evidence-class-deduplicated clustering")
        ]
        for visual_toggle in (
            "showVwap",
            "showEmas",
            "showSmas",
            "showBollingerBands",
            "overlayVwapAnchor",
            "overlayEmaFastLength",
            "overlayEmaSlowLength",
            "overlaySmaFastLength",
            "overlaySmaSlowLength",
            "overlayBbLength",
            "overlayBbDeviation",
        ):
            self.assertNotIn(visual_toggle, zone_inputs)

    def test_user_facing_factor_names_do_not_overstate_observable_data(self) -> None:
        for required in (
            '"HLC3-binned volume profile proxy"',
            '"Moving-average references"',
            '"Round-number reference"',
        ):
            self.assertIn(required, self.source)
        for forbidden in (
            '"Rolling volume profile"',
            '"Institutional moving averages"',
            '"Weak round-number clustering"',
        ):
            self.assertNotIn(forbidden, self.source)


if __name__ == "__main__":
    unittest.main()
