"""Typed provider boundary between pure engine logic and Azure operations."""

from collections.abc import Mapping, Sequence
from typing import Literal, Protocol, TypedDict, runtime_checkable


ResourceSkuRecord = Mapping[str, object]
QuotaUsageRecord = Mapping[str, object]
ProbeMode = Literal["probe-and-release", "probe-and-keep"]


class ZoneMappingRecord(TypedDict):
    """Map a subscription's logical zone number to its physical zone name."""

    logical: int
    physical: str


@runtime_checkable
class IAzureCapacityProvider(Protocol):
    """Read capacity data or run explicitly requested reservation operations."""

    def get_sku_availability(self, subscription_id: str, region: str) -> Sequence[ResourceSkuRecord]:
        """Return SKU availability, including restrictions, for the region."""
        ...

    def get_quota_usage(self, subscription_id: str, region: str) -> Sequence[QuotaUsageRecord]:
        """Return regional and family vCPU usage/limit records."""
        ...

    def get_zone_mappings(self, subscription_id: str) -> Mapping[str, Sequence[ZoneMappingRecord]]:
        """Return subscription-specific logical-to-physical zone mappings."""
        ...

    def new_capacity_probe(  # pylint: disable=too-many-positional-arguments
        self,
        subscription_id: str,
        region: str,
        size: str,
        zones: Sequence[int],
        instances: int,
        mode: ProbeMode,
    ) -> str:
        """Create an explicitly authorized reservation probe and return its group ID."""
        ...

    def remove_capacity_probe(self, subscription_id: str, reservation_group_id: str) -> None:
        """Remove only the reservation group created by this probe."""
        ...
