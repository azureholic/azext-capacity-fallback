"""Run repository checks with Azure access and live-test modes disabled."""

import argparse
import ast
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
TESTS_ROOT = ROOT / "tests"
EXTENSION_ROOT = ROOT / "src" / "capacity-fallback"
PACKAGE_ROOT = EXTENSION_ROOT / "azext_capacity_fallback"
LATEST_TESTS_ROOT = PACKAGE_ROOT / "tests" / "latest"
LIVE_TEST_ENV = {
    "AZURE_TEST_RUN_LIVE",
    "AZCAP_ALLOW_LIVE",
    "AZCAP_ALLOW_CLOUD_TESTS",
    "AZCAP_RECORD_TESTS",
}
OFFLINE_AZURE_ENV = {
    "AZURE_CONFIG_DIR",
    "AZURE_EXTENSION_DIR",
    "AZURE_CORE_COLLECT_TELEMETRY",
}
NETWORK_GUARD_SOURCE = """\
import socket

_UNIX_FAMILY = getattr(socket, "AF_UNIX", None)

def _deny_network(*args, **kwargs):
    raise OSError("Network access is disabled during offline CI checks.")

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
"""


class CheckFailure(Exception):
    """A required offline validation check failed."""


def offline_environment(source=None, temporary_root=None):
    """Remove live-test credentials and isolate CLI state for child processes."""
    env = dict(os.environ if source is None else source)
    for name in list(env):
        if name.startswith(("AZURE_", "ARM_")) or name in LIVE_TEST_ENV:
            env.pop(name, None)
    env["AZCAP_OFFLINE_ONLY"] = "1"
    env["AZURE_CORE_COLLECT_TELEMETRY"] = "0"
    env["PIP_NO_INDEX"] = "1"
    env["PIP_NO_DEPS"] = "1"
    env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    if temporary_root is not None:
        env["AZURE_CONFIG_DIR"] = str(Path(temporary_root) / "azure-config")
        env["AZURE_EXTENSION_DIR"] = str(Path(temporary_root) / "extensions")
        guard_dir = Path(temporary_root) / "network-guard"
        guard_dir.mkdir()
        (guard_dir / "sitecustomize.py").write_text(
            NETWORK_GUARD_SOURCE,
            encoding="utf-8",
        )
        env["PYTHONPATH"] = str(guard_dir)
    return env


def validate_offline_environment(env):
    """Reject Azure credentials or live-test flags before offline checks."""
    inherited = [
        name
        for name in env
        if (
            name.startswith(("AZURE_", "ARM_"))
            and name not in OFFLINE_AZURE_ENV
        )
        or name in LIVE_TEST_ENV
    ]
    if env.get("AZCAP_OFFLINE_ONLY") != "1" or inherited:
        raise CheckFailure("Offline CI environment is not fail-closed.")


def install_network_guard():
    """Block socket-based network access in this Python process."""
    import socket

    socket.socket.connect = _guard_socket_method(socket.socket.connect)
    socket.socket.connect_ex = _guard_socket_method(socket.socket.connect_ex)
    socket.socket.sendto = _guard_socket_method(socket.socket.sendto)
    socket.create_connection = _deny_network
    socket.getaddrinfo = _deny_network


def _guard_socket_method(method):
    import socket

    def guarded(sock, *args, **kwargs):
        unix_family = getattr(socket, "AF_UNIX", None)
        if unix_family is None or sock.family != unix_family:
            _deny_network()
        return method(sock, *args, **kwargs)

    return guarded


def _deny_network(*args, **kwargs):
    raise OSError("Network access is disabled during offline CI checks.")


def _imported_test_base_names(tree):
    scenario_bases = {"ScenarioTest"}
    live_bases = {"LiveScenarioTest"}
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or node.module != "azure.cli.testsdk":
            continue
        for alias in node.names:
            local_name = alias.asname or alias.name
            if alias.name == "ScenarioTest":
                scenario_bases.add(local_name)
            elif alias.name == "LiveScenarioTest":
                live_bases.add(local_name)
    return scenario_bases, live_bases


def require_scenario_recordings(test_root):
    """Refuse azdev playback when any discovered scenario lacks a recording."""
    scenario_methods = []
    live_methods = []
    for test_file in sorted(Path(test_root).glob("test_*.py")):
        tree = ast.parse(test_file.read_text(encoding="utf-8"), filename=str(test_file))
        scenario_bases, live_bases = _imported_test_base_names(tree)
        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            bases = {
                base.id if isinstance(base, ast.Name) else base.attr
                for base in node.bases
                if isinstance(base, (ast.Name, ast.Attribute))
            }
            if bases & live_bases:
                live_methods.extend(
                    f"{node.name}.{method.name}"
                    for method in node.body
                    if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and method.name.startswith("test_")
                )
            elif bases & scenario_bases:
                scenario_methods.extend(
                    method.name
                    for method in node.body
                    if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and method.name.startswith("test_")
                )

    if live_methods:
        raise CheckFailure(
            "LiveScenarioTest cases are not permitted in ordinary CI: "
            + ", ".join(sorted(live_methods))
        )

    missing = []
    for method in scenario_methods:
        recording_paths = (
            Path(test_root).parent / "recording" / "latest" / f"{method}.yaml",
            Path(test_root).parent / "recording" / "latest" / f"{method}.yml",
            Path(test_root) / "recording" / "latest" / f"{method}.yaml",
            Path(test_root) / "recording" / "latest" / f"{method}.yml",
        )
        if not any(path.is_file() for path in recording_paths):
            missing.append(method)
    if missing:
        raise CheckFailure(
            "Refusing azdev test because required playback recordings are missing: "
            + ", ".join(sorted(missing))
        )

    return scenario_methods


def run_checked(command, *, cwd, env):
    """Run a fixed argument list and report missing tools or nonzero exits."""
    print("+ " + " ".join(str(part) for part in command), flush=True)
    try:
        result = subprocess.run(command, cwd=cwd, env=env, check=False)
    except FileNotFoundError as error:
        raise CheckFailure(f"Required command not found: {command[0]}") from error
    if result.returncode:
        raise CheckFailure(f"Command failed with exit code {result.returncode}: {command[0]}")


def run_unit_tests():
    sys.path.insert(0, str(EXTENSION_ROOT))
    sys.path.insert(0, str(TESTS_ROOT))
    suite = unittest.TestSuite()
    for test_root in (TESTS_ROOT / "unit", LATEST_TESTS_ROOT):
        loader = unittest.TestLoader()
        suite.addTests(loader.discover(str(test_root)))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        raise CheckFailure("Python unit tests failed.")


def validate_schema():
    from jsonschema import Draft202012Validator, FormatChecker

    schema_path = PACKAGE_ROOT / "schema" / "azcap.plan.schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    valid_plan = json.loads(
        (TESTS_ROOT / "fixtures" / "valid_plan.json").read_text(encoding="utf-8")
    )
    valid_plan["subscriptionId"] = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(valid_plan)
    for fixture in (
        TESTS_ROOT / "fixtures" / "provider_responses.json",
        TESTS_ROOT / "fixtures" / "invalid_plan.json",
    ):
        json.loads(fixture.read_text(encoding="utf-8"))
    print("JSON Schema and synthetic JSON fixtures are valid.")


def build_and_check_wheel(env, temporary_root):
    source_root = Path(temporary_root) / "extension-source"
    shutil.copytree(
        EXTENSION_ROOT,
        source_root,
        ignore=shutil.ignore_patterns("build", "*.egg-info", "__pycache__"),
    )
    wheel_dir = Path(temporary_root) / "wheelhouse"
    install_dir = Path(temporary_root) / "wheel-install"
    wheel_dir.mkdir()
    install_dir.mkdir()
    run_checked(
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
        cwd=ROOT,
        env=env,
    )
    wheels = sorted(wheel_dir.glob("*.whl"))
    if len(wheels) != 1:
        raise CheckFailure(f"Expected one extension wheel, found {len(wheels)}.")
    run_checked(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--no-deps",
            "--target",
            str(install_dir),
            str(wheels[0]),
        ],
        cwd=ROOT,
        env=env,
    )
    check_code = (
        "import importlib.util, json; "
        "from pathlib import Path; "
        "from azext_capacity_fallback.engine.errors import classify_failure; "
        "spec = importlib.util.find_spec('azext_capacity_fallback'); "
        "assert spec and spec.origin; "
        "package = Path(spec.origin).parent; "
        "json.loads((package / 'schema' / 'azcap.plan.schema.json').read_text(encoding='utf-8')); "
        "assert classify_failure(stderr='Code=AllocationFailed').category == 'CAPACITY'; "
        "assert (package / 'azext_metadata.json').is_file(); "
        "print('Installed wheel resources are available outside the source tree.')"
    )
    resource_env = dict(env)
    resource_env["PYTHONPATH"] = os.pathsep.join(
        (str(install_dir), env["PYTHONPATH"])
    )
    run_checked(
        [sys.executable, "-c", check_code],
        cwd=temporary_root,
        env=resource_env,
    )
    run_checked(
        [
            sys.executable,
            "-m",
            "unittest",
            "discover",
            "-s",
            str(TESTS_ROOT / "unit"),
            "-p",
            "test_integration_adapters.py",
            "-v",
        ],
        cwd=temporary_root,
        env=resource_env,
    )
    return wheels[0]


def export_checked_wheel(wheel_path, output_directory, env, temporary_root):
    """CLI-install the exact release wheel before preserving it outside the test sandbox."""
    destination = Path(output_directory) / wheel_path.name
    if destination.exists():
        raise CheckFailure("Refusing to overwrite an existing wheel output.")
    release_env = dict(env)
    release_env["AZURE_CONFIG_DIR"] = str(Path(temporary_root) / "release-config")
    release_env["AZURE_EXTENSION_DIR"] = str(Path(temporary_root) / "release-extensions")
    run_checked(
        [
            sys.executable, "-m", "azure.cli", "extension", "add",
            "--source", str(wheel_path), "--yes",
        ],
        cwd=temporary_root,
        env=release_env,
    )
    for command in ("preflight", "deploy", "explain"):
        run_checked(
            [sys.executable, "-m", "azure.cli", "capacity-fallback", command, "--help"],
            cwd=temporary_root,
            env=release_env,
        )
    created = False
    complete = False
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        with wheel_path.open("rb") as source:
            with destination.open("xb") as target:
                created = True
                shutil.copyfileobj(source, target)
        complete = True
    except OSError as error:
        raise CheckFailure("Could not export the validated wheel.") from error
    finally:
        if created and not complete:
            try:
                destination.unlink()
            except OSError as cleanup_error:
                raise CheckFailure("Could not remove the incomplete wheel output.") from cleanup_error
    print(f"Exported validated wheel: {destination}")


def run_azdev_checks(env):
    test_files = sorted(LATEST_TESTS_ROOT.glob("test_*.py"))
    if test_files:
        require_scenario_recordings(LATEST_TESTS_ROOT)
    run_checked(
        ["azdev", "extension", "add", "capacity-fallback"],
        cwd=ROOT,
        env=env,
    )
    run_checked(["azdev", "style", "capacity-fallback"], cwd=ROOT, env=env)
    # This rule type fetches shared example configuration from Azure Storage.
    run_checked(
        [
            "azdev",
            "linter",
            "capacity-fallback",
            "--rule-types",
            "params",
            "commands",
            "command_groups",
            "help_entries",
        ],
        cwd=ROOT,
        env=env,
    )

    if not test_files:
        print("Skipping azdev test: no latest command-test modules exist yet.")
        return
    run_checked(
        ["azdev", "test", "capacity-fallback"],
        cwd=ROOT,
        env=env,
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    wheel_options = parser.add_mutually_exclusive_group()
    parser.add_argument(
        "--skip-azdev",
        action="store_true",
        help="Skip azdev style, linter, and guarded command tests.",
    )
    wheel_options.add_argument(
        "--skip-wheel",
        action="store_true",
        help="Skip wheel build and resource checks when build tools are validated separately.",
    )
    wheel_options.add_argument(
        "--wheel-output",
        type=Path,
        help="CLI-verify and retain the checked wheel in this directory after all checks pass.",
    )
    args = parser.parse_args(argv)
    if os.environ.get("AZCAP_OFFLINE_ONLY") != "1":
        print("Set AZCAP_OFFLINE_ONLY=1 to run checks in fail-closed mode.", file=sys.stderr)
        return 2

    with tempfile.TemporaryDirectory(prefix="azcap-checks-") as temporary_root:
        env = offline_environment(temporary_root=temporary_root)
        try:
            validate_offline_environment(env)
        except CheckFailure as error:
            print(f"ERROR: {error}", file=sys.stderr)
            return 1
        for name in list(os.environ):
            if name.startswith(("AZURE_", "ARM_")) or name in LIVE_TEST_ENV:
                os.environ.pop(name, None)
        os.environ.update(env)
        try:
            install_network_guard()
            run_unit_tests()
            validate_schema()
            wheel_path = None
            if args.skip_wheel:
                print("Skipping wheel checks as requested.")
            else:
                wheel_path = build_and_check_wheel(env, temporary_root)
            if args.skip_azdev:
                print("Skipping azdev checks as requested.")
            else:
                run_azdev_checks(env)
            if args.wheel_output is not None:
                export_checked_wheel(wheel_path, args.wheel_output, env, temporary_root)
        except CheckFailure as error:
            print(f"ERROR: {error}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
