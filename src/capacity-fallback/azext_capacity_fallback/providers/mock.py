"""Deterministic local implementation of the capacity provider contract."""

from collections.abc import Mapping, Sequence

from .interface import ProbeMode, QuotaUsageRecord, ResourceSkuRecord, ZoneMappingRecord


class MockProvider:
    """Serve explicitly configured fixture records and track provider calls."""

    def __init__(
        self,
        sku_availability: Mapping[tuple[str, str], Sequence[ResourceSkuRecord]],
        quota_usage: Mapping[tuple[str, str], Sequence[QuotaUsageRecord]],
        zone_mappings: Mapping[str, Mapping[str, Sequence[ZoneMappingRecord]]],
    ):
        self._sku_availability = dict(sku_availability)
        self._quota_usage = dict(quota_usage)
        self._zone_mappings = dict(zone_mappings)
        self.call_counts = {
            "get_sku_availability": 0,
            "get_quota_usage": 0,
            "get_zone_mappings": 0,
            "new_capacity_probe": 0,
            "remove_capacity_probe": 0,
        }
        self.probe_requests: list[dict[str, object]] = []
        self.removed_probe_ids: list[str] = []
        self._probe_owners: dict[str, str] = {}

    def get_sku_availability(self, subscription_id: str, region: str) -> Sequence[ResourceSkuRecord]:
        self.call_counts["get_sku_availability"] += 1
        try:
            return self._sku_availability[(subscription_id, region)]
        except KeyError:
            raise KeyError("No mock SKU response is configured for this subscription and region.") from None

    def get_quota_usage(self, subscription_id: str, region: str) -> Sequence[QuotaUsageRecord]:
        self.call_counts["get_quota_usage"] += 1
        try:
            return self._quota_usage[(subscription_id, region)]
        except KeyError:
            raise KeyError("No mock quota response is configured for this subscription and region.") from None

    def get_zone_mappings(self, subscription_id: str) -> Mapping[str, Sequence[ZoneMappingRecord]]:
        self.call_counts["get_zone_mappings"] += 1
        try:
            return self._zone_mappings[subscription_id]
        except KeyError:
            raise KeyError("No mock zone mappings are configured for this subscription.") from None

    def new_capacity_probe(  # pylint: disable=too-many-positional-arguments
        self,
        subscription_id: str,
        region: str,
        size: str,
        zones: Sequence[int],
        instances: int,
        mode: ProbeMode,
    ) -> str:
        self.call_counts["new_capacity_probe"] += 1
        probe_id = f"mock-probe-{self.call_counts['new_capacity_probe']}"
        self._probe_owners[probe_id] = subscription_id
        self.probe_requests.append(
            {
                "subscription_id": subscription_id,
                "region": region,
                "size": size,
                "zones": tuple(zones),
                "instances": instances,
                "mode": mode,
            }
        )
        return probe_id

    def remove_capacity_probe(self, subscription_id: str, reservation_group_id: str) -> None:
        self.call_counts["remove_capacity_probe"] += 1
        if self._probe_owners.get(reservation_group_id) != subscription_id:
            raise ValueError("Cannot remove a probe not created by this provider for this subscription.")
        del self._probe_owners[reservation_group_id]
        self.removed_probe_ids.append(reservation_group_id)
