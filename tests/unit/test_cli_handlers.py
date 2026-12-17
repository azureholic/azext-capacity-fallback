"""Tests for explicit CLI-boundary errors."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from azext_capacity_fallback.custom import deploy, explain, preflight
from azext_capacity_fallback.engine.command import CommandResult
from azext_capacity_fallback.engine.preflight import QuotaWarning
from azext_capacity_fallback.engine.request_draft import REQUEST_DRAFT_PATH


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
    """Keep input, provider, and execution outcomes distinct."""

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
                with patch(
                    "azext_capacity_fallback.custom.AzCliProvider"
                ) as provider, patch(
                    "azext_capacity_fallback.custom.run_deployment"
                ) as run_deployment:
                    with self.assertRaises(SystemExit) as raised:
                        handler(None, str(INVALID_PLAN_FIXTURE))
                self.assertEqual(raised.exception.code, 2)
                provider.assert_not_called()
                run_deployment.assert_not_called()

    def test_missing_plan_is_exit_twenty_one(self):
        path = os.path.join(self.temp.name, "missing.json")
        with self.assertRaises(SystemExit) as raised:
            preflight(None, path)
        self.assertEqual(raised.exception.code, 21)

    def test_valid_preflight_and_deploy_require_cli_context(self):
        path = self.plan_path(valid_plan())
        with self.assertRaises(SystemExit) as raised:
            preflight(None, path)
        self.assertEqual(raised.exception.code, 21)
        with self.assertRaises(SystemExit) as raised:
            deploy(None, path, deployment_command=["--", "echo", "deployment"])
        self.assertEqual(raised.exception.code, 21)

    def test_deploy_preserves_success_blocked_exhausted_and_stop_exit_codes(self):
        path = self.plan_path(valid_plan())
        command_context = SimpleNamespace(cli_ctx=object())
        result = SimpleNamespace(
            outcome="deployed",
            chosen=SimpleNamespace(region="eastus", size="size-a", zones=()),
            attempts=({"result": "failed"},),
            notes=(),
            preflight=SimpleNamespace(
                blocker_summary={"access": 1, "quota": 0, "zones": 0},
                warnings=(QuotaWarning("eastus", "size-a", "regional", 80.0),),
            ),
            failure=SimpleNamespace(
                category="STOP",
                error_code="RequestDisallowedByPolicy",
            ),
            last_returncode=None,
        )
        with patch("azext_capacity_fallback.custom.AzCliProvider"), patch(
            "azext_capacity_fallback.custom.run_deployment",
            return_value=result,
        ), patch("azext_capacity_fallback.custom._write_deploy_outputs"):
            for outcome, expected_code in (
                ("deployed", 0),
                ("blocked", 10),
                ("exhausted", 11),
                ("failed", 20),
            ):
                with self.subTest(outcome=outcome):
                    result.outcome = outcome
                    if expected_code == 0:
                        with self.assertLogs("cli.azext_capacity_fallback.custom", level="WARNING") as logs:
                            returned = deploy(
                                command_context, path, deployment_command=["--", "echo", "deployment"],
                            )
                        self.assertIn("Projected regional vCPU quota usage is 80.0%", "\n".join(logs.output))
                        self.assertEqual(
                            returned,
                            {
                                "location": "eastus",
                                "vmSize": "size-a",
                                "zones": [],
                                "outcome": "deployed",
                            },
                        )
                    else:
                        with self.assertRaises(SystemExit) as raised:
                            deploy(
                                command_context,
                                path,
                                deployment_command=["--", "echo", "deployment"],
                            )
                        self.assertEqual(raised.exception.code, expected_code)

    def test_failed_deploy_logs_metadata_without_replaying_unlabeled_child_output(self):
        context = SimpleNamespace(cli_ctx=object())
        path = self.plan_path({
            **valid_plan(),
            "attempts": {"maxTotal": 1, "perCandidateRetries": 0, "backoffSeconds": 0},
        })
        for returncode, output, exit_code, reported in (
            (7, "ERROR: (AllocationFailed) Placement failed.", 11, "exhausted after 1 command attempts"),
            (8, "ERROR: (RequestDisallowedByPolicy) Policy denied.", 20, "RequestDisallowedByPolicy"),
            (-15, "ERROR: (AllocationFailed) Placement failed.", 20, "terminated by signal 15"),
        ):
            child = CommandResult(returncode, "synthetic-opaque-stdout\n", f"synthetic-opaque-stderr\n{output}")
            for include_identifiers in (False, True):
                with self.subTest(returncode=returncode, include_identifiers=include_identifiers), patch(
                    "azext_capacity_fallback.engine.runner.run_command", return_value=child,
                ) as run, self.assertLogs("cli.azext_capacity_fallback.custom", level="ERROR") as logs:
                    with self.assertRaises(SystemExit) as raised:
                        deploy(
                            context, path, skip_preflight=True, include_identifiers=include_identifiers,
                            deployment_command=["--", "deploy"],
                        )
                    self.assertEqual(raised.exception.code, exit_code)
                    run.assert_called_once()
                    diagnostics = "\n".join(logs.output)
                    self.assertIn(reported, diagnostics)
                    self.assertNotIn("synthetic-opaque-", diagnostics)
                    self.assertNotIn(output, diagnostics)

    def test_deploy_requires_wrapped_command(self):
        path = self.plan_path(valid_plan())
        with self.assertRaises(SystemExit) as raised:
            deploy(None, path)
        self.assertEqual(raised.exception.code, 2)
        with self.assertRaises(SystemExit) as raised:
            deploy(None, path, deployment_command=["--"])
        self.assertEqual(raised.exception.code, 2)

    def test_deploy_rejects_unsupported_cleanup_and_probes_before_execution(self):
        context = SimpleNamespace(cli_ctx=object())
        for unsupported in (
            {"onFailedAttempt": "delete-deployment-resources"},
            {"odcr": {"probe": True}},
        ):
            with self.subTest(unsupported=unsupported), patch(
                "azext_capacity_fallback.custom.run_deployment",
            ) as run, self.assertRaises(SystemExit) as raised:
                deploy(
                    context, self.plan_path({**valid_plan(), **unsupported}),
                    skip_preflight=True, deployment_command=["--", "deploy"],
                )
            self.assertEqual(raised.exception.code, 2)
            run.assert_not_called()

    def test_request_draft_rejects_output_aliases_before_deployment_or_writes(self):
        context = SimpleNamespace(cli_ctx=object())
        for field in ("decisionLog", "paramsFile"):
            alias = str(Path.cwd() / "outputs" / ".." / REQUEST_DRAFT_PATH)
            path = self.plan_path({**valid_plan(), "outputs": {field: alias}})
            with self.subTest(field=field):
                with patch("azext_capacity_fallback.custom.run_deployment") as run, patch(
                    "azext_capacity_fallback.custom.write_decision_log",
                ) as write_log, patch(
                    "azext_capacity_fallback.custom.write_request_draft",
                ) as write_draft, self.assertRaises(SystemExit) as raised:
                    deploy(
                        context, path, emit_request_draft=True, skip_preflight=True,
                        params_file_mode=(field == "paramsFile"), deployment_command=["--", "deploy"],
                    )
                self.assertEqual(raised.exception.code, 2)
                run.assert_not_called()
                write_log.assert_not_called()
                write_draft.assert_not_called()

    def test_deploy_hands_off_plan_subscription_and_rejects_mismatch_before_child(self):
        path = self.plan_path(valid_plan())
        other_subscription = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
        context = SimpleNamespace(cli_ctx=SimpleNamespace(data={"subscription_id": other_subscription}))
        command = ["--", "az", "deployment", "group", "create"]
        with patch("azext_capacity_fallback.engine.runner.run_command") as child:
            with self.assertRaises(SystemExit) as raised:
                deploy(
                    context, path, skip_preflight=True,
                    deployment_command=[*command, "--subscription", other_subscription],
                )
            self.assertEqual(raised.exception.code, 2)
            child.assert_not_called()

            child.return_value.returncode = 0
            result = deploy(context, path, skip_preflight=True, deployment_command=command)
            self.assertEqual(result["outcome"], "deployed")
            child.assert_called_once_with((*command[1:], "--subscription", SUBSCRIPTION))

    def test_explicit_subscription_conflict_is_exit_two(self):
        path = self.plan_path(valid_plan())
        with self.assertRaises(SystemExit) as raised:
            preflight(None, path, "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
        self.assertEqual(raised.exception.code, 2)

    def test_explain_missing_input_is_exit_two(self):
        with self.assertRaises(SystemExit) as raised:
            explain(None, "", "")
        self.assertEqual(raised.exception.code, 2)
        with self.assertRaises(SystemExit) as raised:
            explain(None, "decision.json", "report.md")
        self.assertEqual(raised.exception.code, 2)
