# Human review and decision checklist

This checklist records work that needs a maintainer, sandbox owner, or schema
owner. Green offline CI and resolved review comments do not establish live
Azure acceptance, approve an external contract, or authorize publication.

The two outstanding "needs a closer look" concerns are **AC2: Reader-only
sandbox validation** and **D03: decision-log schema alignment**. They are
explained below alongside the related human release decisions.

The [specification](docs/capacity-fallback-spec.md) and
[implementation plan](docs/implementation-plan/plan.md) remain the sources of
truth. This checklist does not resolve a decision, waive an acceptance
criterion, or authorize Azure operations. When completing an item, record its
owner, date, decision, and a link to reviewed evidence. Keep credentials,
subscription/resource identifiers, and private schemas out of this file and
public evidence.

## Before merging the current development PR

- [ ] **H1 - Record the merge scope and disposition of the open gates.**
  **Who:** repository maintainer.
  **Needed:** explicitly decide whether to hold the development PR for AC2
  completion or accept it as unreleased development work with named follow-up
  ownership. Acknowledge that D03 remains provisional and blocks public
  contract freeze until alignment is accepted or explicitly deferred.
  **Why:** "no open issues" in an automated review is not human approval of
  these outstanding gates. Merging code must not imply production readiness,
  v1 acceptance, or a schema compatibility promise.
  **Done when:** the PR records the maintainer's decision and links any
  outstanding work to an owner. No deferral or waiver is recorded by adding
  this checklist.

- [ ] **H2 - Review acceptance evidence and reconcile the existing backlog.**
  **Who:** maintainer and test/release reviewer.
  **Needed:** review the final PR revision and its required CI checks against
  [AC1-AC13](docs/capacity-fallback-spec.md#13-acceptance-criteria). Distinguish
  mocked tests, installed-wheel CLI contracts, live evidence, and untested
  claims. Reconcile T028, T035, and T038 with the tests and CI evidence that
  already exist; their unchecked boxes are not proof that all that code is
  missing. Update historical validation notes only after reviewing evidence.
  **Why:** the plan contains older completion notes, while later commits added
  coverage. Neither file existence nor green CI alone proves every acceptance
  criterion, and AC2 is still unverified.
  **Done when:** reviewed evidence identifies met, partial, and outstanding
  criteria, and the task statuses agree with it. Confirm the final-head CI is
  green before merging; do not extend certification claims to Cloud Shell or
  later Azure CLI versions without evidence.

## Before full v1 acceptance or release

These are real outstanding tasks, not automatically completed by a development
merge. H1 determines the current PR's disposition; the gates below still apply
to the acceptance, contract freeze, and publication work they govern.

- [ ] **H3 - Authorize the Reader-only sandbox validation (AC2 / T036).**
  **Who:** maintainer and sandbox/access owner.
  **Needed:** designate a sandbox subscription, permitted test scope, and an
  existing identity whose effective access is Reader-only at the required
  scope. Verify it does not inherit broader permissions that would mask a
  permission requirement. Arrange authentication privately and explicitly
  authorize the read-only run.
  **Why:** transport mocks cannot prove real Azure RBAC suffices. A successful
  run under Contributor/Owner would not demonstrate Reader-only compatibility.
  **Done when:** the test owner has approved scope and access evidence, with
  an agreed handling process for redacted results. Do not automatically grant
  roles or change caller login, cloud, or subscription defaults.

- [ ] **H4 - Review the live-test safeguards, then obtain AC2 evidence.**
  **Who:** test owner and maintainer, after H3.
  **Needed:** commission and review the opt-in integration harness described
  by T036 before running it: the repository does not yet contain a
  `tests/integration/` suite. Require independent explicit opt-in and sandbox
  selection; ordinary CI must remain offline and must never record missing
  scenarios. Then run the Reader-only pre-flight test and review the result.
  **Why:** authorization alone is not validation, and no existing live-suite
  command should be assumed to exist. The test must exercise actual discovery
  without adding resource-write permissions or confusing quota/access with
  capacity.
  **Done when:** reviewed, redacted evidence records the tested commit, CLI
  and Python versions, cloud, Reader-only permission verification, command/test
  outcome, and absence of resource mutations. Failures or skips remain open.
  Any deployment lifecycle testing needs separate explicit authorization;
  AC2 does not authorize deployments, reservations, or cleanup.

- [ ] **H5 - Resolve decision-log schema alignment (D03).**
  **Who:** maintainer and the external heatmap schema owner.
  **Needed:** decide whether the provisional `azcap/decision/v1` format should
  align with the external capacity-signals/heatmap contract. Obtain a
  public-safe compatibility requirement, or explicitly approve deferring the
  integration. If alignment changes fields or semantics, agree compatibility
  and migration handling before changing or freezing the schema.
  **Why:** downstream consumers may depend on field meanings, not just
  schema-valid JSON. Automated tests cannot decide another system's contract
  or accept a future breaking change on its owner's behalf.
  **Done when:** record reviewed alignment or explicit deferral in
  [specification section 16](docs/capacity-fallback-spec.md#16-open-questions)
  and [gate D03](docs/implementation-plan/plan.md#decision-gates-and-specification-gaps),
  with required implementation/tests completed before T039 contract freeze.
  Do not fetch or copy internal/confidential schemas into this repository.

- [ ] **H6 - Approve repository ownership and distribution choices (D02).**
  **Who:** repository owner and prospective release maintainer.
  **Needed:** confirm the intended long-term repository home and publication
  responsibility. Manual GitHub Release wheel assets were selected as the
  direct distribution route on 18 Dec 2026; the workflow implements that
  choice without publishing a release. Private-index or public-catalog
  distribution would be a separate future decision.
  **Why:** hosting, publishing, support ownership, and an organization transfer
  are governance decisions, not consequences of building a wheel.
  **Done when:** document the approved home, responsible publisher, and chosen
  route for T039-T040. MIT licensing is already resolved; do not reopen it or
  imply Microsoft ownership/support. Public index listing is optional and is
  not required for local wheel build/install.

- [ ] **H7 - Review release readiness and separately authorize publication.**
  **Who:** release maintainer, after the applicable gates above close.
  **Needed:** review T039-T040's acceptance record, supported CLI/Python/OS
  matrix, notices, limitations, version/changelog, and direct-wheel
  install/upgrade evidence in isolated CLI directories outside the source
  tree. Ensure release documentation exists before announcing v1.0.0.
  Configure required reviewers and a `main` branch restriction for the manual
  workflow's `github-release` environment; a missing environment can otherwise
  be created without protection rules. See the
  [release instructions](CONTRIBUTING.md#manually-publish-a-github-release-wheel).
  **Why:** the current development wheel and offline CI are not a completed
  release checklist. Users need an accurate support/compatibility statement
  and a verified installation/update path.
  **Done when:** the release reviewer signs off the evidence and explicitly
  authorizes the particular tag, release, wheel hosting, or index submission
  to be performed. Do not claim name-based installation works before an
  approved index entry exists. Approval to merge is not approval to publish.

## Future scope, not a v1 merge or release blocker

- [ ] **H8 - Decide whether VMSS Flexible instance mix belongs in v2.**
  **Who:** maintainer/product owner.
  **Needed:** evaluate mixed-size VMSS Flexible orchestration as an alternative
  to sequential size fallback, as raised in specification section 16.5.
  **Why:** this could change the placement model, parameters, and operational
  assumptions; it should not be silently added to the existing runner.
  **Done when:** record a v2 scope decision or explicit deferral. No v1 change
  is required merely because the question remains open.

## Already decided; do not treat as missing v1 implementation

- Failed-attempt cleanup is **leave-only** for v1 (D06); delete-mode plans are
  rejected. Implementing cleanup is deferred until ownership can be proven.
- ODCR probes are **deferred for v1** (D07); probe-enabled plans are rejected.
  They are not part of Reader-only validation.
- The project license is MIT. Other resolved gates remain resolved unless a
  maintainer explicitly approves a separate specification change.
