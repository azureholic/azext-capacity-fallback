"""Offline Azure CLI parsing contract for the wrapped deployment remainder."""

import json
import sys
import tempfile
from pathlib import Path
from unittest import TestCase

from test_extension import ExtensionContractHelpers


class DeployCommandContractTests(ExtensionContractHelpers, TestCase):
    """Verify Azure CLI preserves the command remainder without executing it."""

    def test_deploy_cli_accepts_quoted_command_remainder_after_separator(self):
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

            plan_path = temporary_root / "plan.json"
            plan_path.write_text(
                json.dumps({
                    "apiVersion": "azcap/v1",
                    "quantity": {"instances": 1},
                    "zones": {"mode": "none"},
                    "residency": {"allowedRegions": ["region-a"]},
                    "regions": ["region-a"],
                    "sizes": ["size-a"],
                }),
                encoding="utf-8",
            )
            missing_command = self._run_cli(
                working_directory,
                environment,
                "capacity-fallback",
                "deploy",
                "--plan",
                str(plan_path),
            )
            self.assertEqual(missing_command.returncode, 2)

            command = (
                sys.executable,
                "-c",
                "print('wrapped-command-must-not-run')",
                "argument with spaces",
                "--output",
                "json",
                "&&",
            )
            result = self._run_cli(
                working_directory,
                environment,
                "capacity-fallback",
                "deploy",
                "--plan",
                str(plan_path),
                "--params-file-mode",
                "--",
                *command,
            )

        self.assertEqual(result.returncode, 21, result.stdout + result.stderr)
        self.assertNotIn("wrapped-command-must-not-run", result.stdout + result.stderr)
        self.assertEqual(result.stdout, "")
