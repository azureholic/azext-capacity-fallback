"""Offline installed-wheel contract tests for the explain command."""

import json
import tempfile
from pathlib import Path
from unittest import TestCase

from azext_capacity_fallback.tests.latest.test_extension import ExtensionContractHelpers


def decision_log(outcome="deployed"):
    value = {
        "schema": "azcap/decision/v1",
        "runId": "11111111-1111-4111-8111-111111111111",
        "timestampUtc": "2026-01-02T03:04:05Z",
        "workload": "sensitive-workload",
        "subscriptionHash": "0123456789abcdef",
        "subscriptionId": "22222222-2222-4222-8222-222222222222",
        "requested": {
            "instances": 1,
            "zones": {"mode": "none"},
        },
        "zoneMappings": {},
        "attempts": [],
        "outcome": outcome,
        "notes": ["tenantId=tenant-private; token=private-token"],
    }
    if outcome == "deployed":
        value["chosen"] = {"region": "region-a", "size": "size-a", "zones": []}
    return value


class ExplainCommandContractTests(ExtensionContractHelpers, TestCase):
    """Verify explain is offline and keeps file output separate from CLI output."""

    def test_explain_cli_writes_markdown_and_preserves_json_query_contract(self):
        extension_root = Path(__file__).resolve().parents[3]
        repository_root = Path(__file__).resolve().parents[5]

        with tempfile.TemporaryDirectory(prefix="azcap-explain-contract-") as directory:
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

            request_log = working_directory / "requests.log"
            request_log.write_text("", encoding="utf-8")
            self._install_mock_arm_transport(
                working_directory,
                environment,
                request_log,
            )

            log_path = working_directory / "decision.json"
            markdown_path = working_directory / "decision.md"
            log_path.write_text(json.dumps(decision_log()), encoding="utf-8")
            result = self._run_cli(
                working_directory,
                environment,
                "capacity-fallback",
                "explain",
                "--log",
                str(log_path),
                "--markdown-file",
                str(markdown_path),
                "--output",
                "json",
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            metadata = json.loads(result.stdout)
            self.assertEqual(metadata["outcome"], "deployed")
            self.assertEqual(metadata["attemptCount"], 0)
            self.assertEqual(metadata["markdownFile"], str(markdown_path))

            report = markdown_path.read_text(encoding="utf-8")
            self.assertIn("Capacity-fallback decision report", report)
            self.assertNotIn("sensitive-workload", report)
            self.assertNotIn("tenant-private", report)
            self.assertNotIn("private-token", report)
            self.assertNotIn("Pre-flight confirms", result.stdout)
            self.assertEqual(request_log.read_text(encoding="utf-8"), "")

            blocked_path = working_directory / "blocked.json"
            blocked_path.write_text(json.dumps(decision_log("blocked")), encoding="utf-8")
            query = self._run_cli(
                working_directory,
                environment,
                "capacity-fallback",
                "explain",
                "--log",
                str(blocked_path),
                "--markdown-file",
                str(working_directory / "blocked.md"),
                "--query",
                "outcome",
                "--output",
                "tsv",
            )
            self.assertEqual(query.returncode, 0, query.stdout + query.stderr)
            self.assertEqual(query.stdout.strip(), "blocked")
            self.assertEqual(request_log.read_text(encoding="utf-8"), "")

            invalid_path = working_directory / "invalid.json"
            invalid_path.write_text('{"schema":"bad"}', encoding="utf-8")
            invalid = self._run_cli(
                working_directory,
                environment,
                "capacity-fallback",
                "explain",
                "--log",
                str(invalid_path),
                "--markdown-file",
                str(working_directory / "invalid.md"),
                "--output",
                "json",
            )
            self.assertEqual(invalid.returncode, 2, invalid.stdout + invalid.stderr)
            self.assertEqual(invalid.stdout, "")
            self.assertFalse((working_directory / "invalid.md").exists())
