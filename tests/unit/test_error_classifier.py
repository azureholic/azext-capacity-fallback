"""Offline tests for deployment error classification."""

import json
import unittest
from pathlib import Path

from azext_capacity_fallback.engine.errors import DeploymentFailure, classify_failure


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


class ErrorClassifierTests(unittest.TestCase):
    def test_documented_codes(self):
        cases = {
            "AllocationFailed": "CAPACITY",
            "ZonalAllocationFailed": "CAPACITY",
            "OverconstrainedAllocationRequest": "CAPACITY",
            "OverconstrainedZonalAllocationRequest": "CAPACITY",
            "SkuNotAvailable": "ACCESS",
            "QuotaExceeded": "QUOTA",
            "RequestDisallowedByPolicy": "STOP",
            "InvalidTemplate": "STOP",
            "AuthorizationFailed": "STOP",
        }
        for code, category in cases.items():
            with self.subTest(code=code):
                result = classify_failure(stderr=json.dumps({"error": {"code": code}}))
                self.assertEqual(result, DeploymentFailure(category, code))

    def test_nested_cli_and_terraform_errors(self):
        cases = {
            "arm_deployment_error.json": DeploymentFailure("CAPACITY", "ZonalAllocationFailed"),
            "terraform_deployment_error.json": DeploymentFailure("ACCESS", "SkuNotAvailable"),
        }
        for name, expected in cases.items():
            with self.subTest(name=name):
                self.assertEqual(classify_failure(stdout=(FIXTURES / name).read_text(encoding="utf-8")), expected)

    def test_text_formats_recognize_explicit_codes(self):
        cases = (
            ("ERROR: (DeploymentFailed) Deployment failed.\nException Details:\n"
             "\t(ZonalAllocationFailed) Placement failed.", "ZonalAllocationFailed"),
            ('ERROR: (DeploymentFailed) Response body: {"error":{"code":"AllocationFailed"}}',
             "AllocationFailed"),
            ('unexpected status 409 (409 Conflict) with error: AllocationFailed: Placement failed.',
             "AllocationFailed"),
            ('│ Code="SkuNotAvailable" Message="VM size is unavailable."', "SkuNotAvailable"),
            ('Status: "QuotaExceeded"', "QuotaExceeded"),
        )
        for text, code in cases:
            with self.subTest(text=text):
                self.assertEqual(classify_failure(stderr=text).error_code, code)

    def test_unresolved_text_wrappers_stop_even_with_other_retryable_errors(self):
        wrapper = "ERROR: (DeploymentFailed) See deployment operations."
        capacity = "ERROR: (AllocationFailed) Placement failed."
        for streams in (
            {"stderr": wrapper, "stdout": capacity},
            {"stderr": f"{wrapper}\n{capacity}"},
            {"stderr": f"{capacity}\n{wrapper}"},
            {"stderr": f"{wrapper}\nException Details:\n{capacity}"},
            {"stderr": f"{wrapper}\nException Details:\n\t(AllocationFailed) Failed.\n{wrapper}"},
            {"stderr": f"{wrapper}\nCode: DeploymentFailed\nMessage: Failed.\n{wrapper}\n"
                       "Exception Details:\t(AllocationFailed) Failed."},
            {"stderr": "Code: DeploymentFailed\nCode: DeploymentFailed\n"
                       "Exception Details:\t(AllocationFailed) Failed."},
        ):
            with self.subTest(streams=streams):
                self.assertEqual(classify_failure(**streams), DeploymentFailure("STOP"))

    def test_cli_inline_details_do_not_hide_non_capacity_siblings(self):
        wrapper = "ERROR: (DeploymentFailed) Failed.\nCode: DeploymentFailed\nMessage: Failed."
        capacity = (
            "Exception Details:\t(AllocationFailed) Unavailable.\n"
            "\tCode: AllocationFailed\n\tMessage: Unavailable."
        )
        for code, expected in (("RequestDisallowedByPolicy", "RequestDisallowedByPolicy"), ("None", None)):
            with self.subTest(code=code):
                sibling = f"\t({code}) Rejected.\n\tCode: {code}\n\tMessage: Rejected."
                self.assertEqual(
                    classify_failure(stderr=f"{wrapper}\n{capacity}{sibling}"),
                    DeploymentFailure("STOP", expected),
                )

    def test_azapi_boxed_response_and_independent_local_error(self):
        capacity = (
            "\x1b[38:2::255:0:0m\u2577\x1b[0m\n\u2502 Error: creating Resource\n"
            "\u2502 RESPONSE 409: 409 Conflict\n\u2502 {\n"
            '\u2502   "error": {"code": "ZonalAllocationFailed"}\n\u2502 }\n\u2575'
        )
        self.assertEqual(classify_failure(stderr=capacity), DeploymentFailure("CAPACITY", "ZonalAllocationFailed"))
        invalid = "\u2577\n\u2502 Error: Invalid function argument\n\u2575"
        self.assertEqual(classify_failure(stderr=f"{capacity}\n{invalid}"), DeploymentFailure("STOP"))

    def test_azurerm_diagnostic_operation_prefix_preserves_code_and_stop_boundaries(self):
        prefix = 'Linux Virtual Machine (Name "vm-example" / Resource Group "rg-example")'
        for detail, expected in (
            (f'waiting for creation of {prefix}: Code="OverconstrainedAllocationRequest" Message="Unavailable."',
             DeploymentFailure("CAPACITY", "OverconstrainedAllocationRequest")),
            (f"creating {prefix}: performing CreateOrUpdate: unexpected status 409 (409 Conflict) "
             "with error: SkuNotAvailable: Unavailable.", DeploymentFailure("ACCESS", "SkuNotAvailable")),
        ):
            self.assertEqual(classify_failure(stderr=detail), DeploymentFailure("STOP"))
            boxed = f"\u2577\n\u2502 Error: {detail}\n\u2575"
            diagnostic = json.dumps({
                "type": "diagnostic",
                "diagnostic": {"severity": "error", "summary": "Error creating virtual machine", "detail": detail},
            })
            for output in (boxed, diagnostic):
                with self.subTest(output=output):
                    self.assertEqual(classify_failure(stderr=output), expected)
                    invalid = "\u2577\n\u2502 Error: Invalid function argument\n\u2575"
                    self.assertEqual(classify_failure(stderr=f"{output}\n{invalid}"), DeploymentFailure("STOP"))

    def test_operation_not_allowed_requires_quota_evidence_on_that_error(self):
        for message in ("Operation results in exceeding quota limits of Core.",
                        "Requested VM count exceeds the regional vCPU limit.",
                        "Cores limit reached."):
            with self.subTest(message=message):
                expected = DeploymentFailure("QUOTA", "OperationNotAllowed")
                self.assertEqual(classify_failure(stderr=f'Code="OperationNotAllowed" Message="{message}"'), expected)
                self.assertEqual(classify_failure(stderr=f"Code=OperationNotAllowed\nMessage={message}"), expected)
                self.assertEqual(classify_failure(stdout=json.dumps(
                    {"code": "OperationNotAllowed", "message": message})), expected)
        expected = DeploymentFailure("STOP", "OperationNotAllowed")
        self.assertEqual(classify_failure(
            stdout="Quota utilization is 80%.",
            stderr="ERROR: (OperationNotAllowed) This operation would detach a protected disk.",
        ), expected)
        self.assertEqual(classify_failure(
            stderr="Code=OperationNotAllowed Message=Disk is protected.\nQuota utilization is 80%.",
        ), expected)

    def test_non_capacity_failure_wins_over_retryable_sibling(self):
        for code, expected_code in (("RequestDisallowedByPolicy", "RequestDisallowedByPolicy"), ("NewError", None)):
            with self.subTest(code=code):
                payload = {"error": {"code": "DeploymentFailed", "details": [
                    {"code": "AllocationFailed"}, {"code": code},
                ]}}
                self.assertEqual(classify_failure(stderr=json.dumps(payload)), DeploymentFailure("STOP", expected_code))
        self.assertEqual(classify_failure(
            stdout='{"error":{"code":"AllocationFailed"}}',
            stderr="ERROR: (AuthorizationFailed) Sign-in required.",
        ), DeploymentFailure("STOP", "AuthorizationFailed"))

    def test_python_tracebacks_stop_even_with_retryable_evidence(self):
        capacity = '{"error":{"code":"AllocationFailed"}}'
        for header in (
            "Traceback (most recent call last):",
            "  + Exception Group Traceback (most recent call last):",
        ):
            traceback = (
                f'{header}\n  File "wrapper.py", line 10, in deploy\n'
                "ValueError: invalid deployment configuration"
            )
            for streams in (
                {"stdout": capacity, "stderr": traceback},
                {"stderr": f"{capacity}\n{traceback}"},
            ):
                with self.subTest(streams=streams):
                    self.assertEqual(classify_failure(**streams), DeploymentFailure("STOP"))

    def test_uncoded_error_stops_but_json_prefix_and_informational_lines_do_not(self):
        capacity = 'ERROR: Response body: {"error":{"code":"AllocationFailed"}}'
        self.assertEqual(
            classify_failure(stderr=f"INFO: Checking placement.\n{capacity}"),
            DeploymentFailure("CAPACITY", "AllocationFailed"),
        )
        for error in (
            "ERROR: Please run 'az login' to setup account.",
            'ERROR: Response body: {"status":"unknown"}',
        ):
            for output in (f"{capacity}\n{error}", f"{error}\n{capacity}"):
                with self.subTest(output=output):
                    self.assertEqual(classify_failure(stderr=output), DeploymentFailure("STOP"))

    def test_malformed_error_documents_stop_even_with_valid_retryable_json(self):
        capacity = '{"error":{"code":"AllocationFailed"}}'
        for malformed in (
            '{"error":{"code":"AuthorizationFailed"',
            '[{"code":"AuthorizationFailed"',
            'response body: {"error":',
        ):
            for streams in (
                {"stdout": capacity, "stderr": malformed},
                {"stderr": f"{malformed}\n{capacity}"},
            ):
                with self.subTest(streams=streams):
                    self.assertEqual(classify_failure(**streams), DeploymentFailure("STOP"))
        self.assertEqual(
            classify_failure(stdout=capacity, stderr="[INFO] Checking placement."),
            DeploymentFailure("CAPACITY", "AllocationFailed"),
        )

    def test_duplicate_json_members_stop_even_with_a_retryable_error(self):
        authorization = '"error":{"code":"AuthorizationFailed"}'
        capacity = '"error":{"code":"AllocationFailed"}'
        for first, last in ((authorization, capacity), (capacity, authorization)):
            payload = "{" + first + "," + last + "}"
            for output in (payload, json.dumps({"properties": {"statusMessage": payload}})):
                with self.subTest(output=output):
                    self.assertEqual(classify_failure(stderr=output), DeploymentFailure("STOP"))

    def test_uncoded_explicit_payload_stops_fallback_in_any_document_order(self):
        capacity = '{"error":{"code":"AllocationFailed"}}'
        for field in ("error", "innererror", "innerError", "statusMessage"):
            for value in ({"message": "Unidentified failure"}, "Unidentified failure"):
                error = json.dumps({field: value})
                for output in (f"{capacity}\n{error}", f"{error}\n{capacity}"):
                    with self.subTest(field=field, output=output):
                        self.assertEqual(classify_failure(stderr=output), DeploymentFailure("STOP"))

    def test_uncoded_nested_payload_stops_but_empty_details_and_envelopes_do_not(self):
        error = {"code": "AllocationFailed", "details": [], "properties": {"status": "Failed"}}
        expected = DeploymentFailure("CAPACITY", "AllocationFailed")
        self.assertEqual(classify_failure(stderr=json.dumps({"properties": {"error": error}})), expected)
        for field in ("error", "innererror", "innerError", "statusMessage"):
            with self.subTest(field=field):
                payload = {"error": {**error, field: [{"code": "AllocationFailed"}, {}]}}
                self.assertEqual(classify_failure(stderr=json.dumps(payload)), DeploymentFailure("STOP"))

    def test_error_arrays_stop_for_unknown_entries_but_not_informational_diagnostics(self):
        capacity = {"code": "AllocationFailed"}
        warning = {"type": "diagnostic", "diagnostic": {"severity": "warning", "summary": "Informational only"}}
        for entries, expected in (
            ([capacity, {"message": "Unidentified failure"}], DeploymentFailure("STOP")),
            ([capacity, warning], DeploymentFailure("CAPACITY", "AllocationFailed")),
        ):
            payload = json.dumps(entries)
            for output in (payload, json.dumps({"properties": {"statusMessage": payload}})):
                with self.subTest(output=output):
                    self.assertEqual(classify_failure(stderr=output), expected)

    def test_missing_unknown_or_ambiguous_evidence_stops(self):
        for text in (
            "",
            "Consider checking whether this is an AllocationFailed error.",
            'ERROR: (DeploymentFailed) See deployment operations.',
            '{"code":"InternalError","message":"Previous error: AllocationFailed"}',
            '{"@level":"warn","type":"diagnostic",'
            '"diagnostic":{"severity":"warning","detail":"Code=AllocationFailed"}}',
            '{"code":"AllocationFailed"}\n{"code":"QuotaExceeded"}',
            '{"error":{"code":"SkuNotAvailable","details":[{"message":"Unidentified error"}]}}',
        ):
            with self.subTest(text=text):
                self.assertEqual(classify_failure(stderr=text), DeploymentFailure("STOP"))
