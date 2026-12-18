"""Decision-log creation and explicit parameter/log file writers."""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from uuid import uuid4

from .candidates import PlacementCandidate
from .constants import CAPACITY_DISCLAIMER
from .parameters import render_parameter_file
from .plan import Plan
from .preflight import PreflightResult
from .privacy import sanitize_text, subscription_hash
from .request_draft import REQUEST_DRAFT_PATH, render_request_draft


DecisionOutcome = Literal["ready", "blocked", "deployed", "exhausted", "failed"]


class OutputError(OSError):
    """A requested output file could not be written."""


@dataclass(frozen=True)
class DecisionOptions:
    """Optional metadata for a private decision log."""

    include_identifiers: bool = False
    run_id: str | None = None
    timestamp_utc: str | None = None
    outcome: DecisionOutcome | None = None
    chosen: PlacementCandidate | None = None
    notes: tuple[str, ...] = ()
    deployment_attempts: tuple[Mapping[str, object], ...] = ()


def _placement(candidate: PlacementCandidate) -> dict[str, object]:
    return {
        "region": candidate.region,
        "size": candidate.size,
        "zones": list(candidate.zones or ()),
    }


def _timestamp(value: str | None) -> str:
    timestamp = value or datetime.now(timezone.utc).isoformat(timespec="seconds")
    return timestamp[:-6] + "Z" if timestamp.endswith("+00:00") else timestamp


def _zone_mappings(plan: Plan, result: PreflightResult) -> dict[str, list[dict[str, object]]]:
    return {
        region: [
            {"logical": item["logical"], "physical": item["physical"]}
            for item in result.zone_mappings.get(region, ())
        ]
        for region in plan["regions"]
    }


def _attempts(
    result: PreflightResult,
    deployment_attempts: tuple[Mapping[str, object], ...] = (),
) -> list[dict[str, object]]:
    attempts: list[dict[str, object]] = []
    for number, evaluation in enumerate(result.evaluations, start=1):
        candidate = evaluation.candidate
        rejection = evaluation.rejection
        attempt: dict[str, object] = {
            "n": number,
            "region": candidate.region,
            "size": candidate.size,
            "phase": "preflight",
            "result": "rejected" if rejection is not None else "succeeded",
        }
        if candidate.zones is not None:
            attempt["zones"] = list(candidate.zones)
        if rejection is not None:
            attempt["reason"] = rejection.reason
            if rejection.shortfall_vcpu is not None:
                attempt["shortfallVcpu"] = rejection.shortfall_vcpu
        attempts.append(attempt)
    attempts.extend(dict(attempt) for attempt in deployment_attempts)
    return attempts


def build_decision_log(
    plan: Plan,
    subscription_id: str,
    result: PreflightResult,
    options: DecisionOptions = DecisionOptions(),
) -> dict[str, object]:
    """Build the provisional v1 decision-log object without performing I/O."""
    decision: dict[str, object] = {
        "schema": "azcap/decision/v1",
        "runId": options.run_id or str(uuid4()),
        "timestampUtc": _timestamp(options.timestamp_utc),
        "subscriptionHash": subscription_hash(subscription_id),
        "requested": {
            "instances": plan["quantity"]["instances"],
            "zones": dict(plan["zones"]),
        },
        "zoneMappings": _zone_mappings(plan, result),
        "attempts": _attempts(result, options.deployment_attempts),
        "outcome": options.outcome or result.outcome,
        "notes": [
            CAPACITY_DISCLAIMER,
            *(sanitize_text(note) for note in options.notes),
        ],
    }
    if "workload" in plan:
        decision["workload"] = (
            sanitize_text(plan["workload"])
            if options.include_identifiers
            else "[REDACTED]"
        )
    if options.include_identifiers:
        decision["subscriptionId"] = subscription_id

    selected = options.chosen
    if decision["outcome"] == "ready" and selected is None:
        selected = result.chosen
    if selected is not None:
        decision["chosen"] = _placement(selected)
    return decision


def _write_text(path: str, contents: str) -> Path:
    destination = Path(path)
    try:
        destination.write_text(contents, encoding="utf-8")
    except (OSError, UnicodeError):
        raise OutputError("Could not write the requested capacity-fallback output file.") from None
    return destination


def write_decision_log(path: str, decision: dict[str, object]) -> Path:
    """Write a stable UTF-8 JSON decision log to the explicit destination."""
    serialized = json.dumps(decision, indent=2, ensure_ascii=False) + "\n"
    return _write_text(path, serialized)


def write_parameter_file(
    plan: Plan,
    candidate: PlacementCandidate,
    path: str,
) -> Path:
    """Render and write ARM JSON, Bicep parameter, or Terraform variable output."""
    return _write_text(path, render_parameter_file(plan, candidate, path))


def write_request_draft(
    plan: Plan,
    preflight: PreflightResult,
    outcome: str,
    attempts: tuple[Mapping[str, object], ...],
    *,
    include_identifiers: bool = False,
) -> Path:
    """Write the explicitly requested human-reviewed support draft."""
    return _write_text(
        REQUEST_DRAFT_PATH,
        render_request_draft(
            plan,
            preflight,
            outcome,
            attempts,
            include_identifiers=include_identifiers,
        ),
    )
