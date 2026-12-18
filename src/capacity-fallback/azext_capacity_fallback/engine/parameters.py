"""Pure parameter-file renderers for Azure deployment formats."""

import json
import re
from pathlib import Path
from typing import Literal

from .candidates import PlacementCandidate
from .plan import Plan


_PARAMETER_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_SAFE_BICEP_STRING = re.compile(r"[A-Za-z0-9._-]+\Z")
ParameterFormat = Literal["arm", "bicepparam", "tfvars"]


class ParameterFormatError(ValueError):
    """The selected candidate or output path cannot be rendered safely."""


def _placement_values(plan: Plan, candidate: PlacementCandidate) -> dict[str, object]:
    if candidate.zones is None:
        raise ParameterFormatError("Cannot write parameters for an infeasible zone placement.")
    parameter_map = plan.get("parameterMap", {})
    values = {
        parameter_map.get("location", "location"): candidate.region,
        parameter_map.get("vmSize", "vmSize"): candidate.size,
        parameter_map.get("zones", "zones"): list(candidate.zones),
    }
    if len(values) != 3:
        raise ParameterFormatError("Parameter mappings must use distinct names.")
    if not all(
        isinstance(name, str) and _PARAMETER_NAME.fullmatch(name)
        for name in values
    ):
        raise ParameterFormatError(
            "Parameter mappings must be valid Bicep and Terraform identifiers."
        )
    return values


def _bicep_string(value: str) -> str:
    if not _SAFE_BICEP_STRING.fullmatch(value):
        raise ParameterFormatError("Placement contains a value unsafe for a Bicep parameter file.")
    return f"'{value}'"


def render_parameter_file(
    plan: Plan,
    candidate: PlacementCandidate,
    output_path: str,
) -> str:
    """Render a parameter file based on its supported output suffix."""
    file_name = Path(output_path).name.casefold()
    values = _placement_values(plan, candidate)
    if file_name.endswith(".auto.tfvars.json"):
        return json.dumps(values, indent=2, ensure_ascii=False) + "\n"
    if file_name.endswith(".bicepparam"):
        lines = ["using none", ""]
        for name, value in values.items():
            if isinstance(value, str):
                rendered = _bicep_string(value)
            elif not value:
                rendered = "[]"
            else:
                rendered = "[\n" + "".join(f"  {zone}\n" for zone in value) + "]"
            lines.append(f"param {name} = {rendered}")
        return "\n".join(lines) + "\n"
    if file_name.endswith(".json"):
        arm_parameters = {
            "$schema": (
                "https://schema.management.azure.com/schemas/2019-04-01/"
                "deploymentParameters.json#"
            ),
            "contentVersion": "1.0.0.0",
            "parameters": {
                name: {"value": value}
                for name, value in values.items()
            },
        }
        return json.dumps(arm_parameters, indent=2, ensure_ascii=False) + "\n"
    raise ParameterFormatError(
        "Parameter output must end in .json, .bicepparam, or .auto.tfvars.json."
    )
