"""Regression tests for the CI check runner's fail-closed behavior."""

import importlib.util
import socket
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch


TESTS_ROOT = Path(__file__).parents[1]
RUN_CHECKS_SPEC = importlib.util.spec_from_file_location(
    "azcap_run_checks", TESTS_ROOT / "run_checks.py"
)
if RUN_CHECKS_SPEC is None or RUN_CHECKS_SPEC.loader is None:
    raise RuntimeError("Could not load the check runner.")
RUN_CHECKS = importlib.util.module_from_spec(RUN_CHECKS_SPEC)
RUN_CHECKS_SPEC.loader.exec_module(RUN_CHECKS)


class CheckRunnerSafetyTests(TestCase):
    def test_skip_wheel_runs_unit_schema_and_azdev_checks_without_building(self):
        with (
            patch.dict("os.environ", {"AZCAP_OFFLINE_ONLY": "1"}, clear=True),
            patch.object(RUN_CHECKS, "install_network_guard"),
            patch.object(RUN_CHECKS, "run_unit_tests") as unit_tests,
            patch.object(RUN_CHECKS, "validate_schema") as schema,
            patch.object(RUN_CHECKS, "build_and_check_wheel") as build,
            patch.object(RUN_CHECKS, "run_azdev_checks") as azdev,
        ):
            result = RUN_CHECKS.main(["--skip-wheel"])

        self.assertEqual(result, 0)
        unit_tests.assert_called_once_with()
        schema.assert_called_once_with()
        build.assert_not_called()
        azdev.assert_called_once()

    def test_skip_wheel_cannot_be_combined_with_wheel_output(self):
        with self.assertRaises(SystemExit):
            RUN_CHECKS.main(["--skip-wheel", "--wheel-output", "dist"])

    def test_azdev_registers_source_metadata_before_style_and_linter(self):
        with patch.object(RUN_CHECKS, "run_checked") as run:
            RUN_CHECKS.run_azdev_checks({})
        commands = [call.args[0] for call in run.call_args_list]
        registration = commands.index(["azdev", "extension", "add", "capacity-fallback"])
        self.assertLess(registration, commands.index(["azdev", "style", "capacity-fallback"]))
        self.assertLess(registration, next(i for i, command in enumerate(commands) if command[1] == "linter"))

    def test_missing_recording_blocks_azdev_before_extension_registration(self):
        with patch.object(
            RUN_CHECKS, "require_scenario_recordings", side_effect=RUN_CHECKS.CheckFailure("missing recordings")
        ), patch.object(RUN_CHECKS, "run_checked") as run, self.assertRaisesRegex(
            RUN_CHECKS.CheckFailure, "missing recordings"
        ):
            RUN_CHECKS.run_azdev_checks({})
        run.assert_not_called()

    def test_wheel_build_excludes_stale_generated_files_from_reused_checkout(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            original = root / "original"
            package = original / "azext_capacity_fallback"
            package.mkdir(parents=True)
            (package / "current.py").write_text("current = True\n", encoding="utf-8")
            for name in ("build", "capacity_fallback.egg-info", "__pycache__"):
                generated = original / name
                generated.mkdir()
                (generated / "stale.py").write_text("stale = True\n", encoding="utf-8")
            checks = root / "checks"
            checks.mkdir()

            def run(command, **_):
                if command[2:4] == ["pip", "wheel"]:
                    snapshot = Path(command[-1])
                    self.assertNotEqual(snapshot, original)
                    self.assertTrue((snapshot / "azext_capacity_fallback" / "current.py").is_file())
                    for name in ("build", "capacity_fallback.egg-info", "__pycache__"):
                        self.assertFalse((snapshot / name).exists())
                    (checks / "wheelhouse" / "release.whl").write_bytes(b"synthetic-wheel")

            with patch.object(RUN_CHECKS, "EXTENSION_ROOT", original), patch.object(
                RUN_CHECKS, "run_checked", side_effect=run
            ):
                wheel = RUN_CHECKS.build_and_check_wheel({"PYTHONPATH": "network-guard"}, checks)
            self.assertEqual(wheel.read_bytes(), b"synthetic-wheel")

    def test_wheel_export_preserves_exact_bytes_after_isolated_cli_checks(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            wheel = root / "capacity_fallback-0.1.0.dev0-py3-none-any.whl"
            wheel.write_bytes(b"synthetic-wheel")
            output = root / "dist"
            environment = {"PYTHONPATH": "network-guard", "PIP_NO_INDEX": "1"}
            with patch.object(RUN_CHECKS, "run_checked") as run:
                RUN_CHECKS.export_checked_wheel(wheel, output, environment, root)
            self.assertEqual((output / wheel.name).read_bytes(), wheel.read_bytes())
            self.assertEqual(run.call_count, 4)
            self.assertEqual(
                run.call_args_list[0].args[0],
                [
                    sys.executable, "-m", "azure.cli", "extension", "add",
                    "--source", str(wheel), "--yes",
                ],
            )
            for call in run.call_args_list:
                self.assertEqual(call.kwargs["cwd"], root)
                self.assertEqual(
                    call.kwargs["env"]["AZURE_EXTENSION_DIR"], str(root / "release-extensions")
                )
                self.assertEqual(call.kwargs["env"]["PIP_NO_INDEX"], "1")
            self.assertNotIn("AZURE_EXTENSION_DIR", environment)

    def test_failed_release_cli_check_does_not_export_a_wheel(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            wheel = root / "release.whl"
            wheel.write_bytes(b"synthetic-wheel")
            with patch.object(
                RUN_CHECKS, "run_checked", side_effect=RUN_CHECKS.CheckFailure("CLI check failed")
            ), self.assertRaisesRegex(RUN_CHECKS.CheckFailure, "CLI check failed"):
                RUN_CHECKS.export_checked_wheel(wheel, root / "dist", {}, root)
            self.assertFalse((root / "dist").exists())

    def test_wheel_export_refuses_to_replace_an_existing_asset(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            wheel = root / "release.whl"
            wheel.write_bytes(b"existing-wheel")
            with patch.object(RUN_CHECKS, "run_checked") as run, self.assertRaisesRegex(
                RUN_CHECKS.CheckFailure, "overwrite"
            ):
                RUN_CHECKS.export_checked_wheel(wheel, root, {}, root)
            run.assert_not_called()
            self.assertEqual(wheel.read_bytes(), b"existing-wheel")

    def test_interrupted_wheel_export_removes_only_its_incomplete_output(self):
        for error, expected in ((OSError, RUN_CHECKS.CheckFailure), (KeyboardInterrupt, KeyboardInterrupt)):
            def partial_copy(source, target):
                target.write(source.read(3))
                raise error("Synthetic interrupted copy")

            with self.subTest(error=error), TemporaryDirectory() as directory:
                root = Path(directory)
                wheel = root / "release.whl"
                wheel.write_bytes(b"synthetic-wheel")
                output = root / "dist"
                with patch.object(RUN_CHECKS, "run_checked"), patch.object(
                    RUN_CHECKS.shutil, "copyfileobj", side_effect=partial_copy
                ), self.assertRaises(expected):
                    RUN_CHECKS.export_checked_wheel(wheel, output, {}, root)
                self.assertFalse((output / wheel.name).exists())
                self.assertEqual(wheel.read_bytes(), b"synthetic-wheel")

    def test_offline_environment_validation_rejects_live_flags(self):
        with self.assertRaisesRegex(
            RUN_CHECKS.CheckFailure,
            "not fail-closed",
        ):
            RUN_CHECKS.validate_offline_environment(
                {
                    "AZCAP_OFFLINE_ONLY": "1",
                    "AZURE_TEST_RUN_LIVE": "1",
                }
            )

    def test_offline_environment_validation_requires_offline_mode(self):
        with self.assertRaisesRegex(
            RUN_CHECKS.CheckFailure,
            "not fail-closed",
        ):
            RUN_CHECKS.validate_offline_environment({})

    def test_offline_environment_removes_live_flags_and_credentials(self):
        environment = RUN_CHECKS.offline_environment(
            {
                "AZCAP_OFFLINE_ONLY": "0",
                "AZURE_TEST_RUN_LIVE": "1",
                "AZURE_CLIENT_SECRET": "not-a-real-secret",
                "AZURE_SUBSCRIPTION_ID": "not-a-real-subscription",
                "KEEP_THIS": "value",
            }
        )
        self.assertEqual(environment["AZCAP_OFFLINE_ONLY"], "1")
        self.assertEqual(environment["PIP_NO_INDEX"], "1")
        self.assertEqual(environment["PIP_NO_DEPS"], "1")
        self.assertEqual(environment["KEEP_THIS"], "value")
        self.assertNotIn("AZURE_TEST_RUN_LIVE", environment)
        self.assertNotIn("AZURE_CLIENT_SECRET", environment)
        self.assertNotIn("AZURE_SUBSCRIPTION_ID", environment)
        RUN_CHECKS.validate_offline_environment(environment)

    def test_offline_environment_isolates_cli_directories(self):
        with TemporaryDirectory() as directory:
            environment = RUN_CHECKS.offline_environment({"KEEP_THIS": "value"}, directory)
        self.assertEqual(environment["AZURE_CONFIG_DIR"], str(Path(directory) / "azure-config"))
        self.assertEqual(environment["AZURE_EXTENSION_DIR"], str(Path(directory) / "extensions"))

    def test_network_guard_blocks_socket_connection(self):
        with (
            patch.object(socket.socket, "connect"),
            patch.object(socket.socket, "connect_ex"),
            patch.object(socket.socket, "sendto"),
            patch("socket.create_connection"),
            patch("socket.getaddrinfo"),
        ):
            RUN_CHECKS.install_network_guard()
            with socket.socket() as connection:
                with self.assertRaisesRegex(OSError, "Network access is disabled"):
                    connection.connect(("127.0.0.1", 1))

    def test_child_python_process_loads_network_guard(self):
        with TemporaryDirectory() as directory:
            environment = RUN_CHECKS.offline_environment({}, directory)
            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import socket; socket.create_connection(('127.0.0.1', 1))",
                ],
                env=environment,
                check=False,
                capture_output=True,
                text=True,
            )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Network access is disabled", result.stderr)

    def test_child_python_process_allows_local_ipc(self):
        if not hasattr(socket, "AF_UNIX"):
            self.skipTest("This Python runtime has no Unix-domain sockets.")
        with TemporaryDirectory() as directory:
            environment = RUN_CHECKS.offline_environment({}, directory)
            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    (
                        "import socket, tempfile\n"
                        "from pathlib import Path\n"
                        "with tempfile.TemporaryDirectory() as directory:\n"
                        "    path = str(Path(directory) / 'ipc.sock')\n"
                        "    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:\n"
                        "        server.bind(path)\n"
                        "        server.listen(1)\n"
                        "        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:\n"
                        "            client.connect(path)\n"
                        "        connection, _ = server.accept()\n"
                        "        connection.close()\n"
                    ),
                ],
                env=environment,
                check=False,
                capture_output=True,
                text=True,
            )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_missing_scenario_recording_fails_before_playback(self):
        with TemporaryDirectory() as directory:
            test_root = Path(directory)
            (test_root / "test_capacity.py").write_text(
                "from azure.cli.testsdk import ScenarioTest\n"
                "class CapacityTests(ScenarioTest):\n"
                "    def test_capacity_plan(self):\n"
                "        pass\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(RUN_CHECKS.CheckFailure, "recordings are missing"):
                RUN_CHECKS.require_scenario_recordings(test_root)

    def test_live_only_scenario_is_rejected(self):
        with TemporaryDirectory() as directory:
            test_root = Path(directory)
            (test_root / "test_live.py").write_text(
                "from azure.cli.testsdk import LiveScenarioTest\n"
                "class LiveCapacityTests(LiveScenarioTest):\n"
                "    def test_live_capacity(self):\n"
                "        pass\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(RUN_CHECKS.CheckFailure, "not permitted"):
                RUN_CHECKS.require_scenario_recordings(test_root)

    def test_scenario_with_playback_recording_is_allowed(self):
        with TemporaryDirectory() as directory:
            tests_root = Path(directory)
            test_root = tests_root / "latest"
            test_root.mkdir()
            (tests_root / "recording" / "latest").mkdir(parents=True)
            (test_root / "test_capacity.py").write_text(
                "from azure.cli.testsdk import ScenarioTest\n"
                "class CapacityTests(ScenarioTest):\n"
                "    def test_capacity_plan(self):\n"
                "        pass\n",
                encoding="utf-8",
            )
            (tests_root / "recording" / "latest" / "test_capacity_plan.yaml").write_text(
                "interactions: []\n",
                encoding="utf-8",
            )
            self.assertEqual(
                RUN_CHECKS.require_scenario_recordings(test_root),
                ["test_capacity_plan"],
            )

