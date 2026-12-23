# quality-pass

An evidence-first quality pass for existing codebases, packaged as a Claude Code plugin **and** a set of portable [Agent Skills](https://agentskills.io) with native reviewer agents for OpenAI Codex, Google Gemini CLI, and Antigravity CLI.

The method: **review with evidence → verify every claim yourself → fix in return-on-effort order, one green-gated commit per phase.** It has run on three production codebases (React + .NET, React + Node) and found multi-tenant data leaks, cut ~26% of first-paint JS, and removed 3,500–9,000 dead lines per pass without behavior changes.

New here? Start with the **[user guide](docs/USER_GUIDE.md)**: install, which skill to use, what each one produces, and troubleshooting.

## What's inside

| Skill | Invoke (Claude Code) | Invoke (Codex) | Invoke (Gemini CLI) | Does |
|---|---|---|---|---|
| `quality-pass` | `/quality-pass:quality-pass` | `$quality-pass` | `/quality-pass:run` | Full pass: baseline → 7 reviews → verify → plan → approval → gated execution → hand-off |
| `quality-pass-review` | `/quality-pass:quality-pass-review` | `$quality-pass-review` | `/quality-pass:review` | Phase 1 only. Ranked report with `file:line` evidence, no code changes |
| `quality-pass-execute` | `/quality-pass:quality-pass-execute` | `$quality-pass-execute` | `/quality-pass:execute` | Phase 2 from an approved report, one commit per phase |
| `quality-pass-dead-code` | `/quality-pass:quality-pass-dead-code` | `$quality-pass-dead-code` | `/quality-pass:dead-code` | Two-pattern verified deletion sweep |
| `quality-pass-tests` | `/quality-pass:quality-pass-tests` | `$quality-pass-tests` | `/quality-pass:tests` | Test-suite audit: finds tests that cannot fail, duplicates, over-specified and wrong-level tests, over-engineered support; prunes and redesigns with survivor proof |
| `quality-pass-gate` | `/quality-pass:quality-pass-gate` | `$quality-pass-gate` | `/quality-pass:gate` | Runs typecheck/lint/tests/build, reports verbatim |

Plus seven **read-only reviewer agents**: `qp-slop-reviewer`, `qp-bug-hunter`, `qp-security-reviewer`, `qp-perf-reviewer`, `qp-dead-code-reviewer`, `qp-architecture-reviewer`, `qp-test-reviewer` (Codex names use underscores, e.g. `qp_bug_hunter`). `agents/*.md` is the source; `scripts/build-host-agents.py` generates the Codex TOML agents, Gemini CLI subagents, and Gemini commands under `hosts/`. The briefs are also mirrored in `skills/quality-pass/references/reviewer-briefs.md` for runtimes without custom agents.

### Model tiers

Each reviewer pins a model tier per host. Deep reasoning goes to the reviewers whose misses are most costly; the mechanical sweeps use the faster model.

| Reviewer | Claude Code | Codex | Gemini CLI |
|---|---|---|---|
| bugs, security, architecture, tests | `opus`, effort `high` | `gpt-6.2-astra`, effort `high` | `gemini-3.1-pro-preview` |
| performance | `sonnet`, effort `high` | `gpt-6.2-sol`, effort `high` | `gemini-3.5-flash` |
| slop, dead code | `sonnet`, effort `medium` | `gpt-6.2-sol`, effort `medium` | `gemini-3.5-flash` |

Claude aliases always resolve to the newest model in each family. To change a tier, edit `model`/`effort` in `agents/*.md` or the host mapping in `hosts/models.json` (null inherits the session model), then run `python scripts/build-host-agents.py`.

And `skills/quality-pass/scripts/gate.sh`: a toolchain-detecting gate runner (npm/pnpm/yarn/bun, dotnet, cargo, go, python) with `--baseline` and a `.quality-pass/gates` override for monorepos.

## Install

### Every project, every host (recommended)

```bash
git clone https://github.com/telli/quality-pass-plugin ~/.quality-pass-plugin
python3 ~/.quality-pass-plugin/scripts/install.py            # every host detected on this machine
python3 ~/.quality-pass-plugin/scripts/install.py --host all # or: --host claude --host codex --host gemini
```

Installs at user level, so it is available in all projects:

| Host | What is installed |
|---|---|
| Claude Code | `quality-pass@quality-pass-marketplace`, user scope (`claude plugin marketplace add` + `claude plugin install --scope user`) |
| Codex | skills → `~/.agents/skills`, reviewer agents → `$CODEX_HOME/agents` (`~/.codex/agents`) |
| Gemini CLI | skills → `~/.agents/skills`, subagents → `~/.gemini/agents`, commands → `~/.gemini/commands/quality-pass` |
| Antigravity CLI | skills → `~/.gemini/antigravity-cli/skills` |

For Codex alone, skills are linked to the checkout, so `git -C ~/.quality-pass-plugin pull` updates them in place. Gemini and Antigravity only let a skill read its own directory, so when either is selected the shared skills are installed as standalone copies (also available with `--copy`); after a `git pull`, re-run the installer to refresh copies and agents (it also runs `claude plugin update`). Files you modified and unrelated files are preserved and reported, never overwritten. Windows: `scripts/install.ps1`. Python 3.9+, no third-party dependencies. Restart open sessions afterwards.

### Claude Code only

```
/plugin marketplace add telli/quality-pass-plugin
/plugin install quality-pass@quality-pass-marketplace
```

Local checkout, without installing: `claude --plugin-dir /path/to/quality-pass-plugin`.

### Skills only (Codex and other Agent Skills hosts)

```bash
~/.quality-pass-plugin/scripts/install-codex.sh                               # legacy location ~/.codex/skills
~/.quality-pass-plugin/scripts/install-codex.sh --target ~/.agents/skills     # cross-runtime location
~/.quality-pass-plugin/scripts/install-codex.sh --skill quality-pass-review --target ~/.agents/skills
```

The default installation links all six skills into the retained checkout. `--copy` installs self-contained copies; `--skill NAME` selects independently usable skills and implies `--copy`. Existing files and unrelated links are preserved, and refreshing a modified copied skill fails with a clear message. Python 3.9+ is required, with no third-party Python dependencies. On Windows use `scripts/install-codex.ps1` or `python scripts/install-codex.py`.

Generate individually distributable packages before listing skills on a marketplace:

```bash
python scripts/package-skills.py --output dist
```

Each deterministic ZIP includes its required references, complete background/checklists, portable scripts, license, and ownership manifest. The builder extracts each archive into its own temporary directory, verifies local links, and runs its standalone gate with no sibling skills. `dist/SHA256SUMS` records archive hashes.

## Targeted reviews and evidence

Request a base branch or PR diff, selected paths, or a feature boundary. **Quick** reviews bugs/security and their direct affected boundaries; **standard** covers all seven dimensions within the selected feature and affected callers, tests, authorization boundaries, and contracts; **full** reviews the repository. Every report states what was scanned, excluded, and unrun. Standard is the default for a target; full is the default for a whole-codebase request.

```bash
python skills/quality-pass/scripts/review.py scope --base origin/main --mode standard
python skills/quality-pass/scripts/review.py scope --files 'src/auth/*' --feature 'tenant authorization' --mode quick
python skills/quality-pass/scripts/review.py status
python skills/quality-pass/scripts/review.py dismiss QP-0123456789ab --reason 'Accepted risk until the billing migration'
python skills/quality-pass/scripts/review.py report --output docs/quality-pass/2026-12-23.md
```

The scope helper records seed files and commits; reviewers follow affected boundaries beyond the diff. Findings have stable IDs, per-claim verification, reproductions, validation commands, and observed results. Suspected defects are separate from demonstrated findings. Zero rejected claims is valid. Bug fixes include their regression tests in the same commit.

Local `.quality-pass/state.json` retains reviewed scope, approval already granted by the user, dismissed and deferred findings with the user's reasons, completed fixes, and gate results. `report` renders it as Markdown and leaves text outside its markers alone. Watched primary/related files changing marks affected findings for re-verification and invalidates their approvals. See [finding records and resume commands](skills/quality-pass/references/finding-records.md).

## Test-suite audit

`quality-pass-tests` (or the tests dimension of a full pass) aims for a smaller suite that catches more. It is written for ASP.NET Core / C# first (xUnit, NUnit, MSTest; `WebApplicationFactory`, EF Core, Moq/NSubstitute/FakeItEasy) and applies the same method to JavaScript/TypeScript, Python, Go, Java, and Kotlin.

| It reports | Evidence required before acting |
|---|---|
| Tests that cannot fail (no assertion, tautology, asserting their own stub, swallowed exceptions) | The behavior broken on purpose and the test still green |
| Redundant tests (identical bodies, literal variants, same behavior at two levels) | A named surviving test that goes red for the same break |
| Over-specified tests (interaction checks on internals, private access, exact log text) | A behavior-preserving refactor that fails them |
| Wrong level (controllers called directly, queries against mocked sets or an in-memory provider) | The production behavior that level cannot observe |
| Nondeterminism and slowness (sleeps, wall clock, shared state) | The mechanism plus a measured duration or failure |
| Over-engineered support (fixture hierarchies, single-use builders and DSLs) | Size, user count, and hops to read one test |

```bash
python skills/quality-pass/scripts/audit_tests.py inventory                                   # leads: duplicates, per-test signals, fixture chains
python skills/quality-pass/scripts/audit_tests.py removed --approved .quality-pass/approved-removals.txt
python skills/quality-pass/scripts/audit_tests.py coverage-diff --before before.cobertura.xml --after after.cobertura.xml
python skills/quality-pass/scripts/audit_tests.py mutation-diff --before before/mutation-report.json --after after/mutation-report.json
```

`inventory` reads source text and produces leads, never verdicts. `removed` checks that exactly the approved tests stopped executing before a baseline is replaced. The two diffs accept Cobertura XML (Coverlet, `coverage xml`, Jest/Vitest) and Stryker-format JSON (Stryker.NET, StrykerJS). Style on sound tests, library preference, coverage percentage, and test count are explicitly not findings. Criteria, ASP.NET Core guidance, recipes, and sources: [test audit reference](skills/quality-pass/references/test-audit.md).

## Reliable gates

```bash
skills/quality-pass/scripts/gate.sh --baseline
skills/quality-pass/scripts/gate.sh --project services/api/Api.csproj --timeout 300
```

Use `gate.ps1` or `python skills/quality-pass/scripts/gate.py` on Windows. Discovery handles nested projects and explicit .NET targets; native argv configurations are portable, while legacy shell commands require Bash. Missing required tools, optional skips, zero reported tests, failures, and timeouts have distinct statuses.

JSON baselines retain HEAD, source fingerprint, configuration, test counts, test identities, and failure details from current-run JUnit, TRX, Jest JSON, or Go reports. A red command changing from failure A to failure B is a regression. Unsupported, stale, or incomplete evidence reports **failure equivalence unknown**, including legacy text baselines. Failing gates keep a failure exit code even when identified as pre-existing. Baselines are preserved unless deliberately replaced. See [configuration examples and comparison rules](skills/quality-pass/references/gate-configuration.md).

Codex and Gemini CLI run the reviewers as native subagents once `install.py` has placed their agents; other hosts spawn subagents or fresh sessions with the mirrored briefs, or run the seven dimensions sequentially in fresh contexts.

## Iron rules (short form)

1. Baseline first, gate every phase, paste output verbatim.
2. Verify and record every reviewer claim before acting; zero rejections is valid.
3. Two search patterns (path + symbol/string) immediately before every deletion.
4. Resume from saved progress, inspect the diff, and re-verify changed findings before reusing approval.
5. Mechanical means mechanical: no state moves for line counts; tests pass unchanged.
6. Every added/rewritten test is mutation-checked once.
7. Survivor proof before every test deletion; equal coverage is not proof.

## Layout

```
.claude-plugin/plugin.json, marketplace.json   Claude Code manifest + single-repo marketplace
skills/quality-pass/                           orchestrator skill
  references/review-dimensions.md              what each reviewer hunts for + output contract
  references/reviewer-briefs.md                generated mirror of agents/ for non-Claude hosts
  references/refactor-recipes.md               the only structural refactors allowed
  references/test-audit.md                     test finding classes, required evidence, ASP.NET Core guidance, recipes
  references/report-template.md
  scripts/gate.sh, gate.ps1, gate.py             portable gate runner with structured baselines
  scripts/review.py                              scope, finding records, decisions, progress history, and the generated report
  scripts/audit_tests.py                         test inventory and leads; removed-test, coverage, and mutation reconciliation
skills/quality-pass-{review,execute,dead-code,tests,gate}/
agents/qp-*.md                                 Claude Code read-only reviewer agents (source of truth)
hosts/models.json                              per-host model tiers
hosts/codex/agents/*.toml                      generated Codex custom agents
hosts/gemini/agents/*.md, commands/            generated Gemini CLI subagents and /quality-pass:* commands
scripts/build-host-agents.py                   regenerate hosts/ (CI runs --check)
scripts/install.py, install.sh, install.ps1    user-wide install for Claude Code, Codex, Gemini, Antigravity
scripts/build-reviewer-briefs.sh               regenerate the mirror (CI runs --check)
scripts/install-codex.sh
scripts/install-codex.py, install-codex.ps1       safe single-skill/copy installation
scripts/package-skills.py                        deterministic standalone ZIPs + isolation validation
scripts/test.py, tests/                          behavioral regression suite (optional JUnit output)
docs/USER_GUIDE.md                               task-oriented guide for people using the plugin
```

Skill frontmatter uses only the portable fields (`name`, `description`, `license`, `metadata`) so the same folders load unchanged in any Agent Skills host. Each skill also carries `agents/openai.yaml` for Codex's skill picker; Claude Code ignores it.

## Contributing

Run `python scripts/test.py` for behavioral regression tests, `scripts/build-reviewer-briefs.sh --check` for the generated mirror, and `python scripts/package-skills.py` for standalone archives. This repository's `.quality-pass/gates.json` runs the regression tests with JUnit evidence and package validation; `skills/quality-pass/scripts/gate.sh` runs both.

Edit an agent → run `scripts/build-reviewer-briefs.sh` and `python scripts/build-host-agents.py`. Validate with `claude plugin validate --strict .claude-plugin/plugin.json`, `claude plugin validate --strict skills`, and `claude plugin validate --strict agents`. CI runs behavioral tests on Linux and Windows, including gate evidence, discovery, timeouts, saved progress, and isolated archives. Keep new guidance in the form that matches the failure: rules for discipline failures, recipes for shape failures.

MIT.
