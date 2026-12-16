"""Offline contract tests for the installed capacity-fallback wheel."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest import TestCase
from zipfile import ZipFile


LIVE_TEST_ENV = {
    "AZURE_TEST_RUN_LIVE",
    "AZCAP_ALLOW_LIVE",
    "AZCAP_ALLOW_CLOUD_TESTS",
    "AZCAP_RECORD_TESTS",
}


class ExtensionContractTests(TestCase):
    """Verify installed-wheel command loading and packaged plan resources."""

    @staticmethod
    def _run_cli(working_directory, environment, *arguments):
        return subprocess.run(
            [sys.executable, "-m", "azure.cli", *arguments],
            cwd=working_directory,
            env=environment,
            capture_output=True,
            check=False,
            text=True,
        )

    def _assert_cli_succeeds(self, working_directory, environment, *arguments):
        """Run an Azure CLI command and include captured output on failure."""
        result = self._run_cli(working_directory, environment, *arguments)
        self.assertEqual(
            result.returncode,
            0,
            f"az {' '.join(arguments)} failed:\n"
            f"{result.stdout}\n{result.stderr}",
        )
        return result.stdout + result.stderr

    def _offline_environment(self, temporary_root):
        """Isolate CLI state and prevent test commands from reaching Azure."""
        environment = dict(os.environ)
        for name in list(environment):
            if name.startswith(("AZURE_", "ARM_")) or name in LIVE_TEST_ENV:
                environment.pop(name, None)
        environment.update(
            {
                "AZCAP_OFFLINE_ONLY": "1",
                "AZURE_CONFIG_DIR": str(temporary_root / "azure-config"),
                "AZURE_EXTENSION_DIR": str(temporary_root / "extensions"),
                "AZURE_CORE_COLLECT_TELEMETRY": "0",
                "PIP_NO_INDEX": "1",
                "PIP_NO_DEPS": "1",
                "PIP_DISABLE_PIP_VERSION_CHECK": "1",
            }
        )
        return environment

    def _build_wheel(
        self, repository_root, extension_root, wheel_dir, environment
    ):
        """Build one local wheel without resolving or fetching dependencies."""
        build = subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "wheel",
                "--no-build-isolation",
                "--no-deps",
                "--wheel-dir",
                str(wheel_dir),
                str(extension_root),
            ],
            cwd=repository_root,
            env=environment,
            capture_output=True,
            check=False,
            text=True,
        )
        self.assertEqual(build.returncode, 0, build.stdout + build.stderr)
        wheels = sorted(wheel_dir.glob("*.whl"))
        self.assertEqual(
            len(wheels), 1, f"Expected one wheel, found {wheels}."
        )
        return wheels[0]

    def _assert_wheel_metadata_and_resources(self, wheel_path):
        """Check Azure CLI metadata and the packaged plan schema."""
        with ZipFile(wheel_path) as wheel:
            metadata_path = "azext_capacity_fallback/azext_metadata.json"
            schema_path = (
                "azext_capacity_fallback/schema/azcap.plan.schema.json"
            )
            self.assertIn(metadata_path, wheel.namelist())
            self.assertIn(schema_path, wheel.namelist())
            metadata = json.loads(wheel.read(metadata_path))
        self.assertEqual(metadata["azext.minCliCoreVersion"], "2.94.1")
        self.assertTrue(metadata["azext.isPreview"])

    def _assert_commands_and_existing_command(
        self, working_directory, environment, wheel_path
    ):
        """Verify extension help and the built-in account command."""
        account_help_before = self._run_cli(
            working_directory, environment, "account", "--help"
        )
        self.assertEqual(
            account_help_before.returncode,
            0,
            account_help_before.stdout + account_help_before.stderr,
        )

        install = self._run_cli(
            working_directory,
            environment,
            "extension",
            "add",
            "--source",
            str(wheel_path),
            "--yes",
        )
        self.assertEqual(
            install.returncode, 0, install.stdout + install.stderr
        )

        global_help = self._assert_cli_succeeds(
            working_directory, environment, "--help"
        )
        self.assertIn("capacity-fallback", global_help)
        for command in (
            ("capacity-fallback", "--help"),
            ("capacity-fallback", "preflight", "--help"),
            ("capacity-fallback", "deploy", "--help"),
            ("capacity-fallback", "explain", "--help"),
        ):
            with self.subTest(command=command):
                help_output = self._assert_cli_succeeds(
                    working_directory, environment, *command
                )
                self.assertIn("capacity-fallback", help_output)

        account_help_after = self._run_cli(
            working_directory, environment, "account", "--help"
        )
        self.assertEqual(
            account_help_after.returncode,
            0,
            account_help_after.stdout + account_help_after.stderr,
        )
        self.assertEqual(account_help_before.stdout, account_help_after.stdout)

    def _assert_packaged_schema_is_used(self, working_directory, environment):
        """Validate a local plan through the installed command and schema."""
        plan_path = working_directory / "minimal-plan.json"
        plan_path.write_text(
            json.dumps(
                {
                    "apiVersion": "azcap/v1",
                    "quantity": {"instances": 1},
                    "zones": {"mode": "none"},
                    "residency": {"allowedRegions": ["test-region"]},
                    "regions": ["test-region"],
                    "sizes": ["test-size"],
                }
            ),
            encoding="utf-8",
        )
        preflight = self._run_cli(
            working_directory,
            environment,
            "capacity-fallback",
            "preflight",
            "--plan",
            str(plan_path),
            "--output",
            "json",
        )
        self.assertEqual(
            preflight.returncode, 21, preflight.stdout + preflight.stderr
        )
        self.assertIn(
            "preflight command is registered for help and validation",
            preflight.stderr,
        )

    def test_installed_wheel_loads_commands_metadata_and_schema_offline(self):
        """Exercise the wheel's CLI, metadata, and schema contracts."""
        extension_root = Path(__file__).resolve().parents[3]
        repository_root = Path(__file__).resolve().parents[5]

        with tempfile.TemporaryDirectory(
            prefix="azcap-extension-contract-"
        ) as directory:
            temporary_root = Path(directory)
            wheel_dir = temporary_root / "wheels"
            working_directory = temporary_root / "outside-repository"
            wheel_dir.mkdir()
            working_directory.mkdir()
            self.assertFalse(working_directory.is_relative_to(repository_root))

            environment = self._offline_environment(temporary_root)
            wheel_path = self._build_wheel(
                repository_root, extension_root, wheel_dir, environment
            )
            self._assert_wheel_metadata_and_resources(wheel_path)
            self._assert_commands_and_existing_command(
                working_directory, environment, wheel_path
            )
            self._assert_packaged_schema_is_used(
                working_directory, environment
            )
