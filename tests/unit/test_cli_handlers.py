"""Tests for explicit CLI-boundary errors while commands are being implemented."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from azext_capacity_fallback.custom import deploy, explain, preflight


SUBSCRIPTION = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
INVALID_PLAN_FIXTURE = Path(__file__).parents[1] / "fixtures" / "invalid_plan.json"


def valid_plan():
    return {
        "apiVersion": "azcap/v1",
        "subscriptionId": SUBSCRIPTION,
        "quantity": {"instances": 1},
        "zones": {"mode": "none"},
        "residency": {"allowedRegions": ["eastus"]},
        "regions": ["eastus"],
        "sizes": ["Standard_D2s_v5"],
    }


class CliHandlerTests(TestCase):
    """Keep input, provider, and not-yet-implemented outcomes distinct."""

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        patcher = patch.dict(os.environ, {}, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def plan_path(self, payload):
        path = os.path.join(self.temp.name, "plan.json")
        with open(path, "w", encoding="utf-8") as file:
            json.dump(payload, file)
        return path

    def test_invalid_plan_is_exit_two_without_echoing_subscription(self):
        path = self.plan_path({**valid_plan(), "subscriptionId": "sensitive-invalid-value"})
        with self.assertRaises(SystemExit) as raised:
            preflight(None, path)
        self.assertEqual(raised.exception.code, 2)

    def test_invalid_plan_stops_before_provider_or_deployment_path(self):
        for handler in (preflight, deploy):
            with self.subTest(handler=handler.__name__):
                with patch("azext_capacity_fallback.custom._unavailable") as unavailable:
                    with self.assertRaises(SystemExit) as raised:
                        handler(None, str(INVALID_PLAN_FIXTURE))
                self.assertEqual(raised.exception.code, 2)
                unavailable.assert_not_called()

    def test_missing_plan_is_exit_twenty_one(self):
        path = os.path.join(self.temp.name, "missing.json")
        with self.assertRaises(SystemExit) as raised:
            preflight(None, path)
        self.assertEqual(raised.exception.code, 21)

    def test_valid_preflight_and_deploy_report_not_implemented_as_exit_twenty_one(self):
        path = self.plan_path(valid_plan())
        with self.assertRaises(SystemExit) as raised:
            preflight(None, path)
        self.assertEqual(raised.exception.code, 21)
        with self.assertRaises(SystemExit) as raised:
            deploy(None, path, command=["--", "echo", "deployment"])
        self.assertEqual(raised.exception.code, 21)

    def test_deploy_requires_wrapped_command(self):
        path = self.plan_path(valid_plan())
        with self.assertRaises(SystemExit) as raised:
            deploy(None, path)
        self.assertEqual(raised.exception.code, 2)
        with self.assertRaises(SystemExit) as raised:
            deploy(None, path, command=["--"])
        self.assertEqual(raised.exception.code, 2)

    def test_explicit_subscription_conflict_is_exit_two(self):
        path = self.plan_path(valid_plan())
        with self.assertRaises(SystemExit) as raised:
            preflight(None, path, "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
        self.assertEqual(raised.exception.code, 2)

    def test_explain_requires_its_explicit_output_path(self):
        with self.assertRaises(SystemExit) as raised:
            explain(None, "", "")
        self.assertEqual(raised.exception.code, 2)
        with self.assertRaises(SystemExit) as raised:
            explain(None, "decision.json", "report.md")
        self.assertEqual(raised.exception.code, 21)
