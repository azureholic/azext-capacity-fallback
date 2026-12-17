"""Read-only Terraform external data source for capacity-fallback preflight."""

import json
import subprocess
import sys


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
                "az",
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
