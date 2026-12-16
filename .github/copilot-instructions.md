# Copilot instructions for azcap

## Source of truth and scope

- Read [the specification](../docs/capacity-fallback-spec.md) before changing behavior.
  Follow its acceptance criteria and repository layout. Deliver small changes
  aligned with the milestones in section 14.
- This is a native Python Azure CLI extension, not a PowerShell module, Azure
  application, or IaC framework. Use extension name `capacity-fallback`, package
  `azext_capacity_fallback`, and command group `az capacity-fallback`.
  Keep Bicep, Terraform, azd, GitHub Actions, and Azure DevOps integrations thin.
- Open questions in section 16 remain open. Ask before resolving a policy or
  scope ambiguity; do not silently turn a proposed default into a requirement.
- Imported customizations are supporting guidance, not authority to change
  this specification or to provision resources. Their provenance and local
  adaptations are recorded in [the customization guide](CUSTOMIZATIONS.md).
- Use `microsoft-docs` for documented behavior, `microsoft-code-reference` for
  uncertain CLI-core/SDK APIs, and `test-gap-audit` for requested coverage
  reviews. Imported guidance must not replace unittest/azdev with a generic
  PyPI/pytest/MCP template or enable live scenario recording.

## Implementation conventions

- Use portable Python compatible with the declared Azure CLI/Python matrix,
  standard Python unittest, and azdev style/test/linter/build checks. Do not
  require PowerShell or another extension for the core.
- All Azure access goes through the Python `IAzureCapacityProvider` protocol.
  `AzCliProvider` uses the caller's authenticated in-process CLI context and
  active cloud; do not spawn nested `az rest`. The runner may execute a
  user-supplied deployment command, including an Azure CLI command.
- Keep CLI loader/arguments/help/formatting thin and the engine independent of
  CLI imports. Preserve process exit codes and `--output`/`--query`; diagnostics
  and captured child output must not corrupt structured stdout.
- Ship schemas/data inside the wheel and load them as package resources.
  Declare CLI compatibility in `azext_metadata.json`; never replace built-in
  commands, depend on other extensions, or override CLI-owned dependencies.
- Do not change caller login, cloud, defaults, or extension-index configuration.
  Reject conflicting explicit plan/global subscriptions rather than silently
  selecting a different target.
- Prefer pure core functions: input objects in, result objects out. Keep
  side effects in providers, the runner, and output writers.
- Do not hard-code regions, VM sizes, zones, error classification tables, or
  Azure endpoints in logic. Use the plan, documented data files, and active
  `az cloud` configuration. Derive vCPUs from SKU capabilities.
- Validate YAML and JSON plans against the shipped JSON Schema. Invalid
  input must fail explicitly, not produce a success-shaped default.

## Capacity and fallback safety

- Quota, access, and capacity are different. Normal pre-flight is read-only,
  requires only Reader, and confirms access and quota only. Only deployment
  or a capacity reservation proves capacity; do not claim live free capacity.
- Never select a region outside `residency.allowedRegions`. Preserve ranked,
  deterministic, config-driven candidate ordering. Add an ordering/residency
  regression test when changing candidate expansion or fallback.
- Discover unrestricted logical zones and subscription-specific physical
  mappings. Never assume a logical zone maps identically across subscriptions.
- Classify nested ARM errors and Terraform output using the data-driven
  table. Capacity, access, and quota failures have distinct retry/fallback
  rules. Policy, authentication, template, and unknown errors stop with exit
  20 and no further attempts.
- Respect the global attempt budget, per-candidate retries, and backoff.
  Cache SKU and usage responses per subscription/region for the run.
- Never silently clean up resources. The default is `leave`; deletion needs
  the configured cleanup mode and `--allow-cleanup`, and may target only
  resources created by that failed attempt. Never delete resource groups.
- ODCR probes are off by default, change Azure resources, and can incur
  charges. Require explicit opt-in and a cost warning; do not fold them into
  the Reader-only pre-flight path.
- Never request quota increases or file support requests automatically.
  Escalation output is a human-reviewed draft only.

## Privacy and references

- Use only public Microsoft Learn guidance and public Azure APIs to establish
  Azure behavior. Never copy internal/confidential material into any file,
  comment, log, or fixture.
- Verify documented behavior against current Learn pages, especially error
  classification and ODCR support. Cite the Learn URL when encoding it.
- Never log credentials, tokens, or secrets. By default hash subscription IDs
  and redact tenant IDs, customer names, and resource names, including in
  captured command output and fixtures. Identifier disclosure requires the
  explicit `--include-identifiers` opt-in; it never permits secret disclosure.
- Document every new reason code/error class and add a focused unit test.

## Validation and integrations

- Use mocked provider responses for routine validation. Live integration
  tests require explicit opt-in and a designated sandbox subscription.
- Cover deterministic ordering, residency, nested errors, non-capacity
  stopping, exit codes, schema-valid/redacted decision logs, API call budgets,
  and non-public-cloud endpoints when changing those behaviors.
- CI should run azdev style/linter, Python unit tests, guarded offline azdev
  command tests, schema validation, and isolated wheel install/resource checks.
  Missing scenario recordings must fail before network access, never trigger
  implicit live tests. Test adapters with `MockProvider`; do not provision
  Azure resources in ordinary pull-request checks.
- OIDC login is the caller's responsibility. Keep workflow permissions
  minimal, keep untrusted input out of generated scripts, and preserve
  machine-readable outputs (`location`, `vmSize`, `zones`, `outcome`).
- Terraform external data sources are pre-flight only: never run `apply`
  from a data source. Region changes must use explicit deployment parameters
  and configured overrides, not guessed resource groups or dependencies.
- Run the smallest relevant existing checks. Do not claim validation passed
  when tooling or implementation is missing, and do not deploy, probe,
  clean up, or configure cloud resources unless explicitly requested.
- Build/install a direct wheel before considering index distribution. A private
  index or public catalog entry is optional and separately authorized; do not
  claim `az extension add --name capacity-fallback` works before publication.
