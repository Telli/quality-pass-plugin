# Changelog

## Unreleased

- `review.py dismiss` and `defer` record the user's decision to leave a finding, with a reason that is kept when the code changes; `reopen` takes it back. `review.py report` renders scope, gates, ranked findings, plan, fixes, and decisions as Markdown, and updates only its own part of an existing report. Findings accept a checked `severity`.

## 1.2.1 — 2026-12-23

- Saved-progress fixes in `review.py`:
  - `complete` accepts several finding IDs, and completing one finding no longer blocks others fixed by the same commit.
  - Running `status` between a fix and `complete` no longer blocks completion. The lapsed approval is honored only when Git shows that the watched files changed in the fix commit alone.
  - Failures the gate identified as the baseline's own no longer block completion; they are returned and counted on the fix.
  - `status` summarizes gate results and long file lists. New state entries link the run's `results.json` instead of embedding it.
  - `record` refuses a primary file that does not exist unless the claim is rejected, reports missing related files, and applies changed titles, severities, and other fields instead of ignoring them.
  - `scope` includes new files not yet added to Git.
- Gate reports with repeated test names no longer turn a passing gate into `ERROR`. Tests of multi-targeted .NET projects are named by framework; other repeats are told apart by assembly or method, then numbered. When only some tests sharing a name fail, the comparison stays unknown instead of guessing.
- `.quality-pass/` gets its own `.gitignore` that exposes only gate definitions, and committed copies of its files no longer make every gate result stale.

## 1.2.0 — Unreleased

- Reviewer agents pin model tiers: Claude `opus`/`sonnet` with explicit effort; mapped to `gpt-6.2-astra`/`gpt-6.2-sol` for Codex and `gemini-3.1-pro-preview`/`gemini-3.5-flash` for Gemini CLI via `hosts/models.json`.
- Native Codex custom agents (`~/.codex/agents/qp_*.toml`) and Gemini CLI subagents (`~/.gemini/agents/qp-*.md`) plus `/quality-pass:*` Gemini commands, generated from `agents/` by `scripts/build-host-agents.py` and checked in CI.
- `scripts/install.py` (with `install.sh`/`install.ps1`) installs user-wide for Claude Code, Codex, Gemini CLI, and Antigravity CLI; skills go to the shared `~/.agents/skills`. Re-runs refresh only unmodified files it installed.
- Added a **tests** review dimension, the `qp-test-reviewer` agent, and the `quality-pass-tests` skill: audit a test suite for tests that cannot fail, redundant and duplicate tests, over-specified mock-heavy tests, wrong-level tests, nondeterminism, and over-engineered support code, then prune and redesign it in gated commits. ASP.NET Core / C# is the primary target (`WebApplicationFactory`, EF Core, xUnit/NUnit/MSTest); JavaScript/TypeScript, Python, Go, Java, and Kotlin use the same method.
- New iron rule 7: **survivor proof before every test deletion.** Redundant tests need a named survivor shown red against the guarded behavior; worthless tests need to be shown green against it. Equal coverage is not proof.
- `scripts/audit_tests.py`: `inventory` lists test cases with duplicate groups, per-test and per-file leads, fixture inheritance chains, and support-code size; `removed` reconciles the test identities that stopped executing against the approved list before a baseline is replaced; `coverage-diff` (Cobertura) and `mutation-diff` (Stryker JSON) report lines, branches, and mutants no longer covered or detected.
- `review.py scope --dimension` records a pass restricted to named dimensions. Standard and full modes now cover seven dimensions.
- Phase 2 step 4 is now test-suite repair (fill gaps, fix determinism, delete, merge, rewrite, simplify support) and precedes structural refactors. The report template gained a test-suite section.
- Added a user guide (`docs/USER_GUIDE.md`): install, choosing a skill, what each produces, gate configuration, and troubleshooting.
- New reference `test-audit.md` with finding classes, the evidence each needs, ASP.NET Core guidance, VSTest and Microsoft.Testing.Platform commands, redesign recipes, and sources. Gate configuration documents an explicit `.NET` test gate for Microsoft.Testing.Platform repositories.

## 1.1.0 — Unreleased

- Structured baselines record commits, gate configuration, counts, failure identities/details, and current-run report evidence. Changed failures and reduced execution counts are regressions; unsupported/legacy evidence reports failure equivalence unknown. Existing baselines require explicit replacement.
- Removed the rejection quota. Every claim needs a verification record, and zero rejections is valid.
- Added branch/diff/file/feature scopes and quick, standard, and full modes with explicit coverage limits and affected-boundary tracing.
- Added stable finding IDs, reproducible evidence records, local progress/decision history, stale-approval invalidation, and gated completion. Regression tests accompany bug fixes.
- Generate deterministic self-contained ZIPs validated in isolation. Single-skill installation uses complete standalone copies and preserves modified installations.
- Portable Python gate and installer cores, Bash/PowerShell entry points, recursive project discovery with explicit .NET targets, timeouts, and distinct missing-tool/optional-skip/zero-test outcomes.
- .NET discovery attaches structured test gates only to test projects; relative argv executables resolve against the gate `cwd`; path containment compares resolved roots (Windows short names, macOS `/private` temp dirs); legacy shell gates on Windows use Git Bash rather than the WSL launcher.
- Added regression tests and Linux/Windows CI coverage. Python 3.9+ is now required for the executable tools; legacy Bash gate commands remain supported.

## 1.0.0 — 2026-09-02

First packaged release. Derived from the single-file `quality-pass` personal skill, with these changes:

- Split into five skills so phases can run alone: full pass, review-only, execute, dead-code sweep, gate.
- Added a **security & data integrity** review dimension (authz, tenant/owner scoping, enumeration, secrets in responses, unbounded pagination, private-data egress). Previous passes found these under "bugs"; they deserve their own reviewer.
- Six read-only reviewer agents with a fixed output contract (`Where` + `Evidence` required, "Not findings" section, ≤15 items) and a generated mirror of the briefs for non-Claude hosts.
- New iron rules: **baseline gate before touching anything** (pre-existing reds are named, not chased) and **mutation-check every added test** (a replacement test that stays green against broken code is deleted).
- `gate.sh`: detects the toolchain, runs each gate, logs to `.quality-pass/logs/`, diffs against the saved baseline, exits non-zero on any failure. `.quality-pass/gates` overrides detection.
- Report template gained "Rejected on verification" and "Deliberately not done" sections, both mandatory.
- Structural recipes moved to a reference file and gained the façade-first service split and seeder guidance; explicit "not a recipe" list.
- Portable frontmatter only; `agents/openai.yaml` per skill for the Codex picker; `install-codex.sh`.
