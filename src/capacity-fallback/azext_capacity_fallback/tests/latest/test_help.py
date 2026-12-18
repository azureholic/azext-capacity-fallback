"""Offline installed-wheel help contracts for capacity-fallback commands."""

import tempfile
from pathlib import Path
from unittest import TestCase

from azext_capacity_fallback.tests.latest.test_extension import ExtensionContractHelpers


class HelpContractTests(ExtensionContractHelpers, TestCase):
    """Verify published help describes the actual CLI boundaries."""

    def test_installed_wheel_help_documents_placeholders_and_global_options(self):
        extension_root = Path(__file__).resolve().parents[3]
        repository_root = Path(__file__).resolve().parents[5]

        with tempfile.TemporaryDirectory(prefix="azcap-help-contract-") as directory:
            temporary_root = Path(directory)
            wheel_dir = temporary_root / "wheels"
            working_directory = temporary_root / "outside-repository"
            wheel_dir.mkdir()
            working_directory.mkdir()
            self.assertFalse(working_directory.is_relative_to(repository_root))

            environment = self._offline_environment(temporary_root)
            wheel_path = self._build_wheel(
                repository_root,
                extension_root,
                wheel_dir,
                environment,
            )
            self._install_wheel(working_directory, environment, wheel_path)

            group_help = self._assert_cli_succeeds(
                working_directory,
                environment,
                "capacity-fallback",
                "--help",
            )
            self.assertIn("Quota, access, and capacity are different", group_help)
            self.assertIn("does not prove live free capacity", group_help)

            preflight_help = self._assert_cli_succeeds(
                working_directory,
                environment,
                "capacity-fallback",
                "preflight",
                "--help",
            )
            for option in ("--include-identifiers", "--output", "--query"):
                with self.subTest(option=option):
                    self.assertIn(option, preflight_help)

            deploy_help = self._assert_cli_succeeds(
                working_directory,
                environment,
                "capacity-fallback",
                "deploy",
                "--help",
            )
            for contract in (
                "after '--'",
                "{{location}}",
                "{{vmSize}}",
                "{{zones}}",
                "{{zones:json}}",
                "{{paramsFile}}",
                "{{subscriptionId}}",
                "--params-file-mode",
            ):
                with self.subTest(contract=contract):
                    self.assertIn(contract, deploy_help)

            explain_help = self._assert_cli_succeeds(
                working_directory,
                environment,
                "capacity-fallback",
                "explain",
                "--help",
            )
            self.assertIn("--markdown-file", explain_help)
            self.assertIn("offline", explain_help.lower())
