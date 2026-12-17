"""Verify read-only ARM discovery without credentials, network or subprocesses."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call, patch
from urllib.parse import parse_qs, urlsplit

from azure.cli.core.util import send_raw_request
from knack.util import CLIError

from azext_capacity_fallback.providers.az_cli import AzCliProvider, ProviderError
from azext_capacity_fallback.providers.interface import IAzureCapacityProvider


SUBSCRIPTION = "11111111-1111-4111-8111-111111111111"
OTHER_SUBSCRIPTION = "22222222-2222-4222-8222-222222222222"
ARM = "https://management.example.test"
SKU_PATH = f"/subscriptions/{SUBSCRIPTION}/providers/Microsoft.Compute/skus"
LOCATIONS_PATH = f"/subscriptions/{SUBSCRIPTION}/locations"


class AzCliProviderTests(unittest.TestCase):
    def setUp(self):
        self.ctx = SimpleNamespace(cloud=SimpleNamespace(endpoints=SimpleNamespace(resource_manager=f"{ARM}/")))
        self.request = self.enterContext(patch("azext_capacity_fallback.providers.az_cli.send_raw_request"))
        for target in ("socket.socket.connect", "subprocess.Popen"):
            self.enterContext(patch(target, side_effect=AssertionError(f"Unexpected {target}")))
        self.provider = AzCliProvider(self.ctx)

    def pages(self, *pages):
        self.request.side_effect = [
            page if isinstance(page, Exception) else Mock(json=Mock(return_value=page))
            for page in pages
        ]

    def test_sku_list_consumes_all_pages_and_retains_restrictions(self):
        first = {"name": "VM1", "resourceType": "virtualMachines", "restrictions": []}
        blocked = {"name": "VM2", "resourceType": "virtualMachines", "restrictions": [{"reasonCode": "QuotaId"}]}
        next_url = f"{ARM}{SKU_PATH}?token=opaque%2B%2F%3D"
        self.pages({"value": [first], "nextLink": next_url}, {"value": [blocked], "nextLink": None})

        self.assertIsInstance(self.provider, IAzureCapacityProvider)
        self.assertEqual(list(self.provider.get_sku_availability(SUBSCRIPTION, "region-a")), [first, blocked])
        self.assertEqual(list(self.provider.get_sku_availability(SUBSCRIPTION, "region-a")), [first, blocked])
        args = self.request.call_args_list[0].args
        self.assertEqual(args[:2], (self.ctx, "GET"))
        url = urlsplit(args[2])
        self.assertEqual((url.scheme, url.netloc, url.path), ("https", "management.example.test", SKU_PATH))
        self.assertEqual(parse_qs(url.query), {"api-version": ["2021-07-01"], "$filter": ["location eq 'region-a'"]})
        self.assertEqual(self.request.call_args_list[1:], [call(self.ctx, "GET", next_url)])

    def test_usage_and_zone_mappings_consume_all_pages(self):
        quota = {"name": {"value": "cores"}, "limit": 16, "currentValue": 4}
        regional = {"name": "region-a"}
        zonal = {"name": "region-b", "availabilityZoneMappings": [{"logicalZone": "2", "physicalZone": "phys-a"}]}
        self.pages(
            {"value": [], "nextLink": "?next=usage"},
            {"value": [quota]},
            {"value": [regional], "nextLink": f"{LOCATIONS_PATH}?next=locations"},
            {"value": [zonal]},
            {"value": [{"name": "region-b", "availabilityZoneMappings": [
                {"logicalZone": "2", "physicalZone": "phys-b"},
            ]}]},
        )

        self.assertEqual(list(self.provider.get_quota_usage(SUBSCRIPTION, "region-a")), [quota])
        expected = {"region-a": (), "region-b": ({"logical": 2, "physical": "phys-a"},)}
        self.assertEqual(self.provider.get_zone_mappings(SUBSCRIPTION), expected)
        self.assertEqual(self.provider.get_zone_mappings(OTHER_SUBSCRIPTION),
                         {"region-b": ({"logical": 2, "physical": "phys-b"},)})
        self.assertEqual(self.provider.get_zone_mappings(SUBSCRIPTION), expected)
        usage_path = f"/subscriptions/{SUBSCRIPTION}/providers/Microsoft.Compute/locations/region-a/usages"
        self.assertEqual(self.request.call_args_list, [
            call(self.ctx, "GET", f"{ARM}{usage_path}?api-version=2022-03-01"),
            call(self.ctx, "GET", f"{ARM}{usage_path}?next=usage"),
            call(self.ctx, "GET", f"{ARM}{LOCATIONS_PATH}?api-version=2022-12-01"),
            call(self.ctx, "GET", f"{ARM}{LOCATIONS_PATH}?next=locations"),
            call(self.ctx, "GET", f"{ARM}/subscriptions/{OTHER_SUBSCRIPTION}/locations?api-version=2022-12-01"),
        ])

    def test_cli_core_authenticates_for_target_subscription_and_active_cloud(self):
        self.ctx.cloud.endpoints.active_directory_resource_id = "https://resource.example.test/"
        self.ctx.data = {"command": "capacity-fallback preflight"}
        self.request.side_effect = send_raw_request
        self.enterContext(
            patch(
                "azure.cli.core.util.get_az_rest_user_agent",
                return_value="offline-test-agent",
            )
        )
        profile = self.enterContext(patch("azure.cli.core._profile.Profile"))
        token = profile.return_value.get_raw_token
        token.return_value = (("Bearer", "offline-token", None), SUBSCRIPTION, None)
        self.enterContext(patch("azure.cli.core.telemetry.set_user_agent"))
        send = self.enterContext(patch("requests.Session.send", return_value=Mock(json=lambda: {"value": []})))

        self.assertEqual(list(self.provider.get_quota_usage(SUBSCRIPTION, "region-a")), [])
        token.assert_called_once_with("https://resource.example.test/", subscription=SUBSCRIPTION)
        prepared = send.call_args.args[0]
        self.assertEqual(prepared.headers["Authorization"], "Bearer offline-token")
        self.assertEqual(prepared.method, "GET")
        self.assertEqual(urlsplit(prepared.url).netloc, "management.example.test")

    def test_failed_second_page_does_not_cache_partial_results_or_disclose_details(self):
        self.pages(
            {"value": [{"name": "stale"}], "nextLink": "?next=1"},
            CLIError("raw service error with sensitive details"),
            {"value": [{"name": "fresh"}]},
        )
        with self.assertRaisesRegex(ProviderError, "^Could not read Azure resource SKUs\\.$") as failure:
            self.provider.get_sku_availability(SUBSCRIPTION, "region-a")
        self.assertTrue(failure.exception.__suppress_context__)
        self.assertEqual(list(self.provider.get_sku_availability(SUBSCRIPTION, "region-a")), [{"name": "fresh"}])
        self.assertEqual(self.request.call_args_list[0], self.request.call_args_list[2])

    def test_bad_pages_stop_without_following_untrusted_links(self):
        for page in (
            {"value": "not a list"},
            {"value": [123]},
            {"value": [], "nextLink": 42},
            {"value": [], "nextLink": "https://other.example.test/page"},
            {"value": [], "nextLink": f"/subscriptions/{OTHER_SUBSCRIPTION}/locations?next=1"},
            {"value": [], "nextLink": f"{LOCATIONS_PATH}?api-version=2022-12-01"},
        ):
            with self.subTest(page=page):
                self.request.reset_mock()
                self.pages(page)
                with self.assertRaises(ProviderError):
                    self.provider.get_zone_mappings(SUBSCRIPTION)
                self.request.assert_called_once()

    def test_three_regions_two_sizes_use_seven_unpaginated_requests(self):
        self.pages(*([{"value": []}] * 7))
        for region in ("region-a", "region-b", "region-c"):
            for _ in ("VM1", "VM2"):
                self.provider.get_sku_availability(SUBSCRIPTION, region)
                self.provider.get_quota_usage(SUBSCRIPTION, region)
                self.provider.get_zone_mappings(SUBSCRIPTION)
        self.assertEqual(self.request.call_count, 7)
        self.assertEqual(len({entry.args[2] for entry in self.request.call_args_list}), 7)
        self.assertTrue(all(entry.args[1] == "GET" for entry in self.request.call_args_list))

    def test_cache_is_scoped_to_subscription_and_provider_instance(self):
        self.pages(*({"value": [{"name": name}]} for name in ("first", "other", "new run")))
        for provider, subscription, expected in (
            (self.provider, SUBSCRIPTION, "first"),
            (self.provider, OTHER_SUBSCRIPTION, "other"),
            (self.provider, SUBSCRIPTION, "first"),
            (AzCliProvider(self.ctx), SUBSCRIPTION, "new run"),
        ):
            self.assertEqual(list(provider.get_sku_availability(subscription, "region-a")), [{"name": expected}])
        self.assertEqual(self.request.call_count, 3)

    def test_probe_methods_fail_without_read_or_write_requests(self):
        with self.assertRaisesRegex(ProviderError, "not implemented"):
            self.provider.new_capacity_probe(SUBSCRIPTION, "region-a", "VM1", (1,), 1, "probe-and-keep")
        with self.assertRaisesRegex(ProviderError, "not implemented"):
            self.provider.remove_capacity_probe(SUBSCRIPTION, "mock-probe")
        self.request.assert_not_called()
