"""Expand ranked plans into deterministic candidate placements."""

import itertools
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from .plan import Plan


_DEFAULT_FALLBACK_ORDER = ("size", "zone", "region")


def _is_zone(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


class CandidateError(ValueError):
    """A plan cannot be expanded without violating its placement boundaries."""


@dataclass(frozen=True)
class PlacementCandidate:
    """One region, SKU, and logical zone set; None zones indicate infeasible any-N."""

    region: str
    size: str
    zones: tuple[int, ...] | None


def _validate(plan: Plan) -> tuple[str, ...]:
    regions = plan["regions"]
    allowed = plan["residency"]["allowedRegions"]
    if not set(regions).issubset(allowed):
        raise CandidateError("Plan regions must all be included in residency.allowedRegions.")
    order = tuple(plan.get("fallbackOrder", _DEFAULT_FALLBACK_ORDER))
    if len(order) != 3 or set(order) != {"size", "zone", "region"}:
        raise CandidateError("Plan fallbackOrder must contain size, zone, and region exactly once.")
    return order


def _zone_sets(
    rule: Mapping[str, object],
    unrestricted: Sequence[int] | None,
) -> tuple[tuple[int, ...] | None, ...]:
    mode = rule["mode"]
    if mode == "none":
        return ((),)
    if mode == "explicit":
        logical = rule["logical"]
        if not isinstance(logical, list) or not all(_is_zone(zone) for zone in logical):
            raise CandidateError("Explicit logical zones must be positive integers.")
        return (tuple(logical),)
    if mode != "any":
        raise CandidateError("Plan contains an unsupported zone mode.")

    count = rule.get("count")
    if not _is_zone(count):
        raise CandidateError("Any-zone count must be a positive integer.")
    if unrestricted is None:
        return (None,)
    if not all(_is_zone(zone) for zone in unrestricted):
        raise CandidateError("Unrestricted logical zones must be positive integers.")
    zones = tuple(sorted(set(unrestricted)))
    if len(zones) < count:
        return (None,)
    return tuple(
        combination
        for size in range(count, len(zones) + 1)
        for combination in itertools.combinations(zones, size)
    )


def expand_candidates(
    plan: Plan,
    unrestricted_zones: Mapping[tuple[str, str], Sequence[int]] | None = None,
) -> list[PlacementCandidate]:
    """Expand region/size-specific zones while preserving ranked fallback order.

    A missing zone record or too few zones produces one infeasible candidate with
    ``zones=None``. The pre-flight evaluator uses that candidate to report the
    appropriate access or zone rejection instead of mistaking it for regional use.
    """
    order = _validate(plan)
    zones_by_candidate = unrestricted_zones or {}
    candidates: list[tuple[tuple[int, ...], PlacementCandidate]] = []
    for region_index, region in enumerate(plan["regions"]):
        for size_index, size in enumerate(plan["sizes"]):
            zone_sets = _zone_sets(
                plan["zones"],
                zones_by_candidate.get((region, size)),
            )
            for zone_index, zone_set in enumerate(zone_sets):
                placement = PlacementCandidate(region=region, size=size, zones=zone_set)
                ranks = {
                    "region": region_index,
                    "size": size_index,
                    "zone": zone_index,
                }
                # The first fallback item changes fastest; the last is the outer loop.
                rank = tuple(ranks[dimension] for dimension in reversed(order))
                candidates.append((rank, placement))
    candidates.sort(key=lambda item: item[0])
    return [candidate for _, candidate in candidates]
