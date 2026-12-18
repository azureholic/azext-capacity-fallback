"""Offline contract tests for the installed capacity-fallback wheel."""

import json
import os
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path
from shutil import copytree, ignore_patterns
from unittest import TestCase
from zipfile import ZipFile


LIVE_TEST_ENV = {
    "AZURE_TEST_RUN_LIVE",
    "AZCAP_ALLOW_LIVE",
    "AZCAP_ALLOW_CLOUD_TESTS",
    "AZCAP_RECORD_TESTS",
}


class ExtensionContractHelpers:
    """Share isolated extension installation and CLI invocation helpers."""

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
        """Build an isolated local wheel without resolving dependencies."""
        source_root = wheel_dir.parent / "extension-source"
        copytree(
            extension_root,
            source_root,
            ignore=ignore_patterns("build", "*.egg-info", "__pycache__"),
        )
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
                str(source_root),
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
            decision_schema_path = (
                "azext_capacity_fallback/schema/azcap.decision.schema.json"
            )
            self.assertIn(metadata_path, wheel.namelist())
            self.assertIn(schema_path, wheel.namelist())
            self.assertIn(decision_schema_path, wheel.namelist())
            metadata = json.loads(wheel.read(metadata_path))
        self.assertEqual(metadata["azext.minCliCoreVersion"], "2.94.1")
        expected = json.loads(
            (Path(__file__).resolve().parents[2] / "azext_metadata.json").read_text(encoding="utf-8")
        )
        self.assertIsInstance(metadata["azext.isPreview"], bool)
        self.assertEqual(metadata, expected)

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

        self._install_wheel(working_directory, environment, wheel_path)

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
        preflight_help = self._assert_cli_succeeds(
            working_directory,
            environment,
            "capacity-fallback",
            "preflight",
            "--help",
        )
        self.assertIn("--include-identifiers", preflight_help)

        account_help_after = self._run_cli(
            working_directory, environment, "account", "--help"
        )
        self.assertEqual(
            account_help_after.returncode,
            0,
            account_help_after.stdout + account_help_after.stderr,
        )
        self.assertEqual(account_help_before.stdout, account_help_after.stdout)

    def _install_wheel(self, working_directory, environment, wheel_path):
        """Install the locally built wheel into the isolated CLI extension directory."""
        install = self._run_cli(
            working_directory,
            environment,
            "extension",
            "add",
            "--source",
            str(wheel_path),
            "--yes",
        )
        self.assertEqual(install.returncode, 0, install.stdout + install.stderr)

    def _install_mock_arm_transport(self, working_directory, environment, call_log):
        """Replace Azure CLI HTTP transport with deterministic local responses."""
        source = textwrap.dedent(
            r'''
            import json
            import os
            import re
            import socket
            from urllib.parse import parse_qs, urlsplit

            import azure.cli.core.util as cli_util

            _UNIX_FAMILY = getattr(socket, "AF_UNIX", None)

            def _deny_network(*args, **kwargs):
                raise OSError("Network access is disabled during offline CLI tests.")

            def _guard_socket_method(method):
                def guarded(sock, *args, **kwargs):
                    if _UNIX_FAMILY is None or sock.family != _UNIX_FAMILY:
                        _deny_network()
                    return method(sock, *args, **kwargs)
                return guarded

            socket.socket.connect = _guard_socket_method(socket.socket.connect)
            socket.socket.connect_ex = _guard_socket_method(socket.socket.connect_ex)
            socket.socket.sendto = _guard_socket_method(socket.socket.sendto)
            socket.create_connection = _deny_network
            socket.getaddrinfo = _deny_network

            class Response:
                def __init__(self, value):
                    self._value = value

                def json(self):
                    return self._value

            def send_raw_request(cli_ctx, method, url, *args, **kwargs):
                parsed = urlsplit(url)
                path = parsed.path
                query = parse_qs(parsed.query)
                if path.endswith("/providers/Microsoft.Compute/skus"):
                    region = re.search(r"'([^']+)'", query["$filter"][0]).group(1)
                    def record(name, count):
                        return {
                            "name": name,
                            "resourceType": "virtualMachines",
                            "family": "standardDSv5Family",
                            "locations": [region],
                            "locationInfo": [{"location": region, "zones": ["1", "2"]}],
                            "capabilities": [{"name": "vCPUs", "value": str(count)}],
                            "restrictions": (
                                [{
                                "type": "Location",
                                "values": [region],
                                "reasonCode": "QuotaId",
                                "restrictionInfo": {"locations": [region]},
                                }]
                                if os.environ.get("AZCAP_FAKE_MODE") == "blocked"
                                else []
                            ),
                        }
                    value = [
                        record("Standard_D2s_v5", 2),
                        record("Standard_D4s_v5", 4),
                    ]
                    operation = f"sku:{region}"
                elif path.endswith("/usages"):
                    region = path.split("/locations/")[1].split("/")[0]
                    value = [
                        {"name": {"value": "standardDSv5Family"}, "currentValue": 0, "limit": 100},
                        {"name": {"value": "cores"}, "currentValue": 0, "limit": 100},
                    ]
                    operation = f"usage:{region}"
                elif re.search(r"/subscriptions/[^/]+/locations$", path):
                    value = [
                        {
                            "name": region,
                            "availabilityZoneMappings": [
                                {"logicalZone": "1", "physicalZone": f"{region}-az1"},
                                {"logicalZone": "2", "physicalZone": f"{region}-az2"},
                            ],
                        }
                        for region in ("region-a", "region-b", "region-c")
                    ]
                    operation = "zone-mappings"
                else:
                    raise AssertionError(f"Unexpected mocked Azure request: {path}")
                with open(os.environ["AZCAP_CALL_LOG"], "a", encoding="utf-8") as log:
                    log.write(operation + "\n")
                return Response({"value": value})

            cli_util.send_raw_request = send_raw_request
            '''
        )
        shim = working_directory / "sitecustomize.py"
        shim.write_text(source, encoding="utf-8")
        pythonpath = environment.get("PYTHONPATH")
        environment["PYTHONPATH"] = os.pathsep.join(
            path for path in (str(working_directory), pythonpath) if path
        )
        environment["AZCAP_CALL_LOG"] = str(call_log)
        return shim

    def _assert_packaged_schema_is_used(self, working_directory, environment, wheel_path):
        """Run mocked three-region pre-flight with structured files and budgets."""
        from jsonschema import FormatChecker, validate

        schema_path = "azext_capacity_fallback/schema/azcap.decision.schema.json"
        with ZipFile(wheel_path) as wheel:
            decision_schema = json.loads(wheel.read(schema_path))

        call_log = working_directory / "requests.log"
        self._install_mock_arm_transport(working_directory, environment, call_log)
        plan_path = working_directory / "minimal-plan.json"
        decision_path = working_directory / "decision.json"
        parameters_path = working_directory / "deployment.parameters.json"
        plan_path.write_text(
            json.dumps(
                {
                    "apiVersion": "azcap/v1",
                    "subscriptionId": "11111111-1111-4111-8111-111111111111",
                    "workload": "sensitive-workload",
                    "quantity": {"instances": 2},
                    "zones": {"mode": "any", "count": 2},
                    "residency": {
                        "allowedRegions": ["region-a", "region-b", "region-c"]
                    },
                    "regions": ["region-a", "region-b", "region-c"],
                    "sizes": ["Standard_D2s_v5", "Standard_D4s_v5"],
                    "outputs": {
                        "decisionLog": str(decision_path),
                        "paramsFile": str(parameters_path),
                    },
                }
            ),
            encoding="utf-8",
        )
        call_log.write_text("", encoding="utf-8")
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
        self.assertEqual(preflight.returncode, 0, preflight.stdout + preflight.stderr)
        result = json.loads(preflight.stdout)
        self.assertEqual(
            {key: result[key] for key in ("location", "vmSize", "zones", "outcome")},
            {
                "location": "region-a",
                "vmSize": "Standard_D2s_v5",
                "zones": [1, 2],
                "outcome": "ready",
            },
        )
        self.assertIn(
            "Pre-flight confirms access and quota only",
            preflight.stderr,
        )
        self.assertNotIn("Pre-flight confirms", preflight.stdout)
        self.assertEqual(len(call_log.read_text(encoding="utf-8").splitlines()), 7)
        decision = json.loads(decision_path.read_text(encoding="utf-8"))
        validate(decision, decision_schema, format_checker=FormatChecker())
        self.assertEqual(decision["workload"], "[REDACTED]")
        self.assertNotIn("subscriptionId", decision)
        self.assertEqual(len(decision["attempts"]), 6)
        parameter_values = json.loads(
            parameters_path.read_text(encoding="utf-8")
        )["parameters"]
        self.assertEqual(parameter_values["location"]["value"], "region-a")
        self.assertEqual(parameter_values["zones"]["value"], [1, 2])

        call_log.write_text("", encoding="utf-8")
        query = self._run_cli(
            working_directory,
            environment,
            "capacity-fallback",
            "preflight",
            "--plan",
            str(plan_path),
            "--query",
            "location",
            "--output",
            "tsv",
        )
        self.assertEqual(query.returncode, 0, query.stdout + query.stderr)
        self.assertEqual(query.stdout.strip(), "region-a")
        self.assertNotIn("Pre-flight confirms", query.stdout)
        self.assertEqual(len(call_log.read_text(encoding="utf-8").splitlines()), 7)

        call_log.write_text("", encoding="utf-8")
        blocked_environment = dict(environment)
        blocked_environment["AZCAP_FAKE_MODE"] = "blocked"
        blocked_plan_path = working_directory / "blocked-plan.json"
        blocked_decision_path = working_directory / "blocked-decision.json"
        blocked_plan = json.loads(plan_path.read_text(encoding="utf-8"))
        blocked_plan["outputs"] = {"decisionLog": str(blocked_decision_path)}
        blocked_plan_path.write_text(json.dumps(blocked_plan), encoding="utf-8")
        blocked = self._run_cli(
            working_directory,
            blocked_environment,
            "capacity-fallback",
            "preflight",
            "--plan",
            str(blocked_plan_path),
            "--output",
            "json",
        )
        self.assertEqual(blocked.returncode, 10, blocked.stdout + blocked.stderr)
        self.assertEqual(blocked.stdout, "")
        self.assertIn("access=6, quota=0, zones=0", blocked.stderr)
        self.assertEqual(len(call_log.read_text(encoding="utf-8").splitlines()), 7)
        blocked_decision = json.loads(blocked_decision_path.read_text(encoding="utf-8"))
        validate(blocked_decision, decision_schema, format_checker=FormatChecker())
        self.assertEqual(blocked_decision["outcome"], "blocked")
        self.assertNotIn("chosen", blocked_decision)

        call_log.write_text("", encoding="utf-8")
        identifiers = self._run_cli(
            working_directory,
            environment,
            "capacity-fallback",
            "preflight",
            "--plan",
            str(plan_path),
            "--include-identifiers",
            "--output",
            "json",
        )
        self.assertEqual(identifiers.returncode, 0, identifiers.stdout + identifiers.stderr)
        private_decision = json.loads(decision_path.read_text(encoding="utf-8"))
        validate(private_decision, decision_schema, format_checker=FormatChecker())
        self.assertEqual(
            private_decision["subscriptionId"],
            "11111111-1111-4111-8111-111111111111",
        )
        self.assertEqual(private_decision["workload"], "sensitive-workload")
        self.assertEqual(len(call_log.read_text(encoding="utf-8").splitlines()), 7)


class ExtensionContractTests(ExtensionContractHelpers, TestCase):
    """Verify installed-wheel command loading and packaged plan resources."""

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
