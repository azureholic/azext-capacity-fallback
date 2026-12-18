# Spec: Azure Capacity Pre-flight and Deployment Fallback (`az capacity-fallback`)

> **Audience:** GitHub Copilot (agent mode / coding agent) and human reviewers.
> **Status:** Draft v0.2 — 16 Dec 2026 — Owner: Remco Brosky
> **Revision:** Native Python Azure CLI extension replaces the proposed PowerShell module. `azcap` remains the plan/log format identifier; no standalone executable or PowerShell runtime is required.
> **Origin:** Implements two deploy-phase checkpoints from the partner capacity guidance: *"Build capacity checks into Bicep, Terraform or pipelines"* and *"Script the fallback: next VM size, then another zone, then another region … and log the option used."*
> **Public-safe:** This repo must only use public Microsoft Learn guidance and public Azure APIs. Do **not** copy text from internal/confidential documents into code, comments, docs or test fixtures.

---

## 1. Problem

Deployments fail for three different reasons that need different fixes:

| Problem | Meaning | Typical signal | Right reaction |
|---|---|---|---|
| **Quota** | Subscription not allowed enough vCPUs (family or regional total) | Quota error on deploy; usage + required > limit | Stop, report the shortfall (fallback to another family/region may help) |
| **Access** | VM size not offered to this subscription in that region/zone | `SkuNotAvailable`; `NotAvailableForSubscription` restriction in SKU list | Skip that size/zone/region; try next candidate |
| **Capacity** | Quota and access OK, but Azure cannot place the VMs right now | `AllocationFailed`, `ZonalAllocationFailed`, `OverconstrainedAllocationRequest`, `OverconstrainedZonalAllocationRequest` | Try next size → other zone(s) → other region |

Most IaC pipelines hard-code one region, one size and three zones, and treat any failure as fatal. Moving the workload then becomes re-engineering instead of a configuration change.

## 2. Goal

A **tool-agnostic** Azure CLI extension that any pipeline or IaC project can plug in, which:

1. **Pre-flight:** given a ranked list of candidate placements, checks access, quota and zone mapping in the target subscription *before* deploying, and returns the best viable placement.
2. **Deploy with fallback:** wraps *any* deployment command (Bicep, ARM, Terraform, azd, custom script), injects the chosen placement as parameters, classifies failures, and walks the fallback order on capacity/access failures.
3. **Records the decision:** writes a machine-readable decision log stating what was tried, why each option was rejected, and what was finally used.

### Non-goals (v1)

- No claim of "live free capacity". Pre-flight proves *access and quota only*; only a successful deployment or an On-demand Capacity Reservation (ODCR) proves capacity. Output and docs must say this.
- No automatic quota-increase requests (v1 may *generate* request text only — see §9).
- No non-VM services (databases, storage, AI model deployments). Design the interfaces so providers can be added later (§10).
- No Microsoft-internal data sources.
- Not tied to any specific landing zone or accelerator.
- No replacement of Azure CLI built-in commands, dependency on another CLI extension, or `azd` extension implementation. An azd hook may invoke this `az` extension.

## 3. Design principles

1. **Generic first.** The core never knows about Bicep/Terraform. Integrations are thin adapters.
2. **Read-only pre-flight.** Pre-flight needs only `Reader` on the subscription and creates nothing.
3. **Policy lives in config, not code.** Candidate regions, sizes, zone rules and residency boundaries come from a declarative plan file.
4. **Residency is a hard boundary.** Fallback never leaves the allowed region set. No "helpful" fallback to an unlisted region, ever.
5. **Never hard-code zones.** Zone needs are expressed as `none`, `any-N` or explicit logical zones; logical→physical mapping is per subscription.
6. **Deterministic and explainable.** Same inputs → same order of attempts. Every skip has a reason code.
7. **Idempotent and safe to retry.** A re-run after partial failure must not leave orphaned resources silently (§7.4).

## 4. Architecture

```
┌──────────────────────────────────────────────────────────────┐
│ Integrations (thin)                                          │
│  GitHub Action │ Azure DevOps template │ azd hook │ TF wrapper│
└──────────────┬───────────────────────────────────────────────┘
               │ az capacity-fallback preflight | deploy | explain
┌──────────────▼───────────────────────────────────────────────┐
│ Python extension: azext_capacity_fallback                   │
│ Azure CLI command loader → thin command handlers            │
│  PlanLoader → CandidateExpander → PreflightEvaluator         │
│  → FallbackRunner → ErrorClassifier → DecisionLogWriter      │
└──────────────┬───────────────────────────────────────────────┘
               │ Python provider protocol (IAzureCapacityProvider)
┌──────────────▼───────────────────────────────────────────────┐
│ Azure provider: Resource SKUs API, Compute usages API,       │
│ Subscription locations (zone mappings), deployment ops       │
└──────────────────────────────────────────────────────────────┘
```

**Language and packaging:** Python, distributed as an Azure CLI extension wheel named `capacity-fallback`, with import package `azext_capacity_fallback`. Commands run inside Azure CLI as `az capacity-fallback preflight`, `az capacity-fallback deploy`, and `az capacity-fallback explain`. These are planned names, not a claim that the extension is already available in an index.

The extension uses the standard Azure CLI command loader, argument registration, help, output formatting, and authenticated CLI context. The engine remains independent of Azure CLI and any wrapped deployment tool. All Azure API access goes through `IAzureCapacityProvider`; `AzCliProvider` uses authenticated in-process CLI-core clients/REST facilities with the active cloud configuration. Do not spawn nested `az rest` processes for provider operations. A caller-supplied deployment command may still launch `az deployment`, Terraform, azd, or another executable.

Support the Python runtimes supported by the declared Azure CLI core version on Linux/macOS/Windows and Cloud Shell. Record the tested CLI/Python matrix and `azext.minCliCoreVersion` during M1. Do not add a separate PowerShell runtime requirement or override dependencies already supplied by Azure CLI. Package schemas and data alongside the Python module and load them as package resources, not relative to the repository working directory.

### 4.1 Extension development

Follow the [official extension authoring guide](https://github.com/Azure/azure-cli/blob/dev/doc/extensions/authoring.md), linked from [Microsoft Learn's extension overview](https://learn.microsoft.com/en-us/cli/azure/azure-cli-extensions-overview).

In an isolated development virtual environment, the intended setup is:

```text
python -m pip install azdev
azdev setup -r <repository-path>
azdev extension create capacity-fallback
```

Use the generated Python extension layout rather than wrapping PowerShell. Keep command registration/help in the CLI layer and pure planning/evaluation logic in the engine. Validate with `azdev style capacity-fallback`, `azdev linter capacity-fallback`, guarded offline `azdev test capacity-fallback`, focused Python unit tests, and `azdev extension build capacity-fallback`.

**Test safety:** azdev/CLI scenario tests can contact Azure when recordings are missing. Ordinary CI must use MockProvider or explicitly guarded playback, fail before network access if a required recording is missing, and never fall back to live/record mode. Live tests require separate opt-in and a sandbox, even if a test SDK would normally create resources automatically. See [official test authoring guidance](https://github.com/Azure/azure-cli/blob/dev/doc/authoring_tests.md).

### 4.2 Installation and distribution

The independently buildable wheel is the initial deliverable. Public catalog listing is optional and requires a separately reviewed publication decision; it is not a prerequisite for developing or installing a custom wheel.

| Route | Installation/update contract | Scope |
|---|---|---|
| Direct wheel | `az extension add --source <wheel-path-or-URL>`; for a supported CLI version, source updates can use `az extension add --upgrade --source <wheel-path-or-URL>` | Build and test locally first; hosting/publication needs explicit authorization. Do not require unconditional remove/reinstall. |
| Private extension index | An Azure CLI extension `index.json` endpoint selected explicitly with `az config set extension.index_url=<URL>`; then install/update by extension name | Optional distribution route. Changing the index affects caller CLI configuration; never do it implicitly in the extension or adapters. |
| Public extension index | Publish the wheel and submit the required reviewed entry to `Azure/azure-cli-extensions` | Optional catalog integration. Source may remain in this repository; do not promise listing or Microsoft support before acceptance. |

Hosting a wheel on PyPI or other storage does not itself register it with Azure CLI's extension index. Install through `az extension add`, not ordinary `pip install` into an unrelated Python environment. No extension may depend on another extension or replace an existing command.

For version-specific installation/update behavior, use [Microsoft Learn's extension management overview](https://learn.microsoft.com/en-us/cli/azure/azure-cli-extensions-overview) and [`az extension add` reference](https://learn.microsoft.com/en-us/cli/azure/extension#az-extension-add). Setup/install/configure/publish commands above are documentation, not authorization to run them.

## 5. Input: the capacity plan (`azcap.plan.yaml`)

JSON Schema must be shipped (`src/capacity-fallback/azext_capacity_fallback/schema/azcap.plan.schema.json`) and validated on load. YAML and JSON both accepted. The `azcap/v1` plan and `azcap/decision/v1` decision format names remain unchanged by the packaging revision.

```yaml
apiVersion: azcap/v1
workload: avd-gpu-pool            # free text, used in logs only
subscriptionId: ${AZURE_SUBSCRIPTION_ID}   # env-var substitution supported
quantity:
  instances: 20                   # VM count needed
  # vCPUs are derived per size from the SKU API; never typed by hand
zones:
  mode: any                       # none | any | explicit
  count: 2                        # for mode=any: minimum distinct zones required
  # logical: [1, 2]               # for mode=explicit
residency:
  allowedRegions: [westeurope, northeurope, swedencentral, germanywestcentral]
  # Fallback may only use regions in this list. Required field.
regions:                          # ranked; first = preferred
  - westeurope
  - swedencentral
  - germanywestcentral
sizes:                            # ranked; must be pre-approved for perf + licensing
  - Standard_NV36ads_A10_v5
  - Standard_NV28adms_V710_v5
fallbackOrder: [size, zone, region]   # default; see §7.1
attempts:
  maxTotal: 8                     # hard stop across all candidates
  perCandidateRetries: 1          # retry same candidate once on capacity error (with backoff)
  backoffSeconds: 60
quota:
  headroomPercentWarn: 80         # warn when usage after deploy ≥ this % of limit
odcr:
  probe: false                    # if true, create a short-lived capacity reservation to prove capacity (billed!) — see §8
outputs:
  decisionLog: ./azcap-decision.json
  paramsFile: ./azcap.parameters.json
parameterMap:                     # how to inject the chosen placement into the wrapped tool
  location: location
  vmSize: vmSize
  zones: availabilityZones
```

Validation rules (fail fast, exit code 2):
- Every entry in `regions` must be in `residency.allowedRegions`.
- `sizes` non-empty; `regions` non-empty; `quantity.instances ≥ 1`.
- `zones.mode=explicit` requires `logical`; `mode=any` requires `count` 1–3.
- An explicit global `--subscription` must agree with the plan's subscription. A conflict fails validation rather than silently switching subscriptions; reuse caller credentials without modifying CLI defaults.
- `outputs.decisionLog` and `outputs.paramsFile` must resolve to distinct files.
  Relative output paths are interpreted from the command's working directory.
  When `--emit-request-draft` is set, neither output may resolve to the draft
  destination, `azcap-request-draft.md`. No output may refer to the input plan,
  even through a symlink or hard link.

For the file format, use UTF-8 and JSON-compatible YAML values (no aliases or
duplicate keys). `${NAME}` references in string values are resolved after parsing
and before validation. Missing or empty variables fail validation; substituted
text is not re-parsed as YAML or JSON. Supply `subscriptionId`, when present, as
a UUID. Ranked lists and optional settings are preserved as supplied.

### CLI process exit contract

The CLI boundary preserves these process exit codes:

| Exit | Meaning |
|---:|---|
| 0 | Command completed successfully. |
| 2 | Invalid plan or command input. |
| 10 | Pre-flight completed, but no candidate passed access, quota, and zone checks. |
| 11 | Deployment exhausted its eligible candidates. |
| 20 | A wrapped deployment failed with a STOP/non-capacity error, including policy, authentication, template, or unknown errors. |
| 21 | A provider/API, CLI infrastructure, capacity-probe, or output I/O operation failed. |

Commands report expected input and provider failures through the CLI boundary;
the pure engine does not exit the process. Provider, API, infrastructure, and
output failures must not be reported as a successful result or as exhausted
capacity. Preserve useful sanitized diagnostics on stderr. Other unexpected
errors remain nonzero CLI failures and must not be converted to an outcome.

## 6. Pre-flight (`az capacity-fallback preflight`)

### 6.1 Candidate expansion

Build the ordered candidate list from `regions × sizes × zone-sets`, following `fallbackOrder`. With the default `[size, zone, region]`, order is:

```
for region in regions:
  for zoneSet in zoneSetsFor(region):      # see 6.3
    for size in sizes:
      yield (region, size, zoneSet)
```

i.e. within a region try every size first, then alternative zone combinations, and only then move region. Make the nesting driven by `fallbackOrder` rather than hard-coded.

### 6.2 Checks per candidate

| # | Check | Source (public API) | Rejection reason codes |
|---|---|---|---|
| C1 | Size offered in region for this subscription, and in which zones | `Microsoft.Compute/skus` ([Resource SKUs list](https://learn.microsoft.com/en-us/rest/api/compute/resource-skus/list), filtered by location, include restricted) | `ACCESS_REGION_RESTRICTED`, `ACCESS_ZONE_RESTRICTED`, `ACCESS_OFFER_INELIGIBLE` (location-scoped QuotaId restriction), `SIZE_UNKNOWN` |
| C2 | Quota: family vCPU and total regional vCPU: `current + required ≤ limit` | `Microsoft.Compute/locations/{loc}/usages` | `QUOTA_FAMILY_SHORT`, `QUOTA_REGIONAL_SHORT` (include shortfall in vCPUs) |
| C3 | Zone feasibility: enough unrestricted logical zones for `zones` rule | C1 output + subscription location zone mappings | `ZONES_INSUFFICIENT` |
| C4 | (optional) Capacity proof via ODCR probe | Capacity reservation create/delete | `CAPACITY_PROBE_FAILED` |

Derive `required vCPUs = instances × vCPUs(size)` from the SKU capabilities, never from a hand-maintained table.

For each run, start one SKU list and one usage list per (subscription, region),
and one zone-mapping list per subscription, not per candidate. Follow every
continuation page before caching or using a list for a placement decision.
Retain restricted SKUs from all pages. If any page fails, report a provider
failure instead of evaluating or deploying with partial data. Continuation
requests may increase the request count in production.

Public API references: [Resource SKUs list](https://learn.microsoft.com/en-us/rest/api/compute/resource-skus/list),
[Compute usage list](https://learn.microsoft.com/en-us/rest/api/compute/usage/list?view=rest-compute-2022-03-01),
and [subscription locations](https://learn.microsoft.com/en-us/rest/api/resources/subscriptions/list-locations?view=rest-resources-2022-12-01).

### 6.3 Zones

- `mode: none` → one zone-set: regional (no zones).
- `mode: any, count: N` → for each size, generate zone-sets from that
  size's *unrestricted* logical zones in that region. Enumerate combinations
  by ascending set size, starting at N and continuing through all available
  zones, then sort combinations of equal size by ascending logical-zone tuples
  (numeric lexicographic order). This tries minimum-size sets first and any
  strict supersets later. Each size uses its own unrestricted-zone set. If
  fewer than N unrestricted zones exist → `ZONES_INSUFFICIENT`.
- `mode: explicit` → single zone-set; still validated against restrictions.
- Enumerate region, size, and zone-set dimensions according to the plan's
  `fallbackOrder`; the ordering rule above applies to zone sets for each size.
- Always record the **logical→physical mapping** for the subscription in the decision log, so cross-subscription alignment issues are visible. Never assume zone 1 is the same physical zone across subscriptions.

Match discovered region names case-insensitively to the plan's region names.
Preserve the plan's region spelling and ranked order in placements and
decision-log mapping keys; residency validation is unchanged.

### 6.4 Result

- Exit `0` and write `paramsFile` with the first candidate that passes all enabled checks.
- Exit `10` if no candidate passes; decision log lists every rejection and a **summary of the blocker type** (quota vs access vs zones) so the user knows whether to raise a quota request, an access request, or re-plan.
- Console output follows Azure CLI formatting: return a structured result with `location`, `vmSize`, `zones`, and `outcome`, support `--output`/`--query`, and provide a short human view with `--output table`. Send the summary/disclaimer to the appropriate diagnostic stream, never mix them into JSON/TSV stdout: "Pre-flight confirms access and quota only. Capacity is confirmed only by deployment or a capacity reservation."
- Preserve the specified process exit codes at the Azure CLI boundary; an engine result must not be converted into a generic CLI error code or a success-shaped response.

## 7. Deploy with fallback (`az capacity-fallback deploy`)

```
az capacity-fallback deploy --plan azcap.plan.yaml -- <wrapped command with {{location}} {{vmSize}} {{zones}} placeholders>
```

Examples:
```bash
az capacity-fallback deploy --plan azcap.plan.yaml -- \
  az deployment group create --subscription "{{subscriptionId}}" -g rg-app -f main.bicep \
    -p location={{location}} vmSize={{vmSize}} availabilityZones='{{zones:json}}'

az capacity-fallback deploy --plan azcap.plan.yaml -- \
  terraform apply -auto-approve \
    -var location={{location}} -var vm_size={{vmSize}} -var 'zones={{zones:json}}'
```

Placeholder formats: `{{zones}}` (comma list), `{{zones:json}}` (JSON array), empty list when regional. Alternative to placeholders: `--params-file-mode` writes `paramsFile` and the wrapped command reads it (Bicep `.bicepparam`/ARM parameters JSON and Terraform `.auto.tfvars.json` writers both required).

`{{parameter.location}}`, `{{parameter.vmSize}}`, and `{{parameter.zones}}`
resolve to the configured `parameterMap` names (or the corresponding default
names). They can be used as argument values alongside the placement placeholders.
`{{paramsFile}}` resolves to `outputs.paramsFile` only with
`--params-file-mode`; that mode cannot be combined with inline placement
placeholders. All substitutions preserve argument boundaries and are passed
without shell evaluation. Literal closing braces in nested JSON are preserved,
and substituted values are not interpreted as new templates.

`{{subscriptionId}}` resolves to the subscription selected for the run and
works in either parameter mode. Direct `az deployment` commands receive that
ID in `--subscription` if omitted; an explicit value must match the resolved
ID. The extension cannot infer the target of an arbitrary script or tool:
configure it to consume `{{subscriptionId}}` or otherwise target the same
subscription explicitly. Caller defaults are not changed.

On Windows, a bare `az deployment` launches the Azure CLI Python module.
Batch-file launchers are rejected because Windows can pass their arguments
through a shell even when `shell=False`
([Python subprocess security considerations](https://docs.python.org/3/library/subprocess.html#security-considerations)).

Register and test the wrapped argument remainder after `--` through Azure CLI's parser. Preserve argument boundaries without implicit shell evaluation. Capture subprocess stdout and stderr for classification only. Report allowlisted failure metadata on stderr; never replay captured child text in CLI output or decision logs, including under `--include-identifiers`.

### 7.1 Algorithm

1. Run pre-flight (unless `--skip-preflight`) to get the filtered candidate list (only candidates passing C1–C3, in order). When pre-flight is skipped, only `zones.mode: none` or `explicit` can be expanded without discovery; enforce the residency allowlist before running any command. Since VM family data is unavailable in this mode, a quota failure suppresses the rest of that region and fallback may continue only in another allowed region.
2. For each candidate, up to `attempts.maxTotal`:
   1. Render the command; run it; capture exit code, stdout, stderr.
   2. On success → write decision log (`outcome: deployed`), exit 0.
   3. On failure → **classify** (§7.2):
      - A negative child return code (signal termination on POSIX) → **stop**, exit `20`, without classifying captured output or making another attempt.
      - `CAPACITY` → retry same candidate `perCandidateRetries` times with backoff, then advance.
      - `ACCESS` → advance immediately (mark size/region as restricted for the rest of the run).
      - `QUOTA` → advance to next candidate with a **different VM family or region** (same family + region will fail the same way).
      - `UNKNOWN` / non-capacity error (template error, auth, policy deny) → **stop**, exit `20`. Never fall back on errors unrelated to capacity.
3. If candidates are exhausted → exit `11`, decision log `outcome: exhausted`, plus an optional escalation draft (§9).

### 7.2 Error classification

Implement as a pure, table-driven function with unit tests per row. Parse ARM error JSON (nested `details[]`) from Azure CLI and Terraform (azurerm/azapi) output; fall back to regex on text.

| Class | Codes / patterns (match nested details too) |
|---|---|
| CAPACITY | `AllocationFailed`, `ZonalAllocationFailed`, `OverconstrainedAllocationRequest`, `OverconstrainedZonalAllocationRequest` |
| ACCESS | `SkuNotAvailable` |
| QUOTA | `QuotaExceeded`, `OperationNotAllowed` *when message mentions quota/cores/vCPU limit* |
| STOP | everything else (incl. `RequestDisallowedByPolicy`, `InvalidTemplate`, `AuthorizationFailed`) |

> Copilot: verify each code against current Microsoft Learn troubleshooting pages for allocation failures and `SkuNotAvailable` before finalising; keep the table in one packaged data file (`src/capacity-fallback/azext_capacity_fallback/data/error-classes.json`) so it can be updated without code changes.

### 7.3 Region change constraints

A region change usually requires a different resource group location or dependent resources (VNet, storage) in the new region. The tool must **not** guess this. Rules:
- The wrapped command must accept location as a parameter; document this as a prerequisite ("region is a deployment parameter").
- Optional `regionOverrides` in the plan: per-region extra parameters (e.g. resource group name, address space) merged into the render context as `{{region.<key>}}`.

### 7.4 Partial-failure cleanup

Allocation failures can leave partially created resources. Configurable `onFailedAttempt`:
- `leave` (default) — log resource IDs from deployment operations; do nothing.
- `delete-deployment-resources` — delete resources created by *that* deployment only (resource group deployments: query deployment operations for created resource IDs). Requires explicit opt-in flag `--allow-cleanup`.

Never delete resource groups. Never delete anything not created by the failed attempt.

**v1 scope decision:** implement `leave` only. Reject
`delete-deployment-resources` during plan validation until the supported
deployment-operation contract can prove resource ownership. No cleanup is
performed implicitly.

## 8. Optional ODCR probe

`odcr.probe: true` (or `--probe`) creates a capacity reservation group + reservation for the chosen (region, size, zone, quantity) before deploy, to turn "probably" into "proven".
- Off by default; print a cost warning (reservations are billed at the pay-as-you-go rate whether used or not).
- Modes: `probe-and-release` (delete after successful deploy check) or `probe-and-keep` (output the reservation group ID so the template can associate VMs with it — the recommended path for critical or schedule-stopped workloads).
- Skip with a clear message for sizes/deployment types ODCR does not support; do not hard-code the support list — read it from the docs-derived data file and flag it as needing verification.

**v1 scope decision:** ODCR probes are deferred. Reject `odcr.probe: true`
during plan validation; do not create reservations or claim capacity based on
an ODCR probe. Ordinary pre-flight remains read-only.

## 9. Outputs

### 9.1 Decision log (`azcap-decision.json`)

```json
{
  "schema": "azcap/decision/v1",
  "runId": "uuid",
  "timestampUtc": "2026-12-16T13:00:00Z",
  "workload": "avd-gpu-pool",
  "subscriptionHash": "sha256-prefix",
  "requested": { "instances": 20, "zones": {"mode":"any","count":2} },
  "zoneMappings": { "westeurope": [{"logical":1,"physical":"westeurope-az2"}] },
  "attempts": [
    { "n":1, "region":"westeurope", "size":"Standard_NV36ads_A10_v5", "zones":[1,2],
      "phase":"preflight", "result":"rejected", "reason":"QUOTA_FAMILY_SHORT", "shortfallVcpu":240 },
    { "n":2, "region":"westeurope", "size":"Standard_NV28adms_V710_v5", "zones":[1,2],
      "phase":"deploy", "result":"failed", "class":"CAPACITY", "errorCode":"ZonalAllocationFailed" },
    { "n":3, "region":"westeurope", "size":"Standard_NV28adms_V710_v5", "zones":[2,3],
      "phase":"deploy", "result":"succeeded" }
  ],
  "outcome": "deployed",
  "chosen": { "region":"westeurope", "size":"Standard_NV28adms_V710_v5", "zones":[2,3] },
  "notes": ["Pre-flight confirms access and quota only."]
}
```

- **No subscription IDs, tenant IDs, customer or resource names in clear text** by default (hash the subscription ID). `--include-identifiers` opt-in for private use.
- Also emit a one-line GitHub/ADO job summary and set step outputs (`location`, `vmSize`, `zones`, `outcome`).

The `.bicepparam` writer uses `using none` because the plan does not identify a
template file; this syntax requires Bicep CLI 0.31.0 or later. See Microsoft's
[Bicep parameter-file documentation](https://learn.microsoft.com/en-us/azure/azure-resource-manager/bicep/parameter-files).

### 9.2 `az capacity-fallback explain`

Renders a decision log as Markdown (for PR comments, job summaries, or attaching to a quota/escalation request). Use an explicit `--markdown-file <path>` destination that does not identify the input decision log, even through a symlink or hard link. Return structured report metadata through normal Azure CLI output so Markdown does not conflict with `--output`/`--query`. This command is offline and must not require Azure login.

In the report's attempts table, an omitted `zones` field means no zone set
was recorded. Only an explicit empty `zones` array is shown as `regional`.

### 9.3 Escalation draft (optional, `--emit-request-draft`)

When outcome is `exhausted` or blocked by quota, generate `azcap-request-draft.md` pre-filled with: service type, region(s) + reason placeholder, zone need, ranked sizes, quantity and vCPUs, alternatives tried with results, error codes, quota position, and placeholders for business impact, dates and support request numbers. This is a draft for a human; the tool never files anything.

The file is created in the current working directory only when
`--emit-request-draft` is explicitly supplied. Identifiers remain redacted
unless `--include-identifiers` is also supplied; secrets are always redacted.

## 10. Extensibility

- `IAzureCapacityProvider` Python protocol: `get_sku_availability`, `get_quota_usage`, `get_zone_mappings`, `new_capacity_probe`, `remove_capacity_probe`. Ship `AzCliProvider` and `MockProvider` (fixtures from JSON files). The provider receives the Azure CLI context for credentials, subscription validation, and cloud endpoints; the pure engine does not import CLI-core APIs.
- The capacity-probe protocol methods are reserved for future work; v1 does not call them.
- Resource kinds: v1 = `virtualMachines` (VMs, VMSS, AVD session hosts, AKS node pools use the same VM quota/SKUs). Design `resourceKind` in the plan so later providers (e.g. Foundry model deployments by deployment type) can plug in without changing the runner.
- Sovereign/other clouds: resource manager endpoint and region list come from the active `az cloud` — never hard-code `management.azure.com`.

## 11. Integrations (thin adapters, v1)

| Integration | Deliverable | Notes |
|---|---|---|
| GitHub Actions | `action.yml` composite action (`uses: <org>/azcap@v1`) | Inputs: required local `extension-wheel` and `plan`, `mode` (`preflight`/`deploy`), and a JSON-array `command` for deploy; invoke `az capacity-fallback`; outputs as in §9.1; OIDC login is the caller's job |
| Azure DevOps | `templates/azdo/azcap-steps.yml` step template | Canonical nested path; no root-level forwarding alias. Inputs: local `extensionWheel`, `plan`, `mode`, and a command array for deploy; expose placement values as escaped step output variables |
| Azure Developer CLI | Example `preprovision` hook invoking `az capacity-fallback preflight`, then writing `azd env set AZURE_LOCATION/VM_SIZE` | Docs + sample only, not an `azd` extension |
| Terraform | Example using `.auto.tfvars.json` writer + wrapper; optional `external` data source script for pre-flight only | Never run `apply` inside a data source |
| Bicep | `examples/bicep/` with `location`, `vmSize`, `availabilityZones` params and a `.bicepparam` produced by `az capacity-fallback preflight` | Show zone array empty = regional |

On Windows, the Python adapters use a native `az.exe` on `PATH` or invoke
the Azure CLI Windows Installer's Python module directly when `az` resolves
to its `wbin\az.cmd` shim. The adapters never run the batch shim or assume
Azure CLI is installed in their own Python runtime.

## 12. Repository layout

```
/src/capacity-fallback/setup.py
/src/capacity-fallback/setup.cfg
/src/capacity-fallback/HISTORY.rst
/src/capacity-fallback/azext_capacity_fallback/
  __init__.py              Azure CLI command loader
  commands.py, _params.py, _help.py, custom.py
  azext_metadata.json      declared minimum CLI-core version
  engine/                 pure plan/evaluation/classification/fallback logic
  providers/              interface.py, az_cli.py, mock.py
  data/error-classes.json
  data/odcr-support.json   (future ODCR support; docs-derived, marked "verify")
  schema/azcap.plan.schema.json
  schema/azcap.decision.schema.json
  tests/latest/           azdev-discoverable offline command/scenario tests
/action.yml
/templates/azdo/azcap-steps.yml
/examples/{bicep,terraform,azd}/
/tests/unit/                Python unittest, MockProvider fixtures
/tests/fixtures/            recorded (sanitised) SKU/usage/error payloads
/tests/integration/         opt-in, needs a sandbox subscription
/docs/                      README, concepts (quota vs access vs capacity), FAQ
/.github/copilot-instructions.md
/.github/workflows/ci.yml   azdev style/linter, offline tests, schema/wheel checks
```

## 13. Acceptance criteria

1. `az capacity-fallback preflight` with the unpaginated fixture of 3 regions × 2 sizes returns a viable placement or exit 10, using ≤ 2 HTTP requests per region (SKUs + usages) plus one zone-mapping request. Test paginated responses separately: fetch every page before the data can be used, even when that exceeds the fixture's seven-request ceiling.
2. Pre-flight requires only `Reader`; verified by an integration test with a Reader-only identity.
3. Error classifier unit tests cover every row in §7.2, including nested `details[]` from both Azure CLI and Terraform azurerm output.
4. Fallback never selects a region outside `residency.allowedRegions` (property-based test over random plans).
5. Non-capacity failures (policy deny, template error) stop the run with exit 20 and **no** further attempts.
6. Decision log validates against its schema and contains no clear-text subscription ID unless `--include-identifiers`.
7. Same plan + same mocked responses → identical attempt order (determinism test).
8. GitHub Action and ADO template examples run green against `MockProvider` in CI.
9. README explains, in the first screen: quota ≠ access ≠ capacity, and that pre-flight does not prove capacity.
10. Works against a non-public Azure cloud endpoint configured via `az cloud set` (mocked test).
11. A built wheel installs from a local path into an isolated extension directory, exposes all three `az capacity-fallback` commands/help, declares CLI compatibility, and finds its schemas/data outside the repository working directory. It requires no PowerShell or other extension and does not replace existing commands.
12. Real CLI-boundary tests preserve exits 0/2/10/11/20/21, global `--output`/`--query`, a parseable structured result, offline explain/help, and the wrapped command's argument remainder after `--`; diagnostics and child output never corrupt machine-readable stdout.
13. Ordinary CI cannot contact Azure even if a scenario recording is absent or live-test environment variables are present; missing required recordings fail explicitly and live suites require independent opt-in.

## 14. Milestones (suggested Copilot task breakdown)

1. **M1 – Core skeleton:** native extension scaffold/command registration/help, CLI/Python compatibility, plan schema + loader + validation, MockProvider, offline azdev CI, installable wheel.
2. **M2 – Pre-flight:** SKU/usage/zone-mapping provider calls, candidate expansion, checks C1–C3, params writers (ARM JSON, bicepparam, tfvars.json), decision log.
3. **M3 – Deploy runner:** command templating, error classifier + data file, retry/backoff, exit codes, leave-only partial-failure behavior. Cleanup is deferred until ownership can be proven.
4. **M4 – Integrations:** GitHub Action, ADO template, Bicep/Terraform/azd examples.
5. **M5 – Extras:** `explain` and escalation draft. ODCR probes are deferred for v1.
6. **M6 – Hardening:** integration tests in sandbox, packaged-resource/CLI contract checks, installation/update/distribution docs, release v1.0.0 wheel. Index listing/publication remains separately authorized.

Each milestone = one PR with tests; no PR merges without passing CI.

## 15. `.github/copilot-instructions.md` (seed content)

```markdown
# Copilot instructions for azcap
- Language: Python native Azure CLI extension, package azext_capacity_fallback, commands az capacity-fallback preflight/deploy/explain. No PowerShell runtime dependency.
- Follow the declared Azure CLI/Python compatibility matrix; use Python unittest and azdev style/test/linter/build checks.
- All Azure access goes through the provider protocol and authenticated in-process CLI context; never spawn az rest from provider/core logic.
- Package schemas/data in the wheel; keep pure engine functions independent of CLI imports.
- Do not replace built-in commands, depend on other extensions, or change caller index/login/cloud configuration.
- Keep structured CLI output/query handling separate from diagnostics and preserve documented exit codes.
- Tests use mocks or explicitly guarded playback; missing recordings must never trigger live Azure calls in CI.
- Core functions are pure where possible: input objects in, result objects out. Side effects only in providers and the runner.
- Never hard-code regions, VM sizes, zones, error codes or API endpoints in logic; they come from the plan, data files or the active cloud.
- Fallback must never leave residency.allowedRegions. Add a test whenever touching candidate ordering.
- Never fall back on non-capacity errors. Unknown error => stop.
- Hash/redact identifiers by default; --include-identifiers never permits tokens or other secrets.
- Every new reason code or error class needs a unit test and a docs entry.
- Use only public Microsoft Learn documentation as a reference. Cite the Learn URL in a comment when encoding a documented behaviour.
- Prefer small PRs that map to the milestones in docs/capacity-fallback-spec.md.
```

## 16. Open questions

1. **Resolved by v0.2 direction:** ship a native Python Azure CLI extension, not a PowerShell module. A standalone executable or additional runtime is outside v1.
2. **Resolved for v1:** quota failures allow fallback only to a candidate in a different VM family or region; candidates with the same family and region are skipped. This adopts the proposed fallback default and does not add a per-plan policy field. Request drafts are created only when `--emit-request-draft` is explicitly supplied; they are never filed.
3. **Licence resolved:** [MIT](../LICENSE). Repository home and any future proposal for the Azure GitHub org remain open decisions.
4. Should the decision log format be aligned with the capacity-signals file used by the partner capacity heatmap, so failed attempts can feed the capacity impact log directly? Needs the heatmap schema owner's input.
5. VMSS Flexible orchestration with mixed sizes (instance mix) as an alternative to size fallback — include as a plan option in v2?
6. Which wheel host and distribution channel should be used for publication: direct distribution, private index, or optional public index? The build/install contract does not authorize hosting or listing.

## 17. References (public)

- Design for capacity resilience (Well-Architected): https://learn.microsoft.com/en-us/azure/well-architected/design-guides/capacity-resilience
- Troubleshoot VM allocation failures: https://learn.microsoft.com/en-us/troubleshoot/azure/virtual-machines/windows/allocation-failure
- Resolve errors for SKU not available: https://learn.microsoft.com/en-us/azure/azure-resource-manager/troubleshooting/error-sku-not-available
- On-demand capacity reservation overview: https://learn.microsoft.com/en-us/azure/virtual-machines/capacity-reservation-overview
- Region access request process: https://learn.microsoft.com/en-us/troubleshoot/azure/general/region-access-request-process
- Azure region pairs and nonpaired regions: https://learn.microsoft.com/en-us/azure/reliability/regions-paired
- Azure CLI extension management and private indexes: https://learn.microsoft.com/en-us/cli/azure/azure-cli-extensions-overview
- Azure CLI extension installation and source upgrades: https://learn.microsoft.com/en-us/cli/azure/extension#az-extension-add
- Azure CLI structured output formats: https://learn.microsoft.com/en-us/cli/azure/format-output-azure-cli
- Official extension authoring, linked from Learn: https://github.com/Azure/azure-cli/blob/dev/doc/extensions/authoring.md
- Official extension metadata: https://github.com/Azure/azure-cli/blob/dev/doc/extensions/metadata.md
- Official command and test authoring: https://github.com/Azure/azure-cli/blob/dev/doc/authoring_command_modules/authoring_commands.md and https://github.com/Azure/azure-cli/blob/dev/doc/authoring_tests.md
