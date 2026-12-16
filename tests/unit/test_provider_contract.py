"""Offline tests for the provider protocol and deterministic mock."""

import json
from pathlib import Path
from unittest import TestCase

from azext_capacity_fallback.providers.interface import IAzureCapacityProvider
from azext_capacity_fallback.providers.mock import MockProvider


SUBSCRIPTION = "test-subscription"
REGION = "test-region"
FIXTURE_PATH = Path(__file__).parents[1] / "fixtures" / "provider_responses.json"


def fixture_data():
    with FIXTURE_PATH.open(encoding="utf-8") as file:
        return json.load(file)


def create_provider():
    fixture = fixture_data()
    return MockProvider(
        sku_availability={(SUBSCRIPTION, REGION): fixture["sku_availability"]},
        quota_usage={(SUBSCRIPTION, REGION): fixture["quota_usage"]},
        zone_mappings={SUBSCRIPTION: fixture["zone_mappings"]},
    )


class MockProviderContractTests(TestCase):
    """Exercise all provider methods without credentials or network access."""

    def test_mock_satisfies_protocol_and_returns_fixture_responses(self):
        provider = create_provider()
        fixture = fixture_data()

        self.assertIsInstance(provider, IAzureCapacityProvider)
        self.assertEqual(provider.get_sku_availability(SUBSCRIPTION, REGION), fixture["sku_availability"])
        self.assertEqual(provider.get_quota_usage(SUBSCRIPTION, REGION), fixture["quota_usage"])
        self.assertEqual(provider.get_zone_mappings(SUBSCRIPTION), fixture["zone_mappings"])
        self.assertEqual(
            provider.call_counts,
            {
                "get_sku_availability": 1,
                "get_quota_usage": 1,
                "get_zone_mappings": 1,
                "new_capacity_probe": 0,
                "remove_capacity_probe": 0,
            },
        )

    def test_missing_fixture_fails_explicitly_and_counts_the_attempt(self):
        provider = create_provider()

        with self.assertRaisesRegex(KeyError, "No mock SKU response is configured"):
            provider.get_sku_availability("other-subscription", REGION)

        self.assertEqual(provider.call_counts["get_sku_availability"], 1)

    def test_probe_removal_is_limited_to_probe_created_for_same_subscription(self):
        provider = create_provider()
        probe_id = provider.new_capacity_probe(
            SUBSCRIPTION, REGION, "MockVmSize", [1, 2], 2, "probe-and-release"
        )

        self.assertEqual(probe_id, "mock-probe-1")
        self.assertEqual(
            provider.probe_requests[0],
            {
                "subscription_id": SUBSCRIPTION,
                "region": REGION,
                "size": "MockVmSize",
                "zones": (1, 2),
                "instances": 2,
                "mode": "probe-and-release",
            },
        )
        with self.assertRaisesRegex(ValueError, "not created by this provider"):
            provider.remove_capacity_probe("other-subscription", probe_id)

        provider.remove_capacity_probe(SUBSCRIPTION, probe_id)
        self.assertEqual(provider.removed_probe_ids, [probe_id])
        self.assertEqual(provider.call_counts["new_capacity_probe"], 1)
        self.assertEqual(provider.call_counts["remove_capacity_probe"], 2)
