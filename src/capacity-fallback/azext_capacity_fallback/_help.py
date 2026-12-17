"""Azure CLI help for the capacity-fallback command group."""

from knack.help_files import helps

helps["capacity-fallback"] = """
type: group
short-summary: Pre-flight VM placements and deploy with bounded fallback.
long-summary: |
  Quota, access, and capacity are different. Pre-flight confirms access and
  quota only; it does not prove live free capacity.
"""

helps["capacity-fallback preflight"] = """
type: command
short-summary: Check access, quota, and zones for a capacity plan.
long-summary: |
  Pre-flight is read-only and does not prove live capacity. Capacity is
  confirmed only by deployment or a capacity reservation. Decision logs
  redact subscription and workload identifiers unless --include-identifiers
  is explicitly supplied; secrets are always redacted.
"""

helps["capacity-fallback deploy"] = """
type: command
short-summary: Run a deployment command with bounded placement fallback.
long-summary: |
  Supply the wrapped command after '--'. Arguments are passed without shell
  evaluation. Inline placement placeholders are {{location}}, {{vmSize}},
  {{zones}} (comma-separated), and {{zones:json}} (JSON array). Use
  --params-file-mode with {{paramsFile}} to reference the generated parameters
  file instead. {{subscriptionId}} is the resolved target in either mode.
  A direct az deployment uses that subscription; a conflicting argument is rejected.
  --skip-preflight still enforces residency and requires zones.mode 'none' or
  'explicit'; zone mode 'any' requires discovery. Decision logs redact
  identifiers unless --include-identifiers is supplied; secrets are always
  redacted. --emit-request-draft writes a human-reviewed draft only for
  quota-blocked or exhausted runs; it never files a support request.
"""

helps["capacity-fallback explain"] = """
type: command
short-summary: Explain a capacity decision log as Markdown.
long-summary: |
  Validate the decision log offline, redact identifiers and secrets, and write
  the report to --markdown-file. Return report metadata for --output/--query.
"""
