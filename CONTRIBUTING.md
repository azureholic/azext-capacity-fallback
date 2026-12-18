# Contributing to capacity-fallback

Thank you for helping improve this project. Documentation fixes, bug reports,
test improvements, and focused implementation contributions are welcome.
Keep discussions respectful, constructive, and inclusive.

## Before you start

The core pre-flight and deployment workflows, offline explain command, and
thin integrations are implemented, with CI and offline CLI contract checks.
The extension remains unreleased. Live Reader-only sandbox validation and
decision-log schema alignment (D03) are still outstanding, along with release
preparation. Offline checks do not establish live acceptance or freeze the
provisional decision-log contract. See the [current limitations](README.md#safety-and-current-limitations)
and [decision gates](docs/implementation-plan/plan.md#decision-gates-and-specification-gaps).

Read:

- The [README](README.md) for project status and scope.
- The [specification](docs/capacity-fallback-spec.md) for requirements,
  acceptance criteria, milestones, and unresolved policy questions.
- The [implementation plan](docs/implementation-plan/plan.md) for task
  dependencies and decision gates.
- The [human task checklist](TODO.md) for outstanding merge review,
  sandbox acceptance, schema decisions, and release approvals.
- The [repository instructions](.github/copilot-instructions.md) and applicable
  [scoped instructions](.github/instructions/).

Search existing
[issues](https://github.com/azureholic/azext-capacity-fallback/issues) and
[pull requests](https://github.com/azureholic/azext-capacity-fallback/pulls) before
starting. Discuss substantial features or policy changes in an issue first.
Small corrections can go directly to a pull request. Open questions in the
specification require a maintainer decision, not an assumed default.

## Reporting bugs and requesting features

**For suspected vulnerabilities, use the [security policy](SECURITY.md), not a
public bug report.**

For ordinary bugs or documentation errors, include:

- A clear summary and the affected commit or release.
- Minimal reproduction steps, expected behavior, and observed behavior.
- Relevant OS, Python, and Azure CLI versions, if applicable.
- Redacted diagnostics or a small synthetic example.
- Related issues and the relevant specification section, if known.

For features, explain the use case, desired behavior, alternatives, and how the
change fits the project's scope. A proposal does not authorize implementation
of unresolved policy or changes to Azure resources.

Never publish credentials, tokens, customer data, or identifying subscription,
tenant, or resource details. Use public Microsoft Learn documentation and public
Azure APIs to establish Azure behavior; do not contribute confidential material.

## Development workflow

1. Fork the repository and create a topic branch from the default branch.
2. Select a small, unblocked task aligned with a specification milestone.
3. Keep changes focused and follow existing layout, naming, and formatting.
4. Add focused regression tests for changed behavior and update related docs.
5. Run the smallest applicable checks and include the results in your PR.
6. Submit a pull request and respond to review feedback.

The intended implementation is the native Python extension
`capacity-fallback`, package `azext_capacity_fallback`, command group
`az capacity-fallback`. Keep the engine independent of CLI imports, route Azure
access through the provider protocol, and keep integrations thin. Do not add a
PowerShell runtime, a standalone application stack, or a different test runner.

### Set up azdev and build the development wheel

Activate an isolated Python 3.11-3.14 environment, install the pinned
development dependencies, and point azdev at a matching Azure CLI source
checkout:

```text
python -m pip install -r tests/requirements-azdev.txt
azdev setup --cli <azure-cli-source-path> --repo .
azdev style capacity-fallback
azdev linter capacity-fallback --rule-types params commands command_groups help_entries
azdev extension build capacity-fallback --dist-dir dist
```

The wheel is a local development build, not a release. To install it explicitly
into Azure CLI, use:

```text
az extension add --source dist/<wheel-filename>.whl --yes
```

Use temporary `AZURE_CONFIG_DIR` and `AZURE_EXTENSION_DIR` values for local CLI
checks so they do not depend on or alter the caller's CLI state. CI verifies
Azure CLI 2.94.1 with Python 3.11-3.14 on Linux, macOS, and Windows; Cloud Shell
and later Azure CLI core versions are not separately tested.

See the [extension development design](docs/capacity-fallback-spec.md#41-extension-development)
for azdev setup and the direct-wheel distribution contract. Build tools are not
needed for documentation changes.

### Validation

Run the fail-closed check runner from the repository root. In Bash:

```bash
AZCAP_OFFLINE_ONLY=1 python tests/run_checks.py
```

In PowerShell:

```powershell
$env:AZCAP_OFFLINE_ONLY = "1"
python tests\run_checks.py
```

This runs unit and isolated CLI contract tests, schema/resource and wheel
checks, azdev style/linter checks, and guarded `azdev test` playback. The full
run requires `azdev setup` as above. It invokes `azdev test capacity-fallback`
only after checking required scenario recordings. Use `--skip-azdev` for the
Python, schema, wheel, and CLI contract checks only. The runner blocks network
access, clears Azure/live-test environment variables, and refuses scenario
playback if a required recording is missing. Do not run `azdev test` directly
in ordinary CI or record missing scenarios.

Ordinary tests must use `MockProvider`, transport mocks, or explicitly guarded
playback. Live tests require separate opt-in and a designated sandbox
subscription. A contribution does not authorize deployments, billed probes,
cleanup, publication, or changes to caller login, cloud, defaults, or extension
index configuration.

For documentation-only changes, check accuracy and links; runtime tests are not
required unless the repository gains documentation-specific checks.

## Pull request checklist

- [ ] Describe the problem, change, and related issue or milestone.
- [ ] Identify applicable acceptance criteria and resolved decision gates.
- [ ] Keep changes focused; add regression tests for changed behavior.
- [ ] Preserve residency, deterministic ordering, explicit failure handling,
      output/exit contracts, privacy, and cleanup safeguards where affected.
- [ ] Update related documentation and preserve third-party notices.
- [ ] Include validation commands and results; state checks not run and why.
- [ ] Include no secrets, private data, live-test recordings, or generated
      deployment artifacts containing identifiers.

Maintainer review and applicable CI checks are required before merge. Keep
automated offline results clearly distinguished from any separately authorized
live validation.

## Licensing

Submit only material you have the right to contribute. Contributions are
licensed under this project's [MIT License](LICENSE); preserve applicable
third-party licenses and attribution. This independent project does not require
the Microsoft Contributor License Agreement or claim Microsoft's CLA-bot
integration.

## Guidance

This guide follows the issue, feature-proposal, and pull-request practices in
[Microsoft's open-source contribution template](https://github.com/microsoft/repo-templates/blob/main/projections/azure-samples/CONTRIBUTING.md),
adapted to this repository's ownership, license, and offline Azure CLI workflow.
