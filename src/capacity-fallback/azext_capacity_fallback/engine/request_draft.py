"""Render explicitly requested, human-reviewed quota and capacity drafts."""

import json
from collections.abc import Mapping, Sequence

from .markdown import escape_markdown
from .plan import Plan
from .preflight import PreflightResult
from .privacy import sanitize_value


REQUEST_DRAFT_PATH = "azcap-request-draft.md"


def should_emit_request_draft(
    enabled: bool,
    outcome: str,
    blocker_summary: Mapping[str, int],
) -> bool:
    """Return whether an explicit request covers a quota-blocked or exhausted run."""
    return enabled and (
        outcome == "exhausted"
        or (outcome == "blocked" and blocker_summary["quota"] > 0)
    )


def _safe(value: object, *, key: str = "", include_identifiers: bool = False) -> str:
    redacted = sanitize_value(value, include_identifiers=include_identifiers, key=key)
    return escape_markdown(redacted)


def render_request_draft(
    plan: Plan,
    preflight: PreflightResult,
    outcome: str,
    attempts: Sequence[Mapping[str, object]],
    *,
    include_identifiers: bool = False,
) -> str:
    """Render a sanitized Markdown draft without performing I/O or filing a request."""
    workload = plan.get("workload")
    lines = [
        "# Human-reviewed capacity request draft",
        "",
        "> Draft only. Review and complete the placeholders before sending; no request was filed.",
        "",
        f"- **Outcome:** {_safe(outcome)}",
        f"- **Service type:** {_safe(plan.get('resourceKind', 'virtualMachines'))}",
        f"- **Requested instances:** {_safe(plan['quantity']['instances'])}",
        f"- **Zone need:** `{_safe(json.dumps(plan['zones'], sort_keys=True))}`",
    ]
    if workload is not None:
        lines.append(
            "- **Workload:** "
            f"`{_safe(workload, key='workload', include_identifiers=include_identifiers)}`"
        )

    lines.extend([
        "",
        "## Regions and reasons",
        "",
        "| Region | Preflight reason or follow-up |",
        "| --- | --- |",
    ])
    for region in plan["regions"]:
        reasons = []
        for evaluation in preflight.evaluations:
            rejection = evaluation.rejection
            if evaluation.candidate.region == region and rejection is not None:
                reason = rejection.reason
                if rejection.shortfall_vcpu is not None:
                    reason += f" (shortfall {rejection.shortfall_vcpu} vCPU)"
                reasons.append(reason)
        follow_up = (
            "; ".join(dict.fromkeys(reasons))
            if reasons
            else "[Describe the regional need and observed failure]"
        )
        lines.append(f"| {_safe(region)} | {_safe(follow_up)} |")

    lines.extend([
        "",
        "## Ranked sizes and requested vCPUs",
        "",
        "| Region | VM size | Instances | Requested total vCPUs |",
        "| --- | --- | ---: | ---: |",
    ])
    for region in plan["regions"]:
        for size in plan["sizes"]:
            demand = preflight.requested_vcpus.get((region, size))
            demand_text = (
                str(demand)
                if demand is not None
                else "[Confirm from the SKU vCPU capability]"
            )
            lines.append(
                f"| {_safe(region)} | {_safe(size)} "
                f"| {_safe(plan['quantity']['instances'])} | {_safe(demand_text)} |"
            )

    lines.extend([
        "",
        "## Quota position",
        "",
        "| Region | VM size | Quota scope | Current usage | Limit | "
        "Requested vCPUs | Shortfall vCPUs |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ])
    quota_positions = []
    for region in plan["regions"]:
        for size in plan["sizes"]:
            positions = preflight.quota_positions.get((region, size), ())
            if positions:
                quota_positions.extend(
                    (region, size, position) for position in positions
                )
            else:
                quota_positions.append((region, size, None))
    for region, size, position in quota_positions:
        if position is None:
            lines.append(
                f"| {_safe(region)} | {_safe(size)} "
                "| [Not queried] | [unknown] | [unknown] | [unknown] | [unknown] |"
            )
            continue
        scope = (
            f"Family ({position.name})"
            if position.scope == "family"
            else "Regional cores"
        )
        lines.append(
            f"| {_safe(region)} | {_safe(size)} | {_safe(scope)} "
            f"| {_safe(position.current)} | {_safe(position.limit)} "
            f"| {_safe(position.requested_vcpu)} "
            f"| {_safe(position.shortfall_vcpu)} |"
        )

    lines.extend([
        "",
        "## Alternatives and errors",
        "",
        "| # | Phase | Region | VM size | Zones | Result | Reason / error code |",
        "| ---: | --- | --- | --- | --- | --- | --- |",
    ])
    if attempts:
        for number, attempt in enumerate(attempts, start=1):
            zones = attempt.get("zones", [])
            zone_text = (
                ", ".join(str(zone) for zone in zones)
                if isinstance(zones, list) and zones
                else "regional"
            )
            reason = (
                attempt.get("errorCode")
                or attempt.get("reason")
                or attempt.get("class")
                or "[Add error code or reason]"
            )
            lines.append(
                f"| {number} "
                f"| {_safe(attempt.get('phase', ''))} "
                f"| {_safe(attempt.get('region', ''))} "
                f"| {_safe(attempt.get('size', ''))} "
                f"| {_safe(zone_text)} "
                f"| {_safe(attempt.get('result', ''))} "
                f"| {_safe(reason)} |"
            )
    else:
        lines.append(
            "| - | - | - | - | - | No deployment attempt | "
            "[Add reason or error code] |"
        )

    lines.extend([
        "",
        "## Request details to complete",
        "",
        "- Business impact: [Describe the impact and affected workload.]",
        "- Requested quota change: [Specify quota family/region and amount.]",
        "- Needed by: [YYYY-MM-DD]",
        "- Support request number: [Add an existing number, if applicable.]",
        "",
        "Confirm the current quota usage and limit in the target subscription before sending.",
        "This draft is not submitted automatically.",
        "",
    ])
    return "\n".join(lines)
