"""Pass a capacity-fallback preflight placement into the active azd environment."""

import json
import os
import subprocess
import sys


def main():
    plan_path = os.environ.get("AZCAP_PLAN")
    if not plan_path:
        print(
            "Set AZCAP_PLAN to the capacity plan path in the active azd environment.",
            file=sys.stderr,
        )
        return 2

    arguments = ["az", "capacity-fallback", "preflight", "--plan", plan_path, "--output", "json"]
    if subscription := os.environ.get("AZURE_SUBSCRIPTION_ID"):
        arguments.extend(["--subscription", subscription])
    preflight = subprocess.run(
        arguments,
        check=False,
        shell=False,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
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
