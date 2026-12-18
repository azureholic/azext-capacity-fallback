# Terraform placement adapter

This example shows two thin, alternative handoffs:

- The `external` data source runs read-only
  `az capacity-fallback preflight` and exposes the selected placement to
  Terraform.
- The extension's deploy wrapper can write a generated
  `terraform.auto.tfvars.json` for each candidate before invoking the caller's
  Terraform deployment command.

The included Terraform configuration only returns placement outputs; it does
not define Azure resources. Add and review your own resources before using a
deployment command.

## Prerequisites

- Terraform 1.4 or later and Python available on `PATH`.
- Azure CLI with an explicitly installed compatible capacity-fallback wheel.
  Build the wheel using the repository
  [README](../../README.md); this example does not assume a published package
  index.
- The caller has selected and authenticated the intended Azure CLI
  subscription. The data source does not log in, change subscriptions, or
  provision Azure resources.
- A valid capacity plan with the intended residency boundary and explicit
  `regionOverrides` for every candidate region. Provide an existing
  region-matched resource group and any region-dependent network or storage
  IDs required by your actual resources. Do not guess or reuse them across
  regions.

For deploy-wrapper mode, map the generated Terraform parameter names and use
the auto-loaded filename:

```yaml
parameterMap:
  location: location
  vmSize: vm_size
  zones: availability_zones
outputs:
  paramsFile: terraform.auto.tfvars.json
regionOverrides:
  "<allowed-region-1>":
    resourceGroup: "<existing-resource-group-in-region-1>"
  "<allowed-region-2>":
    resourceGroup: "<existing-resource-group-in-region-2>"
```

## Read-only Terraform preflight

Set `plan_path` to the plan file and `python_executable` to `python` on Windows
or `python3` on POSIX. The external program reads Terraform's JSON query from
stdin and returns only a JSON object whose values are strings, as required by
Terraform's external data protocol. The `zones` value is JSON-encoded; the
configuration decodes it back to a list. A regional placement is represented
by an empty list.

```text
terraform init
terraform plan -var="plan_path=<path-to-plan.yaml>" -var="python_executable=<python-or-python3>"
```

The helper invokes only `az capacity-fallback preflight`. It never invokes
`terraform apply` or another deployment command. Use this data source for
preflight-only evaluation; it is not a substitute for the bounded deploy
runner.

## Extension-generated parameters and wrapped deploy

For the deploy wrapper, configure the plan's `outputs.paramsFile` as
`terraform.auto.tfvars.json` in the Terraform working directory. The extension
writes `location`, `vmSize`, and `zones` to that file for each candidate.
Terraform auto-loads the file when the wrapped command runs. Keep generated
placement files, local state, and saved plans out of source control. This
repository ignores `.tfvars` and `.tfvars.json` inputs, `.tfstate` files, and
plans saved with a `.tfplan` extension. Terraform's dependency lock file
remains eligible for source control.

Use the wrapper with your actual Terraform resources only after reviewing the
plan and prerequisites:

```text
az capacity-fallback deploy --plan <plan.yaml> --params-file-mode -- terraform apply
```

The extension performs preflight and fallback before invoking the wrapped
command. Do not use the external data source and deploy wrapper together for
the same run: each performs its own preflight. Remove the example's
`data.external.placement` block from the Terraform root module used by the
deploy wrapper. The example has no Azure resources, so `terraform apply` here
would not provision infrastructure.

Preflight confirms access and quota, not live free capacity. Only deployment
or a separately authorized capacity reservation proves capacity.
