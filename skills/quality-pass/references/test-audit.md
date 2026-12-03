# Test-suite audit — what to hunt, what proves it, how to fix it

A test earns its place on four counts: it **fails when the behavior breaks**, it **stays green when the code is refactored without changing behavior**, it **runs fast enough to be run**, and it **costs little to read and keep**. A test that scores zero on either of the first two is a liability however many lines it covers. Ask two questions of every test: *which defect makes this fail, and does another test already fail for it?* and *which harmless refactor makes this fail?*

The goal is a smaller suite that catches more. Test count and coverage percentage are not goals; Microsoft's own guidance says "a high code coverage percentage isn't an indicator of success."

## Classes of finding and the evidence each needs

A lead becomes a finding only with the evidence in its row. Leads come from reading the tests and from `scripts/audit_tests.py inventory`; neither is evidence.

| Class | Typical shapes | Evidence that demonstrates it | Fix |
|---|---|---|---|
| **Cannot fail** | No assertion; tautology; asserts only what its own stub was told to return; exception swallowed by `catch`; only `NotNull`/"does not throw"; skipped or focused-out forever; outside the runner's glob | Break the behavior the test's name claims (one-line mutation, recorded) and show the test stays green; or quote the body when it has no assertion at all | Delete, or rewrite to assert the outcome (rule 6) |
| **Redundant** | Identical bodies; bodies differing only in literals; rows in one equivalence class; the same behavior re-asserted at a second level with no added risk covered | Name the surviving test and show it goes red for each mutation the candidate catches (rule 7) | Delete, or merge into one parameterized test |
| **Over-specified** | Verifies calls on internal collaborators or stubs, call counts and order; strict mocks; reflection into privates; exact log or exception message text; whole-payload snapshot where one field matters; expected value computed by re-implementing the production logic | Name a behavior-preserving refactor (inline a helper, reorder two calls, rename a private) and show the test fails for it, or quote the assertion and the internal it pins | Assert the returned value, resulting state, or the message that leaves the process |
| **Nondeterministic or slow** | Sleeps; wall clock; unseeded random; shared static or database state; order dependence; real network or fixed ports; blocking on async; culture or time-zone dependence | The mechanism quoted, plus a measured duration from the gate's report or an observed order/parallel failure. Without a measurement it is *suspected* | Inject time; await a condition; isolate state per test or collection |
| **Wrong level** | Query logic "tested" against a mocked set or an in-memory provider; HTTP contract tested by calling a controller method; every data permutation run through the database; pure logic tested only end-to-end | The production behavior the chosen level cannot observe (SQL translation, routing, binding, filters, authorization, serialization), with the line that depends on it | Move the assertion to the level that can observe it; keep permutations in fast tests |
| **Over-engineered support** | Fixture base-class chains; builders, DSLs, or custom assertion libraries with one or two users; a DI container assembled for a unit test; in-memory fakes that re-implement querying; an interface that exists only to be mocked; auto-generated data hiding the values the test depends on | Size of the support code, the count of tests that use it, and the hops needed to see what one test arranges | Inline single-use helpers; replace inheritance with a fixture or a plain helper; delete unused support |
| **Gap** | A demonstrated invariant (authorization, tenant scoping, money, idempotency) with no test that fails when it breaks | The mutation that no test catches | Add the test **before** any pruning |

## Not findings

Do not report, and do not "fix": naming or Arrange/Act/Assert style on tests that are otherwise sound; one assertion library or mocking library versus another; mock-based versus state-based preference where the test is not brittle; a coverage number; a large test count; duplication of *setup* that keeps each test readable on its own. Renaming is warranted only when a name claims behavior the body does not check. Apply the style rules below to tests you write or rewrite.

## ASP.NET Core and C#

**Choose the level by what must be observed.**
- Domain and application logic: plain unit tests, real collaborators, no host, no database. If a test needs four doubles to construct its subject, the finding is usually the design, not the test.
- HTTP behavior (routes, model binding, validation wiring, filters, authorization, status codes, serialization): `WebApplicationFactory<Program>` with a real request. A test that calls `new OrdersController(...)` skips all of it; keep such tests only for logic that lives in the action, and prefer moving that logic out.
- Data access (queries, mappings, constraints, transactions, migrations): the real database engine. EF Core's guidance is to test against the production database system, calls the in-memory provider "highly discouraged", and says to "avoid mocking `DbSet` for querying purposes" because LINQ-to-objects does not behave like translated SQL. SQLite in-memory is a fake with known differences (case sensitivity, provider-specific SQL). A repository layer added only so queries can be mocked has "significant cost to implement and maintain" and leaves the queries untested.
- Microsoft's integration-test guidance sets the budget: "If a behavior can be tested using either a unit test or an integration test, choose the unit test," and "don't write integration tests for every permutation of data and file access." Keep unit and integration tests in separate projects.

**Host and fixtures.**
- One `WebApplicationFactory` per class or collection through `IClassFixture`/`ICollectionFixture`; override services with `ConfigureTestServices`; authenticate with a test `AuthenticationHandler` whose scheme matches the app's; set `AllowAutoRedirect = false` when asserting redirects or challenges.
- xUnit creates a new test-class instance per test, so constructor setup is per-test. Expensive shared context belongs in a fixture; cheap setup belongs in the test or a helper method, where the reader can see it.
- Collections run in parallel by default and one class is one collection. Tests sharing a database, a static, or a port must share a collection or own their data (a database per class, a transaction rolled back, or a reset between tests). xUnit v3 assembly fixtures are shared across parallel collections and must be thread-safe.
- A fixture chain deeper than one base class, or a base class whose members most subclasses do not use, is a General Fixture: replace it with composition.

**Doubles.**
- Replace only what leaves the process and is not yours: email, payment and other third-party APIs, the message bus, the clock. Assert the message sent to them. Your own database is part of the system under test at the integration level.
- Never assert interactions with a stub. `Verify`/`Received` on a query-side dependency pins implementation, not behavior.
- Outbound HTTP: stub the `HttpMessageHandler` or run a stub server; do not wrap `HttpClient` in an interface for mocking.
- Logging: assert on logs only when the log is the requirement, and then through a fake logger's collected records rather than `Verify` on `ILogger.Log`.

**Determinism.**
- Time: inject `TimeProvider` and use `FakeTimeProvider` in tests. `DateTime.Now`/`UtcNow`, `Thread.Sleep`, and `Task.Delay` in a test body are findings.
- Async: `async Task` tests, awaited assertions, no `.Result`/`.Wait()`/`GetAwaiter().GetResult()`, no `async void`. In xUnit v3 pass `TestContext.Current.CancellationToken` to cancellable calls.
- No mutable statics in test classes; no reliance on test order; no fixed ports or shared temp paths.

**Let analyzers do the mechanical part.** Recommend enabling the xUnit analyzers as build errors rather than hand-reviewing: xUnit1004 (skipped tests), xUnit1025 (duplicate `InlineData`), xUnit1026 (unused theory parameters), xUnit1031 (blocking task operations), xUnit1051 (cancellation token), xUnit2013 (equality check for collection size), xUnit2021 (async assertions not awaited), xUnit2024 (boolean assert for equality). NUnit and MSTest ship equivalent analyzer packages.

**Style for tests you write or rewrite** (Microsoft's unit-testing guidance): name by unit, scenario, and expected result; one Act per test; no `if`/loops/string building in the test; minimal inputs; named constants over magic values; helper methods over shared setup and teardown; private methods exercised through the public entry point.

**Commands.** Repositories either use VSTest (default) or opt into Microsoft.Testing.Platform (MTP) with `{"test": {"runner": "Microsoft.Testing.Platform"}}` in `global.json` on the .NET 10 SDK or later; check before running.

| Need | VSTest | MTP |
|---|---|---|
| List tests | `dotnet test --list-tests` | `dotnet test --list-tests` |
| Durations and identities | `dotnet test --logger trx --results-directory <dir>` | `dotnet test --report-trx --results-directory <dir>` (TrxReport extension) |
| Coverage (Cobertura) | `dotnet test --collect:"XPlat Code Coverage"` → `TestResults/<guid>/coverage.cobertura.xml` | `dotnet test --coverage --coverage-output-format cobertura` (CodeCoverage extension) |
| Mutation testing | `dotnet stryker -r json -m "**/OrderService.cs"` from the test project (`dotnet tool install dotnet-stryker`) | add `--test-runner mtp` (preview; check its stated limits) |

The auto-detected .NET gate uses the VSTest logger syntax. For an MTP repository define the test gate in `.quality-pass/gates.json` with `--report-trx` and a `trx` report path. The slowest tests are the `duration` attributes in the gate's TRX under `.quality-pass/logs/<run>/`. Do not install packages or tools during a read-only review; report an unavailable measurement as unrun.

## Other stacks

| Concern | JavaScript/TypeScript | Python | Go | Java/Kotlin |
|---|---|---|---|---|
| Parameterize literal variants | `test.each` | `pytest.mark.parametrize` | table-driven subtests | `@ParameterizedTest` |
| Silent exclusion | `.only`, `.skip`, `xit`, `test.todo` | `skip`, `xfail` | `t.Skip` | `@Disabled` |
| Interaction-only assertions | `toHaveBeenCalled*` alone | `assert_called*` alone | `AssertExpectations` alone | `verify(...)` alone |
| Time | fake timers | injected clock, `freezegun`/`time-machine` | injected clock | `Clock` injection |
| HTTP level | request through the app (`supertest`) | framework test client | `httptest` | `MockMvc`/`WebTestClient` |
| Data level | real engine in a container | real engine in a container | real engine in a container | real engine in a container |
| Mutation testing | StrykerJS | mutmut, cosmic-ray | go-mutesting, gremlins | PIT |
| Coverage as Cobertura | Jest/Vitest `cobertura` reporter | `coverage xml` | `gocover-cobertura` | JaCoCo via converter |

The same classes of finding and the same evidence apply. Idiomatic forms are not findings: `if got != want { t.Errorf(...) }` is Go's assertion, not conditional test logic.

## Mechanical inventory

```bash
python scripts/audit_tests.py --dir /path/to/app inventory            # optional: --files 'tests/Api.Tests/*'
```

Writes `.quality-pass/test-inventory.json` and prints a summary: tests per file, groups of identical bodies and of bodies differing only in literals, per-test signals (`no-assertion`, `interaction-only`, `weak-assertion-only`, `tautology`, `sleep`, `wall-clock`, `skipped`, `many-doubles`, …), C# file signals (`ef-inmemory-provider`, `mocked-dbset-or-dbcontext`, `controller-instantiated-directly`, `log-call-verification`), fixture inheritance chains, and the size of non-test support code inside test projects. It reads source text only (C#, JavaScript/TypeScript, Python, Go, Java, Kotlin); it runs nothing and resolves no helpers, so a test that asserts through a helper it cannot recognize is still listed. Open every lead before reporting it.

## Rule 7 — survivor proof before every test deletion

Deleting a test is deleting a check. Tests of code removed by the dead-code sweep leave with that code under rule 3; this rule covers tests of behavior that stays. Before each deletion, record in the finding:

1. **What the candidate protects**: the behavior, with the production `file:line`.
2. **Cannot-fail candidates**: the mutation applied and the candidate's green result against it. Restore the mutation.
3. **Redundant candidates**: the surviving test by name, and for each behavior in (1) the mutation applied and the survivor's red result. Restore the mutation. If no survivor goes red, the candidate is not redundant: keep it, or strengthen the survivor first.
4. **A mutation only counts if it ran.** Rebuild after each one (`dotnet test` without `--no-build`; clear bytecode and incremental caches elsewhere) and require at least one test to go red. If nothing fails, either the stale build was tested or the behavior is unguarded, which is a gap, not a licence to delete.
5. For batches, tool evidence replaces hand mutation: a mutation report before and after shows no mutant newly undetected, and coverage shows no line or branch newly uncovered. Equal coverage alone proves nothing about assertions; equal mutation results do.

```bash
python scripts/audit_tests.py --dir . coverage-diff --before before.cobertura.xml --after after.cobertura.xml
python scripts/audit_tests.py --dir . mutation-diff --before before/mutation-report.json --after after/mutation-report.json
```

After the commit, the gate reports `executed test count decreased` against the baseline; that is expected and still blocks. Reconcile it exactly, then replace the baseline deliberately:

```bash
python scripts/audit_tests.py --dir . removed --approved .quality-pass/approved-removals.txt   # MATCH required
scripts/gate.sh --baseline --replace-baseline
```

`removed` compares executed test identities between `baseline.json` and `latest.json`. `--approved` lists one identity or glob per line; any removal not listed, any listed test still executing, or a gate without identities fails the check. Never replace a baseline while any gate is red or any removal is unexplained.

## Redesign recipes

Each is one gated commit. The replacement is mutation-checked (rule 6) **before** the old test is deleted (rule 7).

- **Literal variants → one parameterized test.** Same arrange and assertions, one row per former test, row names that keep the scenario readable. Merge rows that sit in one equivalence class; keep boundaries.
- **Interaction assertion → outcome assertion.** Replace `Verify(repo.Save(...))` with an assertion on what the caller can observe: the returned value, the stored state read back, or the message published. If nothing is observable, the behavior under test is the interaction with an external system; keep that one mock and delete the rest.
- **Mocked query → real engine.** Move the assertion to an integration test on the production database engine, sharing one container per collection and isolating data per test. If the environment cannot run containers, record the finding as deferred rather than substituting another fake.
- **Direct controller call → HTTP request**, when the assertion concerns status codes, binding, validation, authorization, or response shape.
- **Fixture hierarchy → composition.** Move shared expensive setup into a fixture class, cheap setup into helper methods called from the test, and delete base-class members with no remaining user. Tests must pass unchanged apart from where their setup comes from.
- **Sleep or wall clock → controlled time.** Inject the clock; advance it explicitly; await the condition rather than a duration.

## Order of work

1. Add tests for demonstrated gaps (so later pruning cannot be a net loss).
2. Remove nondeterminism that makes other evidence untrustworthy.
3. Delete cannot-fail tests.
4. Merge or delete redundant tests.
5. Rewrite over-specified and wrong-level tests.
6. Simplify support code last, when its remaining users are known.

Structural refactors of production code come after this: they rely on tests that survive refactoring.

## Sources

- Microsoft Learn — [Unit testing best practices for .NET](https://learn.microsoft.com/dotnet/core/testing/unit-testing-best-practices), [Integration tests in ASP.NET Core](https://learn.microsoft.com/aspnet/core/test/integration-tests), [EF Core: choosing a testing strategy](https://learn.microsoft.com/ef/core/testing/choosing-a-testing-strategy), [`dotnet test` with Microsoft.Testing.Platform](https://learn.microsoft.com/dotnet/core/tools/dotnet-test-mtp), [code coverage for unit testing](https://learn.microsoft.com/dotnet/core/testing/unit-testing-code-coverage)
- xUnit.net — [shared context](https://xunit.net/docs/shared-context), [running tests in parallel](https://xunit.net/docs/running-tests-in-parallel), [analyzer rules](https://xunit.net/xunit.analyzers/rules/), [what's new in v3](https://xunit.net/docs/getting-started/v3/whats-new)
- Stryker — [Stryker.NET configuration](https://stryker-mutator.io/docs/stryker-net/configuration/), [mutant states and metrics](https://stryker-mutator.io/docs/mutation-testing-elements/mutant-states-and-metrics/)
- Vladimir Khorikov, *Unit Testing: Principles, Practices, and Patterns* (Manning, 2020) — the four pillars; mocks only for unmanaged out-of-process dependencies; never assert interactions with stubs
- *Software Engineering at Google*, [ch. 12 Unit Testing](https://abseil.io/resources/swe-book/html/ch12.html) and [ch. 13 Test Doubles](https://abseil.io/resources/swe-book/html/ch13.html) — test behaviors, not methods; prefer real implementations and state over interaction
- van Deursen, Moonen, van den Bergh, Kok, "Refactoring Test Code" (2001), and the [test smells catalog](https://testsmells.org/) — General Fixture, Mystery Guest, Eager Test, Assertion Roulette, Sleepy Test
