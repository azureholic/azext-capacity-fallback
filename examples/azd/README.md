# Azure Developer CLI placement hook example

This directory contains a `preprovision` hook example only. It is not an
`azd` extension or a complete application/infrastructure scaffold. Copy the
hook configuration into an existing `azure.yaml` project that defines its own
infrastructure. Keep the local `.azure/` directory out of source control; this
repository ignores it.

## Prerequisites

- Azure CLI and Azure Developer CLI (`azd`) are installed.
- Python 3 is installed and available as `python` on Windows or `python3` on
  POSIX.
- The caller has selected and authenticated the intended Azure subscription
  using the normal Azure CLI context.
- The intended `azd` environment is selected by the caller.
- A compatible capacity-fallback wheel is installed explicitly. Build the
  wheel using the repository's [development instructions](../../README.md),
  then install that wheel:

  ```text
  az extension add --source <wheel-path> --yes
  ```

  This example uses a direct wheel source; it does not assume that the
  extension is published in an index.

## Configure the plan

From this directory, select an existing `azd` environment and set
`AZCAP_PLAN` to the path of a valid capacity plan:

```text
azd env select <existing-environment>
azd env set AZCAP_PLAN <path-to-plan.yaml>
```

The path is passed as one argument to Azure CLI, so paths containing spaces
are supported. AZD makes active environment values available to hooks as
environment variables; see Microsoft's [AZD environment variable
documentation](https://learn.microsoft.com/azure/developer/azure-developer-cli/manage-environment-variables).
The hook passes the selected `azd` environment's `AZURE_SUBSCRIPTION_ID` to
preflight as `--subscription` when set. A conflicting plan subscription stops
the hook. If the variable is unset, the normal plan/CLI subscription rules
apply. The hook does not log in or change the caller's subscription or environment.

## Hook behavior

When AZD runs the `preprovision` hook, `azure.yaml` invokes
`hooks/preprovision.py` through PowerShell on Windows or `sh` on POSIX. The
helper runs:

```text
az capacity-fallback preflight --plan <AZCAP_PLAN> --output json
```

On success, it stores the selected `location` and `vmSize` in the active `azd`
environment as `AZURE_LOCATION` and `VM_SIZE` using `azd env set`. A failed
preflight or environment update is returned as a hook failure with the
underlying command's exit code. If the second environment update fails after
the first succeeds, the first value may already have been stored; fix the
reported issue and rerun the hook.

Preflight is read-only and confirms access and quota, not live free capacity.
Only deployment or a separately authorized capacity reservation confirms
capacity. This folder has no infrastructure definition, so integrate the hook
into an existing project before running `azd provision` or `azd up`. To run
the hook independently, use `azd hooks run preprovision` only after selecting
the intended Azure CLI subscription and `azd` environment.

See Microsoft's documentation for [AZD command and event
hooks](https://learn.microsoft.com/azure/developer/azure-developer-cli/azd-extensibility)
and [Python hooks](https://learn.microsoft.com/azure/developer/azure-developer-cli/hooks-multi-language#python-hooks).
