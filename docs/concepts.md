# Capacity-fallback concepts

## Access, quota, and capacity are different

- **Access** asks whether the subscription can use the requested VM size in a
  region and logical zone.
- **Quota** compares current usage plus requested vCPUs with the applicable
  VM-family and regional core limits.
- **Capacity** is whether Azure can allocate the VMs now. A read-only
  pre-flight cannot establish this; only a deployment attempt can prove
  allocation. Capacity reservation probes are not supported in v1.

Pre-flight is read-only and uses the caller's authenticated Azure CLI context.
It checks access, quota, and zone feasibility; passing all checks means only
that a candidate is eligible to try.

## Candidate selection and residency

The plan supplies ranked regions and sizes, a fallback order, and a hard
`residency.allowedRegions` list. Candidates outside that list are never tried,
including when pre-flight is skipped.

Zone mode `none` requests regional placement. Mode `explicit` uses only the
listed logical zones. Mode `any` discovers unrestricted zones and requires the
configured minimum count. The extension uses each size's own unrestricted
zones and maps logical to subscription-specific physical zones. It tries
minimum-size combinations first, ordered by cardinality and then numeric
lexicographic order; it does not assume that logical zone numbers map
identically across subscriptions.

## Deployment fallback

`az capacity-fallback deploy` runs the command and argument tokens supplied
after `--`; it does not evaluate them through a shell. Placement placeholders
such as `{{location}}`, `{{vmSize}}`, and `{{zones}}` are rendered for each
candidate. A plan may also provide a parameter file destination and region
overrides.

The runner enforces the global attempt budget, per-candidate retries, and
backoff. Allocation-capacity failures may retry; access and quota failures
have separate suppression rules. Policy, authentication, template, and
unknown failures stop without trying another candidate. See
[reason codes](reason-codes.md) for the distinctions and the corresponding
exit behavior.

Failed-attempt resources are left in place in v1. Delete-mode plans are
rejected because the supported deployment contract cannot yet prove which
resources belong to an attempt. ODCR probe plans are also rejected; no
reservation is created and no probe can justify a capacity claim.

## Outputs and privacy

Azure CLI's normal `--output` and `--query` options apply to command results.
Decision logs use the `azcap/decision/v1` schema and redact subscription,
tenant, workload, and resource identifiers by default. `--include-identifiers`
is an explicit opt-in for identifiers only; credentials, tokens, and secrets
remain redacted.

Parameter files and integration outputs contain placement data such as region,
VM size, zones, and outcome. They are not authentication artifacts. Keep plan
files and any deployment-specific parameters under the caller's normal
configuration and secret-management controls.

## Installation and integrations

The extension is distributed as a wheel. Install an explicitly selected local
wheel with `az extension add --source <wheel-path> --yes`; use `--upgrade` when
replacing an installed version from a direct source. The project is not
published in an extension index, and installation does not change the caller's
index configuration.

The [GitHub composite action](../action.yml) and
[Azure DevOps step template](../templates/azdo/azcap-steps.yml) expect a
compatible local wheel, Azure CLI, Python, and caller-managed authentication.
Neither integration logs in or requests additional permissions. The
[Azure Developer CLI hook](../examples/azd/README.md) and
[Bicep](../examples/bicep/README.md) and
[Terraform](../examples/terraform/README.md) examples demonstrate placement
handoffs; the IaC examples do not provision resources.
