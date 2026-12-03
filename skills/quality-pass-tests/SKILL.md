---
name: quality-pass-tests
description: Use when asked to audit, clean up, or redesign a test suite — "review our tests", "too many tests", "remove redundant or duplicate tests", "tests are over-engineered", "tests break on every refactor", "too many mocks", "slow or flaky tests", "are these tests any good" — especially for ASP.NET Core / C# (xUnit, NUnit, MSTest), and also JavaScript/TypeScript, Python, Go, Java, and Kotlin suites.
license: MIT
metadata:
  version: "1.2.0"
  part-of: quality-pass
---

# Quality Pass — Test-suite audit

Make the suite smaller and stronger: every remaining test fails when its behavior breaks and stays green through a behavior-preserving refactor. Deleting a test deletes a check, so removal gets the same discipline as deleting code: **prove the survivor before every deletion.**

**REQUIRED BACKGROUND:** read [the test-audit reference](../quality-pass/references/test-audit.md) (finding classes, required evidence, ASP.NET Core guidance, recipes), [quality-pass rules](../quality-pass/SKILL.md), [gate comparison](../quality-pass/references/gate-configuration.md), and [evidence records](../quality-pass/references/finding-records.md). Iron rules 1, 2, 4, 6, and 7 apply. Standalone packages bundle these resources locally.

## Audit (report only)

1. **Baseline and scope.** Run `../quality-pass/scripts/gate.sh --baseline` if no JSON baseline exists; the test gate needs a structured report (TRX, JUnit, Jest JSON, Go) so test identities and durations are recorded. Record scope with `../quality-pass/scripts/review.py scope --dimension tests` (add `--files`/`--base` for a target). Resume with `review.py status`.
2. **Inventory.** Run `../quality-pass/scripts/audit_tests.py inventory`. Note the suite's shape from the project files and runner configuration: frameworks, runner globs, parallel settings, unit versus integration projects, how the host and database are provided, total and slowest durations from the gate's report.
3. **Review.** Claude Code: run this plugin's `quality-pass:qp-test-reviewer` agent with the repo path, reviewed commit, scope, and the inventory path. Other hosts: use the `qp-test-reviewer` brief in `../quality-pass/references/reviewer-briefs.md` in a fresh context. For a large suite run one reviewer per test project.
4. **Verify every claim yourself** with the evidence its class requires (reference table). Run the mutation for each deletion candidate: a *cannot-fail* claim needs the candidate green against the broken behavior; a *redundant* claim needs the named survivor red against it. Restore every mutation and confirm a clean diff. Unrun claims stay *suspected* and outside the plan. Save each record with `review.py record` (dimension `tests`).
5. **Report** using the test-suite section of [the template](../quality-pass/references/report-template.md): suite shape, findings by class, the exact removal list, gaps to fill first, what is deliberately kept, and the plan. **Stop for approval** unless it was already given; record it with `review.py approve`.

## Execute (after approval)

Work in the reference's order, one gated commit per step: fill gaps → remove nondeterminism → delete cannot-fail tests → merge or delete redundant tests → rewrite over-specified and wrong-level tests → simplify support code.

- **Added or rewritten test** — mutation-check it once (rule 6) before deleting what it replaces.
- **Deleted test** — survivor proof recorded first (rule 7). Write the approved identities to `.quality-pass/approved-removals.txt`.
- **After each commit that removes tests** — run the gate; `executed test count decreased` is expected and still blocks. Run `../quality-pass/scripts/audit_tests.py removed --approved .quality-pass/approved-removals.txt`; only `MATCH` with every gate otherwise green justifies `gate.sh --baseline --replace-baseline`. Rerun the gate, then `review.py complete`.
- **Batches** — capture coverage (and a mutation report where the toolchain has one) before and after; `audit_tests.py coverage-diff` and `mutation-diff` must report `NO_LOSS`.
- Production code changes only where a test redesign needs a seam (an injected clock, a public entry point); keep those in their own commit with their own tests.

## Commit message shape

```
qp(tests): merge 14 literal-variant order tests into 3 theories

QP-<id>. Removed identities: .quality-pass/approved-removals.txt (14), added rows: 14.
Survivor proof: mutation-diff NO_LOSS (212/240 detected before and after); coverage-diff NO_LOSS.
Gate: PASS build · PASS test (1148, was 1162; removals MATCH)
```

## Red flags

- "It's obviously a duplicate" — bodies that look alike often differ in the one literal that hits a boundary. Run the mutation.
- "I broke the code and everything stayed green, so these tests are worthless" — check the mutation was rebuilt and loaded (`--no-build`, bytecode caches). Then it is a gap to fill, not a deletion.
- "Coverage didn't drop, so nothing was lost" — coverage counts executed lines, not checked behavior.
- "The count went down, replace the baseline" — only after `removed` reports `MATCH`.
- "This test is ugly, rewrite it" — style is not a finding. Leave sound tests alone.
- "Replace the mocks with an in-memory database" — that trades one fake for another. Use the real engine or defer.
- "The test fails after my cleanup, so it was brittle" — prove the cleanup preserved behavior first; otherwise the test just did its job.
- "Delete the flaky test" — flakiness is a determinism finding. Fix the cause or record the gap its deletion opens.
