"""Pass a capacity-fallback preflight placement into the active azd environment."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path


def _az_command() -> list[str]:
    if sys.platform != "win32":
        return ["az"]
    if (executable := shutil.which("az")) and Path(executable).is_absolute():
        launcher = Path(executable).resolve()
        if launcher.suffix.casefold() == ".exe":
            return [str(launcher)]
        if launcher.name.casefold() == "az.cmd" and launcher.parent.name.casefold() == "wbin":
            python = (launcher.parents[1] / "python.exe").resolve()
            if python.suffix.casefold() == ".exe" and python.is_file():
                return [str(python), "-P", "-m", "azure.cli"]
    raise FileNotFoundError("No shell-free Azure CLI launcher was found.")


def main():
    plan_path = os.environ.get("AZCAP_PLAN")
    if not plan_path:
        print(
            "Set AZCAP_PLAN to the capacity plan path in the active azd environment.",
            file=sys.stderr,
        )
        return 2

    arguments = ["capacity-fallback", "preflight", "--plan", plan_path, "--output", "json"]
    if subscription := os.environ.get("AZURE_SUBSCRIPTION_ID"):
        arguments.extend(["--subscription", subscription])
    try:
        preflight = subprocess.run(
            [*_az_command(), *arguments],
            check=False,
            shell=False,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
    except OSError:
        print("Could not start Azure CLI for capacity-fallback preflight.", file=sys.stderr)
        return 127
    if preflight.returncode:
        return preflight.returncode

    try:
        placement = json.loads(preflight.stdout)
    except json.JSONDecodeError:
        print("Preflight did not return valid JSON placement output.", file=sys.stderr)
        return 2

    if not isinstance(placement, dict) or any(
        not isinstance(placement.get(key), str) or not placement[key]
        for key in ("location", "vmSize")
    ):
        print("Preflight output is missing a valid location or vmSize.", file=sys.stderr)
        return 2

    for name, value in (
        ("AZURE_LOCATION", placement["location"]),
        ("VM_SIZE", placement["vmSize"]),
    ):
        result = subprocess.run(
            ["azd", "env", "set", name, value],
            check=False,
            shell=False,
        )
        if result.returncode:
            return result.returncode

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
