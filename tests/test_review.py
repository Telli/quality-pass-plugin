import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

ROOT = Path(__file__).resolve().parents[1]
REVIEW = ROOT / "skills/quality-pass/scripts/review.py"
GATE = ROOT / "skills/quality-pass/scripts/gate.py"


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.git("init", "-b", "main")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")
        (self.root / "auth.py").write_text("def allowed(): return True\n")
        (self.root / "caller.py").write_text("from auth import allowed\n")
        (self.root / ".gitignore").write_text(".quality-pass/\ninput.json\n")
        self.git("add", ".")
        self.git("commit", "-m", "baseline")

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.root), *args], stderr=subprocess.DEVNULL).decode().strip()

    def run_review(self, *args, expected=0):
        result = subprocess.run([sys.executable, str(REVIEW), "--dir", str(self.root), *args], cwd=self.root, capture_output=True, text=True)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return json.loads(result.stdout) if result.returncode == 0 else result.stderr

    def finding(self, status="demonstrated"):
        data = {"dimension": "security", "title": "Missing tenant check", "file": "auth.py", "anchor": "allowed",
                "related_files": ["caller.py"], "verification": {"status": status, "evidence": "allowed returns True",
                "observed_result": "Tenant B reaches Tenant A data", "reproduction": ["Call allowed with tenant B"], "validation_commands": ["python test_auth.py"]}}
        (self.root / "input.json").write_text(json.dumps(data))
        return data

    def record(self, status="demonstrated"):
        self.finding(status)
        return self.run_review("record", "--input", str(self.root / "input.json"))["id"]

    def test_changed_branch_scope_and_file_selection(self):
        self.git("checkout", "-b", "feature")
        (self.root / "auth.py").write_text("def allowed(): return False\n")
        self.git("add", "auth.py")
        self.git("commit", "-m", "change")
        scope = self.run_review("scope", "--base", "main", "--mode", "quick")
        self.assertEqual(scope["files"], ["auth.py"])
        self.assertEqual(scope["dimensions"], ["bugs", "security"])
        self.assertEqual(scope["reviewed_commit"], self.git("rev-parse", "HEAD"))
        scope = self.run_review("scope", "--files", "caller.py", "--feature", "authorization", "--mode", "standard")
        self.assertEqual(scope["files"], ["caller.py"])
        self.assertEqual(scope["dimensions"], ["architecture", "bugs", "dead-code", "performance", "security", "slop", "tests"])

    def test_dimension_selection_records_a_narrower_review(self):
        scope = self.run_review("scope", "--dimension", "tests")
        self.assertEqual((scope["mode"], scope["dimensions"]), ("full", ["tests"]))
        self.assertTrue(scope["coverage"].startswith("Only tests across the repository"))
        quick = self.run_review("scope", "--files", "auth.py", "--mode", "quick", "--dimension", "tests")
        self.assertTrue(quick["coverage"].startswith("Only tests in selected changes"))
        self.assertIn("Unknown review dimension", self.run_review("scope", "--dimension", "style", expected=2))
        finding = self.finding()
        finding.update(dimension="tests", anchor="test_allowed_duplicate")
        (self.root / "input.json").write_text(json.dumps(finding))
        self.assertTrue(self.run_review("record", "--input", str(self.root / "input.json"))["id"].startswith("QP-"))

    def test_feature_needs_explicit_boundaries_and_invalid_base_fails(self):
        self.assertIn("explicit", self.run_review("scope", "--feature", "auth", expected=2))
        self.run_review("scope", "--base", "unknown", expected=2)

    def test_stable_ids_preserve_approval_and_dismissal(self):
        id_ = self.record()
        self.run_review("approve", id_)
        self.assertEqual(self.record(), id_)
        state = self.run_review("status")
        self.assertTrue(state["findings"][id_]["approved"])
        self.assertEqual(len([e for e in state["history"] if e["action"] == "record"]), 1)
        rejected = self.record("rejected")
        self.assertEqual(rejected, id_)
        self.assertEqual(self.run_review("status")["findings"][id_]["disposition"], "dismissed")

    def test_related_code_change_invalidates_approval(self):
        id_ = self.record()
        self.run_review("approve", id_)
        (self.root / "caller.py").write_text("changed contract\n")
        finding = self.run_review("status")["findings"][id_]
        self.assertFalse(finding["approved"])
        self.assertEqual(finding["verification"]["status"], "needs-reverification")
        self.run_review("approve", id_, expected=2)

    def test_suspected_cannot_be_approved_and_demonstrated_needs_reproduction(self):
        id_ = self.record("suspected")
        self.run_review("approve", id_, expected=2)
        data = self.finding()
        del data["verification"]["reproduction"]
        (self.root / "input.json").write_text(json.dumps(data))
        self.run_review("record", "--input", str(self.root / "input.json"), expected=2)

    def test_completion_requires_fresh_passing_gate_and_records_fix(self):
        id_ = self.record()
        self.run_review("approve", id_)
        (self.root / "auth.py").write_text("def allowed(): return False\n")
        self.git("add", "auth.py")
        self.git("commit", "-m", "fix")
        config = {"gates": [{"id": "check", "command": [sys.executable, "-c", "from auth import allowed;assert not allowed()"]}]}
        (self.root / ".quality-pass/gates.json").write_text(json.dumps(config))
        subprocess.check_call([sys.executable, str(GATE), "--dir", str(self.root)], stdout=subprocess.DEVNULL)
        self.run_review("complete", id_, "--fix-commit", "HEAD")
        state = self.run_review("status")
        self.assertEqual(state["findings"][id_]["disposition"], "completed")
        self.assertEqual(len(state["gate_results"]), 1)
        (self.root / "caller.py").write_text("changed\n")
        self.run_review("complete", id_, "--fix-commit", "HEAD", expected=2)

    def write_record(self, expected=0, **fields):
        data = {**self.finding(), **fields}
        (self.root / "input.json").write_text(json.dumps(data))
        return self.run_review("record", "--input", str(self.root / "input.json"), expected=expected)

    def complete(self, *ids, expected=0):
        return self.run_review("complete", *ids, "--fix-commit", "HEAD", expected=expected)

    def approved(self, **fields):
        id_ = self.write_record(**fields)["id"]
        self.run_review("approve", id_)
        return id_

    def commit_fix(self, *files):
        for name in files:
            with (self.root / name).open("a") as stream:
                stream.write("# fixed\n")
        self.git("add", *files)
        self.git("commit", "-m", "fix")

    def gate(self, *args, expected=0):
        path = self.root / ".quality-pass/gates.json"
        if not path.exists():
            path.parent.mkdir(exist_ok=True)
            path.write_text(json.dumps({"gates": [{"id": "check", "command": [sys.executable, "-c", "pass"]}]}))
        result = subprocess.run([sys.executable, str(GATE), "--dir", str(self.root), *args], capture_output=True, text=True)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)

    def junit_gate(self, *failures, tests=3):
        """Gate whose report comes from an ignored file, so failures can change without touching the source."""
        cases = "".join(f'<testcase classname="s" name="t{i}"/>' for i in range(tests - len(failures)))
        cases += "".join(f'<testcase classname="s" name="{name}"><failure message="{name}"/></testcase>' for name in failures)
        state = self.root / ".quality-pass"
        state.mkdir(exist_ok=True)
        (state / "source.xml").write_text(f"<testsuite>{cases}</testsuite>")
        code = "import pathlib,sys;t=pathlib.Path('.quality-pass/source.xml').read_text();pathlib.Path(sys.argv[1]).write_text(t);sys.exit('failure' in t)"
        (state / "gates.json").write_text(json.dumps({"gates": [{"id": "tests", "command": [sys.executable, "-c", code, "{report}"],
                                                                 "kind": "test", "report": {"format": "junit", "path": "{report}"}}]}))

    def test_one_commit_completes_several_findings_separately_or_together(self):
        first = self.approved(related_files=[])
        second = self.approved(file="caller.py", related_files=[])
        self.commit_fix("auth.py", "caller.py")
        self.gate()
        self.complete(first)
        self.complete(second)
        third = self.approved(anchor="third", related_files=[])
        fourth = self.approved(anchor="fourth", file="caller.py", related_files=[])
        self.commit_fix("auth.py", "caller.py")
        self.gate()
        self.assertEqual(self.complete(third, fourth)["completed"], [third, fourth])
        findings = self.run_review("status")["findings"]
        self.assertEqual([findings[i]["disposition"] for i in (third, fourth)], ["completed", "completed"])

    def test_completing_several_findings_is_all_or_nothing(self):
        first = self.approved(related_files=[])
        unapproved = self.write_record(file="caller.py", related_files=[])["id"]
        self.commit_fix("auth.py")
        self.gate()
        self.assertIn(unapproved, self.complete(first, unapproved, expected=2))
        self.assertEqual(self.run_review("status")["findings"][first]["disposition"], "open")

    def test_status_during_and_after_the_fix_does_not_block_completion(self):
        id_ = self.approved()
        (self.root / "auth.py").write_text("def allowed(): return False\n")
        self.assertFalse(self.run_review("status")["findings"][id_]["approved"])
        self.commit_fix("auth.py")
        self.gate()
        self.assertTrue(self.run_review("status")["findings"][id_]["lapsed_approval"])
        self.complete(id_)
        finding = self.run_review("status")["findings"][id_]
        self.assertEqual((finding["disposition"], finding["verification"]["status"]), ("completed", "demonstrated"))

    def test_lapsed_approval_is_refused_when_something_besides_the_fix_changed(self):
        id_ = self.approved()
        self.commit_fix("caller.py")  # an unrelated change to a watched file
        self.run_review("status")
        self.commit_fix("auth.py")
        self.gate()
        self.assertIn("re-verify", self.complete(id_, expected=2))

    def test_lapsed_approval_is_refused_when_recorded_against_uncommitted_code(self):
        (self.root / "caller.py").write_text("uncommitted\n")
        id_ = self.approved(lapsed_approval=True, watched_clean=True)
        self.commit_fix("auth.py", "caller.py")
        self.gate()
        self.run_review("status")
        self.assertIn("re-verify", self.complete(id_, expected=2))

    def test_unapproved_finding_never_gains_a_lapsed_approval(self):
        id_ = self.write_record(approved=True, lapsed_approval=True)["id"]
        self.commit_fix("auth.py")
        self.gate()
        self.assertFalse(self.run_review("status")["findings"][id_]["lapsed_approval"])
        self.complete(id_, expected=2)

    def test_identified_baseline_failures_allow_completion_and_are_recorded(self):
        self.junit_gate("old")
        self.gate("--baseline", expected=1)
        id_ = self.approved()
        self.commit_fix("auth.py")
        self.gate(expected=1)
        output = self.complete(id_)
        self.assertEqual(output["remaining_baseline_failures"], {"tests": ["s::old"]})
        self.assertEqual(self.run_review("status")["findings"][id_]["completed_fixes"][0]["remaining_failures"], {"tests": 1})

    def test_new_or_uncompared_failures_block_completion(self):
        self.junit_gate("old")
        id_ = self.approved()
        self.commit_fix("auth.py")
        self.gate(expected=1)
        self.assertIn("equivalent to the baseline", self.complete(id_, expected=2))
        self.gate("--baseline", expected=1)
        self.assertIn("equivalent to the baseline", self.complete(id_, expected=2))
        self.junit_gate("new")
        self.gate(expected=1)
        self.assertIn("not verified", self.complete(id_, expected=2))

    def test_status_omits_test_identities_but_links_the_full_run(self):
        self.junit_gate(tests=500)
        id_ = self.approved()
        self.commit_fix("auth.py")
        self.gate()
        self.complete(id_)
        state = self.run_review("status")
        self.assertNotIn("s::t499", json.dumps(state))
        saved = state["gate_results"][0]["result"]
        self.assertEqual(saved["gates"][0]["counts"]["passed"], 500)
        self.assertIn("s::t499", (self.root / saved["results"]).read_text())
        self.gate()  # a later run must not replace the evidence the fix points to
        self.assertEqual(state["findings"][id_]["completed_fixes"][0]["gate_result"], saved["results"])

    def test_status_summarizes_full_results_saved_by_earlier_versions(self):
        self.junit_gate(tests=500)
        self.gate()
        self.run_review("status")
        path = self.root / ".quality-pass/state.json"
        state = json.loads(path.read_text())
        full = json.loads((self.root / ".quality-pass/latest.json").read_text())
        state["gate_results"] = [{"finding_id": "QP-old", "result": full}]
        path.write_text(json.dumps(state))
        shown = self.run_review("status")["gate_results"][0]["result"]
        self.assertEqual(shown["gates"][0]["counts"]["total"], 500)
        self.assertNotIn("evidence", shown["gates"][0])
        self.assertEqual(json.loads(path.read_text())["gate_results"][0]["result"], full)

    def test_long_scope_file_lists_are_counted_on_screen_and_kept_in_state(self):
        for index in range(120):
            (self.root / f"module{index}.py").write_text("")
        self.git("add", ".")
        self.git("commit", "-m", "modules")
        for output in (self.run_review("scope"), self.run_review("status")["scope"]):
            self.assertGreater(output["file_count"], 120)
            self.assertIsInstance(output["files"], str)
        self.assertIn("module7.py", json.loads((self.root / ".quality-pass/state.json").read_text())["scope"]["files"])

    def test_missing_primary_file_is_refused_unless_the_claim_is_rejected(self):
        self.assertIn("does not exist", self.write_record(expected=2, file="src/invented.py"))
        rejected = {**self.finding()["verification"], "status": "rejected"}
        self.assertIn("id", self.write_record(file="src/invented.py", verification=rejected))
        self.assertEqual(self.write_record(related_files=["caller.py", "typo.py"])["missing_related_files"], ["typo.py"])

    def test_rerecording_updates_details_and_keeps_approval(self):
        id_ = self.approved(title="Old title", severity="LOW")
        self.write_record(title="New title", severity="CRITICAL")
        state = self.run_review("status")
        finding = state["findings"][id_]
        self.assertEqual((finding["title"], finding["severity"], finding["approved"]), ("New title", "CRITICAL", True))
        self.assertEqual(state["history"][-1]["fields"], ["severity", "title"])
        self.write_record(title="New title", severity="CRITICAL", fix="Rewrite the module")
        self.assertFalse(self.run_review("status")["findings"][id_]["approved"])

    def test_scope_includes_new_files_not_yet_added_to_git(self):
        (self.root / "endpoint.py").write_text("new\n")
        (self.root / "input.json").write_text("ignored")
        scope = self.run_review("scope", "--base", "main")
        self.assertEqual((scope["files"], scope["untracked_files"]), (["endpoint.py"], ["endpoint.py"]))
        self.assertEqual(self.run_review("scope", "--files", "endpoint.py")["files"], ["endpoint.py"])
        self.assertIn("endpoint.py", self.run_review("scope")["files"])

    def test_committed_state_files_do_not_make_gate_results_stale(self):
        (self.root / ".gitignore").write_text("input.json\n")
        self.gate()
        self.git("add", "-A", "-f", ".quality-pass", ".gitignore")
        self.git("commit", "-m", "state committed by mistake")
        id_ = self.approved()
        self.commit_fix("auth.py")
        self.gate()
        self.complete(id_)

    def test_state_directory_hides_everything_but_gate_definitions(self):
        (self.root / ".gitignore").write_text("input.json\n")
        self.git("commit", "-am", "no ignore rule")
        self.gate()
        self.run_review("status")
        self.assertEqual(self.git("status", "--porcelain", "--untracked-files=all"), "?? .quality-pass/gates.json")
        ignore = self.root / ".quality-pass/.gitignore"
        ignore.write_text("custom\n")
        self.gate()
        self.assertEqual(ignore.read_text(), "custom\n")

    def test_dismissed_and_deferred_findings_keep_the_decision_and_cannot_be_approved(self):
        for command, disposition in (("dismiss", "dismissed"), ("defer", "deferred")):
            id_ = self.approved(anchor=command)
            self.assertEqual(self.run_review(command, id_, "--reason", "Costs more than it saves"), {disposition: [id_]})
            self.assertEqual(self.write_record(anchor=command)["id"], id_)  # the same claim does not come back as new
            finding = self.run_review("status")["findings"][id_]
            self.assertEqual((finding["disposition"], finding["approved"]), (disposition, False))
            self.assertEqual(finding["decisions"][0]["reason"], "Costs more than it saves")
            self.run_review("approve", id_, expected=2)

    def test_reopen_takes_a_decision_back_but_approval_is_asked_again(self):
        id_ = self.approved()
        self.assertIn("already open", self.run_review("reopen", id_, "--reason", "x", expected=2))
        self.run_review("dismiss", id_, "--reason", "Not worth it")
        self.run_review("reopen", id_, "--reason", "Customer reported it")
        finding = self.run_review("status")["findings"][id_]
        self.assertEqual((finding["disposition"], finding["approved"]), ("open", False))
        self.assertEqual([d["decision"] for d in finding["decisions"]], ["dismissed", "reopened"])
        self.run_review("approve", id_)

    def test_decisions_need_a_reason_and_an_undecided_known_finding(self):
        good = self.write_record()["id"]
        self.assertIn("reason", self.run_review("dismiss", good, "--reason", "  ", expected=2))
        self.assertIn("Unknown finding", self.run_review("dismiss", good, "QP-missing", "--reason", "x", expected=2))
        self.assertEqual(self.run_review("status")["findings"][good]["disposition"], "open")  # all or nothing
        rejected = {**self.finding()["verification"], "status": "rejected"}
        claim = self.write_record(anchor="claim", verification=rejected)["id"]
        self.assertIn("rejected on verification", self.run_review("reopen", claim, "--reason", "x", expected=2))
        self.run_review("approve", good)
        self.commit_fix("auth.py")
        self.gate()
        self.complete(good)
        self.assertIn("already completed", self.run_review("defer", good, "--reason", "x", expected=2))

    def test_code_change_reopens_a_decision_and_keeps_its_reason(self):
        id_ = self.write_record()["id"]
        (self.root / "auth.py").write_text("first change\n")
        # The user decided on the code as last shown, so an unseen change is shown before the decision counts.
        for command in ("dismiss", "defer"):
            self.assertIn("changed since", self.run_review(command, id_, "--reason", "Accepted risk", expected=2))
        self.run_review("status")
        self.run_review("dismiss", id_, "--reason", "Accepted risk")
        self.assertEqual(self.run_review("status")["findings"][id_]["disposition"], "dismissed")
        (self.root / "auth.py").write_text("second change\n")
        finding = self.run_review("status")["findings"][id_]
        self.assertEqual((finding["disposition"], finding["verification"]["status"]), ("open", "needs-reverification"))
        self.write_record()
        self.assertEqual(self.run_review("status")["findings"][id_]["decisions"][0]["reason"], "Accepted risk")
        self.assertIn("previously dismissed: Accepted risk", self.report())

    def test_supplied_decisions_are_ignored_and_severity_is_checked(self):
        id_ = self.write_record(decisions=[{"decision": "dismissed"}], disposition="dismissed", severity="high")["id"]
        finding = self.run_review("status")["findings"][id_]
        self.assertEqual((finding["decisions"], finding["disposition"], finding["severity"]), ([], "open", "HIGH"))
        self.assertIn("Unknown severity", self.write_record(expected=2, severity="urgent"))

    def report(self, *args):
        result = subprocess.run([sys.executable, str(REVIEW), "--dir", str(self.root), "report", *args], capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.decode("utf-8")

    def section(self, text, title):
        return text.split(f"## {title}\n", 1)[1].split("\n## ", 1)[0]

    def test_report_places_every_finding_and_ranks_by_severity(self):
        self.run_review("scope")
        low = self.approved(anchor="low", title="Low one", severity="LOW", related_files=[], file="caller.py")
        unrated = self.write_record(anchor="unrated", title="Unrated", related_files=[], file="caller.py")["id"]
        critical = self.write_record(anchor="crit", dimension="tests", title="Critical one", severity="CRITICAL", fix_size="S",
                                     related_files=[], file="caller.py", locations=["caller.py:1"])["id"]
        later = self.write_record(anchor="later", related_files=[], file="caller.py")["id"]
        never = self.write_record(anchor="never", related_files=[], file="caller.py")["id"]
        self.run_review("defer", later, "--reason", "After the migration")
        self.run_review("dismiss", never, "--reason", "Accepted risk")
        base = self.finding()["verification"]
        suspected = self.write_record(anchor="maybe", related_files=[], file="caller.py", verification={**base, "status": "suspected"})["id"]
        wrong = self.write_record(anchor="wrong", related_files=[], file="caller.py", verification={**base, "status": "rejected", "observed_result": "Guarded upstream"})["id"]
        fixed = self.approved(anchor="fixed", related_files=[])
        self.commit_fix("auth.py")
        self.gate()
        self.complete(fixed)
        text = self.report()
        verified = self.section(text, "Verified findings")
        self.assertLess(verified.index(critical), verified.index(low))
        self.assertLess(verified.index(low), verified.index(unrated))
        self.assertIn(f"| {critical} | CRITICAL | tests | Critical one | caller.py:1 | S | needs approval |", verified)
        self.assertIn("Call allowed with tenant B", verified)
        plan = self.section(text, "Execution plan")
        self.assertIn(f"1. Security and bugs, each with its regression test: {low}, {unrated} (needs approval)", plan)
        self.assertIn(f"2. Test suite: {critical} (needs approval)", plan)
        for title, id_, detail in (("Suspected or needs re-verification", suspected, "suspected"), ("Fixed", fixed, self.git("rev-parse", "HEAD")[:12]),
                                   ("Deferred", later, "After the migration"), ("Won't fix", never, "Accepted risk"),
                                   ("Rejected on verification", wrong, "Guarded upstream")):
            self.assertIn(id_, self.section(text, title))
            self.assertIn(detail, self.section(text, title))
        self.assertIn("3 verified and open (1 approved) · 1 unproven or stale · 1 fixed · 1 deferred · 1 won't fix · 1 rejected", text)
        self.assertIn("Latest gate at", text)
        self.assertNotIn("stale:", text)
        self.assertIn("Baseline gate: not recorded", text)
        (self.root / "new.py").write_text("changed after the gate")
        self.assertIn("**stale: files changed after this run**", self.report())

    def test_report_update_keeps_hand_written_text_and_never_replaces_other_files(self):
        self.write_record(title="First title")
        written = self.run_review("report", "--output", "docs/quality-pass/today.md")
        self.assertEqual(len(written["unrated_findings"]), 1)
        path = self.root / "docs/quality-pass/today.md"
        path.write_text("Intro by hand\n" + path.read_text(encoding="utf-8") + "## Policy\nBy hand\n", encoding="utf-8")
        self.write_record(title="Second title")
        self.run_review("report", "--output", "docs/quality-pass/today.md")
        text = path.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("Intro by hand\n") and text.endswith("## Policy\nBy hand\n"))
        self.assertIn("Second title", text)
        self.assertNotIn("First title", text)
        self.run_review("report", "--output", "docs/quality-pass/today.md")
        self.assertEqual(path.read_text(encoding="utf-8"), text)
        self.assertIn("not written by this command", self.run_review("report", "--output", "auth.py", expected=2))
        self.assertIn("return True", (self.root / "auth.py").read_text())
        self.run_review("report", "--output", "../outside.md", expected=2)

    def test_report_survives_markdown_and_markers_inside_findings(self):
        evidence = "```js\nquery(a | b)\n```\n<!-- quality-pass:end -->"
        proof = {**self.finding()["verification"], "evidence": evidence}
        self.write_record(title="`List<T>` | <script>\nsplit", verification=proof)
        self.run_review("report", "--output", "r.md")
        path = self.root / "r.md"
        text = path.read_text(encoding="utf-8")
        self.assertIn("| `List<T>` \\| &lt;script> split |", text)
        self.assertIn("````text\n" + evidence.replace("<!--", " <!--") + "\n````", text)
        path.write_text(text + "By hand\n", encoding="utf-8")
        self.run_review("report", "--output", "r.md")
        self.assertEqual(path.read_text(encoding="utf-8"), text + "By hand\n")

    def test_report_update_is_limited_to_its_own_region(self):
        self.write_record()
        self.run_review("report", "--output", "r.md")
        path = self.root / "r.md"
        begin, *_, end = path.read_text(encoding="utf-8").strip().split("\n")
        tail = f"## Policy\nKeep this.\nThe region ends at `{end}`.\nKeep this too.\n"
        path.write_text(path.read_text(encoding="utf-8") + tail, encoding="utf-8")
        self.run_review("report", "--output", "r.md")
        self.assertTrue(path.read_text(encoding="utf-8").endswith(tail))
        for example in (end, begin):  # a second delimiter line leaves the region ambiguous
            ambiguous = path.read_text(encoding="utf-8") + f"{example}\n"
            (self.root / "two.md").write_text(ambiguous, encoding="utf-8")
            self.assertIn("more than one", self.run_review("report", "--output", "two.md", expected=2))
            self.assertEqual((self.root / "two.md").read_text(encoding="utf-8"), ambiguous)

    def test_markers_in_code_examples_are_not_the_generated_part(self):
        self.write_record(verification={**self.finding()["verification"], "evidence": "```\nopen fence in the evidence"})
        self.run_review("report", "--output", "r.md")
        generated = (self.root / "r.md").read_text(encoding="utf-8")
        begin, *_, end = generated.strip().split("\n")
        for opening, closing in (("```", "```"), ("````md", "````"), ("~~~", "~~~~"), ("````\n```", "````")):
            with self.subTest(opening=opening):
                example = f"By hand\n{opening}\n{begin}\nexample\n{end}\n{closing}\n"
                path = self.root / "example.md"
                path.write_text(example, encoding="utf-8")
                self.assertIn("not written by this command", self.run_review("report", "--output", "example.md", expected=2))
                self.assertEqual(path.read_text(encoding="utf-8"), example)
                path.write_text(example + generated + example, encoding="utf-8")
                self.run_review("report", "--output", "example.md")
                self.assertEqual(path.read_text(encoding="utf-8"), example + generated + example)

    def test_report_update_accepts_windows_line_endings(self):
        self.write_record()
        self.run_review("report", "--output", "r.md")
        path = self.root / "r.md"
        path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n") + b"By hand\r\n")
        self.run_review("report", "--output", "r.md")
        self.assertIn("By hand", path.read_text(encoding="utf-8"))

    def test_failed_report_write_leaves_the_existing_file(self):
        sys.path.insert(0, str(REVIEW.parent))
        import common
        path = self.root / "r.md"
        path.write_text("By hand")
        with unittest.mock.patch("common.os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                common.write_file(path, b"new")
        self.assertEqual(path.read_text(), "By hand")
        self.assertEqual([p.name for p in self.root.glob("*r.md*")], ["r.md"])
        if sys.platform != "win32":
            path.chmod(0o644)
            common.write_file(path, b"new")
            self.assertEqual((path.read_bytes(), path.stat().st_mode & 0o777), (b"new", 0o644))

    def test_report_counts_a_reopened_fix_as_open(self):
        id_ = self.approved(related_files=[])
        self.commit_fix("auth.py")
        self.gate()
        self.complete(id_)
        self.assertIn(id_, self.section(self.report(), "Fixed"))
        (self.root / "auth.py").write_text("changed again\n")
        text = self.report()
        self.assertIn("1 unproven or stale · 0 fixed", text)
        self.assertNotIn(id_, self.section(text, "Fixed"))
        self.assertIn("previously fixed in", self.section(text, "Suspected or needs re-verification"))

    def test_report_ranks_severities_saved_by_earlier_versions(self):
        low = self.write_record(anchor="low", severity="LOW")["id"]
        high = self.write_record(anchor="high", severity="HIGH")["id"]
        path = self.root / ".quality-pass/state.json"
        state = json.loads(path.read_text())
        state["findings"][high]["severity"] = "high"
        path.write_text(json.dumps(state))
        verified = self.section(self.report(), "Verified findings")
        self.assertLess(verified.index(high), verified.index(low))

    def test_report_names_the_selected_files(self):
        self.run_review("scope", "--files", "auth.py")
        self.assertIn("Selected files: `auth.py`", self.report())
        self.run_review("scope")
        self.assertNotIn("Selected files", self.report())

    def test_report_keeps_the_source_change_warning_after_the_source_is_restored(self):
        code = "import pathlib;pathlib.Path('auth.py').write_text('changed by the gate')"
        (self.root / ".quality-pass").mkdir()
        (self.root / ".quality-pass/gates.json").write_text(json.dumps({"gates": [{"id": "check", "command": [sys.executable, "-c", code]}]}))
        self.gate(expected=1)
        self.git("checkout", "auth.py")
        text = self.report()
        self.assertIn("**invalid: files changed during this run**", text)

    def test_revised_evidence_keeps_a_decision_but_a_stronger_claim_reopens_it(self):
        proof = self.finding()["verification"]
        id_ = self.write_record(verification={**proof, "status": "suspected"})["id"]
        self.run_review("defer", id_, "--reason", "Next quarter")
        self.write_record(verification={**proof, "status": "suspected", "evidence": "Clearer wording"})
        finding = self.run_review("status")["findings"][id_]
        self.assertEqual((finding["disposition"], finding["verification"]["evidence"]), ("deferred", "Clearer wording"))
        self.write_record(verification=proof)
        self.assertEqual(self.run_review("status")["findings"][id_]["disposition"], "open")
        self.write_record(verification={**proof, "status": "rejected"})
        self.write_record(verification=proof)  # a rejected claim is not a user decision
        self.assertEqual(self.run_review("status")["findings"][id_]["disposition"], "open")

    def test_report_of_an_empty_review(self):
        text = self.report()
        self.assertIn("Scope: not recorded", text)
        self.assertIn("Nothing verified is open.", text)

    def test_existing_lock_and_escape_are_rejected(self):
        (self.root / ".quality-pass").mkdir()
        (self.root / ".quality-pass/state.lock").write_text("owned by another process")
        self.assertIn("locked", self.run_review("status", expected=2))
        (self.root / ".quality-pass/state.lock").unlink()
        self.run_review("scope", "--files", "../outside", expected=2)

    def test_stale_gate_and_changed_configuration_cannot_complete(self):
        id_ = self.record()
        self.run_review("approve", id_)
        path = self.root / ".quality-pass/gates.json"
        path.write_text(json.dumps({"gates": [{"id": "check", "command": [sys.executable, "-c", "pass"]}]}))
        subprocess.check_call([sys.executable, str(GATE), "--dir", str(self.root)], stdout=subprocess.DEVNULL)
        path.write_text(json.dumps({"gates": [{"id": "different", "command": [sys.executable, "-c", "pass"]}]}))
        self.assertIn("stale", self.run_review("complete", id_, "--fix-commit", "HEAD", expected=2))
        self.assertEqual(self.run_review("status")["findings"][id_]["disposition"], "open")


if __name__ == "__main__":
    unittest.main()
