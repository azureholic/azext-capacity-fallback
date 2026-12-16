# Contributing to capacity-fallback

Thank you for helping improve this project. Documentation fixes, bug reports,
test improvements, and focused implementation contributions are welcome.
Keep discussions respectful, constructive, and inclusive.

## Before you start

This is currently a planning-only repository. The Python Azure CLI extension,
test harness, CI, and wheel are not implemented yet; do not treat planned
commands or unchecked tasks as delivered functionality.

Read:

- The [README](README.md) for project status and scope.
- The [specification](docs/capacity-fallback-spec.md) for requirements,
  acceptance criteria, milestones, and unresolved policy questions.
- The [implementation plan](docs/implementation-plan/plan.md) for task
  dependencies and decision gates.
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

The CLI/Python compatibility matrix and isolated azdev development setup will
be established in the core-skeleton milestone. See the
[extension development design](docs/capacity-fallback-spec.md#41-extension-development)
before scaffolding; setup examples are not prerequisites for editing docs.

### Validation

There are no runnable project test/build checks yet. Do not report a planned
test as passing or use an empty test run as evidence.

Once the relevant implementation and harness exist, use:

- Python `unittest` for focused engine/provider behavior tests.
- `azdev style capacity-fallback` and `azdev linter capacity-fallback`.
- Guarded offline azdev command tests that fail before network access if
  required recordings are absent. Do not run scenario tests unguarded or record
  missing scenarios.
- Plan/log schema validation and `azdev extension build capacity-fallback`,
  including isolated wheel installation and packaged-resource checks.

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

Maintainer review and applicable checks are required before merge. Until CI
exists, clearly distinguish manual documentation checks from future automated
validation.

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
