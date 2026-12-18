"""Pure access, quota and zone evaluation for a capacity plan."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal

from ..providers.interface import IAzureCapacityProvider, ZoneMappingRecord
from .candidates import PlacementCandidate, expand_candidates
from .plan import Plan


_ACCESS_REASONS = {
    "access": {
        "SIZE_UNKNOWN",
        "ACCESS_REGION_RESTRICTED",
        "ACCESS_ZONE_RESTRICTED",
        "ACCESS_OFFER_INELIGIBLE",
    },
    "quota": {"QUOTA_FAMILY_SHORT", "QUOTA_REGIONAL_SHORT"},
}
Blocker = Literal["access", "quota", "zones"]


class PreflightError(ValueError):
    """Provider records do not contain enough valid information to check a candidate."""


@dataclass(frozen=True)
class CandidateRejection:
    """A placement rejection with a safe reason and optional vCPU shortfall."""

    candidate: PlacementCandidate
    reason: str
    shortfall_vcpu: int | None = None


@dataclass(frozen=True)
class CandidateEvaluation:
    """The result for one placement, retained in deterministic candidate order."""

    candidate: PlacementCandidate
    rejection: CandidateRejection | None


@dataclass(frozen=True)
class QuotaWarning:
    """Projected usage at or above the configured warning threshold."""

    region: str
    size: str
    quota: str
    projected_percent: float


@dataclass(frozen=True)
class QuotaPosition:
    """Observed quota usage and requested vCPUs for one quota scope."""

    scope: Literal["family", "regional"]
    name: str
    current: int
    limit: int
    requested_vcpu: int
    shortfall_vcpu: int


@dataclass(frozen=True)
class _EvaluationContext:
    plan: Plan
    zone_mappings: Mapping[str, Sequence[ZoneMappingRecord]]
    warning_threshold: int | float | None


@dataclass(frozen=True)
class QuotaAnalysis:
    """Quota data needed for deployment fallback and request drafts."""

    vm_families: Mapping[tuple[str, str], str] = field(default_factory=dict)
    requested_vcpus: Mapping[tuple[str, str], int] = field(default_factory=dict)
    quota_positions: Mapping[tuple[str, str], tuple[QuotaPosition, ...]] = field(
        default_factory=dict
    )


@dataclass(frozen=True)
class PreflightResult:
    """Ordered viable placements, rejected candidates, mappings and warnings."""

    viable: tuple[PlacementCandidate, ...]
    rejected: tuple[CandidateRejection, ...]
    evaluations: tuple[CandidateEvaluation, ...]
    zone_mappings: Mapping[str, Sequence[ZoneMappingRecord]]
    warnings: tuple[QuotaWarning, ...]
    blocker_summary: Mapping[Blocker, int]
    quota_analysis: QuotaAnalysis = field(default_factory=QuotaAnalysis)

    @property
    def vm_families(self) -> Mapping[tuple[str, str], str]:
        """Return VM family data used to avoid same-family quota retries."""
        return self.quota_analysis.vm_families

    @property
    def requested_vcpus(self) -> Mapping[tuple[str, str], int]:
        """Return requested vCPUs for each evaluated region and size."""
        return self.quota_analysis.requested_vcpus

    @property
    def quota_positions(self) -> Mapping[tuple[str, str], tuple[QuotaPosition, ...]]:
        """Return quota positions for each evaluated region and size."""
        return self.quota_analysis.quota_positions

    @property
    def chosen(self) -> PlacementCandidate | None:
        """Return the highest-ranked viable placement, if one exists."""
        return self.viable[0] if self.viable else None

    @property
    def outcome(self) -> Literal["ready", "blocked"]:
        """Return whether any candidate passed all read-only checks."""
        return "ready" if self.viable else "blocked"


def _record_list(value: object, description: str) -> Sequence[Mapping[str, object]]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise PreflightError(f"Azure returned invalid {description} records.")
    if not all(isinstance(item, Mapping) for item in value):
        raise PreflightError(f"Azure returned invalid {description} records.")
    return value


def _sku_index(records: Sequence[Mapping[str, object]]) -> dict[str, Mapping[str, object]]:
    result: dict[str, Mapping[str, object]] = {}
    for record in records:
        resource_type = record.get("resourceType")
        if resource_type is not None and (
            not isinstance(resource_type, str)
            or resource_type.casefold() != "virtualmachines"
        ):
            continue
        name = record.get("name")
        if not isinstance(name, str) or not name:
            raise PreflightError("Azure returned a SKU without a valid name.")
        if name in result:
            raise PreflightError("Azure returned duplicate virtual machine SKU records.")
        result[name] = record
    return result


def _location_info(sku: Mapping[str, object], region: str) -> tuple[bool, tuple[int, ...]]:
    locations = sku.get("locations", [])
    location_info = sku.get("locationInfo", [])
    if not isinstance(locations, list) or not all(isinstance(item, str) for item in locations):
        raise PreflightError("Azure returned invalid SKU locations.")
    if not isinstance(location_info, list) or not all(
        isinstance(item, Mapping) for item in location_info
    ):
        raise PreflightError("Azure returned invalid SKU location information.")

    matches = [
        item
        for item in location_info
        if isinstance(item.get("location"), str)
        and item["location"].casefold() == region.casefold()
        and not item.get("extendedLocations")
        and item.get("type") != "EdgeZone"
    ]
    offered = region.casefold() in {location.casefold() for location in locations} or bool(matches)
    if not offered:
        return False, ()
    if len(matches) > 1:
        raise PreflightError("Azure returned duplicate SKU location information.")
    raw_zones = matches[0].get("zones", []) if matches else sku.get("zones", [])
    if not isinstance(raw_zones, list):
        raise PreflightError("Azure returned invalid SKU zones.")
    zones: set[int] = set()
    for zone in raw_zones:
        if not isinstance(zone, str) or not zone.isdecimal() or int(zone) < 1:
            raise PreflightError("Azure returned an invalid logical SKU zone.")
        zones.add(int(zone))
    return True, tuple(sorted(zones))


def _restriction_locations(restriction: Mapping[str, object]) -> set[str]:
    restriction_info = restriction.get("restrictionInfo", {})
    if restriction_info is not None and not isinstance(restriction_info, Mapping):
        raise PreflightError("Azure returned invalid SKU restriction details.")
    locations = restriction_info.get("locations") if isinstance(restriction_info, Mapping) else None
    if locations is None and restriction.get("type") == "Location":
        locations = restriction.get("values", [])
    if locations is None:
        return set()
    if not isinstance(locations, list) or not all(isinstance(item, str) for item in locations):
        raise PreflightError("Azure returned invalid SKU restriction locations.")
    return {location.casefold() for location in locations}


def _available_zones(
    sku: Mapping[str, object],
    region: str,
    subscription_zones: Mapping[str, Sequence[ZoneMappingRecord]],
) -> tuple[int, ...]:
    offered, zones = _location_info(sku, region)
    if not offered:
        return ()
    mapped = {
        entry.get("logical")
        for entry in subscription_zones.get(region, ())
        if isinstance(entry, Mapping)
        and isinstance(entry.get("logical"), int)
        and not isinstance(entry.get("logical"), bool)
    }
    unrestricted = set(zones) & mapped
    restrictions = sku.get("restrictions", [])
    if not isinstance(restrictions, list) or not all(
        isinstance(item, Mapping) for item in restrictions
    ):
        raise PreflightError("Azure returned invalid SKU restrictions.")
    for restriction in restrictions:
        restriction_locations = _restriction_locations(restriction)
        if restriction.get("type") != "Zone" or (
            restriction_locations and region.casefold() not in restriction_locations
        ):
            continue
        restriction_info = restriction.get("restrictionInfo", {})
        blocked = (
            restriction_info.get("zones")
            if isinstance(restriction_info, Mapping)
            else None
        ) or restriction.get("values", [])
        if not isinstance(blocked, list) or not all(isinstance(zone, str) for zone in blocked):
            raise PreflightError("Azure returned invalid restricted SKU zones.")
        for zone in blocked:
            if zone.isdecimal():
                unrestricted.discard(int(zone))
    return tuple(sorted(unrestricted))


def _access_reason(
    sku: Mapping[str, object] | None,
    candidate: PlacementCandidate,
    region: str,
    subscription_zones: Mapping[str, Sequence[ZoneMappingRecord]],
    zone_mode: str,
) -> str | None:
    if sku is None:
        return "SIZE_UNKNOWN"
    offered, _ = _location_info(sku, region)
    if not offered:
        return "ACCESS_REGION_RESTRICTED"
    restrictions = sku.get("restrictions", [])
    if not isinstance(restrictions, list) or not all(
        isinstance(item, Mapping) for item in restrictions
    ):
        raise PreflightError("Azure returned invalid SKU restrictions.")
    for restriction in restrictions:
        if restriction.get("type") != "Location":
            continue
        locations = _restriction_locations(restriction)
        if locations and region.casefold() not in locations:
            continue
        if restriction.get("reasonCode") == "QuotaId":
            return "ACCESS_OFFER_INELIGIBLE"
        if restriction.get("reasonCode") == "NotAvailableForSubscription":
            return "ACCESS_REGION_RESTRICTED"
    if zone_mode == "explicit":
        if candidate.zones is None or not set(candidate.zones).issubset(
            _available_zones(sku, region, subscription_zones)
        ):
            return "ACCESS_ZONE_RESTRICTED"
    return None


def _sku_demand(sku: Mapping[str, object], instances: int) -> int:
    family = sku.get("family")
    if not isinstance(family, str) or not family:
        raise PreflightError("Azure SKU data is missing the VM family.")
    capabilities = sku.get("capabilities")
    if not isinstance(capabilities, list) or not all(
        isinstance(item, Mapping) for item in capabilities
    ):
        raise PreflightError("Azure SKU data is missing valid vCPU capabilities.")
    values = [
        capability.get("value")
        for capability in capabilities
        if isinstance(capability.get("name"), str) and capability["name"].casefold() == "vcpus"
    ]
    if len(values) != 1 or not isinstance(values[0], (str, int)):
        raise PreflightError("Azure SKU data is missing an unambiguous vCPU capability.")
    value = str(values[0])
    if not value.isdecimal() or int(value) < 1:
        raise PreflightError("Azure SKU data contains an invalid vCPU capability.")
    return int(value) * instances


def _usage_rows(records: Sequence[Mapping[str, object]]) -> dict[str, tuple[int, int]]:
    result: dict[str, tuple[int, int]] = {}
    for record in records:
        name = record.get("name")
        value = name.get("value") if isinstance(name, Mapping) else name
        current = record.get("currentValue")
        limit = record.get("limit")
        if not isinstance(value, str) or not value:
            raise PreflightError("Azure returned a quota record without a name.")
        if not _valid_quota_value(current) or not _valid_quota_value(limit):
            raise PreflightError("Azure returned invalid quota usage or limit values.")
        key = value.casefold()
        if key in result:
            raise PreflightError("Azure returned duplicate quota usage records.")
        result[key] = (current, limit)
    return result


def _valid_quota_value(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _quota_check(
    sku: Mapping[str, object],
    usage: Mapping[str, tuple[int, int]],
    required_vcpu: int,
) -> tuple[
    str | None,
    int | None,
    tuple[tuple[str, float], ...],
    tuple[QuotaPosition, ...],
]:
    family_name = sku.get("family")
    if not isinstance(family_name, str) or not family_name:
        raise PreflightError("Azure SKU data is missing the VM family.")
    family_usage = usage.get(family_name.casefold())
    regional_usage = usage.get("cores")
    if family_usage is None:
        raise PreflightError("Azure compute usage is missing the VM family quota.")
    if regional_usage is None:
        raise PreflightError("Azure compute usage is missing the regional cores quota.")
    positions: list[QuotaPosition] = []
    rejection_reason = None
    rejection_shortfall = None
    quota_checks: tuple[
        tuple[str, Literal["family", "regional"], str, tuple[int, int]], ...
    ] = (
        ("QUOTA_FAMILY_SHORT", "family", family_name, family_usage),
        ("QUOTA_REGIONAL_SHORT", "regional", "cores", regional_usage),
    )
    for reason, scope, name, values in quota_checks:
        current, limit = values
        shortfall = current + required_vcpu - limit
        positions.append(
            QuotaPosition(
                scope=scope,
                name=name,
                current=current,
                limit=limit,
                requested_vcpu=required_vcpu,
                shortfall_vcpu=max(0, shortfall),
            )
        )
        if shortfall > 0 and rejection_reason is None:
            rejection_reason = reason
            rejection_shortfall = shortfall
    projections = []
    for name, (current, limit) in (("family", family_usage), ("regional", regional_usage)):
        if limit:
            projections.append((name, (current + required_vcpu) * 100 / limit))
    return (
        rejection_reason,
        rejection_shortfall,
        tuple(projections),
        tuple(positions),
    )


def _evaluate_candidate(
    context: _EvaluationContext,
    candidate: PlacementCandidate,
    sku: Mapping[str, object] | None,
    quota_usage: Mapping[str, tuple[int, int]],
    warned: set[tuple[str, str, str]],
) -> tuple[
    CandidateRejection | None,
    tuple[QuotaWarning, ...],
    int | None,
    tuple[QuotaPosition, ...],
]:
    reason = _access_reason(
        sku,
        candidate,
        candidate.region,
        context.zone_mappings,
        context.plan["zones"]["mode"],
    )
    if reason is not None:
        return CandidateRejection(candidate, reason), (), None, ()
    assert sku is not None
    required_vcpu = _sku_demand(sku, context.plan["quantity"]["instances"])
    reason, shortfall, projections, quota_positions = _quota_check(
        sku,
        quota_usage,
        required_vcpu,
    )
    if reason is not None:
        return (
            CandidateRejection(candidate, reason, shortfall),
            (),
            required_vcpu,
            quota_positions,
        )
    if candidate.zones is None:
        return (
            CandidateRejection(candidate, "ZONES_INSUFFICIENT"),
            (),
            required_vcpu,
            quota_positions,
        )
    warnings = []
    if context.warning_threshold is not None:
        for quota_name, projected_percent in projections:
            key = (candidate.region, candidate.size, quota_name)
            if projected_percent >= context.warning_threshold and key not in warned:
                warnings.append(
                    QuotaWarning(
                        candidate.region,
                        candidate.size,
                        quota_name,
                        projected_percent,
                    )
                )
                warned.add(key)
    return None, tuple(warnings), required_vcpu, quota_positions


def _plan_zone_mappings(
    plan: Plan,
    zone_mappings: Mapping[str, Sequence[ZoneMappingRecord]],
) -> dict[str, Sequence[ZoneMappingRecord]]:
    by_region: dict[str, Sequence[ZoneMappingRecord]] = {}
    for region, mappings in zone_mappings.items():
        if not isinstance(region, str) or not region:
            raise PreflightError("Azure returned an invalid zone-mapping region name.")
        key = region.casefold()
        if key in by_region:
            raise PreflightError("Azure returned duplicate region zone mappings.")
        by_region[key] = mappings
    return {
        region: by_region.get(region.casefold(), ())
        for region in plan["regions"]
    }


def _load_region_data(
    plan: Plan,
    provider: IAzureCapacityProvider,
    subscription_id: str,
    zone_mappings: Mapping[str, Sequence[ZoneMappingRecord]],
) -> tuple[
    dict[str, dict[str, Mapping[str, object]]],
    dict[str, dict[str, tuple[int, int]]],
    dict[tuple[str, str], Sequence[int]],
]:
    sku_by_region: dict[str, dict[str, Mapping[str, object]]] = {}
    quota_by_region: dict[str, dict[str, tuple[int, int]]] = {}
    unrestricted_zones: dict[tuple[str, str], Sequence[int]] = {}
    for region in plan["regions"]:
        sku_records = _record_list(
            provider.get_sku_availability(subscription_id, region),
            "SKU",
        )
        sku_by_region[region] = _sku_index(sku_records)
        usage_records = _record_list(
            provider.get_quota_usage(subscription_id, region),
            "quota",
        )
        quota_by_region[region] = _usage_rows(usage_records)
        for size in plan["sizes"]:
            sku = sku_by_region[region].get(size)
            if sku is None:
                continue
            if _access_reason(
                sku,
                PlacementCandidate(region, size, None),
                region,
                zone_mappings,
                "none",
            ):
                continue
            unrestricted_zones[(region, size)] = _available_zones(sku, region, zone_mappings)
    return sku_by_region, quota_by_region, unrestricted_zones


def _evaluate_candidates(
    plan: Plan,
    candidates: Sequence[PlacementCandidate],
    sku_by_region: Mapping[str, Mapping[str, Mapping[str, object]]],
    quota_by_region: Mapping[str, Mapping[str, tuple[int, int]]],
    zone_mappings: Mapping[str, Sequence[ZoneMappingRecord]],
) -> tuple[
    list[PlacementCandidate],
    list[CandidateRejection],
    list[CandidateEvaluation],
    list[QuotaWarning],
    dict[tuple[str, str], int],
    dict[tuple[str, str], tuple[QuotaPosition, ...]],
]:
    viable: list[PlacementCandidate] = []
    rejected: list[CandidateRejection] = []
    evaluations: list[CandidateEvaluation] = []
    warnings: list[QuotaWarning] = []
    requested_vcpus: dict[tuple[str, str], int] = {}
    quota_positions: dict[tuple[str, str], tuple[QuotaPosition, ...]] = {}
    context = _EvaluationContext(
        plan,
        zone_mappings,
        plan.get("quota", {}).get("headroomPercentWarn"),
    )
    warned: set[tuple[str, str, str]] = set()

    for candidate in candidates:
        sku = sku_by_region[candidate.region].get(candidate.size)
        rejection, candidate_warnings, required_vcpu, positions = _evaluate_candidate(
            context,
            candidate,
            sku,
            quota_by_region[candidate.region],
            warned,
        )
        if required_vcpu is not None:
            requested_vcpus[(candidate.region, candidate.size)] = required_vcpu
            quota_positions[(candidate.region, candidate.size)] = positions
        evaluations.append(CandidateEvaluation(candidate, rejection))
        if rejection is not None:
            rejected.append(rejection)
        else:
            viable.append(candidate)
        warnings.extend(candidate_warnings)
    return viable, rejected, evaluations, warnings, requested_vcpus, quota_positions


def _blocker_summary(rejected: Sequence[CandidateRejection]) -> dict[Blocker, int]:
    blockers: dict[Blocker, int] = {"access": 0, "quota": 0, "zones": 0}
    for rejection in rejected:
        category = next(
            (name for name, codes in _ACCESS_REASONS.items() if rejection.reason in codes),
            "zones",
        )
        blockers[category] += 1
    return blockers


def evaluate_preflight(
    plan: Plan,
    provider: IAzureCapacityProvider,
    subscription_id: str,
) -> PreflightResult:
    """Return all viable placements in plan order and a rejection for every other candidate."""
    if not subscription_id:
        raise PreflightError("An Azure subscription is required for pre-flight.")
    zone_mappings = provider.get_zone_mappings(subscription_id)
    if not isinstance(zone_mappings, Mapping):
        raise PreflightError("Azure returned invalid subscription zone mappings.")
    zone_mappings = _plan_zone_mappings(plan, zone_mappings)
    sku_by_region, quota_by_region, unrestricted_zones = _load_region_data(
        plan,
        provider,
        subscription_id,
        zone_mappings,
    )
    (
        viable,
        rejected,
        evaluations,
        warnings,
        requested_vcpus,
        quota_positions,
    ) = _evaluate_candidates(
        plan,
        expand_candidates(plan, unrestricted_zones),
        sku_by_region,
        quota_by_region,
        zone_mappings,
    )
    vm_families = {
        (region, size): family
        for region, skus in sku_by_region.items()
        for size, sku in skus.items()
        if isinstance((family := sku.get("family")), str) and family
    }
    return PreflightResult(
        viable=tuple(viable),
        rejected=tuple(rejected),
        evaluations=tuple(evaluations),
        zone_mappings=zone_mappings,
        warnings=tuple(warnings),
        blocker_summary=_blocker_summary(rejected),
        quota_analysis=QuotaAnalysis(
            vm_families=vm_families,
            requested_vcpus=requested_vcpus,
            quota_positions=quota_positions,
        ),
    )
