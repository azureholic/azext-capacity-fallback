"""Tests for deployment command argument rendering."""

import unittest
from dataclasses import dataclass

from azext_capacity_fallback.engine.command import CommandRenderError, render_command


SUBSCRIPTION = "11111111-1111-4111-8111-111111111111"
OTHER_SUBSCRIPTION = "22222222-2222-4222-8222-222222222222"


@dataclass(frozen=True)
class Candidate:
    region: str
    size: str
    zones: tuple[int, ...] | None


def plan():
    return {
        "apiVersion": "azcap/v1",
        "quantity": {"instances": 1},
        "zones": {"mode": "none"},
        "residency": {"allowedRegions": ["region-a", "region-b"]},
        "regions": ["region-a", "region-b"],
        "sizes": ["size-a"],
        "outputs": {"paramsFile": "azcap.parameters.json"},
        "parameterMap": {
            "location": "azureLocation",
            "vmSize": "machineSize",
            "zones": "availabilityZones",
        },
        "regionOverrides": {
            "region-a": {"resourceGroup": "rg-a", "network": {"addressSpace": ["10.0.0.0/16"]}},
        },
    }


class CommandRenderingTests(unittest.TestCase):
    def test_renders_placement_overrides_and_parameter_names_without_shell_splitting(self):
        rendered = render_command(
            [
                "az", "deploy", "--parameters",
                "location={{location}}",
                "size={{vmSize}}",
                "zones={{zones}}",
                "json={{zones:json}}",
                "{{parameter.location}}={{location}}",
                "rg={{region.resourceGroup}}",
                "network={{region.network}}",
                "",
            ],
            plan(),
            Candidate("region-a", "size-a", (1, 3)),
        )

        self.assertEqual(rendered, (
            "az", "deploy", "--parameters",
            "location=region-a",
            "size=size-a",
            "zones=1,3",
            "json=[1,3]",
            "azureLocation=region-a",
            "rg=rg-a",
            'network={"addressSpace":["10.0.0.0/16"]}',
            "",
        ))

    def test_renders_empty_zone_forms_for_regional_placement(self):
        rendered = render_command(
            ["--zones", "{{zones}}", "--json-zones", "{{zones:json}}"],
            plan(),
            Candidate("region-a", "size-a", ()),
        )

        self.assertEqual(rendered, ("--zones", "", "--json-zones", "[]"))

    def test_renders_nested_json_without_treating_data_braces_as_placeholders(self):
        selected_plan = plan()
        selected_plan["regionOverrides"]["region-a"]["network"] = {"config": {"note": "{{literal}}"}}
        rendered = render_command(
            [
                "deploy",
                'literal={"settings":{"enabled":true}}',
                'settings={"network":{"location":"{{location}}"}}',
                "network={{region.network}}",
                "wrapped={{{location}}}",
            ],
            selected_plan,
            Candidate("region-a", "size-a", ()),
        )
        self.assertEqual(rendered, (
            "deploy",
            'literal={"settings":{"enabled":true}}',
            'settings={"network":{"location":"region-a"}}',
            'network={"config":{"note":"{{literal}}"}}',
            "wrapped={region-a}",
        ))

    def test_removes_parser_retained_separator_from_command_remainder(self):
        rendered = render_command(
            ["--", "deploy", "argument with spaces"],
            plan(),
            Candidate("region-a", "size-a", ()),
        )

        self.assertEqual(rendered, ("deploy", "argument with spaces"))

    def test_parameter_file_mode_only_substitutes_configured_file_path(self):
        rendered = render_command(
            ["deploy", "--parameters", "{{paramsFile}}"],
            plan(),
            Candidate("region-a", "size-a", ()),
            params_file_mode=True,
        )

        self.assertEqual(rendered, ("deploy", "--parameters", "azcap.parameters.json"))
        with self.assertRaisesRegex(CommandRenderError, "params-file-mode"):
            render_command(
                ["deploy", "{{paramsFile}}"],
                plan(),
                Candidate("region-a", "size-a", ()),
            )
        with self.assertRaisesRegex(CommandRenderError, "Placement placeholders"):
            render_command(
                ["deploy", "{{location}}"],
                plan(),
                Candidate("region-a", "size-a", ()),
                params_file_mode=True,
            )
        without_params_file = plan()
        del without_params_file["outputs"]
        with self.assertRaisesRegex(CommandRenderError, "outputs.paramsFile"):
            render_command(
                ["deploy"],
                without_params_file,
                Candidate("region-a", "size-a", ()),
                params_file_mode=True,
            )

    def test_azure_deployment_defaults_to_resolved_subscription(self):
        arguments = (r"C:\tools\az.cmd", "deployment", "group", "create")
        placement = Candidate("region-a", "size-a", ())
        cases = (
            ((), ("--subscription", SUBSCRIPTION)),
            (("--subscription", "{{subscriptionId}}"), ("--subscription", SUBSCRIPTION)),
            ((f"--subscription={SUBSCRIPTION}",), (f"--subscription={SUBSCRIPTION}",)),
        )
        for suffix, expected in cases:
            with self.subTest(suffix=suffix):
                self.assertEqual(
                    render_command(
                        (*arguments, *suffix), plan(), placement,
                        params_file_mode=True, subscription_id=SUBSCRIPTION,
                    ),
                    (*arguments, *expected),
                )

    def test_azure_deployment_rejects_conflicting_or_ambiguous_subscription(self):
        cases = (
            ("--subscription", OTHER_SUBSCRIPTION),
            (f"--subscription={OTHER_SUBSCRIPTION}", "--subscription", SUBSCRIPTION),
            ("--subs", OTHER_SUBSCRIPTION),
            ("--subscription",),
        )
        for suffix in cases:
            with self.subTest(suffix=suffix), self.assertRaisesRegex(CommandRenderError, "subscription"):
                render_command(
                    ("az", "deployment", "group", "create", *suffix),
                    plan(), Candidate("region-a", "size-a", ()), subscription_id=SUBSCRIPTION,
                )

    def test_rejects_missing_values_unknown_parameters_and_out_of_residency_region(self):
        candidate = Candidate("region-a", "size-a", ())
        with self.assertRaisesRegex(CommandRenderError, "regional override"):
            render_command(["{{region.subnet}}"], plan(), candidate)
        with self.assertRaisesRegex(CommandRenderError, "parameter mapping"):
            render_command(["{{parameter.unknown}}"], plan(), candidate)
        with self.assertRaisesRegex(CommandRenderError, "allowed placement"):
            render_command(
                ["deploy"],
                plan(),
                Candidate("region-c", "size-a", ()),
            )
        with self.assertRaisesRegex(CommandRenderError, "command is required"):
            render_command([], plan(), candidate)
        with self.assertRaisesRegex(CommandRenderError, "incomplete placeholder"):
            render_command(["{{location"], plan(), candidate)


if __name__ == "__main__":
    unittest.main()
