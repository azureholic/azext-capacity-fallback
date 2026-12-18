"""Tests for access, quota and zone evaluation without Azure access."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from azext_capacity_fallback.custom import preflight
from azext_capacity_fallback.engine.output import build_decision_log
from azext_capacity_fallback.engine.preflight import PreflightError, evaluate_preflight
from azext_capacity_fallback.providers.az_cli import ProviderError
from azext_capacity_fallback.providers.mock import MockProvider


SUBSCRIPTION = "11111111-1111-4111-8111-111111111111"
FAMILY = "standardDSv5Family"


def sku_record(
    *,
    name="size-a",
    family=FAMILY,
    vcpus="4",
    region="region-a",
    zones=("1", "2"),
    restrictions=(),
):
    return {
        "name": name,
        "resourceType": "virtualMachines",
        "family": family,
        "locations": [region],
        "locationInfo": [{"location": region, "zones": list(zones)}],
        "capabilities": [{"name": "vCPUs", "value": vcpus}],
        "restrictions": list(restrictions),
    }


def usage(name, current, limit):
    return {"name": {"value": name}, "currentValue": current, "limit": limit, "unit": "Count"}


def provider_for(*skus, quota=None, regions=("region-a",)):
    sku_by_region = {}
    quota_by_region = {}
    for region in regions:
        sku_by_region[(SUBSCRIPTION, region)] = [
            record for record in skus if region in record["locations"]
        ]
        quota_by_region[(SUBSCRIPTION, region)] = quota or [
            usage(FAMILY, 0, 100),
            usage("cores", 0, 100),
        ]
    return MockProvider(
        sku_availability=sku_by_region,
        quota_usage=quota_by_region,
        zone_mappings={
            SUBSCRIPTION: {
                region: ({"logical": 1, "physical": f"{region}-az1"},
                         {"logical": 2, "physical": f"{region}-az2"})
                for region in regions
            }
        },
    )


def plan(*, regions=("region-a",), sizes=("size-a",), zones=None, quota=None):
    return {
        "apiVersion": "azcap/v1",
        "subscriptionId": SUBSCRIPTION,
        "quantity": {"instances": 2},
        "zones": zones or {"mode": "any", "count": 2},
        "residency": {"allowedRegions": list(regions)},
        "regions": list(regions),
        "sizes": list(sizes),
        **({"quota": quota} if quota is not None else {}),
    }


class PreflightEvaluatorTests(unittest.TestCase):
    def test_quota_equality_passes_and_results_preserve_mapping_and_order(self):
        provider = provider_for(
            sku_record(name="first"),
            sku_record(name="second", vcpus="2"),
            quota=[usage(FAMILY, 8, 16), usage("cores", 8, 16)],
        )
        result = evaluate_preflight(plan(sizes=("first", "second")), provider, SUBSCRIPTION)

        self.assertEqual([(item.size, item.zones) for item in result.viable], [
            ("first", (1, 2)), ("second", (1, 2)),
        ])
        self.assertEqual(result.chosen, result.viable[0])
        self.assertEqual(result.outcome, "ready")
        self.assertEqual(result.zone_mappings["region-a"][0]["physical"], "region-a-az1")
        self.assertFalse(result.rejected)
        self.assertEqual(
            result.requested_vcpus,
            {("region-a", "first"): 8, ("region-a", "second"): 4},
        )
        self.assertEqual(provider.call_counts["get_sku_availability"], 1)
        self.assertEqual(provider.call_counts["get_quota_usage"], 1)
        self.assertEqual(provider.call_counts["get_zone_mappings"], 1)
        self.assertEqual(provider.call_counts["new_capacity_probe"], 0)

    def test_region_case_preserves_zones_candidate_order_and_logged_mappings(self):
        sizes = ("size-b", "size-a")
        for regions, response_regions in (
            (("Region-B", "REGION-A"), ("region-b", "region-a")),
            (("region-b", "region-a"), ("REGION-B", "Region-A")),
        ):
            mappings = {
                region: (
                    {"logical": 1, "physical": f"{region.lower()}-az1"},
                    {"logical": 2, "physical": f"{region.lower()}-az2"},
                )
                for region in response_regions
            }
            for zones, expected_zones in (
                ({"mode": "any", "count": 2}, (1, 2)),
                ({"mode": "explicit", "logical": [1]}, (1,)),
                ({"mode": "none"}, ()),
            ):
                with self.subTest(regions=regions, zones=zones):
                    provider = MockProvider(
                        sku_availability={
                            (SUBSCRIPTION, region): [
                                sku_record(name=size, region=response_region) for size in sizes
                            ]
                            for region, response_region in zip(regions, response_regions)
                        },
                        quota_usage={
                            (SUBSCRIPTION, region): [
                                usage(FAMILY, 0, 100), usage("cores", 0, 100),
                            ]
                            for region in regions
                        },
                        zone_mappings={SUBSCRIPTION: mappings},
                    )
                    capacity_plan = plan(regions=regions, sizes=sizes, zones=zones)
                    result = evaluate_preflight(capacity_plan, provider, SUBSCRIPTION)
                    self.assertEqual(
                        [(item.region, item.size, item.zones) for item in result.viable],
                        [(region, size, expected_zones) for region in regions for size in sizes],
                    )
                    self.assertFalse(result.rejected)
                    decision = build_decision_log(capacity_plan, SUBSCRIPTION, result)
                    self.assertEqual(
                        decision["zoneMappings"],
                        {
                            region: list(mappings[response_region])
                            for region, response_region in zip(regions, response_regions)
                        },
                    )
                    self.assertEqual(provider.call_counts["get_sku_availability"], 2)
                    self.assertEqual(provider.call_counts["get_quota_usage"], 2)
                    self.assertEqual(provider.call_counts["get_zone_mappings"], 1)

    def test_duplicate_region_case_in_zone_mappings_fails_closed(self):
        provider = provider_for(sku_record())
        with patch.object(
            provider, "get_zone_mappings", return_value={"region-a": (), "REGION-A": ()}
        ), self.assertRaisesRegex(PreflightError, "duplicate.*zone mappings"):
            evaluate_preflight(plan(), provider, SUBSCRIPTION)

    def test_unknown_sku_and_region_restrictions_are_distinct(self):
        unknown = provider_for(sku_record(name="other"))
        result = evaluate_preflight(plan(zones={"mode": "none"}), unknown, SUBSCRIPTION)
        self.assertEqual(result.rejected[0].reason, "SIZE_UNKNOWN")

        restricted = provider_for(
            sku_record(restrictions=[{
                "type": "Location",
                "values": ["region-a"],
                "reasonCode": "NotAvailableForSubscription",
            }]),
        )
        result = evaluate_preflight(plan(zones={"mode": "none"}), restricted, SUBSCRIPTION)
        self.assertEqual(result.rejected[0].reason, "ACCESS_REGION_RESTRICTED")

    def test_quota_id_restriction_is_an_offer_access_failure(self):
        provider = provider_for(
            sku_record(restrictions=[{
                "type": "Location", "values": ["region-a"], "reasonCode": "QuotaId",
            }]),
        )
        result = evaluate_preflight(plan(), provider, SUBSCRIPTION)
        self.assertEqual(result.rejected[0].reason, "ACCESS_OFFER_INELIGIBLE")
        self.assertFalse(result.viable)

    def test_zone_scoped_quota_id_does_not_block_the_region_or_other_zones(self):
        provider = provider_for(sku_record(restrictions=[{
            "type": "Zone", "reasonCode": "QuotaId",
            "restrictionInfo": {"locations": ["region-a"], "zones": ["2"]},
        }]))
        for zones, expected in (
            ({"mode": "none"}, ()),
            ({"mode": "explicit", "logical": [1]}, (1,)),
            ({"mode": "any", "count": 1}, (1,)),
        ):
            with self.subTest(zones=zones):
                result = evaluate_preflight(plan(zones=zones), provider, SUBSCRIPTION)
                self.assertEqual([candidate.zones for candidate in result.viable], [expected])
        blocked = evaluate_preflight(
            plan(zones={"mode": "explicit", "logical": [2]}), provider, SUBSCRIPTION
        )
        self.assertEqual(blocked.rejected[0].reason, "ACCESS_ZONE_RESTRICTED")

    def test_extended_location_does_not_replace_or_duplicate_the_regional_sku(self):
        record = sku_record()
        record["locationInfo"].insert(0, {
            "location": "region-a",
            "extendedLocations": ["edge-a"],
            "type": "EdgeZone",
        })
        result = evaluate_preflight(plan(), provider_for(record), SUBSCRIPTION)
        self.assertEqual([candidate.zones for candidate in result.viable], [(1, 2)])

    def test_explicit_restricted_zone_and_insufficient_any_zones_are_reported(self):
        zone_restriction = {
            "type": "Zone",
            "values": ["2"],
            "restrictionInfo": {"locations": ["region-a"], "zones": ["2"]},
            "reasonCode": "NotAvailableForSubscription",
        }
        restricted = provider_for(sku_record(restrictions=[zone_restriction]))
        explicit = evaluate_preflight(
            plan(zones={"mode": "explicit", "logical": [2]}), restricted, SUBSCRIPTION
        )
        self.assertEqual(explicit.rejected[0].reason, "ACCESS_ZONE_RESTRICTED")

        one_zone = provider_for(sku_record(zones=("1",)))
        any_two = evaluate_preflight(plan(), one_zone, SUBSCRIPTION)
        self.assertEqual(any_two.rejected[0].reason, "ZONES_INSUFFICIENT")

    def test_family_and_regional_quota_shortfalls_are_reported_in_vcpus(self):
        family_short = provider_for(
            sku_record(),
            quota=[usage(FAMILY, 14, 16), usage("cores", 0, 100)],
        )
        result = evaluate_preflight(plan(zones={"mode": "none"}), family_short, SUBSCRIPTION)
        self.assertEqual(result.rejected[0].reason, "QUOTA_FAMILY_SHORT")
        self.assertEqual(result.rejected[0].shortfall_vcpu, 6)
        self.assertEqual(result.blocker_summary["quota"], 1)
        family_position = result.quota_positions[("region-a", "size-a")][0]
        self.assertEqual(
            (
                family_position.scope,
                family_position.name,
                family_position.current,
                family_position.limit,
                family_position.requested_vcpu,
                family_position.shortfall_vcpu,
            ),
            ("family", FAMILY, 14, 16, 8, 6),
        )

        regional_short = provider_for(
            sku_record(),
            quota=[usage(FAMILY, 0, 100), usage("cores", 14, 16)],
        )
        result = evaluate_preflight(plan(zones={"mode": "none"}), regional_short, SUBSCRIPTION)
        self.assertEqual(result.rejected[0].reason, "QUOTA_REGIONAL_SHORT")
        self.assertEqual(result.rejected[0].shortfall_vcpu, 6)
        regional_position = result.quota_positions[("region-a", "size-a")][1]
        self.assertEqual(
            (
                regional_position.scope,
                regional_position.name,
                regional_position.current,
                regional_position.limit,
                regional_position.requested_vcpu,
                regional_position.shortfall_vcpu,
            ),
            ("regional", "cores", 14, 16, 8, 6),
        )

    def test_blocker_summary_distinguishes_access_and_zone_failures(self):
        provider = provider_for(
            sku_record(name="size-zones", zones=("1",)),
            sku_record(name="size-a"),
        )
        result = evaluate_preflight(
            plan(sizes=("unknown-size", "size-zones", "size-a")),
            provider,
            SUBSCRIPTION,
        )
        self.assertEqual(result.blocker_summary, {"access": 1, "quota": 0, "zones": 1})
        self.assertEqual([item.reason for item in result.rejected], [
            "SIZE_UNKNOWN",
            "ZONES_INSUFFICIENT",
        ])

    def test_quota_headroom_warning_uses_inclusive_boundary(self):
        cases = ((6, 20, False), (8, 20, True), (9, 20, True))
        for current, limit, expected in cases:
            with self.subTest(current=current):
                provider = provider_for(
                    sku_record(),
                    quota=[usage(FAMILY, current, limit), usage("cores", current, limit)],
                )
                result = evaluate_preflight(
                    plan(zones={"mode": "none"}, quota={"headroomPercentWarn": 80}),
                    provider, SUBSCRIPTION,
                )
                self.assertEqual(bool(result.warnings), expected)
                if expected:
                    self.assertGreaterEqual(result.warnings[0].projected_percent, 80)

    def test_missing_quota_records_and_malformed_sku_capabilities_fail_closed(self):
        no_family = provider_for(sku_record(), quota=[usage("cores", 0, 100)])
        with self.assertRaisesRegex(PreflightError, "family quota"):
            evaluate_preflight(plan(zones={"mode": "none"}), no_family, SUBSCRIPTION)

        malformed = provider_for(sku_record(vcpus="unknown"))
        with self.assertRaisesRegex(PreflightError, "vCPU"):
            evaluate_preflight(plan(zones={"mode": "none"}), malformed, SUBSCRIPTION)

    def test_nonviable_cli_result_exits_ten_without_provider_or_plan_leaks(self):
        provider = provider_for(
            sku_record(restrictions=[{
                "type": "Location", "values": ["region-a"], "reasonCode": "QuotaId",
            }]),
        )
        with TemporaryDirectory() as directory:
            plan_path = Path(directory) / "plan.json"
            plan_path.write_text(json.dumps(plan()), encoding="utf-8")
            command = type("Command", (), {"cli_ctx": type("Context", (), {"data": {}})()})()
            with patch("azext_capacity_fallback.custom.AzCliProvider", return_value=provider), \
                    patch("azext_capacity_fallback.custom.logger.error") as log_error, \
                    patch("azext_capacity_fallback.custom.logger.warning") as log_warning, \
                    self.assertRaises(SystemExit) as raised:
                preflight(command, str(plan_path))
        self.assertEqual(raised.exception.code, 10)
        self.assertEqual(log_error.call_args.args[1:], (1, 0, 0))
        self.assertIn("Capacity is confirmed only by deployment", log_warning.call_args.args[0])

    def test_provider_failure_maps_to_exit_twenty_one_with_sanitized_diagnostic(self):
        with TemporaryDirectory() as directory:
            plan_path = Path(directory) / "plan.json"
            plan_path.write_text(json.dumps(plan()), encoding="utf-8")
            command = type("Command", (), {"cli_ctx": type("Context", (), {"data": {}})()})()
            with patch(
                "azext_capacity_fallback.custom.AzCliProvider",
                side_effect=ProviderError("sensitive provider detail"),
            ), patch("azext_capacity_fallback.custom.logger.error") as log_error, \
                    self.assertRaises(SystemExit) as raised:
                preflight(command, str(plan_path))
        self.assertEqual(raised.exception.code, 21)
        diagnostic = str(log_error.call_args)
        self.assertIn("no placement decision", diagnostic)
        self.assertNotIn("sensitive provider detail", diagnostic)

    def test_cli_returns_first_placement_and_warns_that_capacity_is_unproven(self):
        provider = provider_for(sku_record())
        with TemporaryDirectory() as directory:
            plan_path = Path(directory) / "plan.json"
            plan_path.write_text(json.dumps(plan()), encoding="utf-8")
            command = type("Command", (), {"cli_ctx": type("Context", (), {"data": {}})()})()
            with patch("azext_capacity_fallback.custom.AzCliProvider", return_value=provider), \
                    patch("azext_capacity_fallback.custom.logger.warning") as log_warning:
                result = preflight(command, str(plan_path))
        self.assertEqual(result["location"], "region-a")
        self.assertEqual(result["vmSize"], "size-a")
        self.assertEqual(result["zones"], [1, 2])
        self.assertEqual(result["outcome"], "ready")
        self.assertEqual(len(result["viableCandidates"]), 1)
        self.assertIn("Capacity is confirmed only by deployment", log_warning.call_args.args[0])
