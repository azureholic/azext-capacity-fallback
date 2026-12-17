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
    last_returncode: int | None = None
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class _RunContext:
    plan: Plan
    preflight: PreflightResult
    max_total: int
    retries_per_candidate: int
    backoff_seconds: int
    params_file_mode: bool
    notes: list[str]


@dataclass
class _RunProgress:
    attempts: list[Mapping[str, object]]
    number: int
    execution_count: int = 0
    last_failure: DeploymentFailure | None = None
    last_returncode: int | None = None


@dataclass
class _SuppressedCandidates:
    access: set[tuple[str, str]] = field(default_factory=set)
    quota_families: set[tuple[str, str]] = field(default_factory=set)
    quota_regions: set[str] = field(default_factory=set)


def _empty_preflight_result() -> PreflightResult:
    return PreflightResult(
        viable=(),
        rejected=(),
        evaluations=(),
        zone_mappings={},
        warnings=(),
        blocker_summary={"access": 0, "quota": 0, "zones": 0},
    )


def _candidate_skip(
    context: _RunContext,
    candidate: PlacementCandidate,
    progress: _RunProgress,
    suppressed: _SuppressedCandidates,
) -> tuple[str | None, DeploymentFailure | None]:
    region_key = candidate.region.casefold()
    size_key = candidate.size.casefold()
    family = context.preflight.vm_families.get((candidate.region, candidate.size))

    if progress.execution_count >= context.max_total:
        return "ATTEMPT_BUDGET_EXHAUSTED", None
    if (region_key, size_key) in suppressed.access:
        return "ACCESS_SUPPRESSED", DeploymentFailure("ACCESS")
    if (
        region_key in suppressed.quota_regions
        or (
            family is not None
            and (region_key, family.casefold()) in suppressed.quota_families
        )
    ):
        return "QUOTA_FAMILY_REGION_SUPPRESSED", DeploymentFailure("QUOTA")
    return None, None


def _record_rejection(
    candidate: PlacementCandidate,
    progress: _RunProgress,
    reason: str,
    failure: DeploymentFailure | None,
) -> None:
    progress.attempts.append(
        _attempt_record(
            candidate,
            progress.number,
            "rejected",
            failure=failure,
            reason=reason,
        )
    )
    progress.number += 1


def _execute_candidate(
    context: _RunContext,
    candidate: PlacementCandidate,
    rendered_command: Sequence[str],
    progress: _RunProgress,
    suppressed: _SuppressedCandidates,
) -> FallbackResult | None:
    """Execute one candidate; return a result only when the run is complete."""
    region_key = candidate.region.casefold()
    size_key = candidate.size.casefold()
    family = context.preflight.vm_families.get((candidate.region, candidate.size))
    candidate_retries = 0

    while progress.execution_count < context.max_total:
        if context.params_file_mode:
            parameter_path = context.plan.get("outputs", {}).get("paramsFile")
            if not isinstance(parameter_path, str) or not parameter_path:
                raise CommandRenderError(
                    "--params-file-mode requires outputs.paramsFile in the plan."
                )
            write_parameter_file(context.plan, candidate, parameter_path)

        command_result = run_command(rendered_command)
        progress.last_returncode = command_result.returncode
        progress.execution_count += 1
        if command_result.returncode == 0:
            progress.attempts.append(
                _attempt_record(candidate, progress.number, "succeeded")
            )
            return FallbackResult(
                context.preflight,
                "deployed",
                candidate,
                tuple(progress.attempts),
                notes=tuple(context.notes),
            )

        if command_result.returncode < 0:
            progress.last_failure = DeploymentFailure("STOP")
        else:
            progress.last_failure = classify_failure(
                stdout=command_result.stdout,
                stderr=command_result.stderr,
                executable=rendered_command[0],
            )
        progress.attempts.append(
            _attempt_record(
                candidate,
                progress.number,
                "failed",
                failure=progress.last_failure,
            )
        )
        progress.number += 1

        if progress.last_failure.category == "STOP":
            return FallbackResult(
                context.preflight,
                "failed",
                None,
                tuple(progress.attempts),
                failure=progress.last_failure,
                last_returncode=progress.last_returncode,
                notes=tuple(context.notes),
            )
        if progress.last_failure.category == "ACCESS":
            suppressed.access.add((region_key, size_key))
            return None
        if progress.last_failure.category == "QUOTA":
            if family is None:
                suppressed.quota_regions.add(region_key)
                quota_note = (
                    "With pre-flight skipped, quota fallback is limited to different "
                    "regions because VM family data is unavailable."
                )
                if quota_note not in context.notes:
                    context.notes.append(quota_note)
            else:
                suppressed.quota_families.add((region_key, family.casefold()))
            return None
        if (
            candidate_retries >= context.retries_per_candidate
            or progress.execution_count >= context.max_total
        ):
            return None
        candidate_retries += 1
        if context.backoff_seconds:
            time.sleep(context.backoff_seconds)
    return None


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
                subscription_id=subscription_id,
            ),
        )
        for candidate in candidates
    ]

    attempts_config = plan.get("attempts", {})
    context = _RunContext(
        plan=plan,
        preflight=preflight,
        max_total=attempts_config.get("maxTotal", _DEFAULT_MAX_TOTAL),
        retries_per_candidate=attempts_config.get(
            "perCandidateRetries",
            _DEFAULT_PER_CANDIDATE_RETRIES,
        ),
        backoff_seconds=attempts_config.get("backoffSeconds", _DEFAULT_BACKOFF_SECONDS),
        params_file_mode=params_file_mode,
        notes=notes,
    )
    progress = _RunProgress([], len(preflight.evaluations) + 1)
    suppressed = _SuppressedCandidates()

    for candidate, rendered_command in rendered:
        reason, failure = _candidate_skip(context, candidate, progress, suppressed)
        if reason is not None:
            _record_rejection(candidate, progress, reason, failure)
            continue
        result = _execute_candidate(
            context,
            candidate,
            rendered_command,
            progress,
            suppressed,
        )
        if result is not None:
            return result

    return FallbackResult(
        preflight,
        "exhausted",
        None,
        tuple(progress.attempts),
        failure=progress.last_failure,
        last_returncode=progress.last_returncode,
        notes=tuple(context.notes),
    )
