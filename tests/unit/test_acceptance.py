"""Cross-component acceptance checks for safe fallback behavior."""

import unittest
from unittest.mock import patch

from azext_capacity_fallback.engine.command import CommandResult
from azext_capacity_fallback.engine.runner import run_deployment
from azext_capacity_fallback.providers.mock import MockProvider


SUBSCRIPTION = "11111111-1111-4111-8111-111111111111"


def acceptance_plan():
    return {
        "apiVersion": "azcap/v1",
        "subscriptionId": SUBSCRIPTION,
        "quantity": {"instances": 1},
        "zones": {"mode": "none"},
        "residency": {"allowedRegions": ["region-a", "region-b"]},
        "regions": ["region-a", "region-b"],
        "sizes": ["size-a"],
        "attempts": {
            "maxTotal": 2,
            "perCandidateRetries": 0,
            "backoffSeconds": 0,
        },
    }


def acceptance_provider():
    sku_records = {
        (SUBSCRIPTION, region): [
            {
                "name": "size-a",
                "resourceType": "virtualMachines",
                "family": "family-a",
                "locations": [region],
                "locationInfo": [{"location": region, "zones": ["1"]}],
                "capabilities": [{"name": "vCPUs", "value": "4"}],
                "restrictions": [],
            }
        ]
        for region in ("region-a", "region-b")
    }
    quota_records = {
        (SUBSCRIPTION, region): [
            {"name": {"value": "family-a"}, "currentValue": 0, "limit": 100},
            {"name": {"value": "cores"}, "currentValue": 0, "limit": 100},
        ]
        for region in ("region-a", "region-b")
    }
    zone_mappings = {
        SUBSCRIPTION: {
            region: [{"logical": 1, "physical": f"{region}-zone-1"}]
            for region in ("region-a", "region-b")
        }
    }
    return MockProvider(sku_records, quota_records, zone_mappings)


class AcceptanceTests(unittest.TestCase):
    def test_policy_error_stops_before_another_resident_candidate(self):
        provider = acceptance_provider()
        command_failure = CommandResult(
            1,
            "",
            "ERROR: (RequestDisallowedByPolicy) Deployment denied by policy.",
        )

        with patch(
            "azext_capacity_fallback.engine.runner.run_command",
            return_value=command_failure,
        ) as run_command:
            result = run_deployment(
                acceptance_plan(),
                ["deploy"],
                provider=provider,
                subscription_id=SUBSCRIPTION,
            )

        self.assertEqual(result.outcome, "failed")
        self.assertEqual(result.failure.category, "STOP")
        self.assertEqual(run_command.call_count, 1)
        self.assertEqual(result.attempts[0]["region"], "region-a")
