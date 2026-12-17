"""Offline tests for the capacity plan input contract."""

import json
import os
from importlib.resources import files
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from jsonschema import Draft202012Validator

from azext_capacity_fallback.engine.plan import PlanError, PlanReadError, load_plan, parse_plan


SUBSCRIPTION = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
OTHER_SUBSCRIPTION = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
FIXTURES = Path(__file__).parents[1] / "fixtures"


def plan_data():
    return {
        "apiVersion": "azcap/v1",
        "subscriptionId": "${TEST_SUBSCRIPTION_ID}",
        "quantity": {"instances": 2},
        "zones": {"mode": "any", "count": 2},
        "residency": {"allowedRegions": ["eastus", "westus"]},
        "regions": ["westus", "eastus"],
        "sizes": ["Standard_D4s_v5", "Standard_D2s_v5"],
    }


class PlanLoaderTests(TestCase):
    """Validate plan semantics without CLI state or a provider."""

    def parse(self, data, **kwargs):
        return parse_plan(
            json.dumps(data), environment={"TEST_SUBSCRIPTION_ID": SUBSCRIPTION}, **kwargs
        )

    def test_yaml_and_json_preserve_ranked_values(self):
        yaml = """
apiVersion: azcap/v1
subscriptionId: ${TEST_SUBSCRIPTION_ID}
quantity:
  instances: 2
zones:
  mode: any
  count: 2
residency:
  allowedRegions: [eastus, westus]
regions: [westus, eastus]
sizes: [Standard_D4s_v5, Standard_D2s_v5]
"""
        with patch.dict(os.environ, {"TEST_SUBSCRIPTION_ID": SUBSCRIPTION}), TemporaryDirectory() as directory:
            yaml_path = Path(directory) / "plan.yaml"
            yaml_path.write_text(yaml, encoding="utf-8")
            result = load_plan(yaml_path)
            self.assertEqual(result, load_plan(FIXTURES / "valid_plan.json"))
        self.assertEqual(result["subscriptionId"], SUBSCRIPTION)
        self.assertEqual(result["regions"], ["westus", "eastus"])
        self.assertEqual(result["sizes"], ["Standard_D4s_v5", "Standard_D2s_v5"])

    def test_subscription_conflict_is_rejected_without_disclosing_ids(self):
        self.assertEqual(
            self.parse(plan_data(), explicit_subscription_id=SUBSCRIPTION.upper())["subscriptionId"],
            SUBSCRIPTION,
        )
        with self.assertRaisesRegex(PlanError, "subscription.*conflict") as raised:
            self.parse(plan_data(), explicit_subscription_id=OTHER_SUBSCRIPTION)
        self.assertNotIn(SUBSCRIPTION, str(raised.exception))
        self.assertNotIn(OTHER_SUBSCRIPTION, str(raised.exception))

    def test_missing_variable_is_an_error_and_expansion_is_not_reparsed(self):
        data = plan_data()
        data["subscriptionId"] = "${MISSING_TEST_SUBSCRIPTION_ID}"
        with self.assertRaisesRegex(PlanError, "environment variable"):
            parse_plan(json.dumps(data))

        data["subscriptionId"] = "${EMPTY_TEST_SUBSCRIPTION_ID}"
        with self.assertRaisesRegex(PlanError, "missing or empty"):
            parse_plan(
                json.dumps(data),
                environment={"EMPTY_TEST_SUBSCRIPTION_ID": ""},
            )

        data = plan_data()
        data["workload"] = "${TEST_WORKLOAD}"
        value = "example\nregions: [outside-residency]"
        result = parse_plan(
            json.dumps(data), environment={"TEST_WORKLOAD": value, "TEST_SUBSCRIPTION_ID": SUBSCRIPTION}
        )
        self.assertEqual(result["workload"], value)
        self.assertEqual(result["regions"], data["regions"])

    def test_schema_rejects_invalid_plan_fields(self):
        cases = {
            "apiVersion": "azcap/v2",
            "subscriptionId": "not-an-id",
            "quantity": {"instances": True},
            "zones": {"mode": "any", "count": 4},
            "residency": {"allowedRegions": []},
            "regions": [],
            "sizes": [],
            "fallbackOrder": ["size", "size", "region"],
            "attempts": {"maxTotal": 0},
            "quota": {"headroomPercentWarn": 101},
            "odcr": {"mode": "probe-and-guess"},
            "outputs": {"decisionLog": ""},
            "parameterMap": {"zones": False},
            "resourceKind": "databases",
            "regionOverrides": {"westus": "not-an-object"},
            "onFailedAttempt": "delete-resource-group",
        }
        for field, invalid in cases.items():
            with self.subTest(field=field), self.assertRaisesRegex(PlanError, field):
                self.parse({**plan_data(), field: invalid})

    def test_zone_modes_require_the_correct_arguments(self):
        for mode in (
            {"mode": "explicit"},
            {"mode": "explicit", "logical": [1, 1]},
            {"mode": "explicit", "logical": [0]},
            {"mode": "any"},
            {"mode": "none", "count": 1},
        ):
            with self.subTest(mode=mode), self.assertRaisesRegex(PlanError, "zones"):
                self.parse({**plan_data(), "zones": mode})
        for mode in ({"mode": "explicit", "logical": [2, 1]}, {"mode": "none"}):
            with self.subTest(mode=mode):
                self.assertEqual(self.parse({**plan_data(), "zones": mode})["zones"], mode)

    def test_integer_fields_reject_integral_floats(self):
        with self.assertRaisesRegex(PlanError, "quantity"):
            self.parse({**plan_data(), "quantity": {"instances": 2.0}})

    def test_candidate_regions_must_stay_inside_residency(self):
        with self.assertRaisesRegex(PlanError, r"regions.*residency\.allowedRegions"):
            load_plan(FIXTURES / "invalid_plan.json")

    def test_parsing_rejects_ambiguous_or_malformed_documents(self):
        cases = (
            ("regions: [eastus]\nregions: [westus]", False),
            ('{"regions":["eastus"],"regions":["westus"]}', True),
            ("regions: [", False),
            ("regions: [eastus]", True),
            ("workload: &loop [*loop]", False),
            ("{true: non-string key}", False),
        )
        for text, json_input in cases:
            with self.subTest(text=text, json_input=json_input), self.assertRaises(PlanError):
                parse_plan(text, json_input=json_input)

    def test_parse_error_does_not_expose_input_value(self):
        marker = "sensitive-value-must-not-be-in-diagnostics"
        with self.assertRaises(PlanError) as raised:
            self.parse({**plan_data(), "subscriptionId": marker})
        self.assertNotIn(marker, str(raised.exception))

    def test_file_read_failure_is_distinct_from_invalid_content(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "not-present.json"
            with self.assertRaises(PlanReadError) as raised:
                load_plan(path)
            self.assertNotIn(directory, str(raised.exception))
            path.write_bytes(b"\xff")
            with self.assertRaisesRegex(PlanError, "UTF-8"):
                load_plan(path)

    def test_accepts_explicit_optional_configuration_without_changing_policy(self):
        options = {
            "fallbackOrder": ["region", "size", "zone"],
            "attempts": {"maxTotal": 3, "perCandidateRetries": 0, "backoffSeconds": 0},
            "quota": {"headroomPercentWarn": 80},
            "resourceKind": "virtualMachines",
            "odcr": {"probe": False, "mode": "probe-and-keep"},
            "onFailedAttempt": "leave",
            "outputs": {"decisionLog": "log.json", "paramsFile": "params.json"},
            "parameterMap": {"location": "location", "vmSize": "size", "zones": "zones"},
            "regionOverrides": {"westus": {"resourceGroup": "synthetic-group", "labels": ["test"]}},
        }
        data = {**plan_data(), **options}
        result = self.parse(data)
        self.assertEqual(result, {**data, "subscriptionId": SUBSCRIPTION})
        self.assertNotIn("odcr", self.parse(plan_data()))

    def test_rejects_output_destinations_that_resolve_to_the_same_path(self):
        relative = "synthetic-placement.json"
        for alias in (relative, os.path.join("output", "..", relative), str(Path.cwd() / relative)):
            with self.subTest(alias=alias):
                with self.assertRaisesRegex(
                    PlanError, r"outputs\.decisionLog and outputs\.paramsFile.*distinct"
                ) as raised:
                    self.parse({**plan_data(), "outputs": {"decisionLog": relative, "paramsFile": alias}})
                self.assertNotIn(relative, str(raised.exception))

    def test_rejects_existing_output_hard_links_to_the_same_file(self):
        with TemporaryDirectory() as directory:
            log = Path(directory) / "decision.json"
            params = Path(directory) / "params.json"
            log.write_text("unchanged", encoding="utf-8")
            os.link(log, params)
            with self.assertRaisesRegex(PlanError, r"outputs\.decisionLog and outputs\.paramsFile.*distinct"):
                self.parse({**plan_data(), "outputs": {"decisionLog": str(log), "paramsFile": str(params)}})
            self.assertEqual(log.read_text(encoding="utf-8"), "unchanged")

    def test_load_plan_rejects_outputs_that_alias_the_input_file(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "plan.json"
            original = {**plan_data(), "subscriptionId": SUBSCRIPTION}
            path.write_text(json.dumps(original), encoding="utf-8")
            alias = Path(directory) / "linked-plan.json"
            alias.hardlink_to(path)
            for field, destination, draft in (
                ("outputs.decisionLog", {"decisionLog": str(path)}, None),
                ("outputs.paramsFile", {"paramsFile": str(alias)}, None),
                ("--emit-request-draft", {}, str(alias)),
            ):
                with self.subTest(field=field):
                    path.write_text(json.dumps({**original, "outputs": destination}), encoding="utf-8")
                    with self.assertRaisesRegex(PlanError, r"and --plan must have distinct destinations"):
                        load_plan(path, request_draft_path=draft)

    def test_unimplemented_cleanup_and_odcr_options_are_rejected(self):
        schema_path = files("azext_capacity_fallback").joinpath("schema", "azcap.plan.schema.json")
        validator = Draft202012Validator(json.loads(schema_path.read_text(encoding="utf-8")))
        valid = {**plan_data(), "subscriptionId": SUBSCRIPTION}
        validator.validate(valid)
        cases = (
            (
                {**valid, "onFailedAttempt": "delete-deployment-resources"},
                "Failed-attempt cleanup is not implemented",
            ),
            (
                {**valid, "odcr": {"probe": True}},
                "ODCR probes are not implemented",
            ),
        )
        for data, message in cases:
            with self.subTest(message=message):
                self.assertFalse(validator.is_valid(data))
                with self.assertRaisesRegex(PlanError, message):
                    self.parse(data)
