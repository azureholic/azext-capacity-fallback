"""Tests for ranked, residency-safe placement candidate expansion."""

import random
import unittest

from azext_capacity_fallback.engine.candidates import CandidateError, PlacementCandidate, expand_candidates


SUBSCRIPTION = "11111111-1111-4111-8111-111111111111"


def plan(**overrides):
    value = {
        "apiVersion": "azcap/v1",
        "subscriptionId": SUBSCRIPTION,
        "quantity": {"instances": 2},
        "zones": {"mode": "any", "count": 2},
        "residency": {"allowedRegions": ["region-a", "region-b"]},
        "regions": ["region-a", "region-b"],
        "sizes": ["size-a", "size-b"],
    }
    value.update(overrides)
    return value


class CandidateExpansionTests(unittest.TestCase):
    def test_default_order_uses_ranked_regions_then_zone_sets_then_ranked_sizes(self):
        zones = {
            ("region-a", "size-a"): (3, 1, 2),
            ("region-a", "size-b"): (2, 1),
            ("region-b", "size-a"): (2, 3),
            ("region-b", "size-b"): (1, 2, 3),
        }
        expected = [
            ("region-a", "size-a", (1, 2)),
            ("region-a", "size-b", (1, 2)),
            ("region-a", "size-a", (1, 3)),
            ("region-a", "size-a", (2, 3)),
            ("region-a", "size-a", (1, 2, 3)),
            ("region-b", "size-a", (2, 3)),
            ("region-b", "size-b", (1, 2)),
            ("region-b", "size-b", (1, 3)),
            ("region-b", "size-b", (2, 3)),
            ("region-b", "size-b", (1, 2, 3)),
        ]
        result = expand_candidates(plan(), zones)
        self.assertEqual([(item.region, item.size, item.zones) for item in result], expected)

    def test_order_changes_follow_the_plan_fallback_order(self):
        value = plan(
            regions=["region-a", "region-b"],
            sizes=["size-a", "size-b"],
            fallbackOrder=["region", "size", "zone"],
        )
        zones = {
            (region, size): (1, 2, 3)
            for region in value["regions"]
            for size in value["sizes"]
        }
        result = expand_candidates(value, zones)
        self.assertEqual(
            [(item.region, item.size, item.zones) for item in result[:4]],
            [
                ("region-a", "size-a", (1, 2)),
                ("region-b", "size-a", (1, 2)),
                ("region-a", "size-b", (1, 2)),
                ("region-b", "size-b", (1, 2)),
            ],
        )
        self.assertEqual(result[4].zones, (1, 3))

    def test_zone_modes_none_and_explicit(self):
        for rule, expected in (
            ({"mode": "none"}, [()]),
            ({"mode": "explicit", "logical": [3, 1]}, [(3, 1)]),
        ):
            with self.subTest(rule=rule):
                result = expand_candidates(plan(zones=rule), {})
                self.assertEqual({candidate.zones for candidate in result}, set(expected))

    def test_zone_combinations_use_each_sizes_unrestricted_zones_and_sort_numeric_tuples(self):
        result = expand_candidates(
            plan(zones={"mode": "any", "count": 1}),
            {
                ("region-a", "size-a"): (10, 2, 1),
                ("region-a", "size-b"): (3, 2),
                ("region-b", "size-a"): (9,),
                ("region-b", "size-b"): (),
            },
        )
        region_a = {
            (candidate.size, candidate.zones)
            for candidate in result if candidate.region == "region-a"
        }
        self.assertEqual(region_a, {
            ("size-a", (1,)), ("size-a", (2,)), ("size-a", (10,)),
            ("size-a", (1, 2)), ("size-a", (1, 10)), ("size-a", (2, 10)),
            ("size-a", (1, 2, 10)),
            ("size-b", (2,)), ("size-b", (3,)), ("size-b", (2, 3)),
        })
        self.assertEqual(
            [candidate.zones for candidate in result
             if candidate.region == "region-b" and candidate.size == "size-a"],
            [(9,)],
        )
        self.assertIsNone(next(
            candidate.zones for candidate in result
            if candidate.region == "region-b" and candidate.size == "size-b"
        ))

    def test_insufficient_zones_emit_a_rejection_candidate_not_regional_placement(self):
        value = plan(zones={"mode": "any", "count": 2}, regions=["region-a"], sizes=["size-a"],
                     residency={"allowedRegions": ["region-a"]})
        result = expand_candidates(value, {("region-a", "size-a"): [1]})
        self.assertEqual(result, [PlacementCandidate("region-a", "size-a", None)])

    def test_residency_and_invalid_order_fail_closed(self):
        with self.assertRaisesRegex(CandidateError, "residency"):
            expand_candidates(plan(regions=["region-c"]), {})
        with self.assertRaisesRegex(CandidateError, "fallbackOrder"):
            expand_candidates(plan(fallbackOrder=["size", "size", "region"]), {})

    def test_seeded_generated_plans_are_deterministic_and_stay_in_residency(self):
        rng = random.Random(20261217)
        for _ in range(50):
            regions = [f"region-{index}" for index in rng.sample(range(1, 8), 3)]
            sizes = [f"size-{index}" for index in rng.sample(range(1, 5), 2)]
            value = plan(
                regions=regions,
                sizes=sizes,
                residency={"allowedRegions": regions + ["not-ranked"]},
                zones={"mode": "any", "count": 2},
            )
            unrestricted = {
                (region, size): rng.sample(range(1, 5), rng.randint(0, 4))
                for region in regions
                for size in sizes
            }
            first = expand_candidates(value, unrestricted)
            second = expand_candidates(value, unrestricted)
            self.assertEqual(first, second)
            self.assertTrue(all(candidate.region in value["residency"]["allowedRegions"] for candidate in first))
