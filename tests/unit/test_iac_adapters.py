"""Offline tests for Bicep and Terraform placement adapters."""

import io
import json
import runpy
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from unittest.mock import patch

from azext_capacity_fallback.engine.candidates import PlacementCandidate
from azext_capacity_fallback.engine.command import render_command
from azext_capacity_fallback.engine.output import write_parameter_file


ROOT = Path(__file__).resolve().parents[2]
TERRAFORM_HELPER = runpy.run_path(
    str(ROOT / "examples" / "terraform" / "preflight_external.py"),
    run_name="preflight_external_test",
)


def plan(params_path, parameter_map=None):
    """Create the adapter inputs for two explicit candidate regions."""
    value = {
        "regions": ["region-a", "region-b"],
        "residency": {"allowedRegions": ["region-a", "region-b"]},
        "sizes": ["size-a"],
        "regionOverrides": {
            "region-a": {"resourceGroup": "existing-rg-a"},
            "region-b": {"resourceGroup": "existing-rg-b"},
        },
        "outputs": {"paramsFile": str(params_path)},
    }
    if parameter_map is not None:
        value["parameterMap"] = parameter_map
    return value


class IaCAdapterTests(unittest.TestCase):
    def setUp(self):
        self.cli_prefix = ["az"]
        if sys.platform == "win32":
            directory = self.enterContext(TemporaryDirectory(prefix="azcap cli "))
            python = Path(directory) / "python.exe"
            shim = Path(directory) / "wbin" / "az.cmd"
            shim.parent.mkdir()
            shim.touch()
            python.touch()
            self.enterContext(patch("shutil.which", return_value=str(shim)))
            self.cli_prefix = [str(python.resolve()), "-P", "-m", "azure.cli"]

    def test_bicep_parameters_keep_regional_zones_empty(self):
        with TemporaryDirectory(prefix="azcap bicep ") as directory:
            parameter_path = Path(directory) / "placement.bicepparam"
            write_parameter_file(
                plan(
                    parameter_path,
                    {
                        "location": "location",
                        "vmSize": "vmSize",
                        "zones": "availabilityZones",
                    },
                ),
                PlacementCandidate("region-b", "size-a", ()),
                str(parameter_path),
            )
            parameters = parameter_path.read_text(encoding="utf-8")
            template = (ROOT / "examples" / "bicep" / "main.bicep").read_text(
                encoding="utf-8"
            )

        self.assertIn("using none", parameters)
        self.assertIn("param location = 'region-b'", parameters)
        self.assertIn("param vmSize = 'size-a'", parameters)
        self.assertIn("param availabilityZones = []", parameters)
        self.assertIn("param availabilityZones array", template)

    def test_tfvars_and_wrapped_command_use_selected_region_override(self):
        with TemporaryDirectory(prefix="azcap terraform ") as directory:
            parameter_path = Path(directory) / "terraform.auto.tfvars.json"
            selected_plan = plan(
                parameter_path,
                {
                    "location": "location",
                    "vmSize": "vm_size",
                    "zones": "availability_zones",
                },
            )
            write_parameter_file(
                selected_plan,
                PlacementCandidate("region-b", "size-a", ()),
                str(parameter_path),
            )
            values = json.loads(parameter_path.read_text(encoding="utf-8"))
            command = render_command(
                [
                    "terraform",
                    "apply",
                    "-var-file={{paramsFile}}",
                    "-var=resource_group={{region.resourceGroup}}",
                ],
                selected_plan,
                PlacementCandidate("region-b", "size-a", ()),
                params_file_mode=True,
            )

        self.assertEqual(
            values,
            {
                "location": "region-b",
                "vm_size": "size-a",
                "availability_zones": [],
            },
        )
        self.assertEqual(command[2], f"-var-file={parameter_path}")
        self.assertEqual(command[3], "-var=resource_group=existing-rg-b")

    def test_external_data_emits_string_map_and_invokes_only_preflight(self):
        placement = {
            "location": "region-a",
            "vmSize": "size-a",
            "zones": [1, 2],
            "outcome": "ready",
        }
        process = CompletedProcess(
            args=[],
            returncode=0,
            stdout=json.dumps(placement),
            stderr="",
        )
        stdout = io.StringIO()
        stderr = io.StringIO()
        query = {"plan_path": "plan with spaces.yaml"}
        with (
            patch("sys.stdin", io.StringIO(json.dumps(query))),
            patch.object(TERRAFORM_HELPER["subprocess"], "run", return_value=process) as run,
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            exit_code = TERRAFORM_HELPER["main"]()

        self.assertEqual(exit_code, 0)
        run.assert_called_once_with(
            self.cli_prefix + [
                "capacity-fallback",
                "preflight",
                "--plan",
                "plan with spaces.yaml",
                "--output",
                "json",
            ],
            check=False,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
        )
        self.assertNotIn("apply", run.call_args.args[0])
        self.assertNotIn("deploy", run.call_args.args[0])
        self.assertEqual(stderr.getvalue(), "")
        result = json.loads(stdout.getvalue())
        self.assertEqual(result["location"], "region-a")
        self.assertEqual(result["vmSize"], "size-a")
        self.assertEqual(result["zones"], "[1,2]")
        self.assertEqual(result["outcome"], "ready")
        self.assertTrue(all(isinstance(value, str) for value in result.values()))

    def test_external_data_propagates_preflight_failure_without_child_output(self):
        process = CompletedProcess(
            args=[],
            returncode=10,
            stdout="",
            stderr="private child output",
        )
        stdout = io.StringIO()
        stderr = io.StringIO()
        with (
            patch("sys.stdin", io.StringIO('{"plan_path":"plan.yaml"}')),
            patch.object(TERRAFORM_HELPER["subprocess"], "run", return_value=process),
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            exit_code = TERRAFORM_HELPER["main"]()

        self.assertEqual(exit_code, 10)
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn("status 10", stderr.getvalue())
        self.assertNotIn("private child output", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
