# Frequently asked questions

## Does a successful pre-flight mean Azure has capacity?

No. Pre-flight is read-only and confirms access, quota, and zone feasibility.
Azure allocation can still fail when the deployment is attempted.

## Does pre-flight change my login, subscription, or cloud?

No. It uses the authenticated in-process Azure CLI context and active cloud.
It does not log in, change defaults, or change the extension index.

## What permissions does pre-flight need?

Pre-flight is designed for a Reader identity. It makes no deployment,
reservation, cleanup, quota-increase, or support-request calls.

## How are zones interpreted?

Plans use logical zone numbers. The extension discovers the subscription's
logical-to-physical mapping and uses only unrestricted zones for the requested
VM size. `zones.mode: any` requires pre-flight; when pre-flight is skipped,
use `none` or `explicit`.

## Can fallback leave my allowed regions?

No. Every plan region must be listed in `residency.allowedRegions`. The
allowlist remains a hard boundary even when `--skip-preflight` is used.

## What happens after a deployment failure?

Capacity failures may retry within the configured attempt budget. Access and
quota failures follow their distinct suppression rules. Policy,
authentication, template, and unknown failures stop without another attempt.
See [reason codes](reason-codes.md).

## Are failed resources deleted automatically?

No. v1 supports only `onFailedAttempt: leave`; plans requesting
`delete-deployment-resources` fail validation. Do not assume partial resources
are removed.

## Can I enable an ODCR probe?

No. ODCR probes are deferred for v1, and `odcr.probe: true` fails plan
validation. Pre-flight never creates reservations or claims live capacity.

## How do I install or upgrade the extension?

Build or obtain a compatible wheel, then install it from its explicit local
path:

```text
az extension add --source <wheel-path> --yes
az extension add --source <wheel-path> --yes --upgrade
```

No extension-index entry is published. A private or public index is optional
and separately authorized; the extension does not change the caller's index.

## How do I use the commands?

These are Azure CLI commands (`az`), not `azd` commands:

```text
az capacity-fallback --help
az capacity-fallback preflight --plan <plan-file> --output json
az capacity-fallback deploy --plan <plan-file> -- <deployment-command> <arguments>
az capacity-fallback explain --log <decision-log> --markdown-file <report.md> --output json
```

The deploy command accepts `{{location}}`, `{{vmSize}}`, `{{zones}}`, and
`{{zones:json}}` placeholders. Use `{{subscriptionId}}` to pass the resolved
subscription to a custom wrapper. Direct `az deployment` commands are bound
to that subscription automatically; conflicting values fail. Argument
boundaries after `--` are preserved without shell evaluation.
On Windows, use the bare `az deployment` command to launch the Azure CLI
module directly. Wrapped `.cmd` and `.bat` launchers are rejected because
Windows can run them through a shell.
Use `--query location --output tsv` to select one
field from a structured command result. The explain command is offline and
writes Markdown only to the explicit `--markdown-file` path. It rejects a
destination that refers to the input decision log, including a symlink or
hard link. Report metadata remains available to Azure CLI output and query
options.

## How do I run the integrations?

The GitHub action requires a local `extension-wheel` path and plan path. Set
`mode` to `preflight` or `deploy`; for deploy, pass `command` as a JSON array
of executable and argument strings. The Azure DevOps template accepts a
command array and exposes `location`, `vmSize`, `zones` (JSON), and `outcome`
as step output variables. Both integrations require Azure CLI, Python, and
authentication established by the caller.
The GitHub action reports failure categories and available blocker/attempt
counts without forwarding installer or wrapped-command output.

The Azure Developer CLI example runs the preprovision helper and sets
`AZURE_LOCATION` and `VM_SIZE`; it is not an azd extension. Bicep and Terraform
examples hand off placement parameters but do not run `apply` or deploy Azure
resources.

## Which exit codes should a pipeline handle?

| Code | Meaning |
| ---: | --- |
| 0 | Success. |
| 2 | Invalid plan or command input. |
| 10 | No candidate passed pre-flight checks. |
| 11 | Deployment attempts were exhausted. |
| 20 | A non-fallback deployment failure stopped the run. |
| 21 | Provider/API, CLI infrastructure, capacity-probe, or output I/O failure. |

Use Azure CLI's `--output` and `--query` options to select structured result
fields. The wrapper propagates deployment failures rather than converting
them into successful pipeline steps.
