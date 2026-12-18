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
azdev extension add capacity-fallback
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

### Manually publish a GitHub Release wheel

The [Release wheel workflow](.github/workflows/release.yml) runs only through
`workflow_dispatch` on `main`; merging code or pushing a tag does not publish
anything. It builds from the selected run's commit in a hash-locked Linux
Python 3.12 environment, runs offline unit/schema/wheel checks, and installs
the exact exported wheel into a separate temporary Azure CLI extension
directory to verify all three command help pages outside the source tree.
The wheel is built from a fresh temporary source copy that excludes generated
build, egg-info, and bytecode caches, including when a local checkout is reused.
A separate invocation of the reusable CI workflow must also pass the full
supported-platform matrix and azdev style/linter/guarded command checks before
publication. The release build does not run azdev setup or resolve additional
dependencies after the locked install.

Before the first publication:

1. Review the applicable acceptance, schema, ownership, and release decisions
   in [TODO.md](TODO.md). A preview does not close the live Reader-only or
   provisional decision-log gates.
2. Configure the GitHub environment **`github-release`** with the required
   reviewers and deployment-branch restriction to `main`. The workflow uses
   this environment for its publishing job. GitHub may create a missing
   environment without protection rules; the workflow alone does **not**
   configure or guarantee an additional approval gate.
3. Ensure repository/organization rules allow that job's `GITHUB_TOKEN` to
   create tags and releases. No Azure credentials, PAT, or index changes are
   required.
4. Choose the package version in `src/capacity-fallback/setup.cfg` through a
   reviewed change. The workflow derives `v<version>` and the wheel filename
   from that version; it does not bump versions or commit changes.

After the workflow is merged into `main`, open **Actions > Release wheel >
Run workflow**, select `main`, and leave **prerelease** enabled for a preview.
The current `0.1.0.dev0` package can only be published as a prerelease. A final
version and an explicitly false `azext.isPreview` value in the exported
wheel's `azext_metadata.json` are both required before disabling that input.
Change version and preview metadata together through review; neither replaces
human v1 acceptance or release sign-off.

The build job has read-only repository access. After any configured
environment approval, a separate publishing job downloads that run's checked
bundle by its immutable artifact ID, verifies the exact wheel and `SHA256SUMS`
against the build job's digest, creates a new tag at the tested commit, and
uses `gh release create` with the wheel and checksum so the CLI uploads to and
publishes that exact draft, without a separate tag-based draft lookup.
An empty or invalid artifact ID fails before downloading anything; the workflow
never falls back to downloading every artifact in the run.
Existing tags/releases/assets are not overwritten. A failed publication may
leave a new tag or draft release; inspect and resolve it manually before
retrying rather than moving tags or replacing published assets. Releases are
not automatically marked as the repository's latest release.

Release validation runs have separate CI concurrency groups. Bundles use
attempt-specific names so **Re-run all jobs** can create a fresh immutable
artifact; a publish-only retry retains the original build artifact ID.
Publication concurrency is per version tag, so different versions do not
replace one another's pending publish jobs. Repeated requests for the same
version are duplicates, not a FIFO queue: only one release of a version can
succeed, and existing tags are never moved.
Bundles request 90-day retention to cover the environment approval/run window.
Ensure repository/organization artifact-retention policy permits this before
dispatching; artifacts are not permanent release hosting.

The release body and successful workflow summary include the actual
installation URL:

```text
az extension add --source "https://github.com/<owner>/<repo>/releases/download/v<version>/capacity_fallback-<version>-py3-none-any.whl" --yes
az extension add --upgrade --source "https://github.com/<owner>/<repo>/releases/download/v<version>/capacity_fallback-<version>-py3-none-any.whl" --yes
```

These are URL templates, not a claim that a release already exists. Verify a
downloaded wheel against the release's `SHA256SUMS` before installing it.
For a private repository, authenticate and download the asset first, then use
its local path with `az extension add --source`. GitHub hosting does not add
the extension to an Azure CLI index or enable installation by name.

For a local build that retains the same CLI-verified wheel without publishing:

```powershell
$env:AZCAP_OFFLINE_ONLY = "1"
python tests\run_checks.py --wheel-output dist
```

This requires the azdev setup above. Add `--skip-azdev` for local development
checks; the release build uses this option because its separate CI dependency
runs the full azdev checks. The runner refuses to replace an existing wheel
and removes incomplete output if its own export fails or is interrupted.

The release dependency lock is
[requirements-release.txt](tests/requirements-release.txt). Linux Python 3.12
CI installs it with `--require-hashes --only-binary=:all:`. Review regenerated
pins/hashes and that CI result when updating dependencies. To regenerate with
uv (without adding an index URL or credentials to the lock):

```powershell
uv pip compile tests\requirements-ci.txt --python-version 3.12 --python-platform x86_64-unknown-linux-gnu --generate-hashes --no-annotate --no-header --output-file tests\requirements-release.txt
```

Keep only SHA-256 hash records if a package mirror emits additional legacy
hash algorithms. Do not remove any package pin or its SHA-256 records.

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

CI runs the wheel checks in its Python matrix and uses `--skip-wheel` in the
azdev job: azdev 0.2.15 requires setuptools `<80`, while the extension build
requires setuptools `>=84.2.1`.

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
