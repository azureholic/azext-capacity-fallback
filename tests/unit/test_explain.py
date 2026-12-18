"""Tests for safe, deterministic decision-log Markdown rendering."""

import json
import tempfile
import unittest
from pathlib import Path

from azext_capacity_fallback.engine.explain import (
    ExplainError,
    ExplainOutputError,
    load_decision_log,
    render_decision_markdown,
    write_explanation,
)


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

    def test_report_distinguishes_unrecorded_zones_from_regional_and_zonal_placements(self):
        log = decision_log()
        rejected = {
            "n": 1,
            "region": "region-c",
            "size": "size-a",
            "phase": "preflight",
            "result": "rejected",
            "reason": "ZONES_INSUFFICIENT",
        }
        log["attempts"] = [rejected, *(
            {**attempt, "n": attempt["n"] + 1} for attempt in log["attempts"]
        )]

        report = render_decision_markdown(log)

        self.assertIn(r"| 1 | preflight | region\-c | size\-a | not recorded | rejected |", report)
        self.assertIn(r"| 2 | deploy | region\-a | size\-a | 1, 2 | failed |", report)
        self.assertIn(r"| 3 | deploy | region\-b | size\-b | regional | succeeded |", report)


class ExplainFileTests(unittest.TestCase):
    def test_deployed_blocked_and_exhausted_logs_write_reports_and_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            for outcome in ("deployed", "blocked", "exhausted"):
                with self.subTest(outcome=outcome):
                    payload = decision_log()
                    payload["outcome"] = outcome
                    if outcome != "deployed":
                        payload.pop("chosen")
                    log_path = Path(directory) / f"{outcome}.json"
                    report_path = Path(directory) / f"{outcome}.md"
                    log_path.write_text(json.dumps(payload), encoding="utf-8")

                    result = write_explanation(str(log_path), str(report_path))
                    report = report_path.read_text(encoding="utf-8")

                    self.assertEqual(result["outcome"], outcome)
                    self.assertEqual(result["attemptCount"], 2)
                    self.assertEqual(result["markdownFile"], str(report_path))
                    self.assertNotIn("private-workload", report)
                    self.assertNotIn("private-token", report)

    def test_blocked_and_exhausted_logs_render_without_a_chosen_placement(self):
        for outcome in ("blocked", "exhausted"):
            with self.subTest(outcome=outcome):
                log = decision_log()
                log["outcome"] = outcome
                log.pop("chosen")
                report = render_decision_markdown(log)
                self.assertIn(f"**Outcome:** {outcome}", report)
                self.assertIn("No placement was chosen.", report)

    def test_invalid_missing_duplicate_and_schema_invalid_logs_fail_explicitly(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "decision.json"
            with self.assertRaisesRegex(ExplainError, "Could not read"):
                load_decision_log(str(Path(directory) / "missing.json"))

            path.write_text('{"schema":', encoding="utf-8")
            with self.assertRaisesRegex(ExplainError, "not valid JSON"):
                load_decision_log(str(path))

            path.write_text('{"schema":"one","schema":"two"}', encoding="utf-8")
            with self.assertRaisesRegex(ExplainError, "not valid JSON"):
                load_decision_log(str(path))

            invalid = decision_log()
            invalid["subscriptionId"] = "not-a-uuid"
            path.write_text(json.dumps(invalid), encoding="utf-8")
            with self.assertRaisesRegex(ExplainError, "supported schema"):
                load_decision_log(str(path))

    def test_report_write_failure_is_distinct_from_invalid_log(self):
        with tempfile.TemporaryDirectory() as directory:
            log_path = Path(directory) / "decision.json"
            log_path.write_text(json.dumps(decision_log()), encoding="utf-8")
            with self.assertRaisesRegex(ExplainOutputError, "Could not write"):
                write_explanation(str(log_path), directory)

    def test_report_cannot_overwrite_the_decision_log_through_a_path_alias(self):
        with tempfile.TemporaryDirectory() as directory:
            log_path = Path(directory) / "decision.json"
            original = json.dumps(decision_log())
            for kind in ("same path", "hard link", "symlink"):
                with self.subTest(kind=kind):
                    log_path.write_text(original, encoding="utf-8")
                    destination = Path(directory) / "report.md"
                    if kind == "same path":
                        destination = log_path
                    elif kind == "hard link":
                        destination.hardlink_to(log_path)
                    else:
                        destination = Path(directory) / "linked-report.md"
                        try:
                            destination.symlink_to(log_path)
                        except OSError as error:
                            if getattr(error, "winerror", None) != 1314:
                                raise
                            self.skipTest("Creating symlinks requires additional Windows privileges")
                    with self.assertRaisesRegex(ExplainError, "must have distinct paths"):
                        write_explanation(str(log_path), str(destination))
                    self.assertEqual(log_path.read_text(encoding="utf-8"), original)


if __name__ == "__main__":
    unittest.main()
