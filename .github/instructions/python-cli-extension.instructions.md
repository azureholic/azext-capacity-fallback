---
description: 'Native Python Azure CLI extension conventions for capacity-fallback'
applyTo: '**/*.py,**/setup.cfg,**/pyproject.toml,**/azext_metadata.json'
---

# capacity-fallback Python extension

- Read the specification and repository-wide instructions before changing
  commands, output, or provider behavior.
- Follow the `azdev` extension layout under `src/capacity-fallback/` with
  package `azext_capacity_fallback`. Register `az capacity-fallback` commands,
  arguments, and help using Azure CLI conventions; do not wrap a PowerShell core.
- Keep typed pure engine functions separate from command handlers and provider
  I/O. Use the `IAzureCapacityProvider` protocol with `AzCliProvider` and
  `MockProvider`; only the real provider accesses Azure through the authenticated
  in-process CLI context. Do not spawn `az rest` for provider operations.
- Preserve the plan's explicit subscription and residency boundaries. Reject
  conflicts with an explicit global `--subscription`; never modify caller cloud,
  login, defaults, or extension-index configuration.
- Return structured results for Azure CLI formatting/query handling. Send only
  redacted diagnostics to diagnostic streams; do not print raw child output.
  Test exact CLI process exit codes, not only engine result objects.
- Preserve argument boundaries after `--` without implicit shell evaluation.
  Only the caller-supplied deployment command belongs in a subprocess.
- Package schemas/data and access them with package-resource APIs. Declare
  compatibility in `azext_metadata.json` and test installed wheels outside the
  source working directory. Do not depend on other extensions or override
  CLI-owned dependencies.
- Use Python unittest and azdev style/linter/test/build checks. Default to mocks;
  guard scenario playback so missing recordings fail without contacting Azure.
  Live environment variables must not bypass the repository's explicit opt-in.
- Keep the required quota/access/capacity distinctions, redaction, budget,
  cleanup ownership/opt-in, and billed-probe warnings intact.
