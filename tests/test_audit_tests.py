import json
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[1]
AUDIT = ROOT / "skills/quality-pass/scripts/audit_tests.py"

ORDER_TESTS = """
    using Xunit;
    namespace Shop.Tests;

    public class OrderServiceTests : ApiTestBase
    {
        private readonly Mock<IOrderRepository> _orders = new Mock<IOrderRepository>();

        [Fact]
        public async Task Get_FirstOrder_ReturnsIt()
        {
            // a comment with an unbalanced } brace
            var label = $"order {{ {1} }}";
            _orders.Setup(r => r.Get(1)).ReturnsAsync(new Order { Id = 1, Name = "first" });
            var result = await new OrderService(_orders.Object).Get(1);
            Assert.Equal(1, result.Id);
        }

        [Fact]
        public async Task Get_SecondOrder_ReturnsIt()
        {
            var label = $"order {{ {2} }}";
            _orders.Setup(r => r.Get(2)).ReturnsAsync(new Order { Id = 2, Name = "second" });
            var result = await new OrderService(_orders.Object).Get(2);
            Assert.Equal(2, result.Id);
        }

        [Fact]
        public async Task Save_CallsRepository()
        {
            await new OrderService(_orders.Object).Save(new Order());
            _orders.Verify(r => r.Save(It.IsAny<Order>()), Times.Once);
        }

        [Fact(Skip = "flaky on CI")]
        public void Expiry_UsesClock()
        {
            Thread.Sleep(1000);
            Assert.True(DateTime.UtcNow > DateTime.MinValue);
        }

        [Fact]
        public void Constructor_Works()
        {
            Assert.NotNull(new OrderService(_orders.Object));
        }

        [Fact]
        public void Warm_DoesSomething()
        {
            new OrderService(_orders.Object).Warm();
        }

        [Theory]
        [InlineData(1, 2)]
        [InlineData(2, 3)]
        public void Next_ReturnsSuccessor(int value, int expected) => Assert.Equal(expected, Sequence.Next(value));

        [TestMethod]
        [ExpectedException(typeof(InvalidOperationException))]
        public void Warm_WithoutRepository_Throws() { new OrderService(null).Warm(); }

        private const string Sample = \"\"\"
            [Fact] public void InsideARawString() { }
            \"\"\";
    }
"""


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="test audit ")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def write(self, path, content):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(textwrap.dedent(content).lstrip("\n"), encoding="utf-8")
        return target

    def run_audit(self, *args, expected=0):
        result = subprocess.run([sys.executable, str(AUDIT), "--dir", str(self.root), *args], cwd=self.root, capture_output=True, text=True)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return json.loads(result.stdout) if result.stdout else result.stderr

    def inventory(self, *args):
        summary = self.run_audit("inventory", *args)
        full = json.loads((self.root / summary["inventory"]).read_text(encoding="utf-8"))
        self.assertEqual(summary["summary"], full["summary"])
        return full

    def signals(self, full):
        return {test["id"].rsplit("::", 1)[1]: test["signals"] for test in full["tests"]}

    def test_csharp_tests_are_found_with_leads_and_literals_do_not_confuse_bodies(self):
        self.write("tests/Shop.Tests/Shop.Tests.csproj", "<Project />")
        self.write("tests/Shop.Tests/OrderServiceTests.cs", ORDER_TESTS)
        full = self.inventory()
        prefix = "Shop.Tests.OrderServiceTests."
        self.assertEqual({name[len(prefix):]: found for name, found in self.signals(full).items()}, {
            "Get_FirstOrder_ReturnsIt": ["literal-variant"],
            "Get_SecondOrder_ReturnsIt": ["literal-variant"],
            "Save_CallsRepository": ["interaction-only"],
            "Expiry_UsesClock": ["skipped", "sleep", "wall-clock"],
            "Constructor_Works": ["weak-assertion-only"],
            "Warm_DoesSomething": ["no-assertion"],
            "Next_ReturnsSuccessor": [],
            "Warm_WithoutRepository_Throws": [],
        })
        self.assertEqual(full["summary"]["tests"], 8)
        self.assertEqual(full["summary"]["cases"], 9)
        first = next(test for test in full["tests"] if test["id"].endswith("Get_FirstOrder_ReturnsIt"))
        self.assertEqual((first["file"], first["line"]), ("tests/Shop.Tests/OrderServiceTests.cs", 8))
        self.assertEqual([group["kind"] for group in full["duplicates"]], ["literal-variant"])

    def test_identical_bodies_are_grouped_across_files_and_trivial_bodies_are_not(self):
        body = """
            namespace Shop.Tests;
            public class {name}
            {{
                [Fact]
                public void Total_WithDiscount_SubtractsIt()
                {{
                    var cart = new Cart(new Money(100), new Discount(10));   // formatting and comments differ
                    {spacing}Assert.Equal(new Money(90), cart.Total());
                }}

                [Fact]
                public void Total_WithDiscount_SubtractsIt_Again()
                {{
                    var cart = new Cart(new Money(100), new Discount(10));
                    Assert.Equal(new Money(90), cart.Total());
                }}

                [Fact]
                public void Tiny() {{ Assert.True(Flag); }}
            }}
        """
        self.write("tests/A/CartTests.cs", body.format(name="CartTests", spacing=""))
        self.write("tests/B/CartCopyTests.cs", body.format(name="CartCopyTests", spacing="\n\n        "))
        full = self.inventory()
        # One group: identical tests are not also reported as literal variants of each other.
        self.assertEqual(full["duplicates"], [{"kind": "exact-duplicate",
            "tests": ["tests/A/CartTests.cs::Shop.Tests.CartTests.Total_WithDiscount_SubtractsIt",
                      "tests/A/CartTests.cs::Shop.Tests.CartTests.Total_WithDiscount_SubtractsIt_Again",
                      "tests/B/CartCopyTests.cs::Shop.Tests.CartCopyTests.Total_WithDiscount_SubtractsIt",
                      "tests/B/CartCopyTests.cs::Shop.Tests.CartCopyTests.Total_WithDiscount_SubtractsIt_Again"],
            "locations": ["tests/A/CartTests.cs:4", "tests/A/CartTests.cs:11", "tests/B/CartCopyTests.cs:4", "tests/B/CartCopyTests.cs:13"]}])
        self.assertEqual(self.inventory("--min-body", "5")["summary"]["duplicate_groups"], {"exact-duplicate": 2})

    def test_aspnet_file_leads_levels_support_code_and_fixture_chains(self):
        self.write("src/Shop/Shop.csproj", "<Project />")
        self.write("src/Shop/OrdersController.cs", "namespace Shop; public class OrdersController { public static int Hits; }")
        self.write("tests/Shop.Tests/Shop.Tests.csproj", "<Project />")
        self.write("tests/Shop.Tests/Support/Bases.cs", """
            public abstract class TestBase : IDisposable { public void Dispose() { } }
            public abstract class ApiTestBase : TestBase, IAsyncLifetime { }
        """)
        self.write("tests/Shop.Tests/OrdersEndpointTests.cs", """
            namespace Shop.Tests
            {
                public class OrdersEndpointTests(WebApplicationFactory<Program> factory) : ApiTestBase, IClassFixture<WebApplicationFactory<Program>>
                {
                    private static int _counter;

                    [Fact]
                    public async Task Get_Unknown_Returns404()
                    {
                        var client = factory.WithWebHostBuilder(b => b.ConfigureTestServices(s =>
                            s.AddDbContext<ShopDb>(o => o.UseInMemoryDatabase("orders")))).CreateClient();
                        var response = await client.GetAsync("/orders/9");
                        response.StatusCode.Should().Be(HttpStatusCode.NotFound);
                    }

                    [Fact]
                    public void Get_LogsRequest()
                    {
                        var logger = new Mock<ILogger<OrdersController>>();
                        new OrdersController(logger.Object).Get(1);
                        logger.Verify(l => l.Log(LogLevel.Information, It.IsAny<EventId>(), It.IsAny<object>(), null, It.IsAny<Func<object, Exception, string>>()));
                    }
                }
            }
        """)
        self.write("tests/Shop.Tests/PriceTests.cs", """
            public class PriceTests
            {
                [Fact]
                public void Rounds() { Assert.Equal(2, Price.Round(1.5m)); }
            }
        """)
        full = self.inventory()
        endpoint = next(entry for entry in full["files"] if entry["path"].endswith("OrdersEndpointTests.cs"))
        self.assertEqual(endpoint["signals"], ["controller-instantiated-directly", "ef-inmemory-provider", "log-call-verification", "non-readonly-static-field"])
        self.assertEqual(full["summary"]["csharp_tests_by_level_heuristic"], {"host": 2, "isolated": 1})
        self.assertEqual(full["support_files"], [{"path": "tests/Shop.Tests/Support/Bases.cs", "lines": 3}])
        self.assertEqual(full["fixture_chains"], [{"class": "OrdersEndpointTests", "file": "tests/Shop.Tests/OrdersEndpointTests.cs",
                                                   "chain": ["OrdersEndpointTests", "ApiTestBase", "TestBase"]}])

    def test_other_languages_report_the_same_leads(self):
        self.write("web/src/cart.test.ts", """
            describe.only('cart', () => {
              it('adds items', () => { expect(total([1, 2])).toBe(3); });
              it.skip('waits', async () => { await sleep(10); });
              test.each([[1, 1], [2, 2]])('each %i', (a, b) => { expect(a).toBe(b); });
              test.each`
                a    | b
                ${1} | ${1}
              `('tagged $a', ({ a, b }) => { expect(a).toBe(b); });
              it('only checks calls', () => { const fn = jest.fn(); run(fn); expect(fn).toHaveBeenCalledTimes(1); });
              test.todo('later');
              fit('runs', () => { run(() => {}); });
            });
        """)
        self.write("web/src/cart.ts", "export const test = (value) => it(value);")
        self.write("api/tests/test_orders.py", """
            import pytest

            class TestOrders:
                @pytest.mark.parametrize(
                    "value,expected",
                    [(1, 2), (2, 3)],
                )
                def test_next(self, value, expected):
                    \"\"\"Says assert nothing here.\"\"\"
                    assert following(value) == expected

                @pytest.mark.skip(reason="broken")
                def test_skipped(self):
                    assert following(1) == 2

                def test_mock_only(self, mocker):
                    send = mocker.Mock()
                    notify(send)
                    send.assert_called_once()

            def test_weak():
                result = following(1)  # assert result == 2
                assert result is not None

            def helper_not_a_test():
                return 1
        """)
        self.write("svc/sum_test.go", """
            package svc

            func TestSum(t *testing.T) {
            	for _, c := range cases {
            		t.Run(c.name, func(t *testing.T) {
            			if got := Sum(c.a, c.b); got != c.want {
            				t.Errorf("got %d", got)
            			}
            		})
            	}
            }

            func TestNothing(t *testing.T) {
            	Sum(1, 2)
            }
        """)
        self.write("jvm/src/test/java/shop/OrderTest.java", """
            package shop;
            class OrderTest {
                @Test
                @DisplayName("adds {braces}")
                void adds() { assertEquals(3, Calc.add(1, 2)); }

                @Disabled("later")
                @Test
                void disabled() { }

                @ParameterizedTest(name = "{0}")
                @ValueSource(ints = {1, 2})
                void savesOnly(int id) { service.run(id); verify(repository).save(any()); }
            }
        """)
        full = self.inventory()
        self.assertEqual(self.signals(full), {
            "adds items": [], "waits": ["no-assertion", "skipped", "sleep"], "each %i": [], "tagged $a": [],
            "only checks calls": ["interaction-only"], "later": ["empty", "skipped"], "runs": ["focused", "no-assertion"],
            "TestOrders.test_next": [], "TestOrders.test_skipped": ["skipped"], "TestOrders.test_mock_only": ["interaction-only"],
            "test_weak": ["weak-assertion-only"],
            "svc.TestSum": [], "svc.TestNothing": ["no-assertion"],
            "shop.OrderTest.adds": [], "shop.OrderTest.disabled": ["empty", "skipped"], "shop.OrderTest.savesOnly": ["interaction-only"],
        })
        self.assertEqual(full["summary"]["by_language"], {"go": 2, "java": 3, "javascript": 7, "python": 4})
        self.assertEqual(full["summary"]["file_signals"], {"focused-suite": 1})

    def test_selection_limits_the_inventory_and_rejects_unmatched_or_escaping_paths(self):
        self.write("a/test_one.py", "def test_one():\n    assert one() == 1\n")
        self.write("b/test_two.py", "def test_two():\n    assert two() == 2\n")
        self.assertEqual([test["file"] for test in self.inventory("--files", "a")["tests"]], ["a/test_one.py"])
        self.assertIn("matched no paths", self.run_audit("inventory", "--files", "missing/*", expected=2))
        self.assertIn("escapes", self.run_audit("inventory", "--files", "../outside", expected=2))
        self.assertIn("escapes", self.run_audit("inventory", "--output", "../inventory.json", expected=2))

    def gate_result(self, name, identities):
        evidence = None if identities is None else {"identities": sorted(identities), "counts": {}, "failures": {}}
        self.write(f".quality-pass/{name}.json", json.dumps({"schema_version": 1, "gates": [
            {"id": "tests", "status": "PASS", "evidence": evidence}, {"id": "build", "status": "PASS"}]}))

    def test_removed_tests_must_equal_the_approved_list(self):
        self.gate_result("baseline", ["Shop.A::Get_First", "Shop.A::Get_Second", "Shop.A::Save", "Shop.B::Total(x: 1)"])
        self.gate_result("latest", ["Shop.A::Get(id: 1)", "Shop.A::Get(id: 2)", "Shop.A::Save"])
        unchecked = self.run_audit("removed")
        self.assertEqual(unchecked["removed"], ["Shop.A::Get_First", "Shop.A::Get_Second", "Shop.B::Total(x: 1)"])
        self.assertEqual(unchecked["gates"]["tests"]["added"], ["Shop.A::Get(id: 1)", "Shop.A::Get(id: 2)"])
        self.assertEqual(unchecked["status"], "UNCHECKED")
        approved = self.write("approved.txt", "# merged into one theory\nShop.A::Get_*\n")
        mismatch = self.run_audit("removed", "--approved", str(approved), expected=1)
        self.assertEqual((mismatch["status"], mismatch["unapproved_removals"]), ("MISMATCH", ["Shop.B::Total(x: 1)"]))
        approved.write_text("Shop.A::Get_*\nShop.B::Total(x: 1)\n")
        self.assertEqual(self.run_audit("removed", "--approved", str(approved))["status"], "MATCH")
        approved.write_text("Shop.A::Get_*\nShop.B::Total(x: 1)\nShop.A::Save\n")
        incomplete = self.run_audit("removed", "--approved", str(approved), expected=1)
        self.assertEqual((incomplete["status"], incomplete["approved_but_still_executed"]), ("MISMATCH", ["Shop.A::Save"]))
        approved.write_text("Shop.A::Get_*\nShop.B::Total(x: 1)\nShop.C::Never\n")
        unknown = self.run_audit("removed", "--approved", str(approved), expected=1)
        self.assertEqual((unknown["status"], unknown["approved_but_never_executed"]), ("MISMATCH", ["Shop.C::Never"]))

    def test_removed_tests_cannot_be_reconciled_without_identities(self):
        self.gate_result("baseline", ["Shop.A::Save"])
        self.gate_result("latest", None)
        approved = self.write("approved.txt", "Shop.A::Save\n")
        self.assertEqual(self.run_audit("removed", "--approved", str(approved), expected=1)["status"], "UNKNOWN")
        self.gate_result("baseline", None)
        self.assertIn("test identities", self.run_audit("removed", expected=2))

    def cobertura(self, name, lines):
        rows = "".join(f'<line number="{number}" hits="{hits}"{extra}/>' for number, hits, extra in lines)
        return str(self.write(name, f'<coverage><sources><source>{self.root}</source></sources><packages><package><classes>'
                                    f'<class filename="src/Orders.cs"><lines>{rows}</lines></class></classes></package></packages></coverage>'))

    def test_coverage_diff_reports_lines_and_branches_no_longer_covered(self):
        branch = ' branch="True" condition-coverage="{}"'
        before = self.cobertura("before.xml", [(10, 3, ""), (11, 1, branch.format("100% (2/2)")), (12, 0, "")])
        partial = self.cobertura("partial.xml", [(10, 1, ""), (11, 1, branch.format("100% (2/2)")), (12, 0, "")])
        after = self.cobertura("after.xml", [(10, 0, ""), (11, 1, branch.format("50% (1/2)")), (12, 4, "")])
        self.assertEqual(self.run_audit("coverage-diff", "--before", before, "--after", partial)["status"], "NO_LOSS")
        lost = self.run_audit("coverage-diff", "--before", before, "--after", after, expected=1)
        self.assertEqual(lost["lines_no_longer_covered"], {"src/Orders.cs": [10]})
        self.assertEqual(lost["lines_with_fewer_branches_covered"], {"src/Orders.cs": [11]})
        # Several reports on one side are merged: a line still covered by any project is not lost.
        self.assertEqual(self.run_audit("coverage-diff", "--before", before, "--after", partial, after)["status"], "NO_LOSS")
        self.assertIn("Cobertura", self.run_audit("coverage-diff", "--before", str(self.write("x.xml", "<report/>")), "--after", after, expected=2))

    def mutation_report(self, name, statuses):
        mutants = [{"id": str(index), "mutatorName": mutator, "replacement": replacement, "status": status,
                    "location": {"start": {"line": line, "column": 5}, "end": {"line": line, "column": 9}}}
                   for index, (line, mutator, replacement, status) in enumerate(statuses)]
        return str(self.write(name, json.dumps({"schemaVersion": "2", "thresholds": {"high": 80, "low": 60},
                                                "files": {str(self.root / "src/Orders.cs"): {"language": "cs", "source": "", "mutants": mutants}}})))

    def test_mutation_diff_reports_mutants_that_stop_being_detected(self):
        before = self.mutation_report("before.json", [(10, "Equality", "!=", "Killed"), (20, "Arithmetic", "-", "Timeout"), (30, "Boolean", "false", "Survived")])
        same = self.mutation_report("same.json", [(30, "Boolean", "false", "Killed"), (20, "Arithmetic", "-", "Killed"), (10, "Equality", "!=", "Killed")])
        weaker = self.mutation_report("weaker.json", [(10, "Equality", "!=", "Survived"), (20, "Arithmetic", "-", "NoCoverage"), (30, "Boolean", "false", "Survived")])
        moved = self.mutation_report("moved.json", [(11, "Equality", "!=", "Killed"), (20, "Arithmetic", "-", "Killed"), (30, "Boolean", "false", "Survived")])
        kept = self.run_audit("mutation-diff", "--before", before, "--after", same)
        self.assertEqual((kept["status"], kept["before"], kept["after"]), ("NO_LOSS", {"detected": 2, "valid": 3}, {"detected": 3, "valid": 3}))
        lost = self.run_audit("mutation-diff", "--before", before, "--after", weaker, expected=1)
        self.assertEqual(lost["no_longer_detected"], ["src/Orders.cs:10:5-10:9 Equality !=", "src/Orders.cs:20:5-20:9 Arithmetic -"])
        # Production code that changed between the runs cannot prove an unchanged safety net.
        self.assertEqual(self.run_audit("mutation-diff", "--before", before, "--after", moved, expected=1)["status"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
