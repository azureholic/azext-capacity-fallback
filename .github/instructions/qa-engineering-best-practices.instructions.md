---
applyTo: 'tests/**/*.py,src/capacity-fallback/azext_capacity_fallback/tests/**/*.py'
description: 'Focused Python unittest and Azure CLI extension QA guidance for azcap offline tests, deterministic fallback, contracts, packaged resources and failure safety.'
---

# QA Engineering Best Practices

A structured set of instructions for GitHub Copilot to assist with quality assurance engineering tasks including test design, automation, and defect management across any technology stack.

## azcap Test Scope

- Read [the specification](../../docs/capacity-fallback-spec.md) and
  [repository instructions](../copilot-instructions.md). This is a Python
  Azure CLI extension, not a web application or a standalone PyPI CLI.
- Use standard Python unittest and the existing azdev checks. Do not introduce
  pytest, another runner, coverage thresholds, or new lint tools just to apply
  these guidelines.
- Test pure engine behavior directly and mock the provider/client/transport,
  subprocess, and clock boundaries. Do not mock away the behavior under test.
- Ordinary tests must not contact Azure. Missing scenario recordings and live
  environment variables must not bypass MockProvider or fail-closed playback.
- Cover the exact source acceptance criteria: residency/order, nested errors,
  retry/attempt/API budgets, quota boundaries, non-capacity stopping, privacy,
  command arguments, process exit codes, and installed wheel resources.
- A synthetic fixture or heuristic test-name match is not proof of actual CLI
  behavior or live Reader permissions. Report planned, mocked, and authorized
  live evidence separately.

---

## Core Testing Principles

- **Test early, test often**: Shift testing left — write tests alongside code, not after.
- **Test one behaviour at a time**: Use as many related assertions as needed to prove that behaviour.
- **Tests are first-class code**: Apply the same readability, naming, and refactoring standards to test code as to production code.
- **Fail fast**: Tests should produce clear, actionable failures that point directly to the broken behaviour.
- **Deterministic tests**: Tests must produce the same result on every run. Seed generated plans and eliminate uncontrolled timing and shared mutable state.
- **Independent tests**: No test should depend on another test's side effects. Tests must be runnable in any order.

---

## Test Pyramid

Follow the test pyramid to balance coverage, speed, and maintenance cost:

| Layer | Scope | Quantity | Speed |
|-------|-------|----------|-------|
| Unit | Pure engine functions and state transitions | Most behavior checks | Fast |
| CLI contract | Command loader, formatting, exit codes, packaged resources | Focused boundary checks | Local/offline |
| Live integration | Existing Reader identity and separately authorized lifecycle | Explicit opt-in only | Sandbox-dependent |

- Prefer unit tests for business logic and edge cases.
- Use offline contract tests to validate the CLI/provider boundary.
- Reserve live checks for the explicitly authorized sandbox suite.

---

## Test Naming Conventions

Use descriptive `test_<component>_<scenario>_<expected>` Python unittest names.

```text
test_runner_policy_failure_stops_without_another_attempt
test_preflight_quota_equality_passes
test_cli_exhaustion_preserves_exit_11
```

- Group related cases in `unittest.TestCase` classes.
- Use `subTest` for related input cases where it improves failure diagnosis.
- Test names must be readable as standalone sentences.

---

## Assertion Best Practices

- **One logical assertion per test** where practical; avoid asserting multiple unrelated things.
- Use **specific unittest assertions** for expected values, collections, and exceptions.
- Assert exact exit codes, attempt counts, call budgets, and output shapes, not just truthiness.
- For exception testing, assert both the exception type and message.
- Prefer **positive assertions** over negative ones when testing the happy path.

For a stop case, assert exit 20 and that no further deployment command was
invoked. For quota/API budgets, test the actual boundary values rather than a
generic successful result.

---

## Test Data Management

- Use **factories or builders** to create test data — avoid hardcoding raw objects in every test.
- Keep test data **minimal**: only include fields relevant to the test.
- Use **synthetic identifiers** and deterministic fixtures in offline tests;
  isolate any explicitly authorized sandbox resources by ownership.
- Never use production data or PII in tests.
- Reset or isolate state between tests, including per-run provider caches.

---

## Mocking and Stubbing Guidelines

- Mock **at the boundary** (HTTP clients, DB adapters, message queues) — not deep inside business logic.
- Prefer **real implementations** for pure functions and simple value objects.
- Stubs return controlled data; mocks additionally verify interactions — choose the right tool.
- Reset all mocks between tests to prevent state leakage.
- Document why a dependency is mocked if the reason is non-obvious.

---

## CLI and Provider Contract Testing

- Exercise `az capacity-fallback` at the CLI boundary, including help and
  offline explain, `--output`/`--query`, and arguments after `--`.
- Keep diagnostic/disclaimer and child-process text out of structured stdout.
- Assert process exits 0/2/10/11/20 rather than only engine result fields.
- Validate plan/log schemas and default identifier/secret redaction, including
  `--include-identifiers` never exposing secrets.
- Test cache isolation and API call budgets with transport counters; verify
  non-public-cloud endpoints through mocks without changing CLI configuration.
- Build/install wheels in isolated extension directories and access bundled
  schemas/data outside the repository working directory.
- Cleanup tests must prove leave-by-default, dual opt-in, failed-attempt
  ownership, and no resource-group deletion; ODCR tests prove explicit opt-in
  and cost warnings without creating reservations.

---

## Bug Reporting Standards

A good bug report includes:

1. **Title**: concise, specific — include component, action, and symptom (`[Checkout] Order total is incorrect when coupon is applied`).
2. **Environment**: OS, Python/CLI version, and offline or authorized sandbox mode.
3. **Steps to reproduce**: numbered, minimal, deterministic.
4. **Expected result**: what should happen.
5. **Actual result**: what actually happens, including error messages and stack traces.
6. **Severity**: Critical / High / Medium / Low (defined by business impact).
7. **Attachments**: redacted logs, synthetic fixtures, and test IDs.

---

## Test Coverage Guidelines

- Aim for **meaningful coverage**, not a percentage target — 100 % line coverage with trivial tests is worthless.
- Prioritise coverage for **critical paths**, **complex logic**, and **previously buggy areas**.
- Use existing coverage tools only when relevant; do not add tooling or numerical gates solely for this guidance.
- Use coverage reports to find untested **edge cases**, not to game metrics.

---

## CI/CD Integration

- Tests must pass in CI before any merge to main/trunk — no exceptions.
- Run **offline tests** and applicable azdev style/linter/schema/wheel checks in CI.
- Do not schedule live Azure tests or record missing scenarios automatically.
- Make test failures **visible and actionable** in CI output — include test name, failure reason, and relevant logs.
- Archive **test reports and artefacts** (JUnit XML, coverage HTML, traces) as CI build artefacts.
- Surface flaky failures and their causes; do not hide failed assertions with automatic retries.

---

## Test Review Checklist

Before approving a PR that changes tests:

- [ ] New behaviour is covered by tests at the appropriate pyramid level.
- [ ] Tests are named clearly and follow the project convention.
- [ ] No `sleep`, `Thread.Sleep`, or arbitrary timeouts.
- [ ] Mocks are reset after each test.
- [ ] No credentials/private identifiers; explicit synthetic expected endpoints/values are allowed in fixtures.
- [ ] Tests are independent and can run in isolation.
- [ ] Test code is readable without needing to read the implementation.
