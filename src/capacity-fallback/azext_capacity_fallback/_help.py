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
"""

helps["capacity-fallback explain"] = """
type: command
short-summary: Explain a capacity decision log as Markdown.
"""
