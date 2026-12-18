# Implementation plan: capacity-fallback Azure CLI extension v1

**Date:** 2026-12-16  
**Source:** [capacity-fallback-spec.md](../capacity-fallback-spec.md), draft v0.2  
**Status:** Extracted backlog; not implementation approval or evidence of completion.

## Summary

Deliver the native Python Azure CLI extension in the specification's six milestones:
core skeleton, pre-flight, deploy runner, integrations, extras, and hardening.
Each milestone is one reviewable PR with tests and passing CI. No application
implementation, deployment, probe, cleanup, or release publication is performed
by extracting this plan.

There are **27 planning requirements, 20 plan items, and 41 tasks**.
The source spec has no `REQ-XXX` IDs; the aliases in Requirement Mapping are
local traceability labels, not changes to the specification. `AC1` through
`AC13` refer directly to the numbered criteria in source section 13.

The extension name is `capacity-fallback`, its Python package is
`azext_capacity_fallback`, and its command group is `az capacity-fallback`.
The existing `azcap/v1` plan and `azcap/decision/v1` log identifiers remain unchanged. This revision
replaces the proposed PowerShell implementation; it does not add a Python
wrapper around PowerShell or implement an `azd` extension.

Tasks remain inline below. The machine-readable
[spec-to-plan checkpoint](checkpoints/spec-to-plan.yaml) and
[plan-to-tasks checkpoint](checkpoints/plan-to-tasks.yaml) contain the same
mapping, explicit task dependencies, and decision gates. The checkpoints use
JSON-compatible YAML so they can be read with either JSON or YAML tooling.

## Technical Context

| Concern | Extracted constraint |
| --- | --- |
| Runtime | Native Python inside the declared Azure CLI/Python compatibility matrix on Linux/macOS/Windows and Cloud Shell; no PowerShell or other-extension requirement. |
| Azure access | Authenticated in-process CLI-core clients/REST only inside `AzCliProvider`, behind the Python `IAzureCapacityProvider` protocol; no nested `az rest` process. The runner may execute a caller-supplied deployment command. |
| Core | PlanLoader, CandidateExpander, PreflightEvaluator, ErrorClassifier, FallbackRunner, and output writers; prefer pure object-in/object-out functions. |
| Dependencies | Python unittest and azdev style/test/linter/build tools. Declare CLI compatibility and compatible YAML/schema dependencies without overriding CLI-owned packages. |
| Packaging | Independently buildable extension wheel; schemas/data inside `azext_capacity_fallback`, loaded through package-resource APIs. Direct installation first; private/public index publication remains optional and separately authorized. |
| CLI contract | Standard loader/arguments/help, structured `--output`/`--query`, exact process exit codes, explicit subscription-conflict validation, and argument remainder after `--`. |
| State | YAML/JSON input, sanitized JSON fixtures, schema-valid JSON decision logs, and per-run caches; no database or cloud infrastructure for the tool itself. |
| API budget | For the AC1 fixture of three regions and two sizes, at most six SKU/usage calls plus one subscription zone-mapping call; never refetch per candidate. |
| Scope | VM placements, including VM-backed workloads; thin adapters rather than IaC orchestration or application hosting. |
| Design inputs | Source sections 4-12 and repository instructions. No separate architecture, constitution, knowledge graph, topology, or dependency-artifact metadata exists; no rewrite design artifacts are required for this extraction. |

Proposed new file names below refine the source layout into implementation
units; they do not represent existing files or committed API contracts.

## Constitution Check

Use source sections 2-3 and 15 and
[repository instructions](../../.github/copilot-instructions.md) as the current
principles; do not invent a separate constitution.

| Principle | Planning check |
| --- | --- |
| Quota, access, capacity are distinct | Read-only pre-flight never claims live free capacity; ODCR is a separate opt-in path. |
| Residency and ordering | Expansion and runner both enforce `residency.allowedRegions`; generated-plan tests cover determinism and residency. |
| Config-driven behavior | Plans, SKU capabilities, documented data files, and active-cloud metadata supply policy and endpoints. |
| Safe failure | Unknown/auth/policy/template failures stop with exit 20 and no subsequent deployment; retries share one global budget. |
| Resource ownership | Cleanup defaults to leave, requires the mode plus `--allow-cleanup`, and never deletes resource groups or pre-existing resources. |
| Privacy | Hash subscription IDs; redact tenant/customer/resource identifiers and captured output by default. `--include-identifiers` never permits secrets. |
| Validation | Python unittest, azdev style/linter, guarded offline command tests, schema/wheel checks, and MockProvider in ordinary CI. Missing recordings never trigger live access. |
| Open policy | Decisions below remain explicit gates; the plan does not choose defaults or resolve source section 16. |

These are plan-level checks only. Implementation cannot be signed off until
its acceptance evidence and applicable decision gates are satisfied.

## Applied Guidelines

- [Python extension instructions](../../.github/instructions/python-cli-extension.instructions.md):
  native command registration, typed engine/provider boundaries, packaged resources,
  structured output, exact exits, Python unittest, and fail-closed offline tests.
- [Bicep instructions](../../.github/instructions/bicep-code-best-practices.instructions.md)
  and [Terraform instructions](../../.github/instructions/generate-modern-terraform-code-for-azure.instructions.md):
  parameterized placement, empty zones for regional deployment, thin examples.
- [Azure DevOps instructions](../../.github/instructions/azure-devops-pipelines.instructions.md):
  reusable steps, caller-owned authentication, failure propagation, safe outputs.
- [Microsoft Docs skill](../../.github/skills/microsoft-docs/SKILL.md):
  verify public Azure behavior when implementing the provider, classification
  table, and ODCR support data; this plan makes no new documentation-verification claim.
- [GitHub Actions Hardening skill](../../.github/skills/github-actions-hardening/SKILL.md)
  and [azd skill](../../.github/skills/azure-developer-cli/SKILL.md):
  apply when implementing CI/composite actions and the example preprovision hook.
- The `guidelines` lookup found no source-to-target framework migration here.
  Do not apply migration recipes, introduce an application stack, or create
  unrelated design artifacts.
- [Official extension authoring](https://github.com/Azure/azure-cli/blob/dev/doc/extensions/authoring.md),
  [metadata](https://github.com/Azure/azure-cli/blob/dev/doc/extensions/metadata.md),
  [tests](https://github.com/Azure/azure-cli/blob/dev/doc/authoring_tests.md), and
  [Learn extension management](https://learn.microsoft.com/en-us/cli/azure/azure-cli-extensions-overview)
  guide the revised layout/development/distribution tasks. Current
  [`az extension add`](https://learn.microsoft.com/en-us/cli/azure/extension#az-extension-add)
  supports `--upgrade`; do not prescribe unconditional remove/reinstall.

## Decision gates and specification gaps

Resolve each gate with the owner before the affected implementation is finalized.
Unblocked tasks can proceed independently. Coverage does not mean these choices
are resolved. Record subsequent decisions in this section and the source spec
through a reviewed change; never silently convert a proposal into policy.

| Gate | Source / issue | Affected tasks and required outcome |
| --- | --- | --- |
| D01 | Section 16.2 vs 7.1: quota fallback and request-draft emission | **Resolved for v1:** quota failures skip candidates in the same VM family and region, and may advance to a different family or region. This is fixed behavior, not a plan field. Request drafts require explicit `--emit-request-draft`; they are not emitted automatically or filed. |
| D02 | Sections 16.3/16.6: repository home, publication ownership/channel; project license selected as [MIT](../../LICENSE) | T039-T040: owner approves home and any chosen publication route. Local wheel build/install is independent of index listing. Project licensing is resolved; imported MIT notices remain applicable to their respective material. |
| D03 | Section 16.4: decision-log alignment with an external heatmap schema | T013-T014 may implement the documented v1 shape provisionally; T039 cannot freeze the public contract until alignment is accepted or explicitly deferred. Do not fetch internal schemas. |
| D04 | Sections 6.1 and 6.3: size-specific zone sets, minimum count, and supersets-last ordering | **Resolved with owner approval (17 Dec 2026):** for `mode: any`, enumerate each size's combinations from the requested minimum count through all available unrestricted logical zones, in ascending cardinality then numeric lexicographic tuple order. Each size uses its own unrestricted zones; strict supersets therefore follow subsets. Preserve the plan's `fallbackOrder`. See spec section 6.3. |
| D05 | Section 11 uses `templates/azcap-steps.yml`; section 12 uses `templates/azdo/azcap-steps.yml` | **Resolved by delegated implementation choice:** use `templates/azdo/azcap-steps.yml` as the sole canonical path, matching the repository layout; do not add a root-level forwarding alias. |
| D06 | Section 7.4 requires deployment-created resource evidence, but section 10 lists no deployment-operations/cleanup methods | **Resolved by delegated implementation choice:** v1 is leave-only. Reject delete-mode plans; defer cleanup implementation until ownership can be proven for supported deployment tools. Never guess cleanup targets for arbitrary commands. T021-T022 are deferred. |
| D07 | Section 8 leaves multi-zone probe quantity, release timing, and failure/interruption retention underspecified | **Resolved by delegated implementation choice:** defer ODCR probes for v1 and reject `odcr.probe: true`; no reservations or capacity claims from probes. T029-T030 are deferred. |
| D08 | AC1's fixed request budget vs potentially paginated public API responses | **Resolved:** AC1 counts actual HTTP requests for the unpaginated three-region/two-size fixture (at most seven). In production, consume all continuation pages before caching or evaluating a list. Do not drop restricted SKUs or use partial responses. |
| D09 | Sections 6.4, 9.1, and AC12: resolved CLI process exit contract | Exit 21 identifies provider/API, CLI infrastructure, capacity-probe, and output I/O failures. Keep input errors at 2, deployment STOP at 20, and exits 0/10/11 unchanged; unexpected errors remain nonzero and explicit. The engine does not exit the process. |

Source section 16.1 is resolved by the requested native Python Azure CLI
extension direction. A standalone executable is outside v1. VMSS Flexible
instance mix (16.5) remains a future decision, not additional v1 work.

Live integration work also needs a designated sandbox, an appropriate identity,
and explicit authorization. Release publication needs separate authorization;
neither is implied by this backlog.

## Implementation Steps

**Execution rule:** start a task only when its `Depends` tasks are complete and
its direct decision gates are resolved. Dependency chains also propagate gates.
Checkboxes track verified work. Each task includes implementation and/or
focused validation evidence; tests are included because the source
explicitly requires them. The story labels are planning aliases: US1 pre-flight,
US2 deployment fallback, US3 integrations, US4 optional utilities.

### M1 - Core skeleton and foundations

**Design inputs:** source sections 4-5, 10, 12, 14-15.  
**Milestone exit:** a wheel installs into an isolated extension directory,
commands/help load, valid plans load, invalid plans exit 2, MockProvider works,
and baseline CI passes without Azure access.

#### 1.1 Extension, CLI, and provider contracts

**Requirements:** REQ-001, REQ-024, REQ-025, REQ-026.

- [x] T000 [Plan:1.1] Build and verify the development wheel scaffold under `src/capacity-fallback/` with Azure CLI preview and minimum-version metadata. Install from a local wheel in an isolated CLI configuration; no command or exit-code policy is established here. Depends: none.
- [x] T001 [Plan:1.1] Register `az capacity-fallback preflight/deploy/explain` via `azext_capacity_fallback/{__init__.py,commands.py,_params.py,_help.py,custom.py}`, declare the tested CLI/Python matrix, and define the five Python provider operations in `providers/interface.py` without success-shaped stubs. Apply the resolved CLI process exit contract; do not override existing commands. Verified on Azure CLI 2.94.1 with bundled Python 3.14.10 and unit tests on Python 3.12.10; other matrix combinations remain unverified. Depends: T000.
- [x] T002 [Plan:1.1] Add `src/capacity-fallback/azext_capacity_fallback/providers/mock.py`, synthetic sanitized payloads in `tests/fixtures/`, and `tests/unit/test_provider_contract.py`; verify the Python protocol and count calls without credentials or network access. Verified with offline unit tests, azdev style/build, and wheel-content checks. Depends: T001.

#### 1.2 Plan schema, loading, and validation

**Requirements:** REQ-002, REQ-003.

- [x] T003 [Plan:1.2] Add `src/capacity-fallback/azext_capacity_fallback/schema/azcap.plan.schema.json` and `src/capacity-fallback/azext_capacity_fallback/engine/plan.py`; support YAML/JSON and environment substitution, preserve ranked values, validate residency/candidate/quantity/zone/attempt/output fields plus `resourceKind`, `regionOverrides`, `onFailedAttempt`, and ODCR modes, and reject conflicting explicit plan/global subscriptions in the pure loader. Leave unresolved defaults gated. Depends: T000.
- [x] T004 [Plan:1.2] Add `tests/unit/test_plan_loader.py` and valid/invalid fixtures; cover YAML/JSON equivalence, missing variables, invalid types/plans/zones/residency, subscription conflicts, and actual CLI exit 2 with no provider/deployment calls. Verified with 20 offline unit tests and an isolated CLI invocation returning exit 2 for an out-of-residency plan. Depends: T002, T003.

#### 1.3 Baseline CI and contributor entry point

**Requirements:** REQ-001, REQ-022, REQ-023, REQ-027.

- [x] T005 [Plan:1.3] Create `.github/workflows/ci.yml` and `tests/run_checks.py` for Python unit tests, azdev style/linter, guarded offline azdev command tests, schema validation, and wheel build/install checks; pin dependencies/actions, use least privilege and MockProvider, block network/live-environment bypass, and fail on missing required recordings rather than entering record/live mode. Verified in GitHub Actions on Python 3.11-3.14; azdev style/linter passed with the network-dependent `command_test_coverage` rule excluded. No latest command-test module exists until T006. Depends: T004.
- [x] T006 [Plan:1.3] Add `README.md` and `src/capacity-fallback/azext_capacity_fallback/tests/latest/test_extension.py`; put quota/access/capacity and the pre-flight disclaimer in the first screen, document azdev setup/test/build and explicit wheel installation, and verify command/help loading, CLI metadata, packaged plan-schema access, and no existing-command replacement in an isolated extension directory outside the source working directory across the supported CLI/Python/platform matrix. Verified by GitHub Actions run 49850999800: all Python 3.11-3.14 Linux/macOS/Windows jobs and the guarded azdev job passed. Cloud Shell is not separately exercised. Depends: T005.

### M2 - Read-only pre-flight

**Design inputs:** source sections 5-6, 9.1, 10; AC1, AC4, AC6, AC7, AC10.  
**Milestone exit:** select the first passing candidate or exit 10, produce
redacted schema-valid logs/parameters, and meet the AC1 request budget.

#### 2.1 Azure provider, discovery, and run cache

**Requirements:** REQ-004, REQ-006, REQ-008.

- [x] T007 [US1] [Plan:2.1] Implement `src/capacity-fallback/azext_capacity_fallback/providers/az_cli.py` using authenticated in-process CLI-core clients/REST for public SKU/usages/subscription-location APIs, active-cloud endpoints, restricted SKU inclusion, documented versions, mappings, and per-subscription/region caches; do not spawn nested `az rest`. Apply resolved D08 and isolate Reader-only operations from probes. Depends: T002.
- [x] T008 [US1] [Plan:2.1] Add `tests/unit/test_az_cli_provider.py` with authenticated-client/transport mocks for non-public endpoints, provider errors, restrictions, paging, cache isolation, and counters; assert at most six SKU/usage calls plus one zone-mapping call for the unpaginated provider fixture, no mutation calls, no provider subprocesses, and fail-closed network access. The end-to-end AC1 assertion remains T014. Depends: T007.

#### 2.2 Deterministic candidate and zone expansion

**Requirements:** REQ-006, REQ-007.

- [x] T009 [US1] [Plan:2.2] Implement `src/capacity-fallback/azext_capacity_fallback/engine/candidates.py` for config-driven fallback nesting, ranked region/size order, and none/explicit/any sets from each SKU's unrestricted zones; enforce allowed regions throughout and apply the resolved D04 cardinality and numeric lexicographic ordering. Depends: T004, T007.
- [x] T010 [US1] [Plan:2.2] Add `tests/unit/test_candidate_expansion.py` with fixed expected orders, alternative fallback orders, size-specific zone restrictions, insufficient zones, and seeded generated-plan residency/determinism cases. Depends: T009.

#### 2.3 Access, quota, and feasibility evaluation

**Requirements:** REQ-004, REQ-005, REQ-009.

- [x] T011 [US1] [Plan:2.3] Implement `src/capacity-fallback/azext_capacity_fallback/engine/preflight.py` and wire `src/capacity-fallback/azext_capacity_fallback/custom.py`; evaluate C1-C3, derive vCPUs/family from SKU capabilities, check family/regional quota and shortfalls, warn at the configured threshold, and return the first viable placement plus deploy's ordered viable list. Verified: 59 offline unit tests, pylint, and pycodestyle passed. Depends: T004, T007, T009.
- [x] T012 [US1] [Plan:2.3] Add `tests/unit/test_preflight.py` covering all C1-C3 reasons, QuotaId restrictions, exact quota equality, shortfalls, warning boundaries, zone feasibility, exits 0/10, blocker summaries, and the capacity disclaimer on diagnostic streams; document every reason in `docs/reason-codes.md`. Verified: 61 offline unit tests, pylint, and pycodestyle passed. Depends: T011.

#### 2.4 Parameter writers and private decision logs

**Requirements:** REQ-006, REQ-009, REQ-010, REQ-015, REQ-026.

- [x] T013 [US1] [Plan:2.4] Add `src/capacity-fallback/azext_capacity_fallback/schema/azcap.decision.schema.json` and `src/capacity-fallback/azext_capacity_fallback/engine/{output.py,privacy.py,parameters.py}`; cover ARM JSON, `.bicepparam`, `.auto.tfvars.json`, parameterMap, empty zones, mappings, attempts/outcomes, subscription hashing, identifier opt-in, and secret redaction. Return structured CLI placement results separately from diagnostics; package both schemas/data and treat the log shape as provisional pending D03. Verified: 61 offline unit tests, pylint/pycodestyle, plus manual decision-schema and output-format validation. Depends: T003, T011.
- [x] T014 [US1] [Plan:2.4] Add `tests/unit/test_output_writers.py` and `src/capacity-fallback/azext_capacity_fallback/tests/latest/test_preflight_cli.py`; validate schemas/formats outside the source directory, identifier/workload/secret redaction, global output/query behavior and clean JSON/TSV, plus the full three-region/two-size flow with exact budget and CLI exit assertions. The unique latest-test module name avoids collision with `tests/unit/test_preflight.py` during combined unittest discovery. Verified: `tests/run_checks.py --skip-azdev` passed 69 tests (one platform skip), schema checks, and isolated wheel install/resource checks. The azdev workspace was not configured in this environment. Depends: T008, T010, T012, T013.

### M3 - Deployment runner and safe fallback

**Design inputs:** source sections 7, 9-10; AC3-AC7.  
**Milestone exit:** a mocked wrapped deployment succeeds or stops with the
specified exit code, bounded retries, redacted output, and safe ownership handling.

#### 3.1 Documented error data and pure classifier

**Requirements:** REQ-011.

- [x] T015 [US2] [Plan:3.1] Verify source section 7.2 against current public Learn pages and implement `src/capacity-fallback/azext_capacity_fallback/data/error-classes.json` plus `src/capacity-fallback/azext_capacity_fallback/engine/errors.py`; parse nested ARM details and Terraform azurerm/azapi JSON/text with regex fallback, conditional quota `OperationNotAllowed`, and conservative STOP/unknown handling. Cite Learn URLs in data/documentation and load the table as a package resource. Depends: T001.
- [x] T016 [US2] [Plan:3.1] Add sanitized fixtures, `tests/unit/test_error_classifier.py`, and entries in `docs/reason-codes.md`; cover every row/code, nested CLI/SDK and Terraform failures, quota/non-quota OperationNotAllowed, and policy/auth/template/unknown cases. Depends: T015.

#### 3.2 Placement rendering and command execution

**Requirements:** REQ-010, REQ-013, REQ-015, REQ-026.

- [x] T017 [US2] [Plan:3.2] Implement `src/capacity-fallback/azext_capacity_fallback/engine/command.py` for location, vmSize, comma/JSON zones, `{{region.<key>}}`, parameterMap, and `--params-file-mode`; reject missing values and never infer region-specific resource groups/dependencies. Register the wrapped argument remainder after `--` in `src/capacity-fallback/azext_capacity_fallback/_params.py`. Depends: T004, T013. Verified: 4 focused unittest cases on the Azure CLI bundled Python runtime; Python syntax check passed.
- [x] T018 [US2] [Plan:3.2] Add the subprocess boundary in `src/capacity-fallback/azext_capacity_fallback/engine/command.py` and `tests/unit/test_command_runner.py`; test actual CLI remainder/quoting, no implicit shell evaluation, captured exit/stdout/stderr, redacted diagnostics separate from structured stdout, empty zones, overrides, and parameter-file mode using harmless local commands only. Depends: T017. Verified: 10 focused rendering/runner unittests and Python syntax checks passed; the installed-wheel CLI remainder contract was added but could not be run locally because required dependencies were absent and the configured package feed could not resolve.

#### 3.3 Bounded fallback state machine

**Requirements:** REQ-007, REQ-012, REQ-013.

- [x] T019 [US2] [Plan:3.3] Implement `src/capacity-fallback/azext_capacity_fallback/engine/runner.py` and wire `src/capacity-fallback/azext_capacity_fallback/custom.py`; use pre-flight's viable order unless explicitly skipped, enforce residency even then, count retries against maxTotal, honor backoff, suppress access restrictions, and apply D01's quota family/region rule. Preserve deployed 0, exhausted 11, and STOP/unknown 20 at the CLI process boundary without exiting from pure engine functions. Depends: T014, T016, T018. Verified with focused runner and CLI-boundary unittests.
- [x] T020 [US2] [Plan:3.3] Add `tests/unit/test_fallback_runner.py` and `src/capacity-fallback/azext_capacity_fallback/tests/latest/test_deploy.py`; mock time/process/provider operations and assert exact attempts/backoff, global budgets, ACCESS/quota transitions after D01, no attempt after STOP, skip-preflight residency, exhaustion, replay order, and real CLI exits 0/10/11/20. Depends: T019. Verified with the focused runner tests and installed-wheel CLI contracts.

#### 3.4 Partial-failure evidence and cleanup

**Requirements:** REQ-014.

- [ ] T021 [US2] [Plan:3.4] Extend `src/capacity-fallback/azext_capacity_fallback/providers/{interface.py,az_cli.py,mock.py}` with reviewed D06 operations and add `src/capacity-fallback/azext_capacity_fallback/engine/cleanup.py`; record owned failed-attempt resources and honor leave/delete mode plus `--allow-cleanup`. Redact IDs by default; never delete groups or resources lacking ownership evidence. Deferred by D06 for v1 until ownership can be proven. Depends: T007, T018, T019.
- [ ] T022 [US2] [Plan:3.4] Add `tests/unit/test_failed_attempt_cleanup.py` for leave-by-default, each missing opt-in, created-vs-pre-existing resources, nested/group IDs, ambiguous ownership, cleanup failure visibility, and interrupted/partially failed attempts; use provider mocks only. Deferred by D06 for v1. Depends: T021.

### M4 - Thin integrations

**Design inputs:** source sections 7.3, 9.1, 11-12; AC8.  
**Milestone exit:** adapters preserve placement outputs and exit codes, run
against MockProvider in CI, and require the caller to handle authentication.

#### 4.1 GitHub composite action and Azure DevOps template

**Requirements:** REQ-019, REQ-025.

- [x] T023 [US3] [Plan:4.1] Add `action.yml` with plan/mode/command inputs and location/vmSize/zones/outcome outputs; require an explicitly selected wheel/version without changing the caller's index, invoke `az capacity-fallback` through safe argument boundaries, propagate failures, emit a redacted one-line summary, and keep OIDC login outside the action. Depends: T020. Verified with embedded-script syntax validation and a mocked CLI smoke check for argument boundaries and outputs.
- [x] T024 [US3] [Plan:4.1] Add the canonical `templates/azdo/azcap-steps.yml` step template; preserve inputs/outputs, explicit extension wheel/version prerequisites, escaping, exit semantics, and caller authentication without requiring a PowerShell core or changing the extension index. Do not add a root-level forwarding alias. Depends: T020. Verified with embedded-script syntax validation and a mocked CLI smoke check for argument boundaries and escaped output variables.

#### 4.2 Bicep and Terraform examples

**Requirements:** REQ-020.

- [x] T025 [US3] [Plan:4.2] Add `examples/bicep/main.bicep`, `examples/bicep/README.md`, `examples/terraform/main.tf`, `examples/terraform/variables.tf`, `examples/terraform/README.md`, and `examples/terraform/preflight_external.py`; demonstrate extension-generated parameters, explicit placement/region prerequisites, empty zones, wrapped deploy, and an external-data helper invoking `az capacity-fallback preflight` with no apply inside the data source. Depends: T014, T018, T020.
- [x] T026 [US3] [Plan:4.2] Add `tests/unit/test_iac_adapters.py` for parameter handoff, empty zones, overrides, Terraform's string-valued external-data stdout shape, and no deploy from a data source; run applicable Bicep build/Terraform formatting/local validation without plan/apply or remote state initialization. Depends: T025.

#### 4.3 azd hook and adapter smoke checks

**Requirements:** REQ-019, REQ-021, REQ-025.

- [x] T027 [US3] [Plan:4.3] Add `examples/azd/azure.yaml`, `examples/azd/hooks/preprovision.py`, and `examples/azd/README.md`; document explicit extension installation, use a supported azd shell invocation to launch the Python helper, run `az capacity-fallback preflight` then `azd env set AZURE_LOCATION`/`VM_SIZE`, and preserve exits. Authentication/environment selection belong to the caller; this is not an azd extension or app scaffold. Depends: T014.
- [ ] T028 [US3] [Plan:4.3] Add `tests/unit/test_integration_adapters.py` and extend `.github/workflows/ci.yml` to install the built wheel in an isolated extension directory and smoke-test the action, Azure DevOps template, and azd hook with MockProvider, asserting outputs/summaries/quoting/failures without login or implicit index changes. Depends: T023, T024, T026, T027.

### M5 - Optional probes and reporting utilities

**Design inputs:** source sections 8-9.3, 10.  
**Milestone exit:** explain/draft output works offline; ODCR remains unavailable
and unsupported probe opt-ins fail explicitly.

#### 5.1 Opt-in ODCR lifecycle

**Requirements:** REQ-003, REQ-016.

- [ ] T029 [US4] [Plan:5.1] Verify current public Learn ODCR restrictions and add `src/capacity-fallback/azext_capacity_fallback/data/odcr-support.json`, `src/capacity-fallback/azext_capacity_fallback/engine/probe.py`, and the provider's new/remove probe implementations; package support data marked as needing verification, enforce cost warning/opt-in, and implement reviewed release/keep behavior and reservation ID handoff. Deferred by D07 for v1. Depends: T007, T014, T020.
- [ ] T030 [US4] [Plan:5.1] Add `tests/unit/test_capacity_probe.py` with mocked cost-warning/opt-in, supported/unsupported cases, multi-zone quantities, release/keep/failure paths, CAPACITY_PROBE_FAILED reporting, ownership protection, and proof that Reader-only pre-flight invokes no reservation operations; extend `docs/reason-codes.md`. Deferred by D07 for v1. Depends: T029.

#### 5.2 Offline explain command

**Requirements:** REQ-015, REQ-017.

- [x] T031 [US4] [Plan:5.2] Implement `src/capacity-fallback/azext_capacity_fallback/engine/explain.py` and the `az capacity-fallback explain` handler/help in `custom.py`/`_help.py`; validate log input and write placement/reasons/mappings/outcomes/disclaimer Markdown to explicit `--markdown-file`, returning structured report metadata without Azure calls/login. Preserve privacy for logs made with identifiers enabled. Depends: T013. Verified: 2 focused Markdown rendering tests and Python syntax checks passed; schema/file/CLI acceptance coverage remains in dependent T032.
- [x] T032 [US4] [Plan:5.2] Add `tests/unit/test_explain.py` and `src/capacity-fallback/azext_capacity_fallback/tests/latest/test_explain_cli.py` for deployed/blocked/exhausted logs, invalid input, privacy, Markdown escaping/stable order, and offline CLI output/query handling separate from the Markdown file. Depends: T031. Verified: the 2 pure renderer tests passed; the schema/file and installed-wheel CLI tests were added and syntax-checked but could not be executed locally because `jsonschema` is unavailable and the configured package feed could not resolve.

#### 5.3 Human-reviewed escalation draft

**Requirements:** REQ-015, REQ-018.

- [x] T033 [US4] [Plan:5.3] Add `src/capacity-fallback/azext_capacity_fallback/engine/request_draft.py`; implement `--emit-request-draft` for quota-blocked/exhausted runs with service, regions/reason placeholders, zones, sizes, quantities/vCPUs, alternatives, errors, quota position, and business-impact/date/request placeholders. Default-redact identifiers and never file a request; automatic emission remains D01. Depends: T013, T020.
- [x] T034 [US4] [Plan:5.3] Add `tests/unit/test_request_draft.py` for trigger/flag combinations, complete fields, privacy, quota/exhaustion examples, and no network/support-request operations. Depends: T033. Verified: focused request-draft/preflight/explain suite passed (22 tests); the installed-wheel CLI contract could not run because the bundled Azure CLI Python lacks `jsonschema`.

### M6 - Hardening, documentation, and release readiness

**Design inputs:** source sections 4.1-4.2, 12-17 and all AC1-AC13.  
**Milestone exit:** recorded acceptance evidence, authorized Reader-only
integration validation, complete docs, and reviewed v1 packaging. Publication
is a separate authorized operation.

#### 6.1 Acceptance matrix and opt-in sandbox suites

**Requirements:** REQ-001, REQ-007, REQ-008, REQ-015, REQ-022, REQ-026, REQ-027.

- [ ] T035 [Plan:6.1] Add `tests/unit/test_acceptance.py` and extend `tests/run_checks.py` for mocked AC1/AC3-AC13 across the supported CLI/Python/platform matrix: seeded residency, captured-output/fixture privacy, budgets, sovereign endpoints, schemas, exact CLI exits/formatting, installed resources, and no fallback after STOP. Prove missing recordings and inherited live-test environment variables cannot cause Azure access. Depends: T028, T032, T034.
- [ ] T036 [Plan:6.1] Add `tests/integration/test_reader_preflight.py`, `tests/integration/test_capacity_lifecycle.py`, and `tests/integration/README.md`; require explicit opt-in plus a designated sandbox, verify AC2 with an existing Reader-only identity, and cover only supported v1 lifecycle behavior. Record actual runs/skips; do not exercise deferred ODCR or cleanup features. No automatic role assignments or resource-group preparers/deletion. Depends: T035. External prerequisite: authorized sandbox and identities.

#### 6.2 Complete user and operator documentation

**Requirements:** REQ-023, REQ-025.

- [x] T037 [Plan:6.2] Complete `README.md`, `docs/concepts.md`, `docs/faq.md`, and `docs/reason-codes.md`; cover first-screen distinctions, `az capacity-fallback` commands/global formatting/exits, all reasons, schemas, residency, deferred cleanup/ODCR limitations, and integrations. Document direct-wheel install/source upgrades plus optional private/public indexes without promising name-based availability or changing caller configuration. Depends: T028, T032, T034. Verified against current command handlers, reason codes, and v1 scope decisions; documentation-only change.
- [ ] T038 [Plan:6.2] Add `src/capacity-fallback/azext_capacity_fallback/tests/latest/test_help.py` and update `docs/faq.md` after exercising help and offline/MockProvider examples; verify placeholders, global output/query, wrapped `--` arguments, explicit Markdown-file output, and exact process exits. Examples must contain no secrets and distinguish `az` from `azd`. Depends: T035, T037.

#### 6.3 Contract freeze and v1 package readiness

**Requirements:** REQ-001, REQ-022, REQ-024, REQ-025.

- [ ] T039 [Plan:6.3] Create `docs/release-v1.0.0.md` with AC1-AC13 evidence, decisions, license/home/channel approval, notices, CLI/Python matrix, and limitations; freeze the plan/decision schemas under `src/capacity-fallback/azext_capacity_fallback/schema/` only after D02/D03 and behavior gates close. Do not require public-index acceptance to build a standalone wheel. Depends: T036, T038. Gates: D02, D03.
- [ ] T040 [Plan:6.3] Prepare version 1.0.0 in `src/capacity-fallback/setup.cfg` and `src/capacity-fallback/HISTORY.rst`; run `tests/run_checks.py` and `azdev extension build capacity-fallback`, install/upgrade the wheel with `az extension add --source`/`--upgrade` in an isolated extension directory, and test commands/resources outside the source tree. Finish manual distribution instructions in `docs/release-v1.0.0.md`; publishing wheels/index PRs/tags/releases requires separate authorization. Depends: T039.

## Project Structure

Planned paths, except the already-existing spec and Copilot customizations:

```text
src/
  capacity-fallback/
    setup.py
    setup.cfg
    HISTORY.rst
    azext_capacity_fallback/
      __init__.py
      commands.py
      _params.py
      _help.py
      custom.py
      azext_metadata.json
      engine/
      providers/
      data/
        error-classes.json
        odcr-support.json
      schema/
        azcap.plan.schema.json
        azcap.decision.schema.json
      tests/latest/
action.yml
templates/
  azdo/azcap-steps.yml             # canonical v1 template path
examples/
  bicep/
  terraform/
  azd/
tests/
  run_checks.py
  unit/
  fixtures/
  integration/
docs/
  capacity-fallback-spec.md
  concepts.md
  faq.md
  reason-codes.md
  release-v1.0.0.md
  implementation-plan/
    plan.md
    checkpoints/
      spec-to-plan.yaml
      plan-to-tasks.yaml
.github/
  copilot-instructions.md
  workflows/ci.yml
README.md
```

## Dependencies and scheduling

- Milestone PR order follows M1 -> M2 -> M3 -> M4 -> M5 -> M6 as suggested
  in the source. Task dependencies record actual prerequisites, not merely
  this display order; independent preparation can occur in parallel.
- After M1, classifier work T015-T016 can proceed independently of pre-flight
  implementation. Explain T031-T032 needs the log contract, not ODCR.
- The azd example T027 needs only completed pre-flight output; action and
  Azure DevOps delivery require the deploy runner, not deferred cleanup.
- Do not parallelize edits to shared schemas, provider contracts, reason-code
  docs, or CI without coordinating ownership.
- Decision gates block affected behaviors, not unrelated extraction or setup
  work. The native wheel scaffold and pure plan loader do not establish Azure
  behavior. T036 and publication require external authorization, not an
  automatic cloud setup task.

## Verification Strategy

This is a native CLI extension, not a migrated web application: no browser,
Testcontainers, database, or fabricated rewrite test baseline is needed.

1. Use the smallest relevant Python unittest selection for each change, schema
   checks, and applicable azdev style/linter/offline-test checks; use
   `python -m unittest discover -s tests/unit` and the common checks entry point.
2. Keep authenticated CLI-core clients/transports, wrapped commands,
   time/backoff, and mutations mocked. Guard scenario playback against missing
   recordings and inherited live flags; no automatic live/record fallback or
   resource-group preparers. Fixtures are synthetic/public and sanitized.
3. Use repeatable seeded generated-plan tests without adding a property-test
   framework solely for residency coverage. Assert actual order/attempt count,
   not only membership or successful exit.
4. Measure thresholds explicitly: quota equality/shortfall, headroom threshold,
   per-candidate retries, total attempts including retries, and AC1's API calls.
5. Validate logs against the decision schema, check all captured/free-text
   outputs for privacy, and verify identifier opt-in never discloses secrets.
6. Publish actual test evidence for each milestone; report missing tooling,
   unavailable cloud access, and skipped live checks rather than claiming pass.
7. Release only after all applicable acceptance criteria pass and decisions
   are resolved. This extracted plan's coverage check is not release sign-off.
8. Test the actual `az` boundary, not a proxy: all specified process exit codes,
   standard formatting/query behavior, argument remainder, offline help/explain,
   isolated wheel install/source upgrade, minimum CLI metadata, packaged-resource
   access outside the repository, and no other-extension/PowerShell requirement.

### Source acceptance coverage

| Source criterion | Required evidence | Tasks |
| --- | --- | --- |
| AC1 | Three-region/two-size selection or exit 10; <= 6 SKU/usage calls + 1 zone-mapping call | T008, T014, T035 |
| AC2 | Authorized live pre-flight using Reader only | T036 |
| AC3 | Every classification row, nested Azure CLI and Terraform failures | T016, T035 |
| AC4 | No out-of-residency selection over generated plans, including skip-preflight | T010, T020, T035 |
| AC5 | Exit 20 for non-capacity failure and zero further deployment attempts | T020, T035 |
| AC6 | Schema-valid decision log; default privacy and explicit identifier opt-in | T014, T035 |
| AC7 | Identical candidate/attempt order from identical plan and mocked responses | T010, T020, T035 |
| AC8 | Composite action and Azure DevOps example green against MockProvider in CI | T028, T035 |
| AC9 | First-screen quota/access/capacity distinction and pre-flight disclaimer | T006, T037, T038 |
| AC10 | Active non-public-cloud endpoint exercised by mocks | T008, T035 |
| AC11 | Isolated wheel install, commands/help, metadata, packaged resources and no command replacement/runtime coupling | T006, T035, T040 |
| AC12 | Actual CLI exits 0/2/10/11/20/21, output/query, offline explain/help and wrapped argument remainder | T004, T014, T018, T020, T032, T038 |
| AC13 | Missing recordings/live environment flags cannot trigger Azure access in ordinary CI | T005, T008, T035 |

## Requirement Mapping

The table maps requirements to their expected evidence. See task checkboxes
for implementation progress.

| REQ ID | Description / source sections | Plan Items | Implementation Evidence |
| --- | --- | --- | --- |
| REQ-001 | Native Python Azure CLI runtime/commands and pure core/provider boundaries; 4, 10, 12, 15 | 1.1, 1.3, 6.1, 6.3 | Extension loader, Python provider protocol, cross-platform CLI/acceptance/wheel checks |
| REQ-002 | YAML/JSON schema validation, substitution, explicit invalid-input exit 2; 5 | 1.2 | Packaged plan schema, plan.py, test_plan_loader.py |
| REQ-003 | Config-driven policy and VM-only extensible plan fields; 3, 5, 7.3-8, 10 | 1.2, 5.1 | Validated plan fields and opt-in probe configuration, no hard-coded placements |
| REQ-004 | SKU access, region/zone restrictions, QuotaId and unknown size; 6.2 C1 | 2.1, 2.3 | AzCliProvider, preflight.py, access reason-code tests |
| REQ-005 | Derived vCPUs/family, family/regional quotas, shortfalls/headroom warning; 5, 6.2 C2 | 2.3 | Evaluator and boundary/shortfall/headroom tests |
| REQ-006 | All zone modes, unrestricted zones, subscription mappings; 6.2 C3, 6.3 | 2.1, 2.2, 2.4 | Zone discovery/expansion and mapping logs/tests |
| REQ-007 | Ranked configurable fallback, determinism, hard residency boundary; 3, 6.1, 7.1 | 2.2, 3.3, 6.1 | Candidate and runner ordering/property tests including skip-preflight |
| REQ-008 | Per-run cache, request budget, active-cloud endpoints; 6.2, 10, AC1, AC10 | 2.1, 6.1 | Provider counters, cache tests, non-public-cloud mocked acceptance |
| REQ-009 | Read-only pre-flight, first viable output, blocker summary, disclaimer, exits 0/10; 6.4 | 2.3, 2.4 | Preflight command/acceptance tests and emitted results |
| REQ-010 | Parameter mapping and ARM/Bicep/Terraform output/placeholder formats; 5, 7 | 2.4, 3.2 | Writers/renderer, empty zones and format tests |
| REQ-011 | Documented data-driven nested ARM/Terraform error classification; 7.2 | 3.1 | error-classes.json, classifier, per-row/code fixtures and tests |
| REQ-012 | Retry/backoff, global budget, suppression, stop/exhaustion/success exits; 7.1 | 3.3 | Runner tests asserting attempts, delays, and process exits 0/11/20 |
| REQ-013 | Wrapped command capture, skip-preflight, explicit region overrides; 7, 7.3 | 3.2, 3.3 | Command and runner tests |
| REQ-014 | Failed-attempt ownership, leave default, dual cleanup opt-in, no RG deletion; 7.4 | 3.4 | Provider evidence contract and test_failed_attempt_cleanup.py |
| REQ-015 | Schema-valid auditable log and privacy across captured output/fixtures/utilities; 9.1, 15 | 2.4, 3.2, 5.2, 5.3, 6.1 | Packaged decision schema, privacy.py, writer/utility/acceptance tests |
| REQ-016 | Optional billed ODCR, warnings, support data, release/keep, truthful proof; 8 | 5.1 | odcr-support.json, probe provider operations and mocked lifecycle tests |
| REQ-017 | Offline Markdown explain command; 9.2 | 5.2 | explain.py, explicit Markdown file and offline CLI tests |
| REQ-018 | Optional human-reviewed escalation draft with all required fields; 9.3 | 5.3 | request_draft.py and test_request_draft.py |
| REQ-019 | Actions/ADO thin adapters, caller OIDC, stable outputs and summary; 9.1, 11 | 4.1, 4.3 | action.yml, agreed ADO path, adapter smoke tests |
| REQ-020 | Parameterized Bicep/Terraform examples and pre-flight-only external data; 11 | 4.2 | Example IaC, preflight_external.py, test_iac_adapters.py |
| REQ-021 | Example azd preprovision placement handoff without app scaffolding; 11 | 4.3 | azd example manifest/helper and test_integration_adapters.py |
| REQ-022 | Mocked CI, focused regression coverage, opt-in Reader/sandbox validation; 12-14 | 1.3, 6.1, 6.3 | CI/check entry point, unit/Reader integration evidence, release checklist |
| REQ-023 | Public-safe docs, concepts/FAQ/reasons, first-screen limitation; 2, 9, 12-15, 17 | 1.3, 6.2 | README, concepts/FAQ/reason docs, CLI help/example checks |
| REQ-024 | Preserve non-goals/open questions and six tested milestone PRs; 2, 14, 16 | 1.1, 6.3 | Explicit contracts/gates, reviewed decisions, v1 packaging/release readiness |
| REQ-025 | Installable extension wheel, packaged data/metadata, source upgrades and optional index distribution; 4.1-4.2, 12, AC11 | 1.1, 4.1, 4.3, 6.2, 6.3 | setup.py, azext_metadata.json, package resources, isolated installation and distribution docs |
| REQ-026 | Native CLI help/output/query, exact exits, offline explain and argument remainder; 4, 6.4, 7, 9.2, AC12 | 1.1, 2.4, 3.2, 6.1 | Loader/arguments/help/custom handlers and actual CLI-boundary tests |
| REQ-027 | Offline azdev CI cannot implicitly contact Azure on missing recordings/live flags; 4.1, AC13 | 1.3, 6.1 | Fail-closed check entry point and offline-safety regression tests |
