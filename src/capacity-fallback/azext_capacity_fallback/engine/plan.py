"""Load and validate capacity plans without Azure CLI or provider access."""

import json
import math
import os
import re
from collections.abc import Iterable, Mapping
from functools import lru_cache
from importlib.resources import files
from itertools import combinations
from pathlib import Path
from typing import Literal, NotRequired, TypeAlias, TypedDict, cast

import yaml
from jsonschema import Draft202012Validator, validators
from yaml.events import AliasEvent
from yaml.nodes import MappingNode, Node

from .json_objects import DuplicateJsonKey, unique_object
from .paths import paths_alias


_ENV_REFERENCE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
JsonValue: TypeAlias = "str | int | float | bool | None | list[JsonValue] | dict[str, JsonValue]"


class PlanError(ValueError):
    """A plan document is invalid."""


class PlanReadError(OSError):
    """A plan file could not be read."""


class Quantity(TypedDict):
    """Requested VM count."""

    instances: int


class ZoneRule(TypedDict):
    """Use regional placement, a minimum count, or explicit logical zones."""

    mode: Literal["none", "any", "explicit"]
    count: NotRequired[int]
    logical: NotRequired[list[int]]


class Residency(TypedDict):
    """Hard regional allowlist."""

    allowedRegions: list[str]


class Attempts(TypedDict, total=False):
    """Configured attempt budget and delay."""

    maxTotal: int
    perCandidateRetries: int
    backoffSeconds: int | float


class Quota(TypedDict, total=False):
    """Configured quota warning threshold."""

    headroomPercentWarn: int | float


class Odcr(TypedDict, total=False):
    """Explicit reservation probe settings."""

    probe: bool
    mode: Literal["probe-and-release", "probe-and-keep"]


class Outputs(TypedDict, total=False):
    """Configured output destinations."""

    decisionLog: str
    paramsFile: str


class ParameterMap(TypedDict, total=False):
    """Placement parameter names for a deployment adapter."""

    location: str
    vmSize: str
    zones: str


class Plan(TypedDict):
    """The validated input shape; optional settings remain unset if omitted."""

    apiVersion: Literal["azcap/v1"]
    workload: NotRequired[str]
    subscriptionId: NotRequired[str]
    resourceKind: NotRequired[Literal["virtualMachines"]]
    quantity: Quantity
    zones: ZoneRule
    residency: Residency
    regions: list[str]
    sizes: list[str]
    fallbackOrder: NotRequired[list[Literal["size", "zone", "region"]]]
    attempts: NotRequired[Attempts]
    quota: NotRequired[Quota]
    odcr: NotRequired[Odcr]
    outputs: NotRequired[Outputs]
    parameterMap: NotRequired[ParameterMap]
    regionOverrides: NotRequired[dict[str, dict[str, JsonValue]]]
    onFailedAttempt: NotRequired[Literal["leave"]]


class _PlanYamlLoader(yaml.SafeLoader):  # pylint: disable=too-many-ancestors
    def compose_node(self, parent: Node | None, index: Node | int | None) -> Node:
        if self.check_event(AliasEvent):
            raise PlanError("YAML aliases are not supported in a capacity plan.")
        return super().compose_node(parent, index)

    def construct_mapping(self, node: MappingNode, deep: bool = False) -> dict[str, object]:
        return unique_object(self._mapping_pairs(node, deep))

    def _mapping_pairs(self, node: MappingNode, deep: bool) -> Iterable[tuple[str, object]]:
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str):
                raise PlanError("Plan object keys must be strings.")
            yield key, self.construct_object(value_node, deep=deep)


def _reject_json_constant(_: str) -> None:
    raise PlanError("Plan numbers must be finite.")


def _expand(value: object, environment: Mapping[str, str]) -> JsonValue:
    if isinstance(value, str):
        def substitute(match: re.Match[str]) -> str:
            replacement = environment.get(match[1])
            if not replacement:
                raise PlanError("A referenced environment variable is missing or empty.")
            return replacement

        return _ENV_REFERENCE.sub(substitute, value)
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise PlanError("Plan numbers must be finite.")
        return value
    if isinstance(value, list):
        return [_expand(item, environment) for item in value]
    if isinstance(value, dict):
        return {key: _expand(item, environment) for key, item in value.items()}
    raise PlanError("Plan values must be representable in JSON.")


@lru_cache(maxsize=1)
def _plan_validator():
    path = files("azext_capacity_fallback").joinpath("schema", "azcap.plan.schema.json")
    schema = json.loads(path.read_text(encoding="utf-8"))
    # Keep integer fields usable as counts without accepting booleans or floats.
    type_checker = Draft202012Validator.TYPE_CHECKER.redefine(
        "integer",
        lambda _, value: type(value) is int,  # pylint: disable=unidiomatic-typecheck
    )
    validator_type = validators.extend(Draft202012Validator, type_checker=type_checker)
    validator_type.check_schema(schema)
    return validator_type(schema, format_checker=validator_type.FORMAT_CHECKER)


def _validate_output_destinations(
    outputs: Outputs, request_draft_path: str | None, *, plan_path: Path | None = None
) -> None:
    configured = (
        ("outputs.decisionLog", outputs.get("decisionLog")),
        ("outputs.paramsFile", outputs.get("paramsFile")),
        ("--emit-request-draft", request_draft_path),
    )
    destinations = [(name, path) for name, path in configured if path is not None]
    pairs = (
        combinations(destinations, 2) if plan_path is None
        else ((output, ("--plan", plan_path)) for output in destinations)
    )
    for (left_name, left_path), (right_name, right_path) in pairs:
        try:
            same_destination = paths_alias(Path(left_path), Path(right_path))
        except (OSError, RuntimeError, ValueError):
            raise PlanError(f"Could not compare {left_name} and {right_name}.") from None
        if same_destination:
            raise PlanError(f"{left_name} and {right_name} must have distinct destinations.")


def parse_plan(
    text: str,
    *,
    json_input: bool = False,
    environment: Mapping[str, str] | None = None,
    explicit_subscription_id: str | None = None,
    request_draft_path: str | None = None,
) -> Plan:
    """Validate plan text and reject a conflict with an already resolved CLI subscription ID."""
    try:
        if json_input:
            raw = json.loads(text, object_pairs_hook=unique_object, parse_constant=_reject_json_constant)
        else:
            raw = yaml.load(text, Loader=_PlanYamlLoader)
        value = _expand(raw, environment if environment is not None else {})
    except PlanError:
        raise
    except json.JSONDecodeError as error:
        raise PlanError(f"Invalid JSON plan at line {error.lineno}, column {error.colno}.") from None
    except yaml.YAMLError as error:
        mark = getattr(error, "problem_mark", None)
        location = f" at line {mark.line + 1}, column {mark.column + 1}" if mark else ""
        raise PlanError(f"Invalid YAML plan{location}.") from None
    except (RecursionError, ValueError) as error:
        message = (
            "Plan object contains a duplicate key." if isinstance(error, DuplicateJsonKey)
            else "Plan contains an unsupported value or nesting level."
        )
        raise PlanError(message) from None

    validator = _plan_validator()
    error = next(validator.iter_errors(value), None)
    if error is not None:
        if error.validator == "const":
            if list(error.absolute_path) == ["odcr", "probe"]:
                raise PlanError("ODCR probes are not implemented; odcr.probe must be false.")
            if list(error.absolute_path) == ["onFailedAttempt"]:
                raise PlanError(
                    "Failed-attempt cleanup is not implemented; onFailedAttempt must be 'leave'."
                )
        # Validation messages can include input values; report the field and rule only.
        field = error.absolute_path[0] if error.absolute_path else None
        location = f" field '{field}'" if field in validator.schema["properties"] else ""
        raise PlanError(f"Invalid plan{location} (schema rule: {error.validator}).")

    plan = cast(Plan, value)
    if not set(plan["regions"]).issubset(plan["residency"]["allowedRegions"]):
        raise PlanError("Plan regions must all be included in residency.allowedRegions.")

    plan_subscription = plan.get("subscriptionId")
    if (
        plan_subscription is not None
        and explicit_subscription_id is not None
        and plan_subscription.lower() != explicit_subscription_id.lower()
    ):
        raise PlanError("Plan subscription and explicit CLI subscription conflict.")
    _validate_output_destinations(plan.get("outputs", {}), request_draft_path)
    return plan


def load_plan(
    path: str | Path,
    *,
    explicit_subscription_id: str | None = None,
    request_draft_path: str | None = None,
) -> Plan:
    """Read a UTF-8 plan, using the current environment for string substitution."""
    plan_path = Path(path)
    try:
        text = plan_path.read_text(encoding="utf-8-sig")
    except UnicodeError:
        raise PlanError("Plan file must be UTF-8 text.") from None
    except OSError:
        raise PlanReadError("Could not read the plan file.") from None
    plan = parse_plan(
        text,
        json_input=plan_path.suffix.lower() == ".json",
        environment=os.environ,
        explicit_subscription_id=explicit_subscription_id,
        request_draft_path=request_draft_path,
    )
    _validate_output_destinations(plan.get("outputs", {}), request_draft_path, plan_path=plan_path)
    return plan
