"""Tests for safe, deterministic decision-log Markdown rendering."""

import unittest

from azext_capacity_fallback.engine.explain import render_decision_markdown


def decision_log():
    return {
        "schema": "azcap/decision/v1",
        "runId": "11111111-1111-4111-8111-111111111111",
        "timestampUtc": "2026-01-02T03:04:05Z",
        "workload": "private-workload",
        "subscriptionHash": "0123456789abcdef",
        "subscriptionId": "22222222-2222-4222-8222-222222222222",
        "requested": {
            "instances": 2,
            "zones": {"mode": "any", "count": 2},
        },
        "zoneMappings": {
            "region-a": [
                {"logical": 1, "physical": "physical-zone-1"},
            ],
        },
        "attempts": [
            {
                "n": 1,
                "region": "region-a",
                "size": "size-a",
                "zones": [1, 2],
                "phase": "deploy",
                "result": "failed",
                "class": "CAPACITY",
                "errorCode": "AllocationFailed",
            },
            {
                "n": 2,
                "region": "region-b",
                "size": "size-b",
                "zones": [],
                "phase": "deploy",
                "result": "succeeded",
            },
        ],
        "outcome": "deployed",
        "chosen": {"region": "region-b", "size": "size-b", "zones": []},
        "notes": [
            "tenantId=tenant-private; token=private-token",
            "Attempt | [link](javascript:alert(1))",
        ],
    }


class ExplainRenderingTests(unittest.TestCase):
    def test_report_preserves_attempt_order_and_includes_capacity_disclaimer(self):
        report = render_decision_markdown(decision_log())

        self.assertIn(r"Pre\-flight confirms access and quota only\.", report)
        self.assertLess(
            report.index(r"| 1 | deploy | region\-a"),
            report.index(r"| 2 | deploy | region\-b"),
        )
        self.assertIn("AllocationFailed", report)
        no_placement = render_decision_markdown(
            {**decision_log(), "chosen": None}
        )
        self.assertIn("No placement was chosen.", no_placement)

    def test_report_redacts_identifiers_and_secrets_and_escapes_markdown(self):
        report = render_decision_markdown(decision_log())

        for value in (
            "private-workload",
            "22222222-2222-4222-8222-222222222222",
            "tenant-private",
            "private-token",
        ):
            self.assertNotIn(value, report)
        self.assertIn(r"Attempt \| \[link\]", report)
        self.assertIn(r"\(javascript:alert", report)
        self.assertEqual(report.count("| 1 | deploy | region\\-a"), 1)
        self.assertEqual(report.count("| 2 | deploy | region\\-b"), 1)


if __name__ == "__main__":
    unittest.main()
