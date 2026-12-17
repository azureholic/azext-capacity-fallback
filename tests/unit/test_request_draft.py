"""Tests for explicitly requested, human-reviewed support drafts."""

import json
import os
import unittest
from contextlib import chdir
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from azext_capacity_fallback.custom import deploy
from azext_capacity_fallback.engine.output import write_request_draft
from azext_capacity_fallback.engine.preflight import evaluate_preflight
from azext_capacity_fallback.engine.request_draft import (
    REQUEST_DRAFT_PATH,
    render_request_draft,
    should_emit_request_draft,
)
from azext_capacity_fallback.providers.mock import MockProvider


SUBSCRIPTION = "11111111-1111-4111-8111-111111111111"
PRIVATE_WORKLOAD = "customer-private-workload"
FAMILY = "standardDSv5Family"


def plan():
    return {
        "apiVersion": "azcap/v1",
        "subscriptionId": SUBSCRIPTION,
        "workload": PRIVATE_WORKLOAD,
        "quantity": {"instances": 2},
        "zones": {"mode": "none"},
        "residency": {"allowedRegions": ["region-a"]},
        "regions": ["region-a"],
        "sizes": ["Standard_D2s_v5", "Standard_D4s_v5"],
        "regionOverrides": {
            "region-a": {"resourceGroup": "private-resource-group"},
        },
    }


def preflight_result(capacity_plan):
    provider = MockProvider(
        sku_availability={
            (SUBSCRIPTION, "region-a"): [
                {
                    "name": "Standard_D2s_v5",
                    "resourceType": "virtualMachines",
                    "family": FAMILY,
                    "locations": ["region-a"],
                    "locationInfo": [{"location": "region-a", "zones": []}],
                    "capabilities": [{"name": "vCPUs", "value": "4"}],
                    "restrictions": [],
                }
            ]
        },
        quota_usage={
            (SUBSCRIPTION, "region-a"): [
                {"name": {"value": FAMILY}, "currentValue": 14, "limit": 16},
                {"name": {"value": "cores"}, "currentValue": 8, "limit": 100},
            ]
        },
        zone_mappings={
            SUBSCRIPTION: {
                "region-a": ({"logical": 1, "physical": "region-a-az1"},)
            }
        },
    )
    result = evaluate_preflight(capacity_plan, provider, SUBSCRIPTION)
    return result, provider


class RequestDraftTests(unittest.TestCase):
    def test_request_draft_is_opt_in_and_limited_to_quota_block_or_exhaustion(self):
        cases = (
            (False, "blocked", 1, False),
            (True, "blocked", 1, True),
            (True, "blocked", 0, False),
            (True, "exhausted", 0, True),
            (True, "failed", 1, False),
            (True, "deployed", 1, False),
        )
        for enabled, outcome, quota_blockers, expected in cases:
            with self.subTest(enabled=enabled, outcome=outcome, quota=quota_blockers):
                self.assertEqual(
                    should_emit_request_draft(
                        enabled,
                        outcome,
                        {"access": 0, "quota": quota_blockers, "zones": 0},
                    ),
                    expected,
                )

    def test_draft_includes_quota_position_vcpus_and_attempt_errors_redacted_by_default(self):
        capacity_plan = plan()
        preflight, provider = preflight_result(capacity_plan)
        call_counts = dict(provider.call_counts)
        draft = render_request_draft(
            capacity_plan,
            preflight,
            "exhausted",
            (
                {
                    "phase": "deploy",
                    "region": "region-a",
                    "size": "Standard_D2s_v5",
                    "zones": [],
                    "result": "failed",
                    "errorCode": (
                        "ZonalAllocationFailed; Authorization: "
                        "Bearer request-secret-synthetic"
                    ),
                },
            ),
        )

        self.assertIn("**Service type:** virtualMachines", draft)
        self.assertIn("**Requested instances:** 2", draft)
        self.assertIn("**Zone need:**", draft)
        self.assertIn("region\\-a", draft)
        self.assertIn("Standard\\_D2s\\_v5", draft)
        self.assertIn("Standard\\_D4s\\_v5", draft)
        self.assertIn("Ranked sizes and requested vCPUs", draft)
        self.assertIn("Alternatives and errors", draft)
        self.assertIn("Requested total vCPUs", draft)
        self.assertIn("Family \\(standardDSv5Family\\) | 14 | 16 | 8 | 6", draft)
        self.assertIn("Regional cores | 8 | 100 | 8 | 0", draft)
        self.assertIn("QUOTA\\_FAMILY\\_SHORT", draft)
        self.assertIn("ZonalAllocationFailed", draft)
        self.assertIn(r"\[REDACTED\]", draft)
        self.assertNotIn(PRIVATE_WORKLOAD, draft)
        self.assertNotIn(SUBSCRIPTION, draft)
        self.assertNotIn("private-resource-group", draft)
        self.assertNotIn("request-secret-synthetic", draft)
        self.assertIn("Business impact:", draft)
        self.assertIn("Needed by:", draft)
        self.assertIn("Support request number:", draft)
        self.assertIn("no request was filed", draft)
        self.assertEqual(provider.call_counts, call_counts)

    def test_identifier_opt_in_and_skipped_preflight_keep_missing_values_explicit(self):
        capacity_plan = plan()
        preflight, _ = preflight_result(capacity_plan)
        draft = render_request_draft(
            capacity_plan,
            preflight,
            "exhausted",
            (),
            include_identifiers=True,
        )

        self.assertIn("customer\\-private\\-workload", draft)
        self.assertIn(r"\[Confirm from the SKU vCPU capability\]", draft)

    def test_writer_uses_fixed_draft_path_in_current_directory(self):
        capacity_plan = plan()
        preflight, _ = preflight_result(capacity_plan)
        with TemporaryDirectory() as directory, chdir(directory):
            output_path = write_request_draft(
                capacity_plan,
                preflight,
                "blocked",
                (),
            )
            draft_path = os.path.join(directory, REQUEST_DRAFT_PATH)
            with open(draft_path, encoding="utf-8") as file:
                contents = file.read()

        self.assertEqual(str(output_path), REQUEST_DRAFT_PATH)
        self.assertIn("Human-reviewed capacity request draft", contents)

    def test_deploy_emits_draft_only_for_opted_in_quota_block_or_exhaustion(self):
        capacity_plan = plan()
        result = SimpleNamespace(
            outcome="blocked",
            chosen=None,
            attempts=(),
            notes=(),
            preflight=SimpleNamespace(
                blocker_summary={"access": 0, "quota": 1, "zones": 0},
                warnings=(),
            ),
            failure=None,
            last_command_result=None,
        )
        command_context = SimpleNamespace(
            cli_ctx=SimpleNamespace(data={"subscription_id": SUBSCRIPTION})
        )
        cases = (
            ("blocked", True, True),
            ("blocked", False, False),
            ("exhausted", True, True),
        )
        with TemporaryDirectory() as directory, chdir(directory):
            plan_path = os.path.join(directory, "plan.json")
            with open(plan_path, "w", encoding="utf-8") as file:
                json.dump(capacity_plan, file)
            for outcome, enabled, expected in cases:
                with self.subTest(outcome=outcome, enabled=enabled):
                    result.outcome = outcome
                    with patch("azext_capacity_fallback.custom.AzCliProvider"), patch(
                        "azext_capacity_fallback.custom.run_deployment",
                        return_value=result,
                    ), patch(
                        "azext_capacity_fallback.custom._write_deploy_outputs"
                    ), patch(
                        "azext_capacity_fallback.custom.write_request_draft"
                    ) as write_draft:
                        with self.assertRaises(SystemExit) as raised:
                            deploy(
                                command_context,
                                plan_path,
                                emit_request_draft=enabled,
                                deployment_command=["--", "echo", "deployment"],
                            )
                    self.assertEqual(
                        raised.exception.code,
                        10 if outcome == "blocked" else 11,
                    )
                    self.assertEqual(write_draft.called, expected)


if __name__ == "__main__":
    unittest.main()
