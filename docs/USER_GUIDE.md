# quality-pass user guide

quality-pass reviews an existing codebase, checks every finding before acting on it, and then fixes things in small, tested commits. This guide covers installing it, running each skill, reading what it produces, and fixing the problems people most often hit.

- [Install](#install)
- [How a pass works](#how-a-pass-works)
- [Which skill to use](#which-skill-to-use)
- [Running a full pass](#running-a-full-pass)
- [Reviewing without changing anything](#reviewing-without-changing-anything)
- [Auditing a test suite](#auditing-a-test-suite)
- [Removing dead code](#removing-dead-code)
- [Checking that the build is green](#checking-that-the-build-is-green)
- [Telling the gate what "green" means](#telling-the-gate-what-green-means)
- [Stopping and resuming](#stopping-and-resuming)
- [Files it creates in your repository](#files-it-creates-in-your-repository)
- [Running the scripts yourself](#running-the-scripts-yourself)
- [Troubleshooting](#troubleshooting)

## Install

You need Python 3.9 or later and Git. Nothing else is installed into your project.

### Claude Code

Run these in a terminal. `--scope user` makes the plugin available in every project on the machine.

```bash
claude plugin marketplace add Telli/quality-pass-plugin
```

```bash
claude plugin install quality-pass@quality-pass-marketplace --scope user
```

Restart Claude Code. The same two steps work inside Claude Code as `/plugin marketplace add Telli/quality-pass-plugin` and `/plugin install quality-pass@quality-pass-marketplace`.

To install for one project only, use `--scope project` from that project's folder.

### Updating

```bash
claude plugin marketplace update quality-pass-marketplace
```

```bash
claude plugin update quality-pass@quality-pass-marketplace
```

Restart Claude Code afterwards.

### Codex and other Agent Skills hosts

```bash
git clone https://github.com/Telli/quality-pass-plugin
```

```bash
quality-pass-plugin/scripts/install-codex.sh
```

This links all six skills into `~/.codex/skills`. Add `--target ~/.agents/skills` for another host, `--skill quality-pass-tests` to install one skill as a self-contained copy, or use `scripts/install-codex.ps1` on Windows. Invoke skills as `$quality-pass`, `$quality-pass-tests`, and so on.

## How a pass works

Every skill follows the same three steps.

1. **Review.** Read-only reviewers look at the code, one per topic: slop and honesty, bugs, security, performance, dead code, architecture, and tests. They change nothing.
2. **Verify.** The assistant re-checks each reviewer claim itself and records the evidence. Claims that do not hold up are listed as rejected. Claims that could not be proven stay "suspected" and are kept out of the plan.
3. **Fix.** After you approve the plan, fixes go in one phase per commit. The gate (typecheck, lint, tests, build) runs before each commit and its output is pasted unchanged.

Seven rules hold throughout. Breaking one invalidates the pass.

| # | Rule | What it means for you |
|---|---|---|
| 1 | Baseline first, gate every phase | Failures that existed before the pass are named up front and never blamed on it |
| 2 | Verify every claim | Nothing is fixed on a reviewer's say-so |
| 3 | Two searches before every deletion | Code is searched for by path and by name before it is removed |
| 4 | Interrupted work is suspect | A resumed pass re-checks anything that changed in the meantime |
| 5 | Mechanical means mechanical | Refactors do not change behavior; existing tests pass unchanged |
| 6 | New tests must be able to fail | Each added test is checked against deliberately broken code |
| 7 | Survivor proof before deleting a test | A test is removed only when another test is shown to catch the same break |

## Which skill to use

| You want to | Say something like | Skill |
|---|---|---|
| Review and fix a whole codebase | "Run a quality pass on this repo" | `/quality-pass:quality-pass` |
| Get a ranked list of problems, change nothing | "Review this repo and give me a prioritized list" | `/quality-pass:quality-pass-review` |
| Apply a report you already approved | "Execute the approved quality-pass report" | `/quality-pass:quality-pass-execute` |
| Clean up a test suite | "Audit our tests and remove the redundant ones" | `/quality-pass:quality-pass-tests` |
| Delete unused code safely | "Remove dead code" | `/quality-pass:quality-pass-dead-code` |
| Know whether the build is green | "Is the build green?" | `/quality-pass:quality-pass-gate` |

You can type the slash command or just describe the task; the skills are picked up from plain requests.

## Running a full pass

Start on a development branch, not your default branch.

> Run a quality pass on this repository.

What happens:

1. The gate runs and saves a baseline. Anything already failing is listed.
2. Seven reviewers run. Expect this to take a while on a large repository.
3. You get a report with ranked findings, each with a `file:line`, its evidence, and a fix size. It also lists rejected claims and work deliberately left out.
4. **The pass stops and asks for approval.** Read the plan, strike anything you do not want, and approve. Say why you struck it: "won't fix" and "later" are saved with your reason, so the finding is not raised again unless the code changes.
5. Fixes are applied in this order, one commit each:
   1. Security and bug fixes, each with a test that fails before the fix and passes after
   2. Bundle and render performance, with measured before and after numbers
   3. Dead-code removal
   4. Test-suite repair
   5. Structural refactors
6. A final report records what shipped, what was rejected, and what was deferred and why.

### Narrowing the scope

A full pass covers the whole repository. To review less, say what to look at and how deep.

| Mode | Covers |
|---|---|
| quick | Bugs and security in the selected changes and their direct callers |
| standard | All seven topics within the selected changes and what they affect |
| full | All seven topics across the repository |

> Run a quick quality pass on the changes in this branch against `main`.

> Do a standard quality pass on `src/billing/`.

A targeted pass says in its report exactly what was and was not read. It is never presented as a whole-repository audit.

## Reviewing without changing anything

> Review this repo before we refactor. Don't change anything.

You get the same report as a full pass, saved to a file such as `docs/quality-pass/2026-12-02.md`, plus a short summary in chat: the top five findings, the baseline status, and how many reviewer claims were rejected. No code is touched. To act on it later, say "execute the approved report."

## Auditing a test suite

Use this when tests are slow, flaky, break on every refactor, or have simply piled up. The goal is a smaller suite that catches more, not a higher test count or coverage number.

> Audit our tests. Find redundant, duplicate, and over-engineered ones and tell me what you'd remove.

It is written for ASP.NET Core and C# first (xUnit, NUnit, MSTest) and applies the same method to JavaScript, TypeScript, Python, Go, Java, and Kotlin.

### What it looks for

| Finding | Example | What proves it |
|---|---|---|
| Cannot fail | No assertion, `Assert.True(true)`, asserting what the test's own mock returns | The behavior is broken on purpose and the test stays green |
| Redundant | Two tests with the same body, or bodies that differ only in the numbers used | A named surviving test goes red for the same break |
| Over-specified | `Verify` on internal calls, reflection into private methods, exact log text | A harmless refactor makes the test fail |
| Wrong level | A controller built with `new` to test routing; EF Core queries run against a mocked `DbSet` or the in-memory provider | The real behavior that level cannot see |
| Nondeterministic or slow | `Thread.Sleep`, `DateTime.Now`, shared static state | The mechanism plus a measured time or failure |
| Over-engineered support | Three-deep test base classes, a builder used by one test | Its size, how many tests use it, how hard it makes one test to read |

It also reports **gaps**: important rules, such as authorization or tenant scoping, that no test would catch if they broke. Gaps are filled before anything is removed.

### What it leaves alone

Naming style, Arrange/Act/Assert layout, which mocking or assertion library you use, your coverage percentage, and how many tests you have are not findings. Sound tests are not rewritten for looks.

### What happens when you approve

Work goes in this order, one commit per step: fill gaps, fix nondeterminism, delete tests that cannot fail, merge or delete redundant tests, rewrite over-specified and wrong-level tests, then simplify support code.

Removing tests lowers the test count, which the gate reports as a regression on purpose. Before the baseline is updated, the removed tests are compared against the approved list. Only an exact match allows the update, so a test cannot disappear unnoticed.

### Tips for ASP.NET Core projects

- A test gate that produces a TRX report lets the audit see test names and durations. The built-in .NET detection sets this up for VSTest projects.
- If your repository opts into Microsoft.Testing.Platform in `global.json`, define the test gate yourself. See [Telling the gate what "green" means](#telling-the-gate-what-green-means).
- Moving query tests onto a real database engine needs containers. If your environment cannot run them, the finding is recorded as deferred; it is not swapped for another fake.
- For large removals, a Stryker.NET mutation report before and after is the strongest evidence. Ask for it if you have Stryker set up.

The full criteria, ASP.NET Core guidance, and sources are in the [test-audit reference](../skills/quality-pass/references/test-audit.md).

## Removing dead code

> Remove dead code from this repository.

Each candidate is searched for twice immediately before deletion: once by file path and once by name, including string references in configuration, route tables, dependency-injection registration, and test-runner globs. If either search finds a user, the code stays and is listed under "NOT dead" with the reference that saved it. Tests of deleted code go with it. The sweep is one commit with the removed line count in the message.

## Checking that the build is green

> Is the build green?

The gate detects your toolchain (npm, pnpm, yarn, bun, .NET, Cargo, Go, Python), runs each check, and pastes the results unchanged.

| Status | Meaning |
|---|---|
| `PASS` | The check ran and succeeded |
| `FAIL` | The check ran and failed; the last 40 log lines are shown |
| `TIMEOUT` | It ran past its time limit (600 seconds by default) |
| `MISSING_TOOL` | A required tool is not installed |
| `NO_TESTS` | A test check ran zero tests |
| `SKIP` | An optional check whose tool is missing; not verified |
| `ERROR` | The check could not be evaluated, for example an unreadable report |

When a baseline exists, the gate also compares against it.

| Comparison | Meaning |
|---|---|
| `EQUIVALENT` | Same results as the baseline |
| `IMPROVED` | Fewer failures than the baseline |
| `REGRESSION` | A new failure, a changed failure, or fewer tests executed |
| `UNKNOWN` | Not enough evidence to compare; treated as blocking |

A check that was already failing is only called "pre-existing" when the same tests fail for the same reasons. Otherwise the gate reports "failure equivalence unknown" and does not wave it through.

## Telling the gate what "green" means

Detection works for common layouts. For a monorepo or custom scripts, write `.quality-pass/gates.json` in your repository and commit it. It becomes your team's definition of green.

```json
{
  "gates": [
    {
      "id": "api-build",
      "cwd": "services/api",
      "command": ["dotnet", "build", "Api.sln", "--nologo"]
    },
    {
      "id": "api-tests",
      "cwd": "services/api",
      "command": ["dotnet", "test", "Api.sln", "--nologo", "--no-build", "--logger", "trx", "--results-directory", "{report_dir}"],
      "kind": "test",
      "timeout": 300,
      "report": {"format": "trx", "path": "{report_dir}/*.trx"}
    }
  ]
}
```

- `report` lets the gate count tests and identify failures by name. Supported formats are `trx`, `junit`, `jest`, and `go`.
- `{report}`, `{report_dir}`, `{log}`, and `{python}` are filled in for each run.
- For a Microsoft.Testing.Platform project, replace `--logger trx` with `--report-trx` and select the project with `--project`.
- `"optional": true` marks a check that may be skipped when its tool is missing.

More examples and the comparison rules are in the [gate configuration reference](../skills/quality-pass/references/gate-configuration.md).

## Stopping and resuming

You can stop a pass at any point. Progress is saved in `.quality-pass/state.json`: what was reviewed, which findings you approved, and which fixes are done.

> Continue the quality pass.

On resume, the assistant checks what changed since it stopped. If a file behind a finding was edited, that finding is marked for re-verification and its approval is withdrawn, so you are asked again before it is acted on. The approved fix itself does not count as such a change. Unchanged decisions are kept.

## Files it creates in your repository

Everything lives under `.quality-pass/`.

| File | Purpose | Commit it? |
|---|---|---|
| `gates.json` or `gates` | Your gate definition | Yes |
| `baseline.json`, `baseline.txt` | Gate results before the pass | No |
| `latest.json`, `logs/` | Most recent gate run and its logs | No |
| `state.json` | Scope, findings, approvals, completed fixes | No |
| `test-inventory.json` | Test listing used by the test audit | No |
| `approved-removals.txt` | Tests approved for removal | No |

The scripts write a `.quality-pass/.gitignore` that hides everything except your gate definition, so there is nothing to set up. An existing one is left alone. If you prefer the rule in your own `.gitignore`, use:

```gitignore
.quality-pass/*
!.quality-pass/gates
!.quality-pass/gates.json
```

Reports for people are written wherever you ask, by default `docs/quality-pass/<date>.md`. Do commit those.

## Running the scripts yourself

You do not normally need to; the skills run them. They are plain Python and work from a checkout of this repository against any project.

```bash
python quality-pass-plugin/skills/quality-pass/scripts/gate.py --dir /path/to/app --print
```

```bash
python quality-pass-plugin/skills/quality-pass/scripts/gate.py --dir /path/to/app --baseline
```

```bash
python quality-pass-plugin/skills/quality-pass/scripts/review.py --dir /path/to/app status
```

```bash
python quality-pass-plugin/skills/quality-pass/scripts/audit_tests.py --dir /path/to/app inventory
```

| Script | Commands |
|---|---|
| `gate.py` | `--print` shows what would run; `--baseline` saves a baseline; `--project` selects a nested project; `--timeout` sets the per-check limit |
| `review.py` | `scope`, `record`, `approve`, `dismiss`, `defer`, `reopen`, `complete`, `status`, `report` |
| `audit_tests.py` | `inventory`, `removed`, `coverage-diff`, `mutation-diff` |

`review.py report` prints everything saved about the current pass as a readable report; add `--output docs/quality-pass/<date>.md` to write it to a file. Text you add to that file outside the generated part is kept when the report is updated.

`audit_tests.py inventory` reads test source and lists duplicate groups and suspicious tests. Its output is a list of things to look at, not a list of things to delete.

The gate exits with 0 when everything passes, 1 on a failure or regression, 2 on a configuration problem, and 130 if interrupted.

## Troubleshooting

**"Cannot add marketplace … its network source differs from the one declared for it in settings."**
The marketplace is already registered from a different source or branch. Remove it, then add and install again:

```bash
claude plugin marketplace remove quality-pass-marketplace
```

```bash
claude plugin marketplace add Telli/quality-pass-plugin
```

```bash
claude plugin install quality-pass@quality-pass-marketplace --scope user
```

**The skills do not appear after installing.**
Restart Claude Code. Check with `claude plugin list` that `quality-pass@quality-pass-marketplace` shows as enabled.

**The gate ran the wrong commands, or ran a workspace twice.**
Run it with `--print` to see what it detected, then write `.quality-pass/gates.json` with the commands you want.

**"No gates found."**
Nothing was detected. Write `.quality-pass/gates.json`.

**`MISSING_TOOL`.**
Install the named tool, or mark that check `"optional": true` if it is not required.

**`NO_TESTS` on a test check.**
The test command ran but reported zero tests. Check the test filter, the runner's file patterns, and that the report path matches where the runner writes.

**"Baseline already exists."**
A baseline is never replaced silently. If the old one is truly out of date, rerun with `--baseline --replace-baseline` and note why in your report.

**"Failure equivalence unknown."**
The gate cannot tell whether a failing check is failing in the same way as before, usually because the test check has no structured report. Add a `report` entry to that gate. If the message says tests sharing a name fail only in part, give those tests distinct names.

**`REGRESSION: executed test count decreased` after removing tests.**
This is expected. The removed tests must be reconciled against the approved list before the baseline is updated; the test-audit skill does this for you.

**"Review state is locked."**
An earlier run was interrupted while saving. Make sure no other session is running, then delete `.quality-pass/state.lock`. Do not delete `state.json`.

**A finding I approved is asking for approval again.**
A file it depends on changed, so it was re-opened for checking. This is rule 4 working as intended.

**The pass wants to stop for approval and I want it to keep going.**
Say so up front: "Run a quality pass and apply the fixes without stopping for approval." Approval you give in advance is recorded the same way.
