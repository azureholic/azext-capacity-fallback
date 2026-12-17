"""CLI boundary handlers for capacity-fallback commands."""

from collections.abc import Mapping

from azure.cli.core._profile import Profile
from knack.util import CLIError
from knack.log import get_logger

from .engine.candidates import CandidateError
from .engine.command import (
    CommandExecutionError,
    CommandRenderError,
    normalize_command,
)
from .engine.explain import ExplainError, ExplainOutputError, write_explanation
from .engine.plan import PlanError, PlanReadError, load_plan
from .engine.output import (
    DecisionOptions,
    OutputError,
    build_decision_log,
    write_decision_log,
    write_parameter_file,
    write_request_draft,
)
from .engine.parameters import ParameterFormatError
from .engine.preflight import PreflightError, QuotaWarning, evaluate_preflight
from .engine.request_draft import REQUEST_DRAFT_PATH, should_emit_request_draft
from .engine.runner import run_deployment
from .providers.az_cli import AzCliProvider, ProviderError

logger = get_logger(__name__)

_PREFLIGHT_DISCLAIMER = (
    "Pre-flight confirms access and quota only. Capacity is confirmed only by deployment "
    "or a capacity reservation."
)


def _validate_plan(path, subscription=None, *, emit_request_draft=False):
    try:
        return load_plan(
            path,
            explicit_subscription_id=subscription,
            request_draft_path=REQUEST_DRAFT_PATH if emit_request_draft else None,
        )
    except PlanError as error:
        logger.error("Invalid capacity plan: %s", error)
        raise SystemExit(2) from None
    except PlanReadError:
        logger.error("Could not read the capacity plan file.")
        raise SystemExit(21) from None


def _explicit_subscription_id(cmd, subscription):
    if not subscription:
        return None
    cli_ctx = getattr(cmd, "cli_ctx", None)
    if cli_ctx is None:
        return subscription
    try:
        return Profile(cli_ctx).get_subscription(subscription)["id"]
    except (CLIError, KeyError):
        logger.error("Could not resolve the explicit Azure subscription.")
        raise SystemExit(2) from None


def _active_subscription_id(cli_ctx):
    data = getattr(cli_ctx, "data", {})
    subscription_id = data.get("subscription_id") if isinstance(data, Mapping) else None
    if subscription_id:
        return subscription_id
    try:
        return Profile(cli_ctx).get_subscription_id()
    except CLIError:
        logger.error("Could not resolve the active Azure subscription.")
        raise SystemExit(21) from None


def _write_preflight_outputs(capacity_plan, subscription_id, result, include_identifiers):
    try:
        decision = build_decision_log(
            capacity_plan,
            subscription_id,
            result,
            DecisionOptions(include_identifiers=include_identifiers),
        )
        outputs = capacity_plan.get("outputs", {})
        decision_path = outputs.get("decisionLog")
        parameter_path = outputs.get("paramsFile")
        if decision_path:
            write_decision_log(decision_path, decision)
        if result.chosen is not None and parameter_path:
            write_parameter_file(capacity_plan, result.chosen, parameter_path)
    except ParameterFormatError:
        logger.error("The plan's parameter-file configuration cannot be rendered.")
        raise SystemExit(2) from None
    except OutputError:
        logger.error("Could not write a requested capacity-fallback output file.")
        raise SystemExit(21) from None


def _write_deploy_outputs(capacity_plan, subscription_id, result, include_identifiers):
    try:
        decision = build_decision_log(
            capacity_plan,
            subscription_id,
            result.preflight,
            DecisionOptions(
                include_identifiers=include_identifiers,
                outcome=result.outcome,
                chosen=result.chosen,
                notes=result.notes,
                deployment_attempts=result.attempts,
            ),
        )
        decision_path = capacity_plan.get("outputs", {}).get("decisionLog")
        if decision_path:
            write_decision_log(decision_path, decision)
    except OutputError:
        logger.error("Could not write a requested capacity-fallback output file.")
        raise SystemExit(21) from None


def _warn_quota_headroom(warnings: tuple[QuotaWarning, ...]) -> None:
    for warning in warnings:
        logger.warning(
            "Projected %s vCPU quota usage is %.1f%% of its limit.",
            warning.quota,
            warning.projected_percent,
        )


# Azure CLI injects `cmd` into custom command handlers as part of this signature.
def preflight(cmd, plan, subscription=None, include_identifiers=False):
    """Run a read-only access, quota and zone evaluation."""
    explicit_subscription = _explicit_subscription_id(cmd, subscription)
    capacity_plan = _validate_plan(plan, explicit_subscription)
    cli_ctx = getattr(cmd, "cli_ctx", None)
    if cli_ctx is None:
        logger.error("Azure CLI context is required for pre-flight.")
        raise SystemExit(21)
    target_subscription = (
        capacity_plan.get("subscriptionId")
        or explicit_subscription
        or _active_subscription_id(cli_ctx)
    )
    try:
        result = evaluate_preflight(capacity_plan, AzCliProvider(cli_ctx), target_subscription)
    except (ProviderError, PreflightError, CandidateError, KeyError):
        logger.error("Capacity pre-flight failed; no placement decision was produced.")
        raise SystemExit(21) from None

    logger.warning(_PREFLIGHT_DISCLAIMER)
    _write_preflight_outputs(
        capacity_plan,
        target_subscription,
        result,
        include_identifiers,
    )

    if result.chosen is None:
        blockers = result.blocker_summary
        logger.error(
            "No viable placement passed pre-flight (access=%d, quota=%d, zones=%d).",
            blockers["access"],
            blockers["quota"],
            blockers["zones"],
        )
        raise SystemExit(10)

    _warn_quota_headroom(result.warnings)
    chosen = result.chosen
    return {
        "location": chosen.region,
        "vmSize": chosen.size,
        "zones": list(chosen.zones or ()),
        "outcome": result.outcome,
        "viableCandidates": [
            {
                "location": candidate.region,
                "vmSize": candidate.size,
                "zones": list(candidate.zones or ()),
            }
            for candidate in result.viable
        ],
    }


def _run_cli_deployment(  # pylint: disable=too-many-arguments
    capacity_plan,
    deployment_command,
    *,
    cli_ctx,
    target_subscription,
    skip_preflight,
    params_file_mode,
):
    try:
        return run_deployment(
            capacity_plan,
            deployment_command,
            provider=None if skip_preflight else AzCliProvider(cli_ctx),
            subscription_id=target_subscription,
            skip_preflight=skip_preflight,
            params_file_mode=params_file_mode,
        )
    except CommandRenderError as error:
        logger.error("Invalid deployment command: %s", error)
        raise SystemExit(2) from None
    except CandidateError as error:
        logger.error("Invalid deployment placement: %s", error)
        raise SystemExit(2) from None
    except ParameterFormatError:
        logger.error("The plan's parameter-file configuration cannot be rendered.")
        raise SystemExit(2) from None
    except OutputError:
        logger.error("Could not write a requested capacity-fallback output file.")
        raise SystemExit(21) from None
    except (CommandExecutionError, PreflightError, ProviderError):
        logger.error("Deployment pre-flight or execution failed; no placement was selected.")
        raise SystemExit(21) from None


def _write_request_draft_if_requested(
    capacity_plan,
    result,
    *,
    emit_request_draft,
    include_identifiers,
):
    if not should_emit_request_draft(
        emit_request_draft,
        result.outcome,
        result.preflight.blocker_summary,
    ):
        return
    try:
        write_request_draft(
            capacity_plan,
            result.preflight,
            result.outcome,
            result.attempts,
            include_identifiers=include_identifiers,
        )
    except OutputError:
        logger.error("Could not write the requested human-reviewed request draft.")
        raise SystemExit(21) from None
    logger.warning(
        "Wrote %s for human review; no support request was filed.",
        REQUEST_DRAFT_PATH,
    )


def _last_deployment_diagnostic(result, include_identifiers):
    if result.last_command_result is None:
        return ""
    return result.last_command_result.redacted_diagnostics(
        include_identifiers=include_identifiers
    )


def _deployment_cli_result(result, *, skip_preflight, include_identifiers):
    if skip_preflight:
        logger.warning(
            "Pre-flight was skipped; access, quota, and zone feasibility were not checked."
        )
    else:
        logger.warning(_PREFLIGHT_DISCLAIMER)
        _warn_quota_headroom(result.preflight.warnings)

    if result.outcome == "blocked":
        blockers = result.preflight.blocker_summary
        logger.error(
            "No viable placement passed pre-flight (access=%d, quota=%d, zones=%d).",
            blockers["access"],
            blockers["quota"],
            blockers["zones"],
        )
        raise SystemExit(10)
    if result.outcome == "failed":
        failure = result.failure
        error_code = (
            failure.error_code or failure.category
            if failure is not None
            else "STOP"
        )
        diagnostic = _last_deployment_diagnostic(result, include_identifiers)
        logger.error(
            "Wrapped deployment stopped on a non-fallback error (%s).%s",
            error_code,
            f"\n{diagnostic}" if diagnostic else "",
        )
        raise SystemExit(20)
    if result.outcome == "exhausted":
        attempt_count = sum(
            attempt.get("result") != "rejected"
            for attempt in result.attempts
        )
        diagnostic = _last_deployment_diagnostic(result, include_identifiers)
        logger.error(
            "Deployment exhausted after %d command attempts.%s",
            attempt_count,
            f"\n{diagnostic}" if diagnostic else "",
        )
        raise SystemExit(11)

    chosen = result.chosen
    if chosen is None:
        logger.error("Deployment completed without a selected placement.")
        raise SystemExit(21)
    return {
        "location": chosen.region,
        "vmSize": chosen.size,
        "zones": list(chosen.zones or ()),
        "outcome": result.outcome,
    }


# Azure CLI binds every registered argument to the custom handler signature.
def deploy(  # pylint: disable=too-many-positional-arguments
    cmd,
    plan,
    subscription=None,
    params_file_mode=False,
    skip_preflight=False,
    include_identifiers=False,
    emit_request_draft=False,
    deployment_command=None,
):
    """Run a wrapped deployment command with bounded, residency-safe fallback."""
    explicit_subscription = _explicit_subscription_id(cmd, subscription)
    capacity_plan = _validate_plan(plan, explicit_subscription, emit_request_draft=emit_request_draft)
    try:
        normalize_command(deployment_command)
    except CommandRenderError as error:
        logger.error("Invalid wrapped deployment command: %s", error)
        raise SystemExit(2) from None

    cli_ctx = getattr(cmd, "cli_ctx", None)
    if cli_ctx is None:
        logger.error("Azure CLI context is required for deployment.")
        raise SystemExit(21)
    target_subscription = (
        capacity_plan.get("subscriptionId")
        or explicit_subscription
        or _active_subscription_id(cli_ctx)
    )
    result = _run_cli_deployment(
        capacity_plan,
        deployment_command,
        cli_ctx=cli_ctx,
        target_subscription=target_subscription,
        skip_preflight=skip_preflight,
        params_file_mode=params_file_mode,
    )

    _write_deploy_outputs(
        capacity_plan,
        target_subscription,
        result,
        include_identifiers,
    )
    _write_request_draft_if_requested(
        capacity_plan,
        result,
        emit_request_draft=emit_request_draft,
        include_identifiers=include_identifiers,
    )
    return _deployment_cli_result(
        result,
        skip_preflight=skip_preflight,
        include_identifiers=include_identifiers,
    )


def explain(cmd, log, markdown_file):  # pylint: disable=unused-argument
    """Render a validated decision log as an offline Markdown report."""
    if not log or not markdown_file:
        logger.error("A decision log and Markdown destination are required.")
        raise SystemExit(2)
    try:
        return write_explanation(log, markdown_file)
    except ExplainError as error:
        logger.error("Invalid decision log: %s", error)
        raise SystemExit(2) from None
    except ExplainOutputError:
        logger.error("Could not write the decision Markdown report.")
        raise SystemExit(21) from None
