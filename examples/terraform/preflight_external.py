"""Read-only Terraform external data source for capacity-fallback preflight."""

import json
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


def _error(message: str, exit_code: int = 2) -> int:
    print(message, file=sys.stderr)
    return exit_code


def main() -> int:
    try:
        query = json.load(sys.stdin)
    except json.JSONDecodeError:
        return _error("Terraform supplied an invalid external-data query.")

    plan_path = query.get("plan_path") if isinstance(query, dict) else None
    if not isinstance(plan_path, str) or not plan_path:
        return _error("The external-data query must include a non-empty plan_path.")

    try:
        preflight = subprocess.run(
            [
                *_az_command(),
                "capacity-fallback",
                "preflight",
                "--plan",
                plan_path,
                "--output",
                "json",
            ],
            check=False,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
        )
    except OSError:
        return _error("Could not start Azure CLI for capacity-fallback preflight.", 127)

    if preflight.returncode:
        return _error(
            "az capacity-fallback preflight exited with status "
            f"{preflight.returncode}.",
            preflight.returncode,
        )

    try:
        placement = json.loads(preflight.stdout)
    except json.JSONDecodeError:
        return _error("Preflight did not return valid JSON placement output.")

    if not isinstance(placement, dict):
        return _error("Preflight output must be a JSON object.")

    location = placement.get("location")
    vm_size = placement.get("vmSize")
    zones = placement.get("zones")
    outcome = placement.get("outcome")
    if (
        not isinstance(location, str)
        or not location
        or not isinstance(vm_size, str)
        or not vm_size
        or not isinstance(zones, list)
        or any(type(zone) is not int for zone in zones)
        or not isinstance(outcome, str)
        or not outcome
    ):
        return _error("Preflight output is missing valid placement values.")

    result = {
        "location": location,
        "vmSize": vm_size,
        "zones": json.dumps(zones, separators=(",", ":")),
        "outcome": outcome,
    }
    json.dump(result, sys.stdout, separators=(",", ":"))
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
