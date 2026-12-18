"""Tests for safe subprocess execution and child-output diagnostics."""

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from azext_capacity_fallback.engine.command import (
    CommandExecutionError,
    CommandRenderError,
    CommandResult,
    render_command,
    run_command,
)
from azext_capacity_fallback.engine.privacy import sanitize_command_output, sanitize_text


def plan():
    return {
        "regions": ["region-a"],
        "residency": {"allowedRegions": ["region-a"]},
        "sizes": ["size-a"],
        "regionOverrides": {"region-a": {"resourceGroup": "explicit-rg"}},
    }


def candidate(zones):
    return SimpleNamespace(region="region-a", size="size-a", zones=zones)


def sanitize_streams(result: CommandResult, *, include_identifiers: bool = False) -> str:
    return "\n".join(
        f"{label}: {sanitize_command_output(output, include_identifiers=include_identifiers).rstrip()}"
        for label, output in (("stderr", result.stderr), ("stdout", result.stdout))
        if output
    )


class CommandRunnerTests(unittest.TestCase):
    def test_captures_exit_code_and_both_streams_without_writing_to_parent_stdout(self):
        command = [
            sys.executable,
            "-c",
            (
                "import sys; print('child stdout'); "
                "print('child stderr', file=sys.stderr); sys.exit(7)"
            ),
        ]

        parent_stdout = io.StringIO()
        parent_stderr = io.StringIO()
        with redirect_stdout(parent_stdout), redirect_stderr(parent_stderr):
            result = run_command(command)

        self.assertEqual(result.returncode, 7)
        self.assertEqual(result.stdout, "child stdout\n")
        self.assertEqual(result.stderr, "child stderr\n")
        self.assertEqual(parent_stdout.getvalue(), "")
        self.assertEqual(parent_stderr.getvalue(), "")

    def test_passes_shell_metacharacters_as_literal_arguments(self):
        literal = "&& echo this must remain data"
        result = run_command(
            [
                sys.executable,
                "-c",
                "import sys; print(sys.argv[1])",
                literal,
            ]
        )

        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, literal + "\n")

    @unittest.skipUnless(os.name == "nt", "Windows batch launchers only")
    def test_refuses_real_batch_files_by_path_and_path_lookup(self):
        with tempfile.TemporaryDirectory() as directory:
            batch = Path(directory) / "azcap-test-launcher.cmd"
            batch.write_text("@exit /b 31\n", encoding="ascii")
            with patch.dict(os.environ, {"PATH": directory, "PATHEXT": ".EXE;.CMD;.BAT"}):
                for executable in (str(batch), batch.stem):
                    with self.subTest(executable=executable):
                        with self.assertRaisesRegex(CommandRenderError, "batch"):
                            run_command([executable])

    @unittest.skipUnless(os.name == "nt", "Windows Azure CLI launcher only")
    def test_windows_az_deployment_help_uses_the_cli_module_without_batch(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
            "PATH": directory,
            "AZURE_CONFIG_DIR": str(Path(directory) / "config"),
            "AZURE_EXTENSION_DIR": str(Path(directory) / "extensions"),
            "AZURE_CORE_COLLECT_TELEMETRY": "0",
        }):
            result = run_command(["az", "deployment", "--help"])
        self.assertEqual(result.returncode, 0)
        self.assertIn("az deployment", result.stdout)

    def test_redacts_identifiers_and_secrets_only_in_diagnostic_view(self):
        payload = {
            "subscriptionId": "11111111-1111-4111-8111-111111111111",
            "tenantId": "tenant-private",
            "resourceGroupName": "rg-private",
            "name": "vm-private",
            "resourcePath": (
                "/subscriptions/11111111-1111-4111-8111-111111111111/"
                "resourceGroups/rg-private/providers/Microsoft.Compute/virtualMachines/vm-private"
            ),
            "token": "token-private",
            "message": "Bearer bearer-private",
        }
        code = "import json,sys; print(json.dumps(json.loads(sys.argv[1])))"
        result = run_command([sys.executable, "-c", code, json.dumps(payload)])
        diagnostics = sanitize_streams(result)

        self.assertEqual(json.loads(result.stdout), payload)
        for identifier in (
            "11111111-1111-4111-8111-111111111111",
            "tenant-private",
            "rg-private",
            "vm-private",
        ):
            self.assertNotIn(identifier, diagnostics)
        self.assertNotIn("token-private", diagnostics)
        self.assertNotIn("bearer-private", diagnostics)
        self.assertIn("tenant-private", sanitize_streams(result, include_identifiers=True))
        self.assertNotIn("token-private", sanitize_streams(result, include_identifiers=True))
        self.assertNotIn("token-private", repr(result))

    def test_redacts_storage_credentials_and_escaped_values_in_both_identifier_modes(self):
        output = "\n".join((
            json.dumps({
                "password": 'before"password-suffix\\with spaces',
                "clientSecret": "before\\client-suffix'with spaces",
                "sharedAccessSignature": "REDACT_ME_SAS",
            }),
            r"password='before\'single-suffix\\with spaces'",
            'Connection: Protocol=https;AccountKey="REDACT_ME_KEY==";EndpointSuffix=example.test',
            "URL: https://storage.example.test/container?sp=r&sig=REDACT_ME_SIG%3D&sv=example",
        ))
        result = CommandResult(1, "", output)
        for diagnostics in (
            sanitize_text(output),
            sanitize_streams(result),
            sanitize_streams(result, include_identifiers=True),
        ):
            with self.subTest(diagnostics=diagnostics):
                for secret in ("-suffix", "REDACT_ME_"):
                    self.assertNotIn(secret, diagnostics)
                self.assertIn("EndpointSuffix=example.test", diagnostics)
                self.assertIn("sig=[REDACTED]&sv=example", diagnostics)

    def test_redacts_uri_userinfo_from_text_and_encoded_diagnostics_in_both_identifier_modes(self):
        diagnostic = (
            "https://user:SYNTHETIC%20PASSWORD@example.test/path "
            "postgresql://SYNTHETIC_TOKEN@example.test/database "
            "https://example.test/contacts/user@example.test"
        )
        expected = (
            "https://[REDACTED]@example.test/path "
            "postgresql://[REDACTED]@example.test/database "
            "https://example.test/contacts/user@example.test"
        )
        encoded = json.dumps({"detail": diagnostic})
        result = CommandResult(1, diagnostic, json.dumps({"message": encoded}))
        for include_identifiers in (False, True):
            with self.subTest(include_identifiers=include_identifiers):
                stderr, stdout = sanitize_streams(result, include_identifiers=include_identifiers).splitlines()
                message = json.loads(stderr.removeprefix("stderr: "))["message"]
                self.assertEqual(json.loads(message), {"detail": expected})
                self.assertEqual(stdout, "stdout: " + expected)

    def test_redacts_password_and_credential_field_variants_in_both_identifier_modes(self):
        stdout = json.dumps({
            "details": {
                "adminPassword": "SYNTHETIC_CAMEL_CASE",
                "administratorLoginPassword": "SYNTHETIC_DATABASE_PASSWORD",
                "credential": "SYNTHETIC_CREDENTIAL",
            },
            "status": "Failed",
        })
        stderr = "admin_password='SYNTHETIC_SNAKE_CASE with spaces'"
        result = CommandResult(1, stdout, stderr)
        for include_identifiers in (False, True):
            with self.subTest(include_identifiers=include_identifiers):
                diagnostics = sanitize_streams(result, include_identifiers=include_identifiers)
                self.assertNotIn("SYNTHETIC_", diagnostics)
                self.assertIn("admin_password=[REDACTED]", diagnostics)
                self.assertIn('"status": "Failed"', diagnostics)

    def test_redacts_complete_authorization_headers_in_both_identifier_modes(self):
        result = CommandResult(
            1, '{"Authorization": "Basic Zml4dHVyZTp0ZXN0LXBhc3M=", "status": 401}',
            "Authorization: bAsIc Zml4dHVyZTp0ZXN0LXBhc3M=\n"
            "Proxy-Authorization: Basic Zml4dHVyZTpwcm94eS1wYXNz\n"
            'Authorization: Digest username="synthetic", response="synthetic-response"\n'
            'Authorization: "SYNTHETIC_QUOTED_HEADER"\n'
            'WWW-Authenticate: Basic realm="example"',
        )
        for include_identifiers in (False, True):
            with self.subTest(include_identifiers=include_identifiers):
                self.assertEqual(
                    sanitize_streams(result, include_identifiers=include_identifiers),
                    "stderr: Authorization: [REDACTED]\n"
                    "Proxy-Authorization: [REDACTED]\n"
                    "Authorization: [REDACTED]\n"
                    "Authorization: [REDACTED]\n"
                    'WWW-Authenticate: Basic realm="example"\n'
                    'stdout: {"Authorization": "[REDACTED]", "status": 401}',
                )

    def test_redacts_entire_secret_objects_and_arrays_in_diagnostic_json(self):
        result = CommandResult(
            1, "",
            'ERROR: {"details": {"adminPassword": {"value": "SYNTHETIC_PASSWORD"}, '
            '"credentials": [{"value": "SYNTHETIC_CREDENTIAL"}]}, "status": 400}',
        )
        for include_identifiers in (False, True):
            with self.subTest(include_identifiers=include_identifiers):
                diagnostics = sanitize_streams(result, include_identifiers=include_identifiers)
                self.assertEqual(
                    json.loads(diagnostics.removeprefix("stderr: ERROR: ")),
                    {
                        "details": {"adminPassword": "[REDACTED]", "credentials": "[REDACTED]"},
                        "status": 400,
                    },
                )

    def test_redacts_secrets_in_json_encoded_diagnostic_strings(self):
        embedded = json.dumps({"credential": {"value": "SYNTHETIC_EMBEDDED"}, "status": "Failed"})
        result = CommandResult(1, "", json.dumps({"message": "response: " + embedded}))
        for include_identifiers in (False, True):
            with self.subTest(include_identifiers=include_identifiers):
                diagnostics = sanitize_streams(result, include_identifiers=include_identifiers)
                message = json.loads(diagnostics.removeprefix("stderr: "))["message"]
                self.assertEqual(
                    json.loads(message.removeprefix("response: ")),
                    {"credential": "[REDACTED]", "status": "Failed"},
                )

    def test_redacts_secret_when_its_value_boundary_is_unknown(self):
        for field, value in (
            ("adminPassword=", '{"value": "SYNTHETIC_TRUNCATED"'),
            ("adminPassword=", '"first SYNTHETIC_DOUBLE_QUOTED'),
            ("adminPassword=", "'first SYNTHETIC_SINGLE_QUOTED"),
            ("Authorization: ", '\n  "first\nSYNTHETIC_HEADER'),
            ("privateKey: ", "|\n  first\n  SYNTHETIC_LITERAL"),
            ("privateKey: ", ">2- # diagnostic\n  first\n  SYNTHETIC_FOLDED"),
        ):
            for include_identifiers in (False, True):
                with self.subTest(field=field, include_identifiers=include_identifiers):
                    result = CommandResult(1, "", f"ERROR: {field}{value}")
                    self.assertEqual(
                        sanitize_streams(result, include_identifiers=include_identifiers),
                        f"stderr: ERROR: {field}[REDACTED]",
                    )

    def test_redacts_secret_collections_and_key_variants_in_both_identifier_modes(self):
        result = CommandResult(1, json.dumps({
            "secrets": [{"value": "SYNTHETIC_COLLECTION"}],
            "keys": [{"keyName": "key1", "permissions": "Full", "value": "SYNTHETIC_STORAGE_KEY"}],
            "privateKey": "SYNTHETIC_PRIVATE_KEY",
            "primaryKey": {"value": "SYNTHETIC_PRIMARY_KEY"},
        }), "secondary_key=SYNTHETIC_SECONDARY_KEY; key=SYNTHETIC_KEY")
        for include_identifiers in (False, True):
            with self.subTest(include_identifiers=include_identifiers):
                diagnostics = sanitize_streams(result, include_identifiers=include_identifiers)
                self.assertNotIn("SYNTHETIC_", diagnostics)
                self.assertIn("secondary_key=[REDACTED]", diagnostics)
                self.assertIn('"keys": "[REDACTED]"', diagnostics)

    def test_redacts_multiword_unquoted_secret_scalars_in_both_identifier_modes(self):
        for diagnostic, expected in (
            ("password: first SYNTHETIC_SECRET_TAIL", "password: [REDACTED]"),
            ("password: first;SYNTHETIC_SECRET_TAIL", "password: [REDACTED]"),
            ("Password=first SYNTHETIC_SECRET_TAIL;Encrypt=True", "Password=[REDACTED]"),
            ("adminPassword=first;part=SYNTHETIC_SECRET_TAIL", "adminPassword=[REDACTED]"),
            ("adminPassword=[1];part=SYNTHETIC_SECRET_TAIL", "adminPassword=[REDACTED]"),
        ):
            for include_identifiers in (False, True):
                with self.subTest(diagnostic=diagnostic, include_identifiers=include_identifiers):
                    result = CommandResult(1, "", diagnostic)
                    self.assertEqual(
                        sanitize_streams(result, include_identifiers=include_identifiers),
                        "stderr: " + expected,
                    )

    def test_redacts_connection_string_fields_and_text_password_aliases(self):
        result = CommandResult(
            1,
            json.dumps({"connectionString": "Server=example.test;Pwd=SYNTHETIC_PASSWORD;Encrypt=True"}),
            'Server=example.test;Pwd="SYNTHETIC_PASSWORD";Encrypt=True\n'
            "Connection String=Server=example.test;Pwd=SYNTHETIC_PASSWORD;Encrypt=True",
        )
        for include_identifiers in (False, True):
            with self.subTest(include_identifiers=include_identifiers):
                stderr, connection, stdout = sanitize_streams(
                    result, include_identifiers=include_identifiers,
                ).splitlines()
                self.assertEqual(stderr, "stderr: Server=example.test;Pwd=[REDACTED];Encrypt=True")
                self.assertEqual(connection, "Connection String=[REDACTED]")
                self.assertEqual(json.loads(stdout.removeprefix("stdout: ")), {"connectionString": "[REDACTED]"})

    def test_redacts_app_service_publishing_profile_passwords_in_both_identifier_modes(self):
        result = CommandResult(
            1, '[{"publishMethod":"MSDeploy","userPWD":"SYNTHETIC_JSON_PASSWORD"}]',
            '<publishProfile userPWD="SYNTHETIC_XML_PASSWORD&amp;" publishMethod="MSDeploy" />',
        )
        for include_identifiers in (False, True):
            with self.subTest(include_identifiers=include_identifiers):
                stderr, stdout = sanitize_streams(result, include_identifiers=include_identifiers).splitlines()
                self.assertEqual(stderr, 'stderr: <publishProfile userPWD=[REDACTED] publishMethod="MSDeploy" />')
                self.assertEqual(json.loads(stdout.removeprefix("stdout: ")), [
                    {"publishMethod": "MSDeploy", "userPWD": "[REDACTED]"},
                ])

    def test_redacts_doubled_quotes_without_leaving_a_secret_suffix(self):
        for value, suffix in (
            ("'first''SYNTHETIC_TAIL';Encrypt=True", ";Encrypt=True"),
            ('"first""SYNTHETIC_TAIL";Encrypt=True', ";Encrypt=True"),
            (r"'first\''SYNTHETIC_TAIL';Encrypt=True", ";Encrypt=True"),
            ("'first''SYNTHETIC_TAIL", ""),
        ):
            for include_identifiers in (False, True):
                with self.subTest(value=value, include_identifiers=include_identifiers):
                    result = CommandResult(1, "", "Password=" + value)
                    self.assertEqual(
                        sanitize_streams(result, include_identifiers=include_identifiers),
                        "stderr: Password=[REDACTED]" + suffix,
                    )

    def test_strips_terminal_styling_before_redacting_secret_fields(self):
        styled = "\x1b[31mPass\x1b[0mword=SYNTHETIC_ANSI_CREDENTIAL"
        result = CommandResult(1, styled, json.dumps({
            "detail": styled,
            "Pass\x1b[38:2::255:0:0mword": "SYNTHETIC_ANSI_KEY_VALUE",
            "ordinary": "\x1b]8;;https://example.test\x1b\\label\x1b]8;;\x1b\\",
        }))
        for include_identifiers in (False, True):
            with self.subTest(include_identifiers=include_identifiers):
                stderr, stdout = sanitize_streams(result, include_identifiers=include_identifiers).splitlines()
                self.assertEqual(stdout, "stdout: Password=[REDACTED]")
                structured = json.loads(stderr.removeprefix("stderr: "))
                self.assertEqual(structured["detail"], "Password=[REDACTED]")
                self.assertEqual(structured["Pass\x1b[38:2::255:0:0mword"], "[REDACTED]")
                self.assertEqual(structured["ordinary"], "label")

    def test_redacts_kubeconfig_client_keys_in_raw_and_encoded_diagnostics(self):
        raw = "users:\n- name: context-user\n  user:\n    client-key-data: SYNTHETIC_KUBECONFIG_KEY"
        encoded = json.dumps({"users": [{"user": {"client-key-data": "SYNTHETIC_JSON_KEY"}}]})
        result = CommandResult(1, raw, json.dumps({"message": encoded}))
        for include_identifiers in (False, True):
            with self.subTest(include_identifiers=include_identifiers):
                diagnostics = sanitize_streams(result, include_identifiers=include_identifiers)
                self.assertNotIn("SYNTHETIC_", diagnostics)
                self.assertIn("client-key-data: [REDACTED]", diagnostics)
                message = json.loads(diagnostics.splitlines()[0].removeprefix("stderr: "))["message"]
                self.assertEqual(
                    json.loads(message), {"users": [{"user": {"client-key-data": "[REDACTED]"}}]},
                )

    def test_ambiguous_json_does_not_render_a_secret_named_settings_value(self):
        raw = '{"name":"CLIENT_SECRET","value":"SYNTHETIC_DUPLICATE_KEY","name":"MODE"}'
        result = CommandResult(1, raw, json.dumps({"message": raw}))
        for include_identifiers in (False, True):
            with self.subTest(include_identifiers=include_identifiers):
                stderr, stdout = sanitize_streams(result, include_identifiers=include_identifiers).splitlines()
                self.assertEqual(json.loads(stderr.removeprefix("stderr: ")), {"message": "[REDACTED]"})
                self.assertEqual(stdout, "stdout: [REDACTED]")

    def test_suppresses_malformed_structured_diagnostics_in_both_identifier_modes(self):
        for raw in (
            'ERROR: {"sensitive": true, "value": "SYNTHETIC_SENSITIVE"',
            'ERROR: [1, {"name":"API_KEY","value":"SYNTHETIC_KEY"}',
        ):
            result = CommandResult(1, raw, json.dumps({"message": raw}))
            for include_identifiers in (False, True):
                with self.subTest(raw=raw, include_identifiers=include_identifiers):
                    stderr, stdout = sanitize_streams(result, include_identifiers=include_identifiers).splitlines()
                    self.assertEqual(stdout, "stdout: [REDACTED]")
                    self.assertEqual(json.loads(stderr.removeprefix("stderr: ")), {"message": "[REDACTED]"})

    def test_redacts_encryption_key_fields_without_hiding_key_references(self):
        result = CommandResult(
            1, '{"encryptionKey":"SYNTHETIC_KEY","encryptionKeyId":"key-reference","partitionKey":"partition"}',
            "[INFO] encryption_key: SYNTHETIC_KEY",
        )
        for include_identifiers in (False, True):
            with self.subTest(include_identifiers=include_identifiers):
                stderr, stdout = sanitize_streams(result, include_identifiers=include_identifiers).splitlines()
                self.assertEqual(stderr, "stderr: [INFO] encryption_key: [REDACTED]")
                self.assertEqual(json.loads(stdout.removeprefix("stdout: ")), {
                    "encryptionKey": "[REDACTED]",
                    "encryptionKeyId": "key-reference",
                    "partitionKey": "partition",
                })

    def test_redacts_storage_key_records_without_a_key_collection_field(self):
        record = {"keyName": "key1", "permissions": "Full", "value": "SYNTHETIC_STORAGE_KEY"}
        safe = {**record, "value": "[REDACTED]"}
        for payload, expected in ((record, safe), ([record], [safe])):
            for include_identifiers in (False, True):
                with self.subTest(payload=payload, include_identifiers=include_identifiers):
                    result = CommandResult(1, "", json.dumps(payload))
                    diagnostic = sanitize_streams(result, include_identifiers=include_identifiers)
                    self.assertEqual(json.loads(diagnostic.removeprefix("stderr: ")), expected)

    def test_redacts_cosmos_master_keys_in_both_identifier_modes(self):
        response = dict.fromkeys((
            "primaryMasterKey", "secondaryMasterKey", "primaryReadonlyMasterKey", "secondaryReadonlyMasterKey",
        ), "SYNTHETIC_COSMOS_KEY")
        result = CommandResult(1, "", json.dumps(response))
        for include_identifiers in (False, True):
            with self.subTest(include_identifiers=include_identifiers):
                diagnostic = sanitize_streams(result, include_identifiers=include_identifiers)
                self.assertEqual(
                    json.loads(diagnostic.removeprefix("stderr: ")), dict.fromkeys(response, "[REDACTED]"),
                )

    def test_redacts_functions_host_key_maps_in_both_identifier_modes(self):
        response = {
            "functionKeys": {"default": "SYNTHETIC_FUNCTION_KEY"},
            "masterKey": "SYNTHETIC_MASTER_KEY",
            "systemKeys": {"service": "SYNTHETIC_SYSTEM_KEY"},
        }
        result = CommandResult(1, "", json.dumps({**response, "status": "failed"}))
        for include_identifiers in (False, True):
            with self.subTest(include_identifiers=include_identifiers):
                diagnostic = sanitize_streams(result, include_identifiers=include_identifiers)
                self.assertEqual(
                    json.loads(diagnostic.removeprefix("stderr: ")),
                    {**dict.fromkeys(response, "[REDACTED]"), "status": "failed"},
                )

    def test_redacts_function_http_keys_without_hiding_error_codes(self):
        url = "https://function.example.test/api/run?code=SYNTHETIC_QUERY%3D&mode=check"
        nested_url = "https://function.example.test/api/run?mode=check&amp;c%6Fde=SYNTHETIC_ENCODED#details"
        result = CommandResult(
            1,
            f"GET {url}\nX-FUNCTIONS-KEY: SYNTHETIC_HEADER",
            json.dumps({
                "headers": {"X-Functions-Key": "SYNTHETIC_JSON_HEADER"},
                "url": nested_url,
                "code": "SkuNotAvailable",
                "detail": "code=ordinary",
            }),
        )
        for include_identifiers in (False, True):
            with self.subTest(include_identifiers=include_identifiers):
                stderr, stdout, header = sanitize_streams(
                    result, include_identifiers=include_identifiers,
                ).splitlines()
                self.assertEqual(stdout, "stdout: GET https://function.example.test/api/run?code=[REDACTED]&mode=check")
                self.assertEqual(header, "X-FUNCTIONS-KEY: [REDACTED]")
                self.assertEqual(json.loads(stderr.removeprefix("stderr: ")), {
                    "headers": {"X-Functions-Key": "[REDACTED]"},
                    "url": "https://function.example.test/api/run?mode=check&amp;c%6Fde=[REDACTED]#details",
                    "code": "SkuNotAvailable",
                    "detail": "code=ordinary",
                })

    def test_redacts_complete_and_truncated_private_key_blocks(self):
        certificate = "-----BEGIN CERTIFICATE-----\nSYNTHETIC_PUBLIC_CERTIFICATE\n-----END CERTIFICATE-----"
        for label, suffix in (("PRIVATE KEY", "\nrequest failed"), ("OPENSSH PRIVATE KEY", "")):
            raw = f"-----BEGIN {label}-----\nSYNTHETIC_PRIVATE_KEY_DATA"
            if suffix:
                raw += f"\n-----END {label}-----{suffix}"
            result = CommandResult(1, raw, json.dumps({"debug": raw, "certificate": certificate}))
            for include_identifiers in (False, True):
                with self.subTest(label=label, include_identifiers=include_identifiers):
                    stderr, stdout = sanitize_streams(
                        result, include_identifiers=include_identifiers,
                    ).split("\nstdout: ", 1)
                    self.assertEqual(stdout, "[REDACTED]" + suffix)
                    self.assertEqual(json.loads(stderr.removeprefix("stderr: ")), {
                        "debug": "[REDACTED]" + suffix, "certificate": certificate,
                    })

    def test_redacts_key_vault_secret_bundles_in_both_identifier_modes(self):
        identifier = "https://synthetic-vault.example.test/secrets/synthetic-name/synthetic-version"
        result = CommandResult(1, "", json.dumps({
            "bundle": {"id": identifier, "value": "SYNTHETIC_VAULT_SECRET", "attributes": {"enabled": True}},
            "ordinary": {"id": "https://example.test/items/public", "value": "public-value"},
        }))
        for include_identifiers in (False, True):
            with self.subTest(include_identifiers=include_identifiers):
                diagnostic = sanitize_streams(result, include_identifiers=include_identifiers)
                output = json.loads(diagnostic.removeprefix("stderr: "))
                self.assertEqual(output["bundle"], {
                    "id": identifier if include_identifiers else "[REDACTED]",
                    "value": "[REDACTED]",
                    "attributes": {"enabled": True},
                })
                self.assertEqual(output["ordinary"]["value"], "public-value")

    def test_redacts_secret_named_settings_in_raw_and_encoded_diagnostics(self):
        settings = [
            {"name": "CLIENT_SECRET", "value": "SYNTHETIC_CLIENT_SECRET"},
            {"name": "Api-Key", "value": {"current": "SYNTHETIC_API_KEY"}},
            {"name": "AZURE_OPENAI_KEY", "value": "SYNTHETIC_SERVICE_KEY"},
            {"name": "LOG_LEVEL", "value": "info"},
        ]
        raw = json.dumps(settings, indent=2)
        result = CommandResult(1, raw, json.dumps({"message": raw}))
        for include_identifiers in (False, True):
            with self.subTest(include_identifiers=include_identifiers):
                stderr, stdout = sanitize_streams(result, include_identifiers=include_identifiers).splitlines()
                expected = [
                    {"name": setting["name"] if include_identifiers else "[REDACTED]", "value": value}
                    for setting, value in zip(settings, ("[REDACTED]", "[REDACTED]", "[REDACTED]", "info"))
                ]
                self.assertEqual(json.loads(stdout.removeprefix("stdout: ")), expected)
                self.assertEqual(json.loads(json.loads(stderr.removeprefix("stderr: "))["message"]), expected)

    def test_suppresses_yaml_name_value_records_in_raw_and_encoded_diagnostics(self):
        for raw in (
            "- name: CLIENT_SECRET\n  value: SYNTHETIC_SECRET",
            '- value: "SYNTHETIC_SECRET"\n  "name": AZURE_OPENAI_KEY',
            "{name: API_KEY, value: SYNTHETIC_SECRET}",
        ):
            result = CommandResult(1, raw, json.dumps({"message": raw}))
            for include_identifiers in (False, True):
                with self.subTest(raw=raw, include_identifiers=include_identifiers):
                    stderr, stdout = sanitize_streams(
                        result, include_identifiers=include_identifiers,
                    ).split("\nstdout: ", 1)
                    self.assertEqual(stdout, "[REDACTED]")
                    self.assertEqual(json.loads(stderr.removeprefix("stderr: ")), {"message": "[REDACTED]"})

    def test_redacts_space_separated_secret_switches_in_both_identifier_modes(self):
        prefix = "ERROR: unrecognized arguments: "
        for arguments, expected in (
            ("--admin-password SYNTHETIC_PASSWORD SYNTHETIC_TAIL --location example",
             "--admin-password [REDACTED]"),
            ('--client-secret "SYNTHETIC_SECRET with spaces" --location example',
             "--client-secret [REDACTED] --location example"),
            ("--key=SYNTHETIC_KEY --location example", "--key=[REDACTED]"),
            ("--admin-password --client-secret SYNTHETIC_SECRET", "--admin-password [REDACTED]"),
        ):
            for include_identifiers in (False, True):
                with self.subTest(arguments=arguments, include_identifiers=include_identifiers):
                    result = CommandResult(1, "", prefix + arguments)
                    self.assertEqual(
                        sanitize_streams(result, include_identifiers=include_identifiers),
                        "stderr: " + prefix + expected,
                    )

    def test_redacts_terraform_output_by_sensitivity_not_name(self):
        result = CommandResult(1, "", json.dumps({
            "db_uri": {"sensitive": True, "value": {"uri": "SYNTHETIC_PRIVATE_URI"}},
            "region": {"sensitive": False, "value": "example-region"},
        }))
        for include_identifiers in (False, True):
            with self.subTest(include_identifiers=include_identifiers):
                output = sanitize_streams(result, include_identifiers=include_identifiers)
                self.assertEqual(json.loads(output.removeprefix("stderr: ")), {
                    "db_uri": {"sensitive": True, "value": "[REDACTED]"},
                    "region": {"sensitive": False, "value": "example-region"},
                })

    def test_identifier_opt_in_applies_inside_json_encoded_diagnostics(self):
        embedded = json.dumps({"name": "private-vm", "diagnostic": "Resource group 'private-rg' missing.",
                              "adminPassword": "SYNTHETIC_EMBEDDED_PASSWORD"})
        result = CommandResult(1, "", json.dumps({"message": embedded}))
        for include_identifiers in (False, True):
            with self.subTest(include_identifiers=include_identifiers):
                output = sanitize_streams(result, include_identifiers=include_identifiers)
                decoded = json.loads(json.loads(output.removeprefix("stderr: "))["message"])
                self.assertEqual(decoded["name"], "private-vm" if include_identifiers else "[REDACTED]")
                self.assertEqual(
                    decoded["diagnostic"],
                    "Resource group 'private-rg' missing." if include_identifiers
                    else "Resource group [REDACTED] missing.",
                )
                self.assertEqual(decoded["adminPassword"], "[REDACTED]")

    def test_redacts_resource_names_in_prose_unless_identifiers_are_enabled(self):
        arm_diagnostic = (
            'Error: creating Linux Virtual Machine (Name "azurerm-private-vm" / Resource Group "private-rg"): '
            'unexpected status 409 with error: SkuNotAvailable: Not available.'
        )
        result = CommandResult(
            1, 'Resource "private-vm" does not exist.\n' + arm_diagnostic,
            "Resource group 'private-rg' could not be found.",
        )
        redacted = sanitize_streams(result)
        self.assertIn("Resource group [REDACTED] could not be found.", redacted)
        self.assertNotIn("private-vm", redacted)
        disclosed = sanitize_streams(result, include_identifiers=True)
        self.assertIn("private-rg", disclosed)
        self.assertIn("private-vm", disclosed)
        self.assertIn(arm_diagnostic, disclosed)

    def test_redacts_identifier_switches_including_short_aliases_in_diagnostics(self):
        prefix = "ERROR: unrecognized arguments: "
        for arguments, expected in (
            ("--name private-vm --resource-group private-rg", "--name [REDACTED]"),
            ('-n "private-vm" -g "private-rg" --location example',
             "-n [REDACTED] -g [REDACTED] --location example"),
            ('--subscription="private-subscription" --name="private-vm"',
             "--subscription=[REDACTED] --name=[REDACTED]"),
        ):
            with self.subTest(arguments=arguments):
                encoded = json.dumps({"message": prefix + arguments, "status": "Failed"})
                result = CommandResult(1, "", encoded)
                self.assertEqual(json.loads(sanitize_streams(result).removeprefix("stderr: ")), {
                    "message": prefix + expected, "status": "Failed",
                })
                included = sanitize_streams(result, include_identifiers=True)
                self.assertEqual(json.loads(included.removeprefix("stderr: ")), json.loads(encoded))

    def test_redacts_subscription_and_group_scopes_unless_identifiers_are_enabled(self):
        subscription = "/subscriptions/11111111-1111-4111-8111-111111111111"
        group = f"{subscription}/resourceGroups/private-rg"
        for scope in (subscription, group):
            with self.subTest(scope=scope):
                diagnostic = f'Scope "{scope}" was denied.'
                result = CommandResult(1, "", diagnostic)
                self.assertEqual(sanitize_streams(result), 'stderr: Scope "[REDACTED]" was denied.')
                self.assertEqual(sanitize_streams(result, include_identifiers=True), "stderr: " + diagnostic)

    def test_runs_rendered_regional_overrides_and_parameter_file_with_local_processes(self):
        selected_plan = plan()
        regional = render_command(
            [
                sys.executable,
                "-c",
                "import json,sys; print(json.dumps(sys.argv[1:]))",
                "zones={{zones}}",
                "zonesJson={{zones:json}}",
                "resourceGroup={{region.resourceGroup}}",
            ],
            selected_plan,
            candidate(()),
        )
        regional_result = run_command(regional)
        self.assertEqual(
            json.loads(regional_result.stdout),
            ["zones=", "zonesJson=[]", "resourceGroup=explicit-rg"],
        )

        with tempfile.TemporaryDirectory() as directory:
            params_path = Path(directory) / "azcap.parameters.json"
            params_path.write_text('{"location":"region-a","zones":[]}', encoding="utf-8")
            params_plan = {
                **selected_plan,
                "outputs": {"paramsFile": str(params_path)},
            }
            file_command = render_command(
                [
                    sys.executable,
                    "-c",
                    "import pathlib,sys; print(pathlib.Path(sys.argv[1]).read_text())",
                    "{{paramsFile}}",
                ],
                params_plan,
                candidate(()),
                params_file_mode=True,
            )
            file_result = run_command(file_command)

        self.assertEqual(file_result.returncode, 0)
        self.assertEqual(file_result.stdout, '{"location":"region-a","zones":[]}\n')

    def test_missing_executable_and_missing_command_fail_explicitly(self):
        with self.assertRaisesRegex(CommandExecutionError, "Could not start"):
            run_command(["azcap-command-that-does-not-exist"])
        with self.assertRaisesRegex(CommandRenderError, "command is required"):
            run_command([])
        with self.assertRaisesRegex(CommandRenderError, "command is required"):
            run_command(["--"])


if __name__ == "__main__":
    unittest.main()
