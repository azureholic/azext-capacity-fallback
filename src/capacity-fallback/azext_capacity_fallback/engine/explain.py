"""Offline validation and Markdown rendering for decision logs."""

import json
from collections.abc import Mapping, Sequence
from importlib.resources import files
from pathlib import Path
from typing import cast

from .constants import CAPACITY_DISCLAIMER
from .markdown import escape_markdown
from .paths import paths_alias
from .privacy import sanitize_command_output, sanitize_value


class ExplainError(ValueError):
    """A decision log is invalid or cannot be rendered."""


class ExplainOutputError(OSError):
    """The Markdown report could not be written."""


class _DuplicateJsonKey(ValueError):
    """A JSON object contains a duplicate key."""


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateJsonKey
        result[key] = value
    return result


def _validate_decision(value: object) -> dict[str, object]:
    from jsonschema import Draft202012Validator, FormatChecker, ValidationError

    schema_path = files("azext_capacity_fallback").joinpath(
        "schema",
        "azcap.decision.schema.json",
    )
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    try:
        validator.validate(value)
    except ValidationError:
        raise ExplainError("Decision log does not match the supported schema.") from None
    if not isinstance(value, dict):
        raise ExplainError("Decision log must be a JSON object.")
    return value


def load_decision_log(path: str) -> dict[str, object]:
    """Read and validate a JSON decision log using the packaged schema."""
    try:
        contents = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        raise ExplainError("Could not read the decision log file.") from None
    try:
        decision = json.loads(contents, object_pairs_hook=_unique_object)
    except (json.JSONDecodeError, _DuplicateJsonKey):
        raise ExplainError("Decision log is not valid JSON.") from None
    return _validate_decision(decision)


def _redact(value: object, key: str = "") -> object:
    if isinstance(value, Mapping):
        return {
            sanitize_command_output(str(child_key)): _redact(child_value, str(child_key))
            for child_key, child_value in value.items()
        }
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return [_redact(item) for item in value]
    safe_value = sanitize_value(value, key=key)
    if isinstance(safe_value, str):
        return sanitize_command_output(safe_value)
    return safe_value


def _mapping(value: object, label: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise ExplainError(f"Decision log {label} must be an object.")
    return value


def _array(value: object, label: str) -> Sequence[object]:
    if not isinstance(value, list):
        raise ExplainError(f"Decision log {label} must be an array.")
    return value


def _zone_label(zones: object) -> str:
    zone_data = _mapping(zones, "zone request")
    mode = zone_data.get("mode")
    if mode == "any":
        return f"Any {zone_data.get('count')} logical zones"
    if mode == "explicit":
        logical = _array(zone_data.get("logical"), "explicit zones")
        return "Logical zones " + ", ".join(str(zone) for zone in logical)
    return "Regional"


def _placement_label(placement: object) -> str:
    details = _mapping(placement, "placement")
    zones = _array(details.get("zones"), "placement zones")
    zone_label = ", ".join(str(zone) for zone in zones) if zones else "regional"
    return (
        f"Region `{escape_markdown(details.get('region', ''))}`, "
        f"size `{escape_markdown(details.get('size', ''))}`, "
        f"zones `{escape_markdown(zone_label)}`"
    )


def render_decision_markdown(decision: Mapping[str, object]) -> str:
    """Render a schema-validated decision log as stable, redacted Markdown."""
    safe = _mapping(_redact(decision), "root")
    requested = _mapping(safe.get("requested"), "request")
    attempts = _array(safe.get("attempts"), "attempts")
    mappings = _mapping(safe.get("zoneMappings"), "zone mappings")
    lines = [
        "# Capacity-fallback decision report",
        "",
        f"- **Outcome:** {escape_markdown(safe.get('outcome', ''))}",
        f"- **Requested instances:** {escape_markdown(requested.get('instances', ''))}",
        f"- **Zone request:** {escape_markdown(_zone_label(requested.get('zones')))}",
        "",
        f"> {escape_markdown(CAPACITY_DISCLAIMER)}",
        "",
        "## Chosen placement",
        "",
    ]
    chosen = safe.get("chosen")
    lines.append(_placement_label(chosen) if chosen is not None else "No placement was chosen.")
    lines.extend(["", "## Zone mappings", ""])
    if mappings:
        lines.extend(["| Region | Logical zone | Physical zone |", "| --- | ---: | --- |"])
        for region, entries in mappings.items():
            for entry in _array(entries, "zone mapping entries"):
                mapping = _mapping(entry, "zone mapping entry")
                lines.append(
                    f"| {escape_markdown(region)} "
                    f"| {escape_markdown(mapping.get('logical', ''))} "
                    f"| {escape_markdown(mapping.get('physical', ''))} |"
                )
    else:
        lines.append("No zone mappings were recorded.")

    lines.extend([
        "",
        "## Attempts",
        "",
        "| # | Phase | Region | VM size | Zones | Result | Class | Reason / error code |",
        "| ---: | --- | --- | --- | --- | --- | --- | --- |",
    ])
    if attempts:
        for attempt_value in attempts:
            attempt = _mapping(attempt_value, "attempt")
            zones = _array(attempt.get("zones", []), "attempt zones")
            zone_text = ", ".join(str(zone) for zone in zones) if zones else "regional"
            reason = attempt.get("errorCode") or attempt.get("reason") or ""
            lines.append(
                f"| {escape_markdown(attempt.get('n', ''))} "
                f"| {escape_markdown(attempt.get('phase', ''))} "
                f"| {escape_markdown(attempt.get('region', ''))} "
                f"| {escape_markdown(attempt.get('size', ''))} "
                f"| {escape_markdown(zone_text)} "
                f"| {escape_markdown(attempt.get('result', ''))} "
                f"| {escape_markdown(attempt.get('class', ''))} "
                f"| {escape_markdown(reason)} |"
            )
    else:
        lines.append("| - | - | - | - | - | No attempts recorded | - | - |")

    notes = _array(safe.get("notes", []), "notes")
    lines.extend(["", "## Notes", ""])
    if notes:
        lines.extend(f"- {escape_markdown(note)}" for note in notes)
    else:
        lines.append("No notes were recorded.")
    return "\n".join(lines) + "\n"


def write_explanation(log_path: str, markdown_path: str) -> dict[str, object]:
    """Validate a decision log, write its report, and return CLI metadata."""
    if not markdown_path:
        raise ExplainError("A Markdown report destination is required.")
    decision = load_decision_log(log_path)
    destination = Path(markdown_path)
    try:
        same_destination = paths_alias(Path(log_path), destination)
    except (OSError, RuntimeError, ValueError):
        raise ExplainError("Could not compare the decision log and Markdown destination.") from None
    if same_destination:
        raise ExplainError("The decision log and Markdown destination must have distinct paths.")
    contents = render_decision_markdown(cast(Mapping[str, object], decision))
    try:
        destination.write_text(contents, encoding="utf-8")
    except (OSError, UnicodeError):
        raise ExplainOutputError("Could not write the Markdown report.") from None
    return {
        "markdownFile": str(destination),
        "outcome": decision["outcome"],
        "attemptCount": len(decision["attempts"]),
    }
