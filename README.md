# capacity-fallback

`capacity-fallback` is a native Python Azure CLI extension for checking
subscription access and VM quota before deployment, then running a supplied
deployment command with bounded placement fallback. It is under active
development: the core pre-flight and deployment workflows are implemented, but
the extension has not been released or published in an Azure CLI extension
index.

> **Pre-flight does not prove live capacity.** It checks SKU access, vCPU
> quota, and zone feasibility. Only a successful deployment or an explicitly
> authorized capacity reservation proves allocation capacity.

## What is implemented

- `az capacity-fallback preflight` validates a YAML or JSON `azcap/v1` plan,
  checks VM SKU availability, family and regional vCPU quota, and
  subscription-specific zone mappings. It returns the first viable placement
  and can write parameter files and a redacted decision log.
- `az capacity-fallback deploy` wraps a caller-supplied command after `--`.
  It passes arguments without shell evaluation, uses deterministic candidates,
  enforces residency and attempt limits, classifies failures, and stops rather
  than falling back on policy, authentication, template, or unknown errors.
- `az capacity-fallback explain` validates a decision log offline and writes a
  redacted Markdown report to an explicit destination.
- `deploy --emit-request-draft` can write a local, human-reviewed draft for
  quota-blocked or exhausted runs. It is opt-in, never files a support request,
  and redacts identifiers by default.
- The GitHub composite action installs an explicitly selected local wheel,
  runs preflight or deploy, and exposes `location`, `vmSize`, `zones` (JSON),
  and `outcome` outputs. Its deploy `command` input is a JSON argument array.
- The [Azure DevOps step template](templates/azdo/azcap-steps.yml) accepts the
  same local wheel, plan, mode, and command inputs; its named step exposes
  `location`, `vmSize`, `zones` (JSON), and `outcome` output variables such
  as `$(capacityFallback.location)` and `$(capacityFallback.outcome)`. Failed
  steps report the exit status without forwarding raw CLI diagnostics.
- Thin placement examples are available for
  [Bicep](examples/bicep/README.md), [Terraform](examples/terraform/README.md),
  and an [Azure Developer CLI preprovision hook](examples/azd/README.md).

The package is `azext_capacity_fallback`; the command group is
`az capacity-fallback`. Plans and decision logs use the `azcap/v1` and
`azcap/decision/v1` formats. See the [capacity plan specification](docs/capacity-fallback-spec.md#5-input-the-capacity-plan-azcapplanyaml)
for the complete plan shape and validation rules.

## Commands

```text
az capacity-fallback preflight --plan <plan.yaml> --output json

az capacity-fallback deploy --plan <plan.yaml> -- <deployment command and arguments>

az capacity-fallback explain --log <decision.json> --markdown-file <report.md>
```

`preflight` and `deploy` support Azure CLI's `--output` and `--query`.
`deploy` also supports `--params-file-mode`, `--skip-preflight`, and
`--include-identifiers`; request-draft output requires `--emit-request-draft`.
When pre-flight is skipped, residency is still enforced and zone mode `any`
cannot be used because it requires zone discovery.

| Exit code | Meaning |
| ---: | --- |
| 0 | Command completed successfully. |
| 2 | Invalid plan or command input. |
| 10 | Pre-flight found no candidate passing access, quota, and zone checks. |
| 11 | Deployment exhausted its eligible candidates. |
| 20 | A wrapped deployment failed with a non-fallback error. |
| 21 | A provider/API, CLI infrastructure, capacity-probe, or output I/O operation failed. |

Quota, access, and capacity are distinct. Quota failures may advance only to a
candidate in a different VM family or region; access and capacity failures
follow their configured candidate/retry rules. Unknown and non-capacity
failures stop the run. See [reason codes](docs/reason-codes.md) for diagnostic
meanings.

## Safety and current limitations

- All pre-flight Azure requests use the caller's authenticated in-process
  Azure CLI context and active cloud. Pre-flight is read-only and does not
  change login, subscription defaults, or cloud configuration.
- Fallback never selects a region outside `residency.allowedRegions`.
- Subscription, tenant, workload, and resource identifiers are redacted or
  hashed by default. `--include-identifiers` is an explicit opt-in and never
  permits secret disclosure. Wrapped deployment stdout and stderr are used
  for classification only: the CLI never echoes either stream, even with
  `--include-identifiers`. Failure diagnostics report the outcome, a known
  error code when available, and the child exit status or terminating signal.
  Use the decision log for per-attempt placement and failure classifications.
  A signal-terminated command stops the run, even if earlier output reports a
  retryable failure.
- Failed-attempt cleanup is not implemented; deployments leave resources in
  place. Only `onFailedAttempt: leave` is accepted; delete-mode plans fail
  validation.
- On-demand Capacity Reservation (ODCR) probes are not implemented. They are
  not part of pre-flight, and `odcr.probe: true` fails plan validation.
- The GitHub Action and Azure DevOps template require Azure CLI, Python, a
  compatible local wheel, and caller-managed authentication; neither changes
  the extension index or performs login. The Bicep, Terraform, and AZD
  examples demonstrate placement handoffs; the IaC examples do not provision
  a VM or other Azure resources.
- The decision-log format is provisional pending review. Sandbox validation,
  release readiness, and extension-index publication are outstanding.

No live Azure deployment, capacity reservation, cleanup, or release publication
is performed by ordinary tests or examples.

## Development and installation

The extension declares Azure CLI core 2.94.1 or later and Python 3.11 or later.
The CI matrix covers Python 3.11–3.14 on Linux, macOS (Intel), and Windows.
Cloud Shell and later Azure CLI core versions are not separately certified.

For development setup, focused tests, and wheel build instructions, see
[CONTRIBUTING.md](CONTRIBUTING.md). Install a built local wheel directly:

```text
az extension add --source <wheel-path-or-URL> --yes
```

There is no released wheel or extension-index entry yet. A private or public
index is an optional, separately authorized distribution route; this project
does not change the caller's extension index.

Maintainers can use the manual [Release wheel workflow](.github/workflows/release.yml)
to publish a tested wheel and checksum as GitHub Release assets. It defaults
to a prerelease and does not run on push or merge. See the
[release instructions](CONTRIBUTING.md#manually-publish-a-github-release-wheel)
for environment approval setup, version selection, and the direct installation
URL. Adding the workflow does not itself publish a release or close acceptance
gates.

## Project direction

The implementation follows the [specification](docs/capacity-fallback-spec.md)
and [task plan](docs/implementation-plan/plan.md): a native Azure CLI command
layer over a pure Python planning and fallback engine, with Azure access behind
`IAzureCapacityProvider`. Remaining work includes broader acceptance and
sandbox tests, and release preparation. Cleanup and
ODCR probes are deferred for v1; open decisions are tracked in the plan and
must not be silently treated as requirements.

For terminology and the v1 security boundaries, see
[Concepts](docs/concepts.md) and [FAQ](docs/faq.md).

Read [CONTRIBUTING.md](CONTRIBUTING.md) and
[repository instructions](.github/copilot-instructions.md) before contributing.
Report vulnerabilities through the [security policy](SECURITY.md), not public
bug reports. The [customization guide](.github/CUSTOMIZATIONS.md) records
repository-specific Copilot guidance and third-party provenance.

## License

Licensed under the [MIT License](LICENSE). Imported Awesome Copilot material
retains its [upstream MIT notice](.github/third-party/awesome-copilot.LICENSE).
