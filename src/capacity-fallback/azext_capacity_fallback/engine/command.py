"""Safe argument-list rendering for user-supplied deployment commands."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING

from .privacy import sanitize_command_output

if TYPE_CHECKING:
    from .candidates import PlacementCandidate
    from .plan import Plan


# Match complete tokens and unmatched openings; closing braces may be literal JSON.
_PLACEHOLDER = re.compile(r"\{\{([^{}]+)\}\}|\{\{(?!\{)")
_PLACEMENT_PLACEHOLDERS = {"location", "vmSize", "zones", "zones:json"}
_PARAMETER_KEYS = {"location", "vmSize", "zones"}
_AZ_EXECUTABLES = {"az", "az.exe", "az.cmd", "az.bat"}
_BATCH_SUFFIXES = {".bat", ".cmd"}
_SUBSCRIPTION_OPTION = "--subscription"


class CommandRenderError(ValueError):
    """A command template references unavailable or unsupported values."""


class CommandExecutionError(RuntimeError):
    """A wrapped process could not be started."""


@dataclass(frozen=True)
class CommandResult:
    """Captured child-process outcome; raw streams remain separate from diagnostics."""

    returncode: int
    stdout: str = field(repr=False)
    stderr: str = field(repr=False)

    def redacted_diagnostics(self, *, include_identifiers: bool = False) -> str:
        """Return sanitized child output without altering the captured streams."""
        parts = []
        for label, output in (("stderr", self.stderr), ("stdout", self.stdout)):
            diagnostic = sanitize_command_output(
                output,
                include_identifiers=include_identifiers,
            ).rstrip("\r\n")
            if diagnostic:
                parts.append(f"{label}: {diagnostic}")
        return "\n".join(parts)


def normalize_command(command: Sequence[str]) -> tuple[str, ...]:
    """Validate a command remainder and remove argparse's retained '--' marker."""
    if (
        not command
        or isinstance(command, str)
        or not isinstance(command[0], str)
        or not all(isinstance(argument, str) for argument in command)
    ):
        raise CommandRenderError("A non-empty deployment command is required after '--'.")
    arguments = tuple(command)
    if arguments[0] == "--":
        arguments = arguments[1:]
    if not arguments or not arguments[0]:
        raise CommandRenderError("A non-empty deployment command is required after '--'.")
    return arguments


def _reject_batch_launcher(executable: str) -> None:
    if PureWindowsPath(executable.rstrip(" .")).suffix.casefold() in _BATCH_SUFFIXES:
        raise CommandRenderError(
            "Windows batch launchers are not supported for wrapped commands. "
            "Use 'az deployment' or a non-batch executable."
        )


def _windows_command(arguments: tuple[str, ...]) -> tuple[str, ...]:
    if arguments[0].casefold() == "az" and arguments[1:2] == ("deployment",):
        return (sys.executable, "-P", "-m", "azure.cli", *arguments[1:])
    _reject_batch_launcher(arguments[0])
    resolved = shutil.which(arguments[0])
    if resolved is None:
        raise CommandExecutionError("Could not start the wrapped deployment command.")
    _reject_batch_launcher(resolved)
    executable = str(Path(resolved).resolve())
    _reject_batch_launcher(executable)
    return (executable, *arguments[1:])


def run_command(command: Sequence[str]) -> CommandResult:
    """Run only the supplied argument vector, capturing both output streams."""
    arguments = normalize_command(command)
    try:
        if os.name == "nt":
            arguments = _windows_command(arguments)
        result = subprocess.run(
            arguments,
            check=False,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
        )
    except OSError:
        raise CommandExecutionError("Could not start the wrapped deployment command.") from None
    return CommandResult(result.returncode, result.stdout, result.stderr)


def _format_override(value: object) -> str:
    if isinstance(value, str):
        return value
    if value is None or isinstance(value, (bool, int, float, list, dict)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    raise CommandRenderError("A region override is not JSON-compatible.")


def _parameter_name(plan: Plan, key: str) -> str:
    if key not in _PARAMETER_KEYS:
        raise CommandRenderError("A command template uses an unknown parameter mapping.")
    parameter_map = plan.get("parameterMap", {})
    return parameter_map.get(key, key)


def _replacement(
    placeholder: str,
    plan: Plan,
    candidate: PlacementCandidate,
    *,
    params_file_mode: bool,
    subscription_id: str | None,
) -> str:
    zones = candidate.zones or ()
    replacement: str
    if placeholder == "location":
        replacement = candidate.region
    elif placeholder == "vmSize":
        replacement = candidate.size
    elif placeholder == "zones":
        replacement = ",".join(str(zone) for zone in zones)
    elif placeholder == "zones:json":
        replacement = json.dumps(list(zones), separators=(",", ":"))
    elif placeholder == "subscriptionId":
        if not subscription_id:
            raise CommandRenderError("{{subscriptionId}} requires a resolved subscription.")
        replacement = subscription_id
    elif placeholder.startswith("region."):
        key = placeholder[len("region."):]
        overrides = plan.get("regionOverrides", {}).get(candidate.region, {})
        if not isinstance(overrides, Mapping) or key not in overrides:
            raise CommandRenderError("A referenced regional override is missing.")
        replacement = _format_override(overrides[key])
    elif placeholder.startswith("parameter."):
        replacement = _parameter_name(plan, placeholder[len("parameter."):])
    elif placeholder == "paramsFile":
        if not params_file_mode:
            raise CommandRenderError("{{paramsFile}} requires --params-file-mode.")
        path = plan.get("outputs", {}).get("paramsFile")
        if not isinstance(path, str) or not path:
            raise CommandRenderError("--params-file-mode requires outputs.paramsFile in the plan.")
        replacement = path
    else:
        raise CommandRenderError("A command template contains an unsupported placeholder.")
    return replacement


def _bind_azure_deployment_subscription(
    arguments: tuple[str, ...], subscription_id: str | None
) -> tuple[str, ...]:
    if (
        PureWindowsPath(arguments[0]).name.casefold() not in _AZ_EXECUTABLES
        or arguments[1:2] != ("deployment",)
    ):
        return arguments
    if not subscription_id:
        raise CommandRenderError("A resolved subscription is required for a wrapped az deployment.")

    end = arguments.index("--", 2) if "--" in arguments[2:] else len(arguments)
    values = []
    for index in range(2, end):
        option, equals, value = arguments[index].partition("=")
        if not option.startswith("--") or not _SUBSCRIPTION_OPTION.startswith(option):
            continue
        if option != _SUBSCRIPTION_OPTION:
            raise CommandRenderError("Use the full --subscription option for a wrapped az deployment.")
        if not equals:
            value = arguments[index + 1] if index + 1 < end else ""
        values.append(value)
    if not values:
        return (*arguments[:end], _SUBSCRIPTION_OPTION, subscription_id, *arguments[end:])
    if len(values) != 1 or values[0].casefold() != subscription_id.casefold():
        raise CommandRenderError(
            "The wrapped az deployment must target the resolved subscription ID "
            "using a single --subscription option."
        )
    return arguments


def render_command(
    command: Sequence[str],
    plan: Plan,
    candidate: PlacementCandidate,
    *,
    params_file_mode: bool = False,
    subscription_id: str | None = None,
) -> tuple[str, ...]:
    """Substitute supported values while preserving each command argument boundary."""
    arguments = normalize_command(command)
    if (
        candidate.region not in plan["regions"]
        or candidate.region not in plan["residency"]["allowedRegions"]
    ):
        raise CommandRenderError(
            "The selected command region is outside the plan's allowed placement."
        )
    if candidate.size not in plan["sizes"]:
        raise CommandRenderError("The selected command VM size is outside the plan.")
    if candidate.zones is None:
        raise CommandRenderError("Cannot render a command for an infeasible zone placement.")
    if params_file_mode:
        params_file = plan.get("outputs", {}).get("paramsFile")
        if not isinstance(params_file, str) or not params_file:
            raise CommandRenderError("--params-file-mode requires outputs.paramsFile in the plan.")

    def replace_match(match: re.Match[str]) -> str:
        placeholder = match[1]
        if placeholder is None:
            raise CommandRenderError("A command template contains an incomplete placeholder.")
        value = _replacement(
            placeholder,
            plan,
            candidate,
            params_file_mode=params_file_mode,
            subscription_id=subscription_id,
        )
        if params_file_mode and placeholder in _PLACEMENT_PLACEHOLDERS:
            raise CommandRenderError(
                "Placement placeholders cannot be combined with --params-file-mode."
            )
        return value

    rendered = tuple(_PLACEHOLDER.sub(replace_match, argument) for argument in arguments)
    return _bind_azure_deployment_subscription(rendered, subscription_id)
