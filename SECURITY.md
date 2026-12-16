# Security policy

## Project status and scope

capacity-fallback is an independently maintained project, not a
Microsoft-supported product. This repository currently contains documentation
and an implementation plan; there is no released extension or supported release
version yet.

Reports about the current default branch are welcome, including unsafe
instructions, exposed secrets, or issues in repository customizations. A
release-support policy will be documented when releases exist. For a
vulnerability in an upstream dependency or Azure service, follow that project's
security reporting policy.

## Reporting a vulnerability

Do not disclose vulnerabilities in public issues, pull requests, discussions,
or logs. Do not submit a public pull request containing an exploit or a fix that
reveals an unreported vulnerability.

1. Open this repository's
   [security advisories](https://github.com/azureholic/azext-capacity-fallback/security/advisories).
   If **Report a vulnerability** is available, use it to submit a private report.
2. If private reporting is unavailable and you have no established private
   contact with a maintainer, open an
   [issue](https://github.com/azureholic/azext-capacity-fallback/issues/new) titled
   **Private security contact requested**. Include only a request for a private
   reporting channel, with no affected component, vulnerability details,
   reproduction steps, logs, or attachments. Wait for a private channel before
   sharing the report.

The second step requests contact only; it is not a public vulnerability report.
Adding this policy does not enable GitHub private vulnerability reporting.

### What to include privately

- The affected commit or release, file paths, and relevant configuration.
- A concise description of the issue, impact, prerequisites, and trust boundary.
- Minimal reproduction steps or a proof of concept using synthetic data.
- Expected and observed behavior, plus OS, Azure CLI, and Python versions where
  relevant.
- A suggested mitigation or fix, if known.

Redact tokens, credentials, subscription and tenant IDs, resource names,
customer information, and other private data, including from captured command
output. Never send live credentials as proof. If a secret has been exposed,
revoke or rotate it promptly; deleting it from a file does not invalidate it.

## Coordinated disclosure

Maintainers will review reports and coordinate investigation, remediation, and
disclosure through the agreed private channel. Please allow an opportunity to
investigate before publishing details and agree on disclosure timing with the
maintainer. This project does not promise a response or resolution deadline,
commercial support, or a bug bounty.

## Safe research

Use local, offline, synthetic reproductions where possible. Do not access
someone else's data, test production subscriptions, incur Azure charges, or
deploy, probe, or delete resources without explicit authorization from their
owner. Reporting a vulnerability does not grant authorization for live testing.

Planned security-sensitive boundaries include residency enforcement, command
argument handling, log redaction, caller authentication and cloud context,
cleanup ownership, and opt-in billed capacity probes. See the
[specification](docs/capacity-fallback-spec.md) for the intended safeguards;
these are requirements, not implemented security guarantees.

## Guidance

This policy follows the private-disclosure approach in
[Microsoft's repository security template](https://github.com/microsoft/repo-templates/blob/main/shared/SECURITY.md),
adapted for this independent repository rather than routing its reports to
Microsoft. The contact-only fallback follows
[GitHub's private vulnerability reporting guidance](https://docs.github.com/en/code-security/how-tos/report-and-fix-vulnerabilities/report-privately).
