# Deployment failure classes

The classifier reads captured Azure CLI and Terraform (azurerm and AzAPI)
diagnostics. It checks structured ARM errors and nested details before relying
on explicit error-code syntax in text. A deployment wrapper is not itself a
retry reason.

| Class | Recognized Azure error codes | Meaning |
|---|---|---|
| `CAPACITY` | `AllocationFailed`, `ZonalAllocationFailed`, `OverconstrainedAllocationRequest`, `OverconstrainedZonalAllocationRequest` | Azure could not place the requested VMs with the given constraints. |
| `ACCESS` | `SkuNotAvailable` | The requested SKU is unavailable for the subscription, region, or zone. |
| `QUOTA` | `QuotaExceeded`; `OperationNotAllowed` only when that error's own message mentions quota or a core/vCPU limit | The request exceeded a quota. This classification does not choose the deployment runner's quota policy. |
| `STOP` | `RequestDisallowedByPolicy`, `InvalidTemplate`, `AuthorizationFailed`, non-quota `OperationNotAllowed`, or unrecognized failures | Do not fall back. A stop reason overrides a retryable sibling; conflicting retryable classes also stop. |

Classification returns only the class and a recognized code, not raw diagnostic
text. Pre-flight reasons are separate from these deployment failure classes.

References: Microsoft Learn's [VM allocation failures](https://learn.microsoft.com/en-us/troubleshoot/azure/virtual-machines/windows/allocation-failure),
[AKS allocation failures](https://learn.microsoft.com/en-us/troubleshoot/azure/azure-kubernetes/error-codes/zonalallocation-allocationfailed-error),
[SKU availability](https://learn.microsoft.com/en-us/azure/azure-resource-manager/troubleshooting/error-sku-not-available),
[resource quota errors](https://learn.microsoft.com/en-us/azure/azure-resource-manager/troubleshooting/error-resource-quota),
[AKS quota errors](https://learn.microsoft.com/en-us/troubleshoot/azure/azure-kubernetes/create-upgrade-delete/quota-exceeded-during-creation-upgrade),
and [common deployment errors](https://learn.microsoft.com/en-us/azure/azure-resource-manager/troubleshooting/common-deployment-errors).
