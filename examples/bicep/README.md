# Bicep placement adapter

This is a small placement-contract example, not a VM or network scaffold.
It accepts the `location`, `vmSize`, and `availabilityZones` values emitted by
`az capacity-fallback`; the template only returns those values as outputs.
Add your own resources before using it for an actual deployment.

## Prerequisites

- Azure CLI and a compatible capacity-fallback wheel installed from an
  explicitly selected local wheel source. The repository
  [README](../../README.md) describes building the wheel.
- Bicep CLI 0.31.0 or later for the generated `.bicepparam` file, which uses
  `using none`.
- A valid plan whose `outputs.paramsFile` points to an ignored or otherwise
  untracked path ending in `.bicepparam`.
- An existing deployment resource group for every candidate region. Configure
  each under `regionOverrides`; do not reuse or guess a resource group when
  fallback changes region. If your resources need region-specific networks,
  storage, or other dependencies, supply those explicitly in the corresponding
  region override as well.

For example, the relevant plan fields can be configured as:

```yaml
outputs:
  paramsFile: .capacity-fallback/placement.bicepparam
parameterMap:
  location: location
  vmSize: vmSize
  zones: availabilityZones
regionOverrides:
  "<allowed-region-1>":
    resourceGroup: "<existing-resource-group-in-region-1>"
  "<allowed-region-2>":
    resourceGroup: "<existing-resource-group-in-region-2>"
```

The override keys must match the regions in the plan. The resource groups and
any region-dependent resource IDs are caller-owned prerequisites; this example
does not create or discover them.

## Generate placement and wrap a deployment

Run preflight to check access, quota, and zone feasibility:

```text
az capacity-fallback preflight --plan <plan.yaml> --output json
```

When a placement is viable, the command writes the configured parameter file.
For a regional placement the generated `availabilityZones` value is `[]`; do
not replace it with a default zone.

To pass the generated file to a deployment command while retaining the
extension's bounded fallback behavior:

```text
az capacity-fallback deploy --plan <plan.yaml> --params-file-mode -- az deployment group create --subscription "{{subscriptionId}}" --resource-group "{{region.resourceGroup}}" --template-file examples/bicep/main.bicep --parameters "{{paramsFile}}"
```

The `{{region.resourceGroup}}` value is resolved from the selected region's
explicit `regionOverrides`; `{{paramsFile}}` is the plan's configured output
path. `{{subscriptionId}}` targets the same subscription as preflight without
changing the Azure CLI default. On Windows, use `az deployment` as shown;
do not replace `az` with `az.cmd`. Run this only after adding and reviewing
the resources your deployment needs. This output-only template is useful
for checking the parameter contract, but does not deploy a VM.

Preflight is read-only and confirms access and quota, not live free capacity.
Only a deployment or a separately authorized capacity reservation proves
capacity.
