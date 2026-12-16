# capacity-fallback

A planned native Python Azure CLI extension for VM placement pre-flight checks
and deployment fallback across approved VM sizes, availability zones, and regions.

**Quota, access, and capacity are different:**

- **Quota:** whether the subscription has enough permitted vCPUs.
- **Access:** whether a VM size is offered to the subscription in a region or zone.
- **Capacity:** whether Azure can actually allocate the requested VMs.

**Pre-flight confirms access and quota only, not live free capacity. Capacity is
confirmed only by deployment or a capacity reservation.**

## Project status

Development wheel packaging, plan validation, and Azure CLI command registration
are in place. The capacity provider, placement checks, deployment fallback, and
integrations are **not implemented yet**, and there is no released wheel.

Start with the [specification](docs/capacity-fallback-spec.md) for requirements,
acceptance criteria, and open questions, then the
[implementation plan](docs/implementation-plan/plan.md) for tasks and dependencies.

## Planned capabilities

- Load schema-validated YAML or JSON capacity plans (`azcap/v1`) with ranked
  regions, VM sizes, zone requirements, and residency boundaries.
- Perform read-only access, vCPU quota, and zone-mapping checks using the caller's
  authenticated Azure CLI context and active cloud.
- Wrap a deployment command with deterministic, bounded fallback. The proposed
  default order tries other sizes, then zones, then regions.
- Write redacted, machine-readable decision logs (`azcap/decision/v1`) and
  placement parameters, with offline Markdown explanations.
- Provide thin adapters for Bicep, Terraform, Azure Developer CLI, GitHub Actions,
  and Azure DevOps rather than replacing those tools.

The extension name is `capacity-fallback`, its Python package is
`azext_capacity_fallback`, and its command group is `az capacity-fallback`.
The core will not require PowerShell or another Azure CLI extension.

## Intended command interface

These command names and help are available from an installed development wheel;
the underlying placement and reporting operations are still in development:

| Command | Intended purpose |
| --- | --- |
| `az capacity-fallback preflight` | Evaluate a plan and return the first viable placement. |
| `az capacity-fallback deploy` | Run a supplied deployment command with bounded fallback. |
| `az capacity-fallback explain` | Render a decision log as Markdown at an explicit destination. |

The plan supplies the candidate placements; see the
[plan format and examples](docs/capacity-fallback-spec.md#5-input-the-capacity-plan-azcapplanyaml).
Deployment commands must accept placement parameters. Region-specific
dependencies and overrides must be explicit, not guessed by the extension.
Normal CLI results will support `--output` and `--query`, with diagnostics kept
separate from structured stdout.

### Installation

There is no released wheel to install yet, and installation by extension name
is not available. The [contribution guide](CONTRIBUTING.md) explains how to
build the development scaffold. The direct installation route for a local
wheel is:

```text
az extension add --source <wheel-path-or-URL> --yes
```

Private or public extension-index publication is optional and separately
authorized. The development wheel declares Azure CLI core 2.94.1+ and Python
3.11+. CI verifies Azure CLI 2.94.1 with Python 3.11-3.14 on Linux, macOS, and
Windows. Cloud Shell is not separately exercised, and later Azure CLI core
versions are not yet in the automated matrix.

## Safety requirements

These are implementation requirements, not claims about delivered functionality:

- Normal pre-flight is read-only, needs only Reader access, and creates nothing.
- Fallback must never leave `residency.allowedRegions`.
- Policy, authentication, template, and unknown failures stop deployment attempts.
- Retries and backoff obey a global attempt budget.
- Cleanup defaults to leaving resources in place. Deletion requires explicit
  configuration and `--allow-cleanup`, is limited to resources created by the
  failed attempt, and must never delete resource groups.
- On-demand Capacity Reservation (ODCR) probes are off by default, require
  explicit opt-in and a cost warning, and can incur charges.
- Logs hash subscription IDs and redact other identifiers by default. Identifier
  opt-in never permits disclosure of credentials, tokens, or secrets.
- Quota increases and support requests are never submitted automatically.

Unresolved policy choices, including quota-failure defaults, remain listed in
the [specification's open questions](docs/capacity-fallback-spec.md#16-open-questions).

## Roadmap and contributing

The [implementation plan](docs/implementation-plan/plan.md) organizes work into:

1. Core skeleton, plan validation, MockProvider, offline CI, and wheel packaging.
2. Read-only pre-flight and placement/decision outputs.
3. Deployment runner, error classification, retries, and cleanup safeguards.
4. Thin integrations and examples.
5. Optional ODCR probes, explanations, and escalation drafts.
6. Hardening, sandbox validation, and release-wheel preparation.

Read the [contribution guide](CONTRIBUTING.md) and
[contributor instructions](.github/copilot-instructions.md) before making
changes. Keep work small and aligned with the specification; resolve applicable
decision gates before implementation. Report vulnerabilities through the
[security policy](SECURITY.md), not public bug reports.

CI runs Python `unittest`, azdev style/linter checks, guarded offline command
tests, schema checks, and isolated wheel/CLI contract checks. The contract test
verifies command help, wheel metadata and schema resources, and that installing
the extension does not replace `az account`. Provider-backed pre-flight,
deployment fallback, and integrations remain unimplemented; these checks do
not make Azure requests or claim live capacity. Missing recordings must fail
before network access. Live tests require explicit opt-in and a designated
sandbox subscription.

The [customization guide](.github/CUSTOMIZATIONS.md) documents the repository's Copilot
instructions, skills, agents, and third-party provenance.

## License

Licensed under the [MIT License](LICENSE).
Imported Awesome Copilot material retains its
[upstream MIT notice](.github/third-party/awesome-copilot.LICENSE).
