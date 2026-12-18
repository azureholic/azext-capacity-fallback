"""Offline end-to-end CLI contract tests for capacity pre-flight."""

import tempfile
from pathlib import Path
from unittest import TestCase

from azext_capacity_fallback.tests.latest.test_extension import ExtensionContractHelpers


class PreflightContractTests(ExtensionContractHelpers, TestCase):
    """Validate mocked pre-flight outputs through an installed extension wheel."""

    def test_preflight_cli_selection_outputs_budget_and_exit_codes(self):
        """Exercise the three-region/two-size flow entirely through mocked Azure calls."""
        extension_root = Path(__file__).resolve().parents[3]
        repository_root = Path(__file__).resolve().parents[5]

        with tempfile.TemporaryDirectory(
            prefix="azcap-preflight-contract-"
        ) as directory:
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
            self._assert_wheel_metadata_and_resources(wheel_path)
            self._install_wheel(working_directory, environment, wheel_path)
            self._assert_packaged_schema_is_used(
                working_directory,
                environment,
                wheel_path,
            )
