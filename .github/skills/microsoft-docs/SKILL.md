---
name: microsoft-docs
description: 'Query public Microsoft Learn documentation for azcap Azure VM capacity, SKU access, vCPU quotas, subscription zone mappings, allocation error codes, sovereign-cloud APIs, and on-demand capacity reservations. Use when verifying or encoding documented Azure behavior.'
---

# Microsoft Docs

Research skill adapted for azcap. Establish Azure behavior using public
learn.microsoft.com guidance and public Azure API documentation only. Never send
private plans, identifiers, logs, or internal guidance to documentation services.
Use generic service names and public error codes in search queries.

---

## Default: Microsoft Learn MCP

Use these tools for Azure concepts, troubleshooting, REST API references, and
PowerShell documentation on learn.microsoft.com. Discover the installed tool
names rather than assuming a particular MCP server prefix.

| Tool | Purpose |
|------|---------|
| `microsoft_docs_search` | Search learn.microsoft.com — concepts, guides, tutorials, configuration |
| `microsoft_code_sample_search` | Find working code snippets from Learn docs. Pass `language` (`python`, `csharp`, etc.) for best results |
| `microsoft_docs_fetch` | Get full page content from a specific URL (when search excerpts aren't enough) |

Use `microsoft_docs_fetch` after search when you need complete tutorials, all config options, or when search excerpts are truncated.

### When Learn MCP is unavailable

Fetch the public Learn URLs in
[the specification](../../../docs/capacity-fallback-spec.md) directly using
available web tools. Do not install a CLI or configure an MCP server merely
to perform a lookup. Report any evidence that could not be verified.

## azcap Research Checklist

- Distinguish quota, access restrictions, zone feasibility, and allocation
  capacity; do not infer free capacity from SKU lists, quotas, or what-if.
- Verify error codes, including nested errors and conditional
  `OperationNotAllowed` quota classification, before updating the data table.
- Check current Resource SKUs, Compute usages, subscription location mappings,
  active-cloud endpoint behavior, and ODCR constraints for the relevant API.
- Record a public Learn URL alongside encoded behavior. Mark docs-derived
  support data as needing verification where the spec requires it.
- Never use documentation lookup as a reason to run a deployment or billed
  capacity probe.

---

## Writing Effective Queries

Be specific — include version, intent, and language:

```
# ❌ Too broad
"Azure Functions"
"agent framework"

# ✅ Specific
"Azure Functions Python v2 programming model"
"Cosmos DB partition key design best practices"
"GitHub Actions workflow_dispatch inputs matrix strategy"
"Aspire AddUvicornApp Python FastAPI integration"
"DevUI serve agents tracing OpenTelemetry directory discovery"
"Agent Framework workflow conditional edges branching handoff"
```

Include context:
- **Version** when relevant (`.NET 8`, `Aspire 13`, `VS Code 1.96`)
- **Task intent** (`quickstart`, `tutorial`, `overview`, `limits`, `API reference`)
- **Language** for polyglot docs (`Python`, `TypeScript`, `C#`)
