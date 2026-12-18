"""Read Azure capacity inputs through the authenticated CLI context."""

import re
from collections.abc import Mapping, Sequence
from urllib.parse import urlencode, urljoin, urlsplit
from uuid import UUID

from azure.cli.core import AzCli
from azure.cli.core.util import is_same_origin, normalize_url, send_raw_request
from knack.util import CLIError
from requests.exceptions import RequestException

from .interface import ProbeMode, QuotaUsageRecord, ResourceSkuRecord, ZoneMappingRecord


_COMPUTE = "providers/Microsoft.Compute"
_REGION = re.compile(r"[A-Za-z0-9._-]+")


class ProviderError(RuntimeError):
    """Azure discovery failed without a usable result."""


def _subscription_path(subscription_id: str) -> str:
    try:
        return f"/subscriptions/{UUID(subscription_id)}/"
    except ValueError:
        raise ProviderError("Azure discovery requires a subscription UUID.") from None


def _zone_mappings(
    rows: Sequence[Mapping[str, object]],
) -> dict[str, tuple[ZoneMappingRecord, ...]]:
    result: dict[str, tuple[ZoneMappingRecord, ...]] = {}
    for row in rows:
        name = row.get("name")
        raw_mappings = row.get("availabilityZoneMappings")
        if not isinstance(name, str) or not name:
            raise ProviderError("Azure returned an invalid subscription location name.")
        if raw_mappings is not None and not isinstance(raw_mappings, list):
            raise ProviderError("Azure returned invalid subscription locations.")
        mappings: list[ZoneMappingRecord] = []
        for mapping in raw_mappings or ():
            logical = mapping.get("logicalZone") if isinstance(mapping, dict) else None
            physical = mapping.get("physicalZone") if isinstance(mapping, dict) else None
            if (not isinstance(logical, str) or not re.fullmatch(r"[1-9][0-9]*", logical)
                    or not isinstance(physical, str) or not physical):
                raise ProviderError("Azure returned an invalid availability zone mapping.")
            try:
                mappings.append({"logical": int(logical), "physical": physical})
            except ValueError:
                raise ProviderError("Azure returned an invalid logical zone number.") from None
        result[name] = tuple(mappings)
    return result


class AzCliProvider:
    """Fetch complete ARM lists and cache them for one run."""

    def __init__(self, cli_ctx: AzCli):
        self._cli_ctx = cli_ctx
        self._arm = cli_ctx.cloud.endpoints.resource_manager.rstrip("/")
        self._skus: dict[tuple[str, str], Sequence[ResourceSkuRecord]] = {}
        self._usage: dict[tuple[str, str], Sequence[QuotaUsageRecord]] = {}
        self._zones: dict[str, Mapping[str, Sequence[ZoneMappingRecord]]] = {}

    def _read_page(self, url: str, operation: str) -> tuple[list[dict[str, object]], str | None]:
        try:
            response = send_raw_request(self._cli_ctx, "GET", url)
        except (CLIError, RequestException):
            raise ProviderError(f"Could not read Azure {operation}.") from None
        try:
            page = response.json()
        except ValueError:
            raise ProviderError(f"Azure returned invalid JSON for {operation}.") from None
        rows = page.get("value") if isinstance(page, dict) else None
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise ProviderError(f"Azure returned an invalid list for {operation}.")
        next_link = page.get("nextLink")
        if next_link is not None and not isinstance(next_link, str):
            raise ProviderError(f"Azure returned an invalid continuation link for {operation}.")
        return rows, next_link

    def _read_all(
        self, subscription: str, path: str, query: Mapping[str, str], operation: str
    ) -> tuple[Mapping[str, object], ...]:
        url = f"{self._arm}{subscription}{path}?{urlencode(query)}"
        rows: list[Mapping[str, object]] = []
        visited: set[str] = set()
        while True:
            if url in visited:
                raise ProviderError(f"Azure returned a repeated continuation link for {operation}.")
            visited.add(url)
            page, next_link = self._read_page(url, operation)
            rows.extend(page)
            if not next_link:
                return tuple(rows)
            url = self._continuation_url(url, next_link, subscription, operation)

    def _continuation_url(
        self, url: str, link: str, subscription: str, operation: str,
    ) -> str:
        try:
            next_url = normalize_url(urljoin(url, link))
            parsed = urlsplit(next_url)
        except ValueError:
            raise ProviderError(f"Invalid Azure continuation link for {operation}.") from None
        if (
            not is_same_origin(next_url, self._arm)
            or parsed.username is not None
            or parsed.fragment
            or not parsed.path.lower().startswith(subscription)
        ):
            raise ProviderError(f"Out-of-scope Azure continuation link for {operation}.")
        return next_url

    def get_sku_availability(
        self, subscription_id: str, region: str,
    ) -> Sequence[ResourceSkuRecord]:
        """Return all SKU records for the location, including restricted SKUs."""
        key = (_subscription_path(subscription_id), region)
        if key not in self._skus:
            location = region.replace("'", "''")
            self._skus[key] = self._read_all(
                key[0], f"{_COMPUTE}/skus",
                {"api-version": "2021-07-01", "$filter": f"location eq '{location}'"},
                "resource SKUs",
            )
        return self._skus[key]

    def get_quota_usage(
        self, subscription_id: str, region: str,
    ) -> Sequence[QuotaUsageRecord]:
        """Return all usage and limit records for the subscription and location."""
        key = (_subscription_path(subscription_id), region)
        if key not in self._usage:
            if not _REGION.fullmatch(region) or region in (".", ".."):
                raise ProviderError("Azure compute usage requires a valid region name.")
            self._usage[key] = self._read_all(
                key[0], f"{_COMPUTE}/locations/{region}/usages",
                {"api-version": "2022-03-01"}, "compute usage",
            )
        return self._usage[key]

    def get_zone_mappings(self, subscription_id: str) -> Mapping[str, Sequence[ZoneMappingRecord]]:
        """Return the subscription's logical-to-physical zone mappings."""
        subscription = _subscription_path(subscription_id)
        if subscription not in self._zones:
            locations = self._read_all(
                subscription, "locations", {"api-version": "2022-12-01"}, "subscription locations",
            )
            self._zones[subscription] = _zone_mappings(locations)
        return self._zones[subscription]

    def new_capacity_probe(  # pylint: disable=too-many-arguments,too-many-positional-arguments,unused-argument
        self,
        subscription_id: str,
        region: str,
        size: str,
        zones: Sequence[int],
        instances: int,
        mode: ProbeMode,
    ) -> str:
        """Fail without a write until the opt-in probe lifecycle is implemented."""
        raise ProviderError("Azure capacity probe creation is not implemented.")

    def remove_capacity_probe(self, subscription_id: str, reservation_group_id: str) -> None:
        """Fail without a write until the opt-in probe lifecycle is implemented."""
        raise ProviderError("Azure capacity probe removal is not implemented.")
