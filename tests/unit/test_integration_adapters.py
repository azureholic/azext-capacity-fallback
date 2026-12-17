"""Offline contract tests for the GitHub, Azure DevOps, and azd adapters."""

import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import yaml

from azext_capacity_fallback.engine.command import CommandResult
from azext_capacity_fallback.engine.preflight import evaluate_preflight
from azext_capacity_fallback.engine.runner import run_deployment
from azext_capacity_fallback.providers.mock import MockProvider


ROOT = Path(__file__).resolve().parents[2]
SUBSCRIPTION = "11111111-1111-4111-8111-111111111111"
FAMILY = "standardDSv5Family"
ACTION = yaml.safe_load((ROOT / "action.yml").read_text(encoding="utf-8"))
AZDO_TEMPLATE = yaml.safe_load(
    (ROOT / "templates" / "azdo" / "azcap-steps.yml").read_text(encoding="utf-8")
)
AZD_HOOK = runpy.run_path(
    str(ROOT / "examples" / "azd" / "hooks" / "preprovision.py"),
    run_name="azd_preprovision_test",
)


def _placement(outcome="ready"):
    """Evaluate one synthetic placement with MockProvider."""
    plan = {
        "apiVersion": "azcap/v1",
        "subscriptionId": SUBSCRIPTION,
        "quantity": {"instances": 2},
        "zones": {"mode": "any", "count": 2},
        "residency": {"allowedRegions": ["region-a"]},
        "regions": ["region-a"],
        "sizes": ["size-a"],
    }
    provider = MockProvider(
        {
            (SUBSCRIPTION, "region-a"): [
                {
                    "name": "size-a",
                    "resourceType": "virtualMachines",
                    "family": FAMILY,
                    "locations": ["region-a"],
                    "locationInfo": [{"location": "region-a", "zones": ["1", "2"]}],
                    "capabilities": [{"name": "vCPUs", "value": "4"}],
                    "restrictions": [],
                }
            ]
        },
        {
            (SUBSCRIPTION, "region-a"): [
                {"name": {"value": FAMILY}, "currentValue": 0, "limit": 100},
                {"name": {"value": "cores"}, "currentValue": 0, "limit": 100},
            ]
        },
        {
            SUBSCRIPTION: {
                "region-a": [
                    {"logical": 1, "physical": "region-a-az1"},
                    {"logical": 2, "physical": "region-a-az2"},
                ]
            }
        },
    )
    if outcome == "deployed":
        with patch(
            "azext_capacity_fallback.engine.runner.run_command",
            return_value=CommandResult(0, "", ""),
        ):
            result = run_deployment(
                plan,
                ["synthetic-deployment"],
                provider=provider,
                subscription_id=SUBSCRIPTION,
            )
    else:
        result = evaluate_preflight(plan, provider, SUBSCRIPTION)

    if result.chosen is None:
        raise AssertionError("Synthetic MockProvider did not produce a placement.")
    return {
        "location": result.chosen.region,
        "vmSize": result.chosen.size,
        "zones": list(result.chosen.zones or ()),
        "outcome": result.outcome,
    }


def _embedded_python(script):
    """Extract the Python body from a literal Bash heredoc."""
    lines = script.splitlines()
    start = lines.index("python - <<'PY'") + 1
    end = lines.index("PY", start)
    return "\n".join(lines[start:end])


def _cli_response(calls, cli_prefix, *, outcome="ready", returncode=0, stderr=""):
    """Mock `az` while retaining the adapter's real argument boundary."""
    placement = _placement(outcome)

    def run(arguments, **kwargs):
        calls.append(arguments)
        if arguments[len(cli_prefix):][:2] == ["extension", "add"]:
            return subprocess.CompletedProcess(arguments, 0, "", "")
        return subprocess.CompletedProcess(
            arguments,
            returncode,
            json.dumps(placement) if not returncode else "",
            stderr,
        )

    return run


def _github_outputs(path):
    """Read GitHub's delimiter-based output format."""
    lines = path.read_text(encoding="utf-8").splitlines()
    outputs = {}
    index = 0
    while index < len(lines):
        name, delimiter = lines[index].split("<<", 1)
        index += 1
        value = []
        while index < len(lines) and lines[index] != delimiter:
            value.append(lines[index])
            index += 1
        outputs[name] = "\n".join(value)
        index += 1
    return outputs


class IntegrationAdapterTests(unittest.TestCase):
    """Exercise the thin adapter boundaries without Azure services."""

    def setUp(self):
        self.cli_prefix = ["az"]
        if sys.platform == "win32":
            directory = self.enterContext(tempfile.TemporaryDirectory(prefix="azcap cli "))
            python = Path(directory) / "python.exe"
            shim = Path(directory) / "wbin" / "az.cmd"
            shim.parent.mkdir()
            shim.touch()
            python.touch()
            self.enterContext(patch("shutil.which", return_value=str(shim)))
            self.cli_prefix = [str(python.resolve()), "-P", "-m", "azure.cli"]

    def test_github_action_installs_local_wheel_and_preserves_command_tokens(self):
        self.assertIn("extension-wheel", ACTION["inputs"])
        self.assertEqual(
            set(ACTION["outputs"]),
            {"location", "vmSize", "zones", "outcome"},
        )
        script = _embedded_python(ACTION["runs"]["steps"][0]["run"])
        command = [
            "az",
            "deployment",
            "group",
            "create",
            "--name",
            "$(not-shell); still-one-argument",
        ]
        calls = []

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            wheel = root / "capacity_fallback.whl"
            wheel.touch()
            output_path = root / "github-output"
            summary_path = root / "summary"
            output_path.touch()
            summary_path.touch()
            env = {
                "AZCAP_EXTENSION_WHEEL": str(wheel),
                "AZCAP_PLAN": "plan with spaces.yaml",
                "AZCAP_MODE": "deploy",
                "AZCAP_COMMAND": json.dumps(command),
                "GITHUB_OUTPUT": str(output_path),
                "GITHUB_STEP_SUMMARY": str(summary_path),
            }
            with patch.dict(os.environ, env, clear=False), patch(
                "subprocess.run", side_effect=_cli_response(calls, self.cli_prefix, outcome="deployed")
            ):
                exec(compile(script, "action.yml", "exec"), {"__name__": "__main__"})

            self.assertEqual(
                calls[0],
                self.cli_prefix + [
                    "extension",
                    "add",
                    "--source",
                    str(wheel.resolve()),
                    "--yes",
                    "--upgrade",
                ],
            )
            self.assertEqual(calls[1][:len(self.cli_prefix)], self.cli_prefix)
            self.assertEqual(calls[1][-len(command):], command)
            self.assertEqual(
                _github_outputs(output_path),
                {
                    "location": "region-a",
                    "vmSize": "size-a",
                    "zones": "[1,2]",
                    "outcome": "deployed",
                },
            )
            self.assertEqual(
                summary_path.read_text(encoding="utf-8"),
                "Capacity fallback completed successfully.\n",
            )

    def test_github_action_propagates_cli_failure_without_success_outputs(self):
        script = _embedded_python(ACTION["runs"]["steps"][0]["run"])
        calls = []

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            wheel = root / "capacity_fallback.whl"
            wheel.touch()
            output_path = root / "github-output"
            summary_path = root / "summary"
            output_path.touch()
            summary_path.touch()
            env = {
                "AZCAP_EXTENSION_WHEEL": str(wheel),
                "AZCAP_PLAN": "plan.yaml",
                "AZCAP_MODE": "preflight",
                "AZCAP_COMMAND": "",
                "GITHUB_OUTPUT": str(output_path),
                "GITHUB_STEP_SUMMARY": str(summary_path),
            }
            for returncode, diagnostic, expected in (
                (
                    10,
                    "ERROR: No viable placement passed pre-flight (access=1, quota=2, zones=3).",
                    "No viable placement (access=1, quota=2, zones=3).",
                ),
                (11, "ERROR: Deployment exhausted after 2 command attempts.", "2 command attempts"),
                (2, "ERROR: Invalid capacity plan: private-path", "Invalid capacity plan"),
                (20, "ERROR: (AuthorizationFailed) private-path", "non-fallback error"),
            ):
                stderr = io.StringIO()
                with self.subTest(returncode=returncode), patch.dict(os.environ, env), patch(
                    "subprocess.run",
                    side_effect=_cli_response(
                        calls, self.cli_prefix, returncode=returncode, stderr=diagnostic + "\nprivate-child-output\n",
                    ),
                ), contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as raised:
                    exec(
                        compile(script, "action.yml", "exec"),
                        {"__name__": "__main__"},
                    )
                self.assertEqual(raised.exception.code, returncode)
                self.assertIn(expected, stderr.getvalue())
                self.assertNotIn("private-", stderr.getvalue())

            stderr = io.StringIO()
            installer_failure = subprocess.CompletedProcess([], 3, "", "private-installer-output")
            with patch.dict(os.environ, env), patch(
                "subprocess.run", return_value=installer_failure,
            ) as run, contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as raised:
                exec(compile(script, "action.yml", "exec"), {"__name__": "__main__"})
            self.assertEqual(raised.exception.code, 3)
            self.assertIn("installing the selected extension wheel failed", stderr.getvalue())
            self.assertNotIn("private-installer-output", stderr.getvalue())
            run.assert_called_once()
            self.assertEqual(output_path.read_text(encoding="utf-8"), "")
            self.assertEqual(summary_path.read_text(encoding="utf-8"), "")

    def test_azure_devops_template_escapes_output_variables(self):
        parameters = {item["name"] for item in AZDO_TEMPLATE["parameters"]}
        self.assertEqual(parameters, {"extensionWheel", "plan", "mode", "command"})
        step = AZDO_TEMPLATE["steps"][0]
        script = _embedded_python(step["bash"])
        calls = []
        stdout = io.StringIO()
        stderr = io.StringIO()
        with tempfile.TemporaryDirectory() as directory:
            wheel = Path(directory) / "capacity_fallback.whl"
            wheel.touch()
            env = {
                "AZCAP_EXTENSION_WHEEL": str(wheel),
                "AZCAP_PLAN": "plan.yaml",
                "AZCAP_MODE": "deploy",
                "AZCAP_COMMAND": json.dumps(["az", "deployment", "group", "create"]),
            }
            with patch.dict(os.environ, env, clear=False), patch(
                "subprocess.run",
                side_effect=_cli_response(calls, self.cli_prefix, outcome="deployed"),
            ), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                exec(
                    compile(script, "azcap-steps.yml", "exec"),
                    {"__name__": "__main__"},
                )

        self.assertEqual(step["name"], "capacityFallback")
        self.assertEqual(
            calls[0],
            self.cli_prefix + [
                "extension",
                "add",
                "--source",
                str(wheel.resolve()),
                "--yes",
                "--upgrade",
            ],
        )
        self.assertEqual(calls[1][:len(self.cli_prefix)], self.cli_prefix)
        self.assertEqual(calls[1][-5:], ["--", "az", "deployment", "group", "create"])
        self.assertIn(
            "##vso[task.setvariable variable=location;isOutput=true]region-a",
            stdout.getvalue(),
        )
        self.assertIn(
            "##vso[task.setvariable variable=zones;isOutput=true][1,2%5D",
            stdout.getvalue(),
        )
        self.assertIn("Capacity fallback completed successfully.", stdout.getvalue())
        self.assertEqual(stderr.getvalue(), "")

    def test_azure_devops_template_propagates_command_failure(self):
        script = _embedded_python(AZDO_TEMPLATE["steps"][0]["bash"])
        calls = []
        stdout = io.StringIO()
        stderr = io.StringIO()
        with tempfile.TemporaryDirectory() as directory:
            wheel = Path(directory) / "capacity_fallback.whl"
            wheel.touch()
            env = {
                "AZCAP_EXTENSION_WHEEL": str(wheel),
                "AZCAP_PLAN": "plan.yaml",
                "AZCAP_MODE": "deploy",
                "AZCAP_COMMAND": json.dumps(["deployment-tool"]),
            }
            with patch.dict(os.environ, env, clear=False), patch(
                "subprocess.run",
                side_effect=_cli_response(calls, self.cli_prefix, returncode=20, stderr="synthetic diagnostic"),
            ), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                with self.assertRaises(SystemExit) as raised:
                    exec(
                        compile(script, "azcap-steps.yml", "exec"),
                        {"__name__": "__main__"},
                    )

        self.assertEqual(raised.exception.code, 20)
        self.assertNotIn("synthetic diagnostic", stderr.getvalue())
        self.assertIn("capacity-fallback deploy failed with exit code 20", stderr.getvalue())
        self.assertNotIn("task.setvariable", stdout.getvalue())
        self.assertNotIn("completed successfully", stdout.getvalue())

    def test_azd_hook_uses_preflight_placement_and_preserves_failures(self):
        calls = []
        placement = _placement()

        def run(arguments, **kwargs):
            calls.append(arguments)
            if arguments[:len(self.cli_prefix)] == self.cli_prefix:
                return subprocess.CompletedProcess(arguments, 0, json.dumps(placement), "")
            return subprocess.CompletedProcess(arguments, 0, "", "")

        with patch.dict(os.environ, {
            "AZCAP_PLAN": "plan with spaces.yaml", "AZURE_SUBSCRIPTION_ID": SUBSCRIPTION,
        }), patch.object(
            AZD_HOOK["subprocess"], "run", side_effect=run
        ):
            self.assertEqual(AZD_HOOK["main"](), 0)

        self.assertEqual(
            calls,
            [
                self.cli_prefix + [
                    "capacity-fallback",
                    "preflight",
                    "--plan",
                    "plan with spaces.yaml",
                    "--output",
                    "json",
                    "--subscription",
                    SUBSCRIPTION,
                ],
                ["azd", "env", "set", "AZURE_LOCATION", "region-a"],
                ["azd", "env", "set", "VM_SIZE", "size-a"],
            ],
        )

        calls.clear()

        def failed_preflight(arguments, **kwargs):
            calls.append(arguments)
            return subprocess.CompletedProcess(arguments, 10, "", "")

        with patch.dict(os.environ, {"AZCAP_PLAN": "plan.yaml"}, clear=True), patch.object(
            AZD_HOOK["subprocess"], "run", side_effect=failed_preflight
        ):
            self.assertEqual(AZD_HOOK["main"](), 10)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][:-4], self.cli_prefix + ["capacity-fallback", "preflight"])
        self.assertNotIn("--subscription", calls[0])

    def test_azd_hook_reports_missing_azure_cli_without_updates(self):
        stderr = io.StringIO()
        with patch.dict(os.environ, {"AZCAP_PLAN": "plan.yaml"}, clear=True), patch.object(
            AZD_HOOK["subprocess"], "run", side_effect=FileNotFoundError,
        ) as run, contextlib.redirect_stderr(stderr):
            self.assertEqual(AZD_HOOK["main"](), 127)
        run.assert_called_once()
        self.assertIn("Could not start Azure CLI", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
