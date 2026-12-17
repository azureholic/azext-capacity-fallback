"""Tests for private decision logs and deployment parameter formats."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from jsonschema import Draft202012Validator

from azext_capacity_fallback.engine.candidates import PlacementCandidate
from azext_capacity_fallback.engine.output import (
    DecisionOptions,
    OutputError,
    build_decision_log,
    write_decision_log,
    write_parameter_file,
)
from azext_capacity_fallback.engine.parameters import (
    ParameterFormatError,
    render_parameter_file,
)
from azext_capacity_fallback.engine.preflight import evaluate_preflight
from azext_capacity_fallback.engine.privacy import (
    sanitize_text,
    sanitize_value,
    subscription_hash,
)
from azext_capacity_fallback.providers.mock import MockProvider


SUBSCRIPTION = "11111111-1111-4111-8111-111111111111"
RUN_ID = "22222222-2222-4222-8222-222222222222"
FAMILY_A = "standardFamilyA"
FAMILY_B = "standardFamilyB"


def plan(*, sizes=("size-a",), zones=None, parameter_map=None):
    """Create a minimum valid plan for output tests."""
    value = {
        "apiVersion": "azcap/v1",
        "subscriptionId": SUBSCRIPTION,
        "workload": "private-workload",
        "quantity": {"instances": 2},
        "zones": zones or {"mode": "any", "count": 2},
        "residency": {"allowedRegions": ["region-a"]},
        "regions": ["region-a"],
        "sizes": list(sizes),
    }
    if parameter_map is not None:
        value["parameterMap"] = parameter_map
    return value


def sku(name, family=FAMILY_A, zones=("1", "2")):
    """Create a sanitized Azure VM SKU record."""
    return {
        "name": name,
        "resourceType": "virtualMachines",
        "family": family,
        "locations": ["region-a"],
        "locationInfo": [{"location": "region-a", "zones": list(zones)}],
        "capabilities": [{"name": "vCPUs", "value": "4"}],
        "restrictions": [],
    }


def usage(name, current, limit):
    """Create one synthetic quota usage record."""
    return {"name": {"value": name}, "currentValue": current, "limit": limit}


def result_for(capacity_plan, *sku_records, quota_records=None):
    """Evaluate the supplied fixture through the real engine and MockProvider."""
    provider = MockProvider(
        sku_availability={(SUBSCRIPTION, "region-a"): sku_records},
        quota_usage={
            (SUBSCRIPTION, "region-a"): quota_records
            or [
                usage(FAMILY_A, 0, 100),
                usage(FAMILY_B, 0, 100),
                usage("cores", 0, 100),
            ]
        },
        zone_mappings={
            SUBSCRIPTION: {
                "region-a": (
                    {"logical": 1, "physical": "region-a-az1"},
                    {"logical": 2, "physical": "region-a-az2"},
                )
            }
        },
    )
    return evaluate_preflight(capacity_plan, provider, SUBSCRIPTION)


class OutputWriterTests(unittest.TestCase):
    """Validate schema, privacy, and parameter output contracts."""

    @classmethod
    def setUpClass(cls):
        schema_path = (
            Path(__file__).parents[2]
            / "src"
            / "capacity-fallback"
            / "azext_capacity_fallback"
            / "schema"
            / "azcap.decision.schema.json"
        )
        cls.schema = json.loads(schema_path.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(cls.schema)

    def test_decision_log_is_schema_valid_ordered_and_redacts_identifiers_by_default(self):
        """Preserve candidate order and omit private identifiers by default."""
        capacity_plan = plan(sizes=("size-a", "size-b"))
        result = result_for(
            capacity_plan,
            sku("size-a"),
            sku("size-b", family=FAMILY_B),
            quota_records=[
                usage(FAMILY_A, 96, 100),
                usage(FAMILY_B, 0, 100),
                usage("cores", 0, 100),
            ],
        )
        decision = build_decision_log(
            capacity_plan,
            SUBSCRIPTION,
            result,
            DecisionOptions(
                run_id=RUN_ID,
                timestamp_utc="2026-01-01T00:00:00Z",
                notes=("authorization=Bearer top-secret",),
            ),
        )

        errors = list(Draft202012Validator(self.schema).iter_errors(decision))
        self.assertEqual(errors, [])
        self.assertEqual(UUID(decision["runId"]), UUID(RUN_ID))
        self.assertEqual(decision["subscriptionHash"], subscription_hash(SUBSCRIPTION))
        self.assertNotIn(SUBSCRIPTION, json.dumps(decision))
        self.assertEqual(decision["workload"], "[REDACTED]")
        self.assertEqual([attempt["n"] for attempt in decision["attempts"]], [1, 2])
        self.assertEqual(decision["attempts"][0]["reason"], "QUOTA_FAMILY_SHORT")
        self.assertEqual(decision["attempts"][0]["shortfallVcpu"], 4)
        self.assertEqual(decision["attempts"][1]["result"], "succeeded")
        self.assertEqual(decision["zoneMappings"]["region-a"][0]["logical"], 1)
        self.assertNotIn("top-secret", json.dumps(decision))

    def test_identifier_opt_in_never_disables_secret_redaction(self):
        """Allow private IDs only when explicitly selected, never secrets."""
        capacity_plan = plan()
        result = result_for(capacity_plan, sku("size-a"))
        decision = build_decision_log(
            {**capacity_plan, "workload": "private-workload"},
            SUBSCRIPTION,
            result,
            DecisionOptions(
                include_identifiers=True,
                run_id=RUN_ID,
                timestamp_utc="2026-01-01T00:00:00Z",
                notes=("Bearer very-secret-token", "client_secret=top-secret"),
            ),
        )
        self.assertEqual(decision["subscriptionId"], SUBSCRIPTION)
        self.assertEqual(decision["workload"], "private-workload")
        self.assertNotIn("very-secret-token", json.dumps(decision))
        self.assertNotIn("top-secret", json.dumps(decision))
        self.assertEqual(
            list(Draft202012Validator(self.schema).iter_errors(decision)),
            [],
        )

    def test_parameter_formats_support_mappings_and_regional_empty_zones(self):
        """Write all supported formats and represent regional placement as empty zones."""
        capacity_plan = plan(
            zones={"mode": "none"},
            parameter_map={
                "location": "azureLocation",
                "vmSize": "machineSize",
                "zones": "availabilityZones",
            },
        )
        candidate = PlacementCandidate("region-a", "size-a", ())
        with TemporaryDirectory() as directory:
            arm_path = str(Path(directory) / "deployment.parameters.json")
            tf_path = str(Path(directory) / "terraform.auto.tfvars.json")
            bicep_path = str(Path(directory) / "deployment.bicepparam")
            write_parameter_file(capacity_plan, candidate, arm_path)
            write_parameter_file(capacity_plan, candidate, tf_path)
            write_parameter_file(capacity_plan, candidate, bicep_path)

            arm = json.loads(Path(arm_path).read_text(encoding="utf-8"))
            tfvars = json.loads(Path(tf_path).read_text(encoding="utf-8"))
            bicep = Path(bicep_path).read_text(encoding="utf-8")
        self.assertEqual(arm["parameters"]["availabilityZones"]["value"], [])
        self.assertEqual(tfvars["availabilityZones"], [])
        self.assertIn("using none", bicep)
        self.assertIn("param availabilityZones = []", bicep)
        zonal_bicep = render_parameter_file(
            plan(parameter_map={
                "location": "azureLocation",
                "vmSize": "machineSize",
                "zones": "availabilityZones",
            }),
            PlacementCandidate("region-a", "size-a", (1, 2)),
            "deployment.bicepparam",
        )
        self.assertIn("param availabilityZones = [\n  1\n  2\n]", zonal_bicep)
        self.assertEqual(
            json.loads(render_parameter_file(capacity_plan, candidate, "values.json"))["parameters"]
            ["azureLocation"]["value"],
            "region-a",
        )

    def test_parameter_mapping_and_bicep_values_fail_closed_when_unsafe(self):
        """Reject ambiguous names and unsafe Bicep string content."""
        duplicate_mapping = plan(
            parameter_map={"location": "placement", "vmSize": "placement", "zones": "zones"}
        )
        with self.assertRaisesRegex(ParameterFormatError, "distinct"):
            render_parameter_file(
                duplicate_mapping,
                PlacementCandidate("region-a", "size-a", (1, 2)),
                "values.json",
            )

        with self.assertRaisesRegex(ParameterFormatError, "unsafe"):
            render_parameter_file(
                plan(),
                PlacementCandidate("region-a\nparam pwned = true", "size-a", (1, 2)),
                "values.bicepparam",
            )

        with self.assertRaisesRegex(ParameterFormatError, "end in"):
            render_parameter_file(
                plan(),
                PlacementCandidate("region-a", "size-a", (1, 2)),
                "values.yaml",
            )

    def test_decision_log_writer_reports_io_failure_without_success_fallback(self):
        """Surface output failures instead of returning a success-shaped value."""
        result = result_for(plan(), sku("size-a"))
        decision = build_decision_log(plan(), SUBSCRIPTION, result)
        with TemporaryDirectory() as directory:
            missing_parent = str(Path(directory) / "missing" / "decision.json")
            with self.assertRaises(OutputError):
                write_decision_log(missing_parent, decision)

    def test_privacy_helpers_redact_identifier_fields_and_secret_text(self):
        """Recursively redact identifiers and credential-shaped text."""
        value = sanitize_value(
            {
                "tenantId": "sensitive-tenant",
                "resourceName": "sensitive-resource",
                "clientSecret": "sensitive-secret",
                "adminPassword": "synthetic-password",
                "proxyAuthorization": "Basic synthetic-credential",
                "ordinary": "Authorization: Bearer abc123",
            }
        )
        self.assertEqual(value["tenantId"], "[REDACTED]")
        self.assertEqual(value["resourceName"], "[REDACTED]")
        self.assertEqual(value["clientSecret"], "[REDACTED]")
        self.assertEqual(value["adminPassword"], "[REDACTED]")
        self.assertEqual(value["proxyAuthorization"], "[REDACTED]")
        self.assertNotIn("abc123", sanitize_text("Bearer abc123"))
