"""Bounded deployment attempts and deterministic placement fallback."""

from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal

from ..providers.interface import IAzureCapacityProvider
from .candidates import CandidateError, PlacementCandidate, expand_candidates
from .command import (
    CommandRenderError,
    CommandResult,
    normalize_command,
    render_command,
    run_command,
)
from .errors import DeploymentFailure, classify_failure
from .output import write_parameter_file
from .plan import Plan
from .preflight import PreflightError, PreflightResult, evaluate_preflight


_DEFAULT_MAX_TOTAL = 8
_DEFAULT_PER_CANDIDATE_RETRIES = 1
_DEFAULT_BACKOFF_SECONDS = 60


@dataclass(frozen=True)
class FallbackResult:
    """Outcome and auditable records from one bounded deployment run."""

    preflight: PreflightResult
    outcome: Literal["blocked", "deployed", "exhausted", "failed"]
    chosen: PlacementCandidate | None
    attempts: tuple[Mapping[str, object], ...]
    failure: DeploymentFailure | None = None
    last_command_result: CommandResult | None = field(default=None, repr=False)
    notes: tuple[str, ...] = ()


def _empty_preflight_result() -> PreflightResult:
    return PreflightResult(
        viable=(),
        rejected=(),
        evaluations=(),
        zone_mappings={},
        warnings=(),
        blocker_summary={"access": 0, "quota": 0, "zones": 0},
    )


def _attempt_record(
    candidate: PlacementCandidate,
    number: int,
    result: Literal["rejected", "failed", "succeeded"],
    *,
    failure: DeploymentFailure | None = None,
    reason: str | None = None,
) -> dict[str, object]:
    attempt: dict[str, object] = {
        "n": number,
        "region": candidate.region,
        "size": candidate.size,
        "phase": "deploy",
        "result": result,
    }
    if candidate.zones is not None:
        attempt["zones"] = list(candidate.zones)
    if failure is not None:
        attempt["class"] = failure.category
        if failure.error_code is not None:
            attempt["errorCode"] = failure.error_code
    if reason is not None:
        attempt["reason"] = reason
    return attempt


def run_deployment(
    plan: Plan,
    command: Sequence[str],
    *,
    provider: IAzureCapacityProvider | None,
    subscription_id: str,
    skip_preflight: bool = False,
    params_file_mode: bool = False,
) -> FallbackResult:
    """Run the wrapped command with residency-safe, bounded fallback behavior."""
    normalized_command = normalize_command(command)
    notes: list[str] = []

    if skip_preflight:
        candidates = expand_candidates(plan)
        if any(candidate.zones is None for candidate in candidates):
            raise CandidateError(
                "--skip-preflight requires zones.mode 'none' or 'explicit'; "
                "mode 'any' requires zone discovery."
            )
        preflight = _empty_preflight_result()
        notes.append("Pre-flight was skipped; access, quota, and zone checks were not run.")
    else:
        if provider is None:
            raise PreflightError("An Azure capacity provider is required for pre-flight.")
        preflight = evaluate_preflight(plan, provider, subscription_id)
        candidates = list(preflight.viable)
        if not candidates:
            return FallbackResult(preflight, "blocked", None, ())

    rendered = [
        (
            candidate,
            render_command(
                normalized_command,
                plan,
                candidate,
                params_file_mode=params_file_mode,
            ),
        )
        for candidate in candidates
    ]

    attempts_config = plan.get("attempts", {})
    max_total = attempts_config.get("maxTotal", _DEFAULT_MAX_TOTAL)
    retries_per_candidate = attempts_config.get(
        "perCandidateRetries",
        _DEFAULT_PER_CANDIDATE_RETRIES,
    )
    backoff_seconds = attempts_config.get("backoffSeconds", _DEFAULT_BACKOFF_SECONDS)
    access_suppressed: set[tuple[str, str]] = set()
    quota_suppressed: set[tuple[str, str]] = set()
    quota_suppressed_regions: set[str] = set()
    deployment_attempts: list[Mapping[str, object]] = []
    number = len(preflight.evaluations) + 1
    execution_count = 0
    last_failure = None
    last_command_result = None

    for candidate, rendered_command in rendered:
        region_key = candidate.region.casefold()
        size_key = candidate.size.casefold()
        family = preflight.vm_families.get((candidate.region, candidate.size))

        if execution_count >= max_total:
            deployment_attempts.append(
                _attempt_record(
                    candidate,
                    number,
                    "rejected",
                    reason="ATTEMPT_BUDGET_EXHAUSTED",
                )
            )
            number += 1
            continue
        if (region_key, size_key) in access_suppressed:
            deployment_attempts.append(
                _attempt_record(
                    candidate,
                    number,
                    "rejected",
                    failure=DeploymentFailure("ACCESS"),
                    reason="ACCESS_SUPPRESSED",
                )
            )
            number += 1
            continue
        if (
            region_key in quota_suppressed_regions
            or (
                family is not None
                and (region_key, family.casefold()) in quota_suppressed
            )
        ):
            deployment_attempts.append(
                _attempt_record(
                    candidate,
                    number,
                    "rejected",
                    failure=DeploymentFailure("QUOTA"),
                    reason="QUOTA_FAMILY_REGION_SUPPRESSED",
                )
            )
            number += 1
            continue

        candidate_retries = 0
        while execution_count < max_total:
            if params_file_mode:
                parameter_path = plan.get("outputs", {}).get("paramsFile")
                if not isinstance(parameter_path, str) or not parameter_path:
                    raise CommandRenderError(
                        "--params-file-mode requires outputs.paramsFile in the plan."
                    )
                write_parameter_file(plan, candidate, parameter_path)

            last_command_result = run_command(rendered_command)
            execution_count += 1
            if last_command_result.returncode == 0:
                deployment_attempts.append(
                    _attempt_record(candidate, number, "succeeded")
                )
                return FallbackResult(
                    preflight,
                    "deployed",
                    candidate,
                    tuple(deployment_attempts),
                    notes=tuple(notes),
                )

            last_failure = classify_failure(
                stdout=last_command_result.stdout,
                stderr=last_command_result.stderr,
            )
            deployment_attempts.append(
                _attempt_record(
                    candidate,
                    number,
                    "failed",
                    failure=last_failure,
                )
            )
            number += 1

            if last_failure.category == "STOP":
                return FallbackResult(
                    preflight,
                    "failed",
                    None,
                    tuple(deployment_attempts),
                    failure=last_failure,
                    last_command_result=last_command_result,
                    notes=tuple(notes),
                )
            if last_failure.category == "ACCESS":
                access_suppressed.add((region_key, size_key))
                break
            if last_failure.category == "QUOTA":
                if family is None:
                    quota_suppressed_regions.add(region_key)
                    quota_note = (
                        "With pre-flight skipped, quota fallback is limited to different "
                        "regions because VM family data is unavailable."
                    )
                    if quota_note not in notes:
                        notes.append(quota_note)
                else:
                    quota_suppressed.add((region_key, family.casefold()))
                break
            if candidate_retries >= retries_per_candidate:
                break
            candidate_retries += 1
            if backoff_seconds:
                time.sleep(backoff_seconds)

    return FallbackResult(
        preflight,
        "exhausted",
        None,
        tuple(deployment_attempts),
        failure=last_failure,
        last_command_result=last_command_result,
        notes=tuple(notes),
    )
