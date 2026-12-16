# Copilot customizations for azcap

These customizations support the native Python Azure CLI capacity pre-flight
and deployment fallback extension described in
[the specification](../docs/capacity-fallback-spec.md).
They were reassessed against draft v0.2 of the spec. They do not implement the
tool, install development dependencies, or authorize Azure deployments.

## Source and license

Imported from [Awesome Copilot](https://aka.ms/awesome-copilot), which resolves to
[`github/awesome-copilot`](https://github.com/github/awesome-copilot), pinned to
commit [`09282f29d6d8c7d54a4b503fb9aa02b606f49cf4`](https://github.com/github/awesome-copilot/tree/09282f29d6d8c7d54a4b503fb9aa02b606f49cf4).
The 24 upstream files (19 original imports plus 5 added for the Python-extension
refresh) were checked against that commit's Git blob hashes before local
adaptations. The upstream MIT notice is retained in
[third-party/awesome-copilot.LICENSE](third-party/awesome-copilot.LICENSE);
it covers the imported material, not a licensing decision for the azcap project.

## Instructions

[copilot-instructions.md](copilot-instructions.md) contains the repository-wide
guardrails derived from specification section 15, using the actual spec path.
The following scoped files come from the upstream `instructions/` directory;
their local scope was revised for the native Python extension:

| File | Applies to | Why selected / local changes |
| --- | --- | --- |
| [PowerShell](instructions/powershell.instructions.md) | Optional caller-facing PowerShell adapters only | Retains portable PowerShell/Pester 5 guidance only for adapters; the extension core uses Python and azdev. Also fixes a misleading switch example, uses a portable username lookup, and removes the Windows-only Active Directory example. |
| [Bicep](instructions/bicep-code-best-practices.instructions.md) | Bicep templates and parameter files | Thin Bicep adapter/examples; adds placement parameter and regional-zone requirements. |
| [Terraform for Azure](instructions/generate-modern-terraform-code-for-azure.instructions.md) | Terraform, variable JSON, and test files | Thin Terraform adapter/examples; extends file matching and adds placement, state/privacy, and pre-flight-only data-source constraints. |
| [Azure DevOps pipelines](instructions/azure-devops-pipelines.instructions.md) | Azure Pipelines and step templates | Includes both template paths mentioned by the spec; adds explicit extension version, Python/azdev offline-test and MockProvider guidance, and removes the unrelated .NET deployment example. |
| [QA engineering](instructions/qa-engineering-best-practices.instructions.md) | Python tests under `tests/` and the extension's `tests/` tree | Narrows upstream's global scope to unittest/azdev tests; replaces web/UI/load-testing and percentage prescriptions with CLI, residency, budgets, redaction, wheel resources, and fail-closed offline checks. |

[Python CLI extension instructions](instructions/python-cli-extension.instructions.md)
are locally authored from the revised spec, not imported upstream material.
They cover command registration, provider isolation, packaged resources,
structured stdout/exit codes, and fail-closed offline tests.

## Skills

Complete upstream skill folders are installed under [skills/](skills/), including
their reference files and the azd manifest example. Copilot can discover them by
their descriptions; explicitly mention a skill name when useful.

| Skill | When useful | Local changes |
| --- | --- | --- |
| [microsoft-docs](skills/microsoft-docs/SKILL.md) | Verify public Azure API behavior, allocation errors, quotas, zone mappings, and ODCR documentation | Narrows research to public Learn guidance; removes unrelated product/Context7 guidance and package-installing fallbacks. |
| [microsoft-code-reference](skills/microsoft-code-reference/SKILL.md) | Verify Python CLI-core/SDK signatures, compatibility, and official command-loader examples | Adds in-process provider/privacy constraints, permits the spec's official CLI authoring links for internals, and replaces package-installing research fallbacks with direct public references. |
| [test-gap-audit](skills/test-gap-audit/SKILL.md) | Review requested regression/acceptance coverage once implementation exists | Adds unittest/azdev/offline boundaries, distinguishes planned from actual evidence, and preserves governing repo instructions. Includes the unchanged read-only [coverage mapper](skills/test-gap-audit/scripts/coverage_map.py); heuristic matches are not proof, especially for CLI entry points. |
| [azure-developer-cli](skills/azure-developer-cli/SKILL.md) | Implement the example azd preprovision hook and placement handoff | None; follow repository scope rather than scaffolding an application. |
| [github-actions-hardening](skills/github-actions-hardening/SKILL.md) | Author/review the composite action and CI, including OIDC boundaries and safe outputs | None; review guidance does not authorize running workflows or cloud changes. |

Microsoft Learn MCP tools are recommended for `microsoft-docs`. If unavailable,
use public Learn pages directly and report unavailable evidence. No MCP server,
extension, CLI, or package is installed or configured by this import. Commands
shown inside skills are guidance for later tasks, not executed setup steps.

## Agents

Select an agent from the chat agent picker:

| Agent | Source / fit | Local changes |
| --- | --- | --- |
| [DevOps Expert](agents/devops-expert.agent.md) | Upstream `agents/devops-expert.agent.md`; bounded milestone implementation across the extension and adapters | Built-in VS Code tool sets, native Python/unittest/azdev workflow, provider/safety boundaries, and relevant skill routing. |
| [GitHub Actions Expert](agents/github-actions-expert.agent.md) | Upstream `agents/github-actions-expert.agent.md`; offline CI, wheel verification, composite-action delivery | Removes mandatory GitHub MCP access, adds spec-first offline/MockProvider constraints and caller-owned OIDC, narrows unrelated cloud/container setup, and prohibits incidental publication/settings changes. |

Neither agent has a model override or depends on a particular Azure/GitHub MCP
installation. Choose the general DevOps agent for extension work; the Actions
agent is specialized for CI/adapters, not a Python MCP-server implementation.

## Deliberate exclusions

- `powershell-pester-6.instructions.md` and the Pester migration skills:
  the core is Python; any optional PowerShell adapter tests stay on Pester 5.
- `azure-deployment-preflight`: validates Bicep/what-if and deployment RBAC,
  not azcap's tool-agnostic, Reader-only SKU/quota checks. What-if does not
  prove allocatable VM capacity.
- General application scaffolding, broad Azure deployment automation, and
  non-VM service skills: outside the v1 scope.
- The broad Terraform/Azure instruction set: brings unrelated directives
  and cross-file dependencies; the smaller modern-Azure-Terraform guidance
  was selected instead.
- `python-pypi-package-builder`: generic PyPI publishing, backend/layout changes,
  standalone click/typer entry points, pytest/tool-stack defaults, and scaffold
  automation conflict with the specified azdev extension contract. Wheel
  packaging remains covered by the local Python-extension instructions and
  official authoring references in the spec.
- Python MCP-server agents/instructions: an MCP server is not an Azure CLI
  extension. A Python filename alone does not make those customizations relevant.
- `pytest-coverage`: the core uses unittest/azdev and behavior-based acceptance
  checks, not a new runner or percentage gate.

## Updating imports

Compare each selected upstream file against the pinned commit before updating.
Review the diff, retain the MIT notice and complete skill reference trees,
reapply the local changes listed above, and update this provenance record.
Do not overwrite the specification or relax residency, privacy, cleanup,
Reader-only pre-flight, native Python extension boundaries, or offline-test
constraints during an update.
