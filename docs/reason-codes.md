# Deployment failure classes

The classifier reads captured Azure CLI and Terraform (azurerm and AzAPI)
diagnostics. It checks structured ARM errors and nested details before relying
on explicit error-code syntax in text. A deployment wrapper is not itself a
retry reason. If its underlying error cannot be identified, fallback stops
even if a separate diagnostic reports a retryable failure. Recognized but
undecodable JSON error documents (including duplicate object keys) and
unidentified entries in error arrays also stop fallback. Explicit
informational or warning diagnostics do not count as errors.

For Azure CLI text, `Exception Details:` can contain the first indented error
on the same line or on the next line. The matching `Code:`, `Message:`, and
`Target:` lines may precede the header. Independent errors still stop fallback
when their class is unknown or conflicts with another error.

For AzureRM diagnostics, an operation prefix such as `creating ...:` or
`waiting for creation ...:` can precede `Code=...` or an explicit HTTP error
code. Plain-text prefixes are recognized for direct `terraform` invocations.
Wrappers should preserve Terraform's boxed or JSON diagnostic format so such
prefixes are not mistaken for unrelated command output. Each error diagnostic
is still evaluated independently.

| Class | Recognized Azure error codes | Meaning |
|---|---|---|
| `CAPACITY` | `AllocationFailed`, `ZonalAllocationFailed`, `OverconstrainedAllocationRequest`, `OverconstrainedZonalAllocationRequest` | Azure could not place the requested VMs with the given constraints. |
| `ACCESS` | `SkuNotAvailable` | The requested SKU is unavailable for the subscription, region, or zone. |
| `QUOTA` | `QuotaExceeded`; `OperationNotAllowed` only when that error's own message mentions quota or a core/vCPU limit | The request exceeded a quota. This classification does not choose the deployment runner's quota policy. |
| `STOP` | `RequestDisallowedByPolicy`, `InvalidTemplate`, `AuthorizationFailed`, non-quota `OperationNotAllowed`, Python tracebacks, signal termination, or unrecognized failures | Do not fall back. A stop reason overrides a retryable sibling; conflicting retryable classes also stop. |

Classification returns only the class and a recognized code, not raw diagnostic
text. Pre-flight reasons are separate from these deployment failure classes.
Signal termination bypasses classification of child output and stops the run.

## Pre-flight placement reasons

The read-only pre-flight reports one of these reasons for each rejected
candidate. Access, quota, and zone feasibility are distinct; none of them
proves that Azure has free allocation capacity.

| Reason | Meaning |
|---|---|
| `SIZE_UNKNOWN` | The requested VM size was not present in the regional SKU response. |
| `ACCESS_REGION_RESTRICTED` | The SKU is not offered in the region or Azure marks it unavailable to the subscription there. |
| `ACCESS_ZONE_RESTRICTED` | An explicitly requested logical zone is not unrestricted and mapped for this subscription. |
| `ACCESS_OFFER_INELIGIBLE` | A location-scoped `QuotaId` restriction makes the SKU ineligible in this region for the subscription's offer. Zone-scoped restrictions exclude only the listed zones. |
| `QUOTA_FAMILY_SHORT` | Current usage plus required vCPUs exceeds the VM-family quota; the result includes the vCPU shortfall. |
| `QUOTA_REGIONAL_SHORT` | Current usage plus required vCPUs exceeds the regional core quota; the result includes the vCPU shortfall. |
| `ZONES_INSUFFICIENT` | Fewer than the configured minimum number of unrestricted, subscription-mapped zones are available. |

Configured quota headroom thresholds produce a warning, not a rejection,
provided the candidate passes the quota limit itself. Both `preflight` and
`deploy` report those warnings on stderr when they evaluate quota. A
quota/access/zone success is not evidence of live capacity; only deployment
or an explicitly authorized capacity reservation can establish that.

## Deployment runner skip reasons

| Reason | Meaning |
|---|---|
| `ACCESS_SUPPRESSED` | After an `ACCESS` deployment failure, later candidates for the same size and region were skipped. |
| `QUOTA_FAMILY_REGION_SUPPRESSED` | After a `QUOTA` deployment failure, later candidates in the same VM family and region were skipped. |
| `ATTEMPT_BUDGET_EXHAUSTED` | The global deployment attempt budget prevented this candidate from being attempted. |

References: Microsoft Learn's [VM allocation failures](https://learn.microsoft.com/en-us/troubleshoot/azure/virtual-machines/windows/allocation-failure),
[AKS allocation failures](https://learn.microsoft.com/en-us/troubleshoot/azure/azure-kubernetes/error-codes/zonalallocation-allocationfailed-error),
[SKU availability](https://learn.microsoft.com/en-us/azure/azure-resource-manager/troubleshooting/error-sku-not-available),
[resource quota errors](https://learn.microsoft.com/en-us/azure/azure-resource-manager/troubleshooting/error-resource-quota),
[AKS quota errors](https://learn.microsoft.com/en-us/troubleshoot/azure/azure-kubernetes/create-upgrade-delete/quota-exceeded-during-creation-upgrade),
and [common deployment errors](https://learn.microsoft.com/en-us/azure/azure-resource-manager/troubleshooting/common-deployment-errors).
