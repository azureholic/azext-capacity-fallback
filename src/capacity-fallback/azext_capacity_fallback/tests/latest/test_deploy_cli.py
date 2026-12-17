"""Offline Azure CLI contracts for bounded deployment fallback."""

import json
import sys
import tempfile
from pathlib import Path
from unittest import TestCase
from zipfile import ZipFile

from azext_capacity_fallback.tests.latest.test_extension import ExtensionContractHelpers


SUBSCRIPTION = "11111111-1111-4111-8111-111111111111"


class DeployCommandContractTests(ExtensionContractHelpers, TestCase):
    """Verify deployment outcomes through an installed wheel and mocked APIs."""

    def test_deploy_cli_command_fallback_decision_log_and_exit_codes(self):
        extension_root = Path(__file__).resolve().parents[3]
        repository_root = Path(__file__).resolve().parents[5]

        with tempfile.TemporaryDirectory(prefix="azcap-deploy-contract-") as directory:
            temporary_root = Path(directory)
            wheel_dir = temporary_root / "wheels"
            working_directory = temporary_root / "outside-repository"
            wheel_dir.mkdir()
            working_directory.mkdir()
            environment = self._offline_environment(temporary_root)
            wheel_path = self._build_wheel(
                repository_root,
                extension_root,
                wheel_dir,
                environment,
            )
            self._install_wheel(working_directory, environment, wheel_path)
            environment.pop("AZCAP_FAKE_MODE", None)

            call_log = working_directory / "requests.log"
            self._install_mock_arm_transport(
                working_directory,
                environment,
                call_log,
            )
            with ZipFile(wheel_path) as wheel:
                decision_schema = json.loads(
                    wheel.read(
                        "azext_capacity_fallback/schema/azcap.decision.schema.json"
                    )
                )
            from jsonschema import FormatChecker, validate

            def plan_payload(name, regions=("region-a",), attempts=None):
                payload = {
                    "apiVersion": "azcap/v1",
                    "subscriptionId": SUBSCRIPTION,
                    "quantity": {"instances": 1},
                    "zones": {"mode": "none"},
                    "residency": {"allowedRegions": list(regions)},
                    "regions": list(regions),
                    "sizes": ["Standard_D2s_v5"],
                    "outputs": {
                        "decisionLog": str(working_directory / f"{name}.json")
                    },
                }
                if attempts is not None:
                    payload["attempts"] = attempts
                return payload

            def invoke(
                name,
                payload,
                command,
                *,
                options=(),
                output="json",
                env=environment,
            ):
                plan_path = working_directory / f"{name}-plan.json"
                plan_path.write_text(json.dumps(payload), encoding="utf-8")
                return self._run_cli(
                    working_directory,
                    env,
                    "capacity-fallback",
                    "deploy",
                    "--plan",
                    str(plan_path),
                    "--output",
                    output,
                    *options,
                    "--",
                    *command,
                )

            def read_decision(name, expected_outcome):
                decision = json.loads(
                    (working_directory / f"{name}.json").read_text(encoding="utf-8")
                )
                validate(
                    decision,
                    decision_schema,
                    format_checker=FormatChecker(),
                )
                self.assertEqual(decision["outcome"], expected_outcome)
                return decision

            argument_values = [
                "region-a",
                "Standard_D2s_v5",
                "",
                SUBSCRIPTION,
                "argument with spaces",
                "--output",
                "json",
                "&&",
            ]
            command_check = (
                "import sys; expected = "
                f"{argument_values!r}; raise SystemExit(sys.argv[1:] != expected)"
            )
            skipped = invoke(
                "skip-preflight",
                plan_payload("skip-preflight"),
                [
                    sys.executable,
                    "-c",
                    command_check,
                    "{{location}}",
                    "{{vmSize}}",
                    "{{zones}}",
                    "{{subscriptionId}}",
                    "argument with spaces",
                    "--output",
                    "json",
                    "&&",
                ],
                options=("--skip-preflight",),
            )
            self.assertEqual(skipped.returncode, 0, skipped.stdout + skipped.stderr)
            self.assertEqual(
                json.loads(skipped.stdout),
                {
                    "location": "region-a",
                    "vmSize": "Standard_D2s_v5",
                    "zones": [],
                    "outcome": "deployed",
                },
            )
            self.assertNotIn("argument with spaces", skipped.stdout)
            self.assertFalse((working_directory / "azcap-request-draft.md").exists())
            read_decision("skip-preflight", "deployed")

            queried = invoke(
                "skip-preflight-query",
                plan_payload("skip-preflight-query"),
                [
                    sys.executable,
                    "-c",
                    command_check,
                    "{{location}}",
                    "{{vmSize}}",
                    "{{zones}}",
                    "{{subscriptionId}}",
                    "argument with spaces",
                    "--output",
                    "json",
                    "&&",
                ],
                options=("--skip-preflight", "--query", "location"),
                output="tsv",
            )
            self.assertEqual(queried.returncode, 0, queried.stdout + queried.stderr)
            self.assertEqual(queried.stdout.strip(), "region-a")
            read_decision("skip-preflight-query", "deployed")

            fallback_plan = plan_payload(
                "fallback",
                regions=("region-a", "region-b"),
                attempts={
                    "maxTotal": 2,
                    "perCandidateRetries": 0,
                    "backoffSeconds": 0,
                },
            )
            fallback_plan["outputs"]["paramsFile"] = str(working_directory / "candidate parameters.auto.tfvars.json")
            observed_params = working_directory / "observed-params.jsonl"
            fallback_code = (
                "import json,pathlib,sys; "
                "params=json.loads(pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')); "
                "pathlib.Path(sys.argv[2]).open('a', encoding='utf-8').write(json.dumps(params)+'\\n'); "
                "region=params['location']; "
                "sys.stderr.write('ERROR: (AllocationFailed) capacity unavailable\\n') "
                "if region == 'region-a' else None; "
                "raise SystemExit(1 if region == 'region-a' else 0)"
            )
            fallback = invoke(
                "fallback",
                fallback_plan,
                [sys.executable, "-c", fallback_code, "{{paramsFile}}", str(observed_params)],
                options=("--params-file-mode",),
            )
            fallback_details = fallback.stdout + fallback.stderr
            fallback_decision_path = working_directory / "fallback.json"
            if fallback_decision_path.is_file():
                fallback_details += fallback_decision_path.read_text(encoding="utf-8")
            self.assertEqual(fallback.returncode, 0, fallback_details)
            self.assertEqual(
                json.loads(fallback.stdout),
                {
                    "location": "region-b",
                    "vmSize": "Standard_D2s_v5",
                    "zones": [],
                    "outcome": "deployed",
                },
            )
            deployment_attempts = [
                item
                for item in read_decision("fallback", "deployed")["attempts"]
                if item["phase"] == "deploy"
            ]
            self.assertEqual(
                [(item["region"], item["result"]) for item in deployment_attempts],
                [("region-a", "failed"), ("region-b", "succeeded")],
            )
            self.assertEqual(
                [json.loads(line) for line in observed_params.read_text(encoding="utf-8").splitlines()],
                [
                    {"location": "region-a", "vmSize": "Standard_D2s_v5", "zones": []},
                    {"location": "region-b", "vmSize": "Standard_D2s_v5", "zones": []},
                ],
            )

            blocked_environment = dict(environment)
            blocked_environment["AZCAP_FAKE_MODE"] = "blocked"
            blocked = invoke(
                "blocked",
                plan_payload("blocked"),
                [sys.executable, "-c", "print('SHOULD_NOT_RUN')"],
                env=blocked_environment,
            )
            self.assertEqual(blocked.returncode, 10, blocked.stdout + blocked.stderr)
            self.assertEqual(blocked.stdout, "")
            self.assertNotIn("SHOULD_NOT_RUN", blocked.stderr)
            read_decision("blocked", "blocked")

            exhausted = invoke(
                "exhausted",
                plan_payload(
                    "exhausted",
                    attempts={
                        "maxTotal": 2,
                        "perCandidateRetries": 1,
                        "backoffSeconds": 0,
                    },
                ),
                [
                    sys.executable,
                    "-c",
                    "import sys; sys.stderr.write("
                    "'ERROR: (AllocationFailed) capacity unavailable\\n'); "
                    "raise SystemExit(1)",
                ],
                options=("--emit-request-draft",),
            )
            self.assertEqual(exhausted.returncode, 11, exhausted.stdout + exhausted.stderr)
            self.assertEqual(exhausted.stdout, "")
            request_draft = working_directory / "azcap-request-draft.md"
            self.assertTrue(request_draft.is_file())
            self.assertIn(
                "no request was filed",
                request_draft.read_text(encoding="utf-8"),
            )
            exhausted_decision = read_decision("exhausted", "exhausted")
            self.assertNotIn("chosen", exhausted_decision)
            exhausted_attempts = [
                item
                for item in exhausted_decision["attempts"]
                if item["phase"] == "deploy"
            ]
            self.assertEqual(len(exhausted_attempts), 2)

            stop_log = working_directory / "stop-attempts.log"
            stop_code = (
                "import pathlib,sys; "
                "pathlib.Path(sys.argv[2]).open('a').write(sys.argv[1]+'\\n'); "
                "print('synthetic-opaque-stdout'); "
                "sys.stderr.write('synthetic-opaque-stderr\\n'); "
                "sys.stderr.write('ERROR: (RequestDisallowedByPolicy) policy denied\\n'); "
                "raise SystemExit(1)"
            )
            stopped = invoke(
                "stopped",
                plan_payload("stopped", regions=("region-a", "region-b")),
                [sys.executable, "-c", stop_code, "{{location}}", str(stop_log)],
                options=("--include-identifiers",),
            )
            self.assertEqual(stopped.returncode, 20, stopped.stdout + stopped.stderr)
            self.assertEqual(stopped.stdout, "")
            self.assertIn("RequestDisallowedByPolicy", stopped.stderr)
            self.assertIn("Wrapped deployment command exited with code 1.", stopped.stderr)
            self.assertNotIn("synthetic-opaque-", stopped.stderr)
            self.assertNotIn("policy denied", stopped.stderr)
            self.assertEqual(
                stop_log.read_text(encoding="utf-8").splitlines(),
                ["region-a"],
            )
            self.assertNotIn("chosen", read_decision("stopped", "failed"))

            launch_failed = invoke(
                "launch-failed",
                plan_payload("launch-failed"),
                [str(working_directory / "missing-deployment-command.exe")],
                options=("--skip-preflight",),
            )
            self.assertEqual(launch_failed.returncode, 21, launch_failed.stdout + launch_failed.stderr)
            self.assertEqual(launch_failed.stdout, "")
            self.assertIn("Deployment pre-flight or execution failed", launch_failed.stderr)
            self.assertFalse((working_directory / "launch-failed.json").exists())
