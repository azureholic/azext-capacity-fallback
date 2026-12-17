"""Tests for bounded deployment attempts and placement fallback."""

import unittest
from pathlib import Path
from unittest.mock import patch

from azext_capacity_fallback.engine.candidates import CandidateError
from azext_capacity_fallback.engine.command import CommandResult
from azext_capacity_fallback.engine.errors import DeploymentFailure
from azext_capacity_fallback.engine.runner import run_deployment
from azext_capacity_fallback.providers.mock import MockProvider


SUBSCRIPTION = "11111111-1111-4111-8111-111111111111"


def sku_record(name, family, region, zones=("1", "2")):
    return {
        "name": name,
        "resourceType": "virtualMachines",
        "family": family,
        "locations": [region],
        "locationInfo": [{"location": region, "zones": list(zones)}],
        "capabilities": [{"name": "vCPUs", "value": "4"}],
        "restrictions": [],
    }


def usage(name, current=0, limit=100):
    return {"name": {"value": name}, "currentValue": current, "limit": limit}


def plan(
    *,
    regions=("region-a",),
    sizes=("size-a",),
    zones=None,
    attempts=None,
    allowed_regions=None,
):
    return {
        "apiVersion": "azcap/v1",
        "subscriptionId": SUBSCRIPTION,
        "quantity": {"instances": 1},
        "zones": zones or {"mode": "none"},
        "residency": {
            "allowedRegions": list(allowed_regions or regions),
        },
        "regions": list(regions),
        "sizes": list(sizes),
        **({"attempts": attempts} if attempts is not None else {}),
    }


def provider_for(regions, sizes, families=None, quota_by_region=None, zones=("1", "2")):
    families = families or {}
    sku_availability = {}
    quota_usage = {}
    zone_mappings = {}
    for region in regions:
        skus = [
            sku_record(size, families.get(size, "family-a"), region, zones)
            for size in sizes
        ]
        sku_availability[(SUBSCRIPTION, region)] = skus
        quota_usage[(SUBSCRIPTION, region)] = (
            quota_by_region.get(region)
            if quota_by_region is not None and region in quota_by_region
            else [usage("family-a"), usage("family-b"), usage("cores")]
        )
        zone_mappings.setdefault(SUBSCRIPTION, {})[region] = [
            {"logical": int(zone), "physical": f"{region}-physical-{zone}"}
            for zone in zones
        ]
    return MockProvider(sku_availability, quota_usage, zone_mappings)


def process(returncode=0):
    return CommandResult(returncode, "", "")


class FallbackRunnerTests(unittest.TestCase):
    def test_runs_first_viable_candidate_and_returns_structured_placement(self):
        selected_plan = plan()
        provider = provider_for(["region-a"], ["size-a"])
        with patch(
            "azext_capacity_fallback.engine.runner.run_command",
            return_value=process(),
        ) as run:
            result = run_deployment(
                selected_plan,
                ["deploy", "location={{location}}"],
                provider=provider,
                subscription_id=SUBSCRIPTION,
            )

        self.assertEqual(result.outcome, "deployed")
        self.assertEqual(result.chosen.region, "region-a")
        self.assertEqual(result.chosen.size, "size-a")
        self.assertEqual(result.attempts[0]["result"], "succeeded")
        self.assertEqual(run.call_args.args[0], ("deploy", "location=region-a"))

    def test_retries_capacity_failure_with_backoff_until_success(self):
        selected_plan = plan(attempts={
            "maxTotal": 3,
            "perCandidateRetries": 2,
            "backoffSeconds": 4,
        })
        provider = provider_for(["region-a"], ["size-a"])
        with patch(
            "azext_capacity_fallback.engine.runner.run_command",
            side_effect=(process(1), process(1), process()),
        ), patch(
            "azext_capacity_fallback.engine.runner.classify_failure",
            return_value=DeploymentFailure("CAPACITY", "AllocationFailed"),
        ), patch("azext_capacity_fallback.engine.runner.time.sleep") as sleep:
            result = run_deployment(
                selected_plan,
                ["deploy"],
                provider=provider,
                subscription_id=SUBSCRIPTION,
            )

        self.assertEqual(result.outcome, "deployed")
        self.assertEqual(len(result.attempts), 3)
        self.assertEqual(sleep.call_args_list, [unittest.mock.call(4), unittest.mock.call(4)])

    def test_unboxed_terraform_errors_retry_only_for_direct_invocations(self):
        selected_plan = plan(attempts={"maxTotal": 2, "perCandidateRetries": 1, "backoffSeconds": 0})
        capacity = 'Error: creating Linux Virtual Machine: Code="AllocationFailed" Message="Unavailable."'
        for executable, diagnostic, expected, attempts in (
            ("terraform", capacity, "deployed", 2),
            (str(Path.cwd() / "tools" / "terraform.exe"), capacity, "deployed", 2),
            ("deploy-wrapper", capacity, "failed", 1),
            ("terraform", capacity + "\nError: authentication failed", "failed", 1),
        ):
            with self.subTest(executable=executable, diagnostic=diagnostic), patch(
                "azext_capacity_fallback.engine.runner.run_command",
                side_effect=(CommandResult(1, "", diagnostic), process()),
            ) as run:
                result = run_deployment(
                    selected_plan, [executable, "apply"], provider=None, subscription_id=SUBSCRIPTION,
                    skip_preflight=True,
                )
                self.assertEqual(result.outcome, expected)
                self.assertEqual(run.call_count, attempts)

    def test_retries_nested_cli_capacity_failure_with_inline_exception_details(self):
        selected_plan = plan(attempts={"maxTotal": 2, "perCandidateRetries": 1, "backoffSeconds": 0})
        diagnostic = (
            "ERROR: (DeploymentFailed) Deployment failed.\n"
            "Code: DeploymentFailed\nMessage: Deployment failed.\nTarget: example-deployment\n"
            "Exception Details:\t(ResourceDeploymentFailure) Operation failed.\n"
            "\tCode: ResourceDeploymentFailure\n\tMessage: Operation failed.\n"
            "\tException Details:\t(AllocationFailed) Could not allocate capacity.\n"
            "\t\tCode: AllocationFailed\n\t\tMessage: Could not allocate capacity."
        )
        with patch(
            "azext_capacity_fallback.engine.runner.run_command",
            side_effect=(CommandResult(1, "", diagnostic), process()),
        ) as run:
            result = run_deployment(
                selected_plan, ["deploy"], provider=None, subscription_id=SUBSCRIPTION, skip_preflight=True,
            )

        self.assertEqual(result.outcome, "deployed")
        self.assertEqual(run.call_count, 2)
        self.assertEqual(result.attempts[0]["errorCode"], "AllocationFailed")

    def test_does_not_retry_or_advance_after_child_termination(self):
        selected_plan = plan(
            regions=("region-a", "region-b"),
            attempts={"maxTotal": 3, "perCandidateRetries": 1, "backoffSeconds": 0},
        )
        for returncode in (-15, -9):
            child = CommandResult(returncode, "", "ERROR: (AllocationFailed) Placement failed.")
            with self.subTest(returncode=returncode), patch(
                "azext_capacity_fallback.engine.runner.run_command",
                side_effect=(child, process()),
            ) as run:
                result = run_deployment(
                    selected_plan, ["deploy"], provider=None, subscription_id=SUBSCRIPTION, skip_preflight=True,
                )
                self.assertEqual(result.outcome, "failed")
                self.assertEqual(result.failure, DeploymentFailure("STOP"))
                run.assert_called_once()
                self.assertEqual(len(result.attempts), 1)

    def test_global_budget_counts_retries_and_marks_later_candidate_as_skipped(self):
        selected_plan = plan(
            regions=("region-a", "region-b"),
            attempts={"maxTotal": 1, "perCandidateRetries": 2, "backoffSeconds": 60},
        )
        provider = provider_for(["region-a", "region-b"], ["size-a"])
        with patch(
            "azext_capacity_fallback.engine.runner.run_command",
            return_value=process(1),
        ) as run, patch(
            "azext_capacity_fallback.engine.runner.classify_failure",
            return_value=DeploymentFailure("CAPACITY", "AllocationFailed"),
        ), patch("azext_capacity_fallback.engine.runner.time.sleep") as sleep:
            result = run_deployment(
                selected_plan,
                ["deploy"],
                provider=provider,
                subscription_id=SUBSCRIPTION,
            )

        self.assertEqual(result.outcome, "exhausted")
        self.assertEqual(run.call_count, 1)
        self.assertEqual(result.attempts[1]["reason"], "ATTEMPT_BUDGET_EXHAUSTED")
        sleep.assert_not_called()

    def test_stop_failure_does_not_attempt_another_candidate(self):
        selected_plan = plan(
            regions=("region-a", "region-b"),
            attempts={"maxTotal": 4, "perCandidateRetries": 1, "backoffSeconds": 0},
        )
        provider = provider_for(["region-a", "region-b"], ["size-a"])
        with patch(
            "azext_capacity_fallback.engine.runner.run_command",
            return_value=process(1),
        ) as run, patch(
            "azext_capacity_fallback.engine.runner.classify_failure",
            return_value=DeploymentFailure("STOP", "RequestDisallowedByPolicy"),
        ):
            result = run_deployment(
                selected_plan,
                ["deploy"],
                provider=provider,
                subscription_id=SUBSCRIPTION,
            )

        self.assertEqual(result.outcome, "failed")
        self.assertEqual(run.call_count, 1)
        self.assertEqual(result.failure.category, "STOP")

    def test_access_failure_suppresses_remaining_zones_for_same_region_and_size(self):
        selected_plan = plan(
            regions=("region-a", "region-b"),
            zones={"mode": "any", "count": 1},
        )
        provider = provider_for(["region-a", "region-b"], ["size-a"])
        with patch(
            "azext_capacity_fallback.engine.runner.run_command",
            side_effect=(process(1), process()),
        ) as run, patch(
            "azext_capacity_fallback.engine.runner.classify_failure",
            return_value=DeploymentFailure("ACCESS", "SkuNotAvailable"),
        ):
            result = run_deployment(
                selected_plan,
                ["deploy"],
                provider=provider,
                subscription_id=SUBSCRIPTION,
            )

        self.assertEqual(result.outcome, "deployed")
        self.assertEqual(run.call_count, 2)
        self.assertEqual(result.chosen.region, "region-b")
        self.assertIn("ACCESS_SUPPRESSED", [item.get("reason") for item in result.attempts])

    def test_quota_failure_skips_same_family_region_but_allows_other_family(self):
        selected_plan = plan(sizes=("size-a", "size-b", "size-c"))
        provider = provider_for(
            ["region-a"],
            ["size-a", "size-b", "size-c"],
            {"size-a": "family-a", "size-b": "family-a", "size-c": "family-b"},
        )
        with patch(
            "azext_capacity_fallback.engine.runner.run_command",
            side_effect=(process(1), process()),
        ) as run, patch(
            "azext_capacity_fallback.engine.runner.classify_failure",
            return_value=DeploymentFailure("QUOTA", "QuotaExceeded"),
        ):
            result = run_deployment(
                selected_plan,
                ["deploy"],
                provider=provider,
                subscription_id=SUBSCRIPTION,
            )

        self.assertEqual(result.outcome, "deployed")
        self.assertEqual(run.call_count, 2)
        self.assertEqual(result.chosen.size, "size-c")
        self.assertIn(
            "QUOTA_FAMILY_REGION_SUPPRESSED",
            [item.get("reason") for item in result.attempts],
        )

    def test_blocked_preflight_returns_without_running_command(self):
        selected_plan = plan()
        provider = provider_for(
            ["region-a"],
            ["size-a"],
            quota_by_region={
                "region-a": [
                    usage("family-a"),
                    usage("cores", current=100, limit=100),
                ],
            },
        )
        with patch(
            "azext_capacity_fallback.engine.runner.run_command",
        ) as run:
            result = run_deployment(
                selected_plan,
                ["deploy"],
                provider=provider,
                subscription_id=SUBSCRIPTION,
            )

        self.assertEqual(result.outcome, "blocked")
        run.assert_not_called()

    def test_skip_preflight_requires_discoverable_zone_set_and_still_enforces_residency(self):
        with self.assertRaisesRegex(CandidateError, "zone discovery"):
            run_deployment(
                plan(zones={"mode": "any", "count": 1}),
                ["deploy"],
                provider=None,
                subscription_id=SUBSCRIPTION,
                skip_preflight=True,
            )
        with self.assertRaisesRegex(CandidateError, "residency"):
            run_deployment(
                plan(regions=("region-a",), allowed_regions=("region-b",)),
                ["deploy"],
                provider=None,
                subscription_id=SUBSCRIPTION,
                skip_preflight=True,
            )

    def test_skip_preflight_quota_fallback_only_uses_different_regions(self):
        selected_plan = plan(
            regions=("region-a", "region-b"),
            sizes=("size-a", "size-b"),
        )
        with patch(
            "azext_capacity_fallback.engine.runner.run_command",
            side_effect=(process(1), process()),
        ) as run, patch(
            "azext_capacity_fallback.engine.runner.classify_failure",
            return_value=DeploymentFailure("QUOTA", "QuotaExceeded"),
        ):
            result = run_deployment(
                selected_plan,
                ["deploy"],
                provider=None,
                subscription_id=SUBSCRIPTION,
                skip_preflight=True,
            )

        self.assertEqual(result.outcome, "deployed")
        self.assertEqual(run.call_count, 2)
        self.assertEqual(result.chosen.region, "region-b")
        self.assertTrue(any("different regions" in note for note in result.notes))


if __name__ == "__main__":
    unittest.main()
