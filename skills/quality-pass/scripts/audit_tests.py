#!/usr/bin/env python3
"""Inventory test cases with mechanical audit leads; reconcile removed tests, coverage, and mutants."""
import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET

from common import commit, contained, git, state_directory, write_json

NOTICE = "Mechanical leads for a reviewer to open and verify. A signal is never a finding or a deletion approval by itself."
VENDORED = {".git", "node_modules", "vendor", "third_party", ".quality-pass"}
SKIP_DIRS = VENDORED | {"bin", "obj", "dist", "build", "out", "target", ".venv", "venv", "__pycache__", "coverage", "TestResults", "StrykerOutput"}
GENERATED = (".g.cs", ".designer.cs", ".generated.cs", ".min.js", ".d.ts", ".pb.go", "_pb2.py")
SUPPORT_DIRS = {"test", "tests", "__tests__", "spec", "specs", "testing", "testutils", "fixtures", "e2e"}
MAX_BYTES = 2_000_000
SLASH = r"//[^\n]*|/\*.*?\*/"
QUOTED = r'"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\''
BRANCHING = r"\b(?:if|for|foreach|while|switch)\b\s*\("
PAIRS = {"{": re.compile(r"[{}]"), "(": re.compile(r"[()]"), "[": re.compile(r"[\[\]]")}
STATEMENT = re.compile(r"[()\[\]{};]")
BLANK = re.compile(r"\b(?:async|function|pass|done)\b|[\s{}();,.]|=>")

# Any call that could plausibly fail the test; a helper named like an assertion counts, so a miss here is a lead only.
ASSERTION = re.compile(
    r"\bassert\w*\s*[.(<]|\bassert\s|\bexpect(?!ed\b|ation)\w*\s*\(|\bshould\w*|\bverif\w*\s*[(<{]"
    r"|\b(?:received|didnotreceive)\w*\s*\(|\bmust(?:not)?havehappened\w*|\.raises\s*\(|\bcheck\.that\s*\("
    r"|\brequire\.\w+\s*\(|\bt\.(?:error|errorf|fatal|fatalf|fail|failnow)\s*\(|\bfail\s*\(|\bExpectedException\b", re.I)
TAUTOLOGY = re.compile(
    r"Assert\.(?:True|IsTrue)\s*\(\s*true\s*\)|Assert\.(?:False|IsFalse)\s*\(\s*false\s*\)|Assert\.Pass\s*\("
    r"|expect\(\s*true\s*\)\.(?:toBe|toEqual)\(\s*true\s*\)|\bassert\s+True\s*$|assertTrue\s*\(\s*(?:true|True)\s*\)", re.M)

LANGUAGES = {
    "csharp": {
        "suffixes": (".cs",),
        "literal": re.compile(SLASH + r'|\$*("{3,}).*?\1|(?:\$@|@\$|@)"(?:[^"]|"")*"|\$?' + QUOTED, re.S),
        "marker": re.compile(r"\[\s*(?:[\w.]+\.)?(?:\w*Fact|\w*Theory|Test|TestCase|TestCaseSource|TestMethod|DataTestMethod|Property|Scenario)(?:Attribute)?\s*[\](,]"),
        "body": re.compile(r"\{|=>|;"),
        "class": re.compile(r"\b(?:class|record|struct)\s+(\w+)"),
        "namespace": re.compile(r"\bnamespace\s+([\w.]+)"),
        "bases": re.compile(r"\bclass\s+(\w+)\s*(?:<[^>{(]*>)?\s*(?:\([^)]*\))?\s*:\s*([^{;]+?)(?=\bwhere\b|\{)"),
        "rows": re.compile(r"\b(?:InlineData|TestCase|DataRow|Arguments)\s*\("),
        "skip": re.compile(r"\bSkip\s*=|\bIgnore\b|\bExplicit\b"),
        "skip_body": re.compile(r"\bAssert\.(?:Skip|Ignore|Inconclusive)\w*\s*\("),
        "interaction": re.compile(r"(?<!Verifier)\.\s*Verify(?:All|Get|Set|Add|Remove|NoOtherCalls)?\s*\(|\.\s*(?:Received|DidNotReceive)\w*\s*\(|MustHaveHappened\w*|MustNotHaveHappened"),
        "weak": re.compile(r"Assert\.(?:NotNull|IsNotNull)\s*\(|\.\s*Should\s*\(\s*\)\s*\.\s*NotBeNull\s*\(|\.\s*ShouldNotBeNull\s*\(|Is\.Not\.Null\b"),
        "sleep": re.compile(r"\bThread\.Sleep\s*\(|\bTask\.Delay\s*\("),
        "clock": re.compile(r"\bDateTime(?:Offset)?\.(?:Now|UtcNow|Today)\b"),
        "random": re.compile(r"\bnew\s+Random\s*\(\s*\)|\bRandom\.Shared\b"),
        "logic": re.compile(BRANCHING),
        "catch": re.compile(r"\bcatch\b"),
        "private": re.compile(r"\bBindingFlags\.NonPublic\b|\bPrivateObject\b|\bPrivateType\b"),
        "doubles": re.compile(r"\bnew\s+Mock\s*<|\bMock\.Of\s*<|\bSubstitute\.For\w*\s*<|\bA\.Fake\s*<|\bA\.Dummy\s*<"),
        "blocking": re.compile(r"\.\s*Wait\s*\(\s*\)|\.\s*GetAwaiter\s*\(\s*\)\s*\.\s*GetResult\s*\(\s*\)"),
        "levels": [("host", re.compile(r"\bWebApplicationFactory\b|\bTestServer\b|\bDistributedApplicationTestingBuilder\b|\bHttpClient\b")),
                   ("database", re.compile(r"\bDbContext\b|\w+DbContext\b|\bUse(?:Sqlite|SqlServer|Npgsql|MySql|InMemoryDatabase)\s*\(|\b\w*Sql\w*Connection\b|\bTestcontainers\b"))],
        "file_leads": {
            "ef-inmemory-provider": re.compile(r"\bUseInMemoryDatabase\s*\("),
            "mocked-dbset-or-dbcontext": re.compile(r"(?:Mock\s*<|Substitute\.For\s*<|A\.Fake\s*<)\s*(?:DbSet\s*<|\w*DbContext\b)|\bBuildMockDbSet\b|\bMockQueryable\b"),
            "controller-instantiated-directly": re.compile(r"\bnew\s+\w+Controller\s*\("),
            "log-call-verification": re.compile(r"\.\s*Verify\s*\(\s*\w+\s*=>\s*\w+\.Log\w*\s*\("),
            "non-readonly-static-field": re.compile(r"\bstatic\s+(?!readonly\b|class\b|async\b|void\b|implicit\b|explicit\b|partial\b)[\w<>\[\],.?]+\s+\w+\s*(?:=(?!>)|;)"),
        },
    },
    "javascript": {
        "suffixes": (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".mts", ".cts"),
        "literal": re.compile(SLASH + r"|`(?:\\.|[^`\\])*`|" + QUOTED, re.S),
        "marker": re.compile(r"(?<![\w.$])(x?(?:it|test|specify)|fit)((?:\.\w+)*)\s*\("),
        "interaction": re.compile(r"\.\s*(?:not\s*\.\s*)?(?:toHaveBeen\w+|toBeCalled\w*|toHaveReturned\w*|calledWith\w*|calledOnce\w*|callCount\b)"),
        "weak": re.compile(r"\.\s*toBeDefined\s*\(\s*\)|\.\s*toBeTruthy\s*\(\s*\)|\.\s*not\s*\.\s*toBe(?:Null|Undefined)\s*\(\s*\)|\.\s*not\s*\.\s*toThrow\s*\(\s*\)"),
        "sleep": re.compile(r"\bsetTimeout\s*\(|\bsleep\s*\(|\bwaitForTimeout\s*\("),
        "clock": re.compile(r"\bDate\.now\s*\(|\bnew\s+Date\s*\(\s*\)"),
        "random": re.compile(r"\bMath\.random\s*\("),
        "logic": re.compile(BRANCHING),
        "catch": re.compile(r"\bcatch\b"),
        "doubles": re.compile(r"\b(?:jest|vi)\.(?:fn|mock|spyOn|doMock)\s*\(|\bsinon\.(?:stub|spy|mock|fake)\b"),
        "file_leads": {
            "focused-suite": re.compile(r"\b(?:describe|context)\.only\b|\bfdescribe\b"),
            "skipped-suite": re.compile(r"\b(?:describe|context)\.skip\b|\bxdescribe\b"),
        },
    },
    "python": {
        "suffixes": (".py",),
        "literal": re.compile(r"#[^\n]*|('''|\"\"\").*?\1|" + QUOTED, re.S),
        "bases": re.compile(r"^\s*class\s+(\w+)\s*\(([^)]*)\)", re.M),
        "skip": re.compile(r"\bskip\w*\b|\bxfail\b"),
        "skip_body": re.compile(r"\bpytest\.skip\s*\(|\.skipTest\s*\("),
        "interaction": re.compile(r"\.\s*assert_(?:called|any_call|has_calls|not_called|awaited|not_awaited|has_awaits|any_await)\w*\s*\(|\.call_count\b|\.called\b|\.call_args\w*"),
        "weak": re.compile(r"^\s*assert\s+(?!True\b|False\b)[\w.]+(?:\s+is\s+not\s+None)?\s*$|\bassertIsNotNone\s*\(", re.M),
        "sleep": re.compile(r"\bsleep\s*\("),
        "clock": re.compile(r"\b(?:datetime|date)\.(?:now|utcnow|today)\s*\(|\btime\.time\s*\("),
        "random": re.compile(r"\brandom\.(?!seed\b)\w+\s*\("),
        "logic": re.compile(r"^\s*(?:if|for|while)\b", re.M),
        "catch": re.compile(r"^\s*except\b", re.M),
        "doubles": re.compile(r"\b(?:Magic|Async|NonCallable)?Mock\s*\(|\bpatch(?:\.object|\.dict)?\s*\(|\bmocker\.\w+\s*\(|\bcreate_autospec\s*\("),
    },
    "go": {
        "suffixes": (".go",),
        "literal": re.compile(SLASH + r"|`[^`]*`|" + QUOTED, re.S),
        "marker": re.compile(r"^func\s+((?:Test|Fuzz)\w*)\s*\(\s*\w+\s+\*testing\.\w+\s*\)\s*\{", re.M),
        "namespace": re.compile(r"^package\s+(\w+)", re.M),
        "rows": re.compile(r"\bt\.Run\s*\("),
        "skip_body": re.compile(r"\bt\.Skip\w*\s*\("),
        "interaction": re.compile(r"\.\s*Assert(?:Expectations|Called|NotCalled|NumberOfCalls)\s*\(|\.\s*EXPECT\s*\(\s*\)"),
        "weak": re.compile(r"\b(?:assert|require)\.(?:NotNil|NoError)\s*\("),
        "sleep": re.compile(r"\btime\.Sleep\s*\("),
        "clock": re.compile(r"\btime\.Now\s*\("),
        "random": re.compile(r"\brand\.(?!Seed\b|New\b|NewSource\b)\w+\s*\("),
        "doubles": re.compile(r"\bgomock\.NewController\s*\(|\bNew\w*Mock\w*\s*\(|\bmocks?\.New\w+\s*\("),
    },
    "java": {
        "suffixes": (".java",),
        "literal": re.compile(SLASH + r'|""".*?"""|' + QUOTED, re.S),
        "marker": re.compile(r"@(?:Test|ParameterizedTest|RepeatedTest|TestFactory|TestTemplate|Property)\b"),
        "body": re.compile(r"\{|;"),
        "class": re.compile(r"\b(?:class|record|object)\s+(\w+)"),
        "namespace": re.compile(r"^\s*package\s+([\w.]+)", re.M),
        "bases": re.compile(r"\bclass\s+(\w+)\s*(?:<[^>{]*>)?\s+extends\s+([\w.]+)"),
        "skip": re.compile(r"@Disabled\b|@Ignore\b"),
        "interaction": re.compile(r"\b(?:coVerify|verify)(?:NoMoreInteractions|NoInteractions|ZeroInteractions)?\s*[({]"),
        "weak": re.compile(r"\bassertNotNull\s*\(|\bassertDoesNotThrow\s*\("),
        "sleep": re.compile(r"\bThread\.sleep\s*\(|\bTimeUnit\.\w+\.sleep\s*\("),
        "clock": re.compile(r"\b(?:LocalDate|LocalDateTime|Instant|ZonedDateTime|OffsetDateTime)\.now\s*\(\s*\)|\bSystem\.currentTimeMillis\s*\(|\bnew\s+Date\s*\(\s*\)"),
        "random": re.compile(r"\bnew\s+Random\s*\(\s*\)|\bMath\.random\s*\("),
        "logic": re.compile(BRANCHING),
        "catch": re.compile(r"\bcatch\b"),
        "private": re.compile(r"\bsetAccessible\s*\(\s*true|\bReflectionTestUtils\b|\bWhitebox\."),
        "doubles": re.compile(r"\bmockk?\s*[<(]|\bspyk?\s*\(|@Mock\b|@MockBean\b|@MockitoBean\b|@MockK\b"),
    },
}
LANGUAGES["kotlin"] = {**LANGUAGES["java"], "suffixes": (".kt", ".kts"),
                       "bases": re.compile(r"\bclass\s+(\w+)[^:{\n]*:\s*([\w.]+)\s*\(")}
SUFFIXES = {suffix: name for name, rules in LANGUAGES.items() for suffix in rules["suffixes"]}


def mask(text, language):
    """Blank comments and literal contents while keeping every offset and newline."""
    return LANGUAGES[language]["literal"].sub(lambda found: re.sub(r"[^\n]", " ", found.group(0)), text)


def normalize(text, language):
    """Formatting-insensitive body, and the same body with literals erased."""
    def comment(found):
        return found.group(0).startswith(("//", "/*", "#"))

    def squeeze(value):
        return re.sub(r"\s*([^\w\s])\s*", r"\1", re.sub(r"\s+", " ", value)).strip()

    pattern = LANGUAGES[language]["literal"]
    exact = squeeze(pattern.sub(lambda found: " " if comment(found) else found.group(0), text))
    shape = squeeze(re.sub(r"\b\d[\w.]*\b", "N", pattern.sub(lambda found: " " if comment(found) else "S", text)))
    return exact, shape


def close(structure, start):
    opening, depth = structure[start], 0
    for found in PAIRS[opening].finditer(structure, start):
        depth += 1 if found.group() == opening else -1
        if not depth:
            return found.start()
    return -1


def opened(structure, end):
    closing = structure[end]
    opening, depth = {"]": "[", ")": "("}[closing], 0
    for index in range(end, max(-1, end - 5000), -1):
        if structure[index] == closing:
            depth += 1
        elif structure[index] == opening:
            depth -= 1
            if not depth:
                return index
    return -1


def statement_end(structure, start):
    depth = 0
    for found in STATEMENT.finditer(structure, start):
        if found.group() in "([{":
            depth += 1
        elif found.group() in ")]}":
            depth -= 1
        elif not depth:
            return found.start()
    return -1


def preceding(positions, index):
    found = bisect_right([position for position, _ in positions], index)
    return positions[found - 1][1] if found else ""


def annotated_cases(text, structure, language):
    """Attribute/annotation-marked methods with brace or expression bodies (C#, Java, Kotlin)."""
    rules, csharp = LANGUAGES[language], language == "csharp"
    classes = [(found.start(), found.group(1)) for found in rules["class"].finditer(structure)]
    namespaces = [(found.start(), found.group(1)) for found in rules["namespace"].finditer(structure)]
    annotation = re.compile(r"@[\w.]+")
    seen = set()
    for marker in rules["marker"].finditer(structure):
        first = marker.start()
        while True:  # earlier attribute lists belong to the same method
            index = first - 1
            while index >= 0 and structure[index].isspace():
                index -= 1
            if index < 0:
                break
            if csharp:
                start = opened(structure, index) if structure[index] == "]" else -1
            else:
                tail = opened(structure, index) if structure[index] == ")" else index + 1
                window = max(0, tail - 200)
                found = re.search(r"@[\w.]+\s*$", structure[window:tail]) if tail >= 0 else None
                start = window + found.start() if found else -1
            if start < 0:
                break
            first = start
        position = marker.start()
        while position >= 0:  # later attribute lists, then the signature
            while position < len(structure) and structure[position].isspace():
                position += 1
            if csharp and structure[position:position + 1] == "[":
                position = close(structure, position) + 1 or -1
            elif not csharp and structure[position:position + 1] == "@":
                named = annotation.match(structure, position)
                arguments = re.compile(r"\s*\(").match(structure, named.end()) if named else None
                if not named:
                    position = -1
                elif arguments:
                    position = close(structure, arguments.end() - 1) + 1 or -1
                else:
                    position = named.end()
            else:
                break
        parameters = structure.find("(", position) if position >= 0 else -1
        signature = structure[position:parameters] if parameters >= 0 else ""
        name = re.search(r"(`[^`]+`|\w+)\s*(?:<[^<>]*>)?\s*$", signature)
        if (not name or re.search(r"[;={}]", signature) or re.search(r"\b(?:class|interface|record|struct|enum|object)\b", signature)
                or len(re.findall(r"`[^`]+`|\w+", signature)) < 2):
            continue
        after = close(structure, parameters)
        then = rules["body"].search(structure, after) if after >= 0 else None
        if not then or then.group() == ";":
            continue
        end = close(structure, then.start()) if then.group() == "{" else statement_end(structure, then.end())
        if end < 0 or then.start() in seen:
            continue
        seen.add(then.start())
        owner = ".".join(part for part in (preceding(namespaces, first), preceding(classes, first)) if part)
        yield {"name": name.group(1).strip("`"), "owner": owner, "class": preceding(classes, first), "start": first,
               "attributes": structure[first:position], "signature": signature, "span": (then.start(), end + 1)}


def javascript_cases(text, structure, language):
    title = re.compile(r"\s*(['\"`])((?:\\.|(?!\1).)*)\1", re.S)
    for marker in LANGUAGES[language]["marker"].finditer(structure):
        opening, modifiers = marker.end() - 1, marker.group(2)
        ending = close(structure, opening)
        following = re.compile(r"\s*\(").match(structure, ending + 1) if ending >= 0 and ".each" in modifiers else None
        if following:  # it.each(table)(name, fn): the second call is the test
            opening = following.end() - 1
            ending = close(structure, opening)
        if ending < 0:
            continue
        name = title.match(text, opening + 1)
        todo = ".todo" in modifiers
        if not todo and not re.search(r"=>|\bfunction\b", structure[opening:ending]):
            continue
        yield {"name": name.group(2) if name else "<dynamic name>", "owner": "", "class": "", "start": marker.start(),
               "attributes": ("skip " if re.search(r"\.(?:skip|todo)\b", modifiers) or marker.group(1).startswith("x") else "")
               + ("only" if ".only" in modifiers or marker.group(1) == "fit" else ""),
               "signature": "", "span": (name.end() if name else opening + 1, ending)}


def python_cases(text, structure, language):
    lines = structure.split("\n")
    starts = [0]
    for line in lines:
        starts.append(starts[-1] + len(line) + 1)

    def indent(line):
        return len(line) - len(line.lstrip())

    owner = None
    for index, line in enumerate(lines):
        if not line.strip():
            continue
        declared = re.match(r"(\s*)class\s+(\w+)", line)
        if declared:
            owner = (indent(line), declared.group(2))
        elif owner and indent(line) <= owner[0]:
            owner = None
        found = re.match(r"\s*(?:async\s+)?def\s+(test\w*)\s*\(", line)
        if not found:
            continue
        depth, end = indent(line), index + 1
        while end < len(lines) and (not lines[end].strip() or indent(lines[end]) > depth):
            end += 1
        while end > index + 1 and not lines[end - 1].strip():
            end -= 1
        first = index
        while first > 0:  # decorators, including ones that continue over several lines
            above = first - 1
            while above >= 0 and lines[above].strip() and not lines[above].lstrip().startswith("@") and (
                    indent(lines[above]) > depth or lines[above].strip()[0] in ")]"):
                above -= 1
            if above < 0 or not lines[above].lstrip().startswith("@") or indent(lines[above]) != depth:
                break
            first = above
        yield {"name": found.group(1), "owner": owner[1] if owner else "", "class": owner[1] if owner else "", "start": starts[index],
               "attributes": "\n".join(lines[first:index]), "signature": "", "span": (starts[index + 1], starts[end] - 1 if end > index + 1 else starts[index + 1])}


def go_cases(text, structure, language):
    rules = LANGUAGES[language]
    package = rules["namespace"].search(structure)
    for marker in rules["marker"].finditer(structure):
        end = close(structure, marker.end() - 1)
        if end >= 0:
            yield {"name": marker.group(1), "owner": package.group(1) if package else "", "class": "", "start": marker.start(),
                   "attributes": "", "signature": "", "span": (marker.end() - 1, end + 1)}


PARSERS = {"csharp": annotated_cases, "java": annotated_cases, "kotlin": annotated_cases,
           "javascript": javascript_cases, "python": python_cases, "go": go_cases}


def candidate(path, language):
    name, folders = path.rsplit("/", 1)[-1], set(path.split("/")[:-1])
    if language == "python":
        return name.startswith("test_") or name.endswith("_test.py") or name == "tests.py" or bool({"test", "tests"} & folders)
    if language == "go":
        return name.endswith("_test.go")
    if language == "javascript":
        return bool(re.search(r"\.(?:test|spec|cy)\.[cm]?[jt]sx?$", name)) or bool(SUPPORT_DIRS & folders)
    return True


def leads(case, body, language, minimum_lines):
    """Signals for one test body whose comments and literal contents are already blanked."""
    rules = LANGUAGES[language]

    def count(key, value=body):
        return len(rules[key].findall(value)) if key in rules else 0

    signals = []
    attributes = case["attributes"]
    if (language == "javascript" and "skip" in attributes) or count("skip", attributes) or count("skip_body"):
        signals.append("skipped")
    if language == "javascript" and "only" in attributes:
        signals.append("focused")
    if not BLANK.sub("", body):
        return signals + ["empty"]
    interactions = count("interaction")
    assertions = max(len(ASSERTION.findall(body)) + len(ASSERTION.findall(attributes)), interactions)
    outcomes = assertions - interactions
    if not assertions:
        signals.append("no-assertion")
    elif not outcomes:
        signals.append("interaction-only")
    elif not interactions and count("weak") >= outcomes:
        signals.append("weak-assertion-only")
    if TAUTOLOGY.search(body):
        signals.append("tautology")
    for key, signal in (("sleep", "sleep"), ("clock", "wall-clock"), ("random", "unseeded-random"), ("logic", "conditional-logic"),
                        ("catch", "try-catch"), ("private", "private-access"), ("blocking", "blocking-async")):
        if count(key):
            signals.append(signal)
    if re.search(r"\basync\s+void\b", case["signature"]):
        signals.append("async-void")
    if count("doubles") >= 4:
        signals.append("many-doubles")
    if sum(bool(line.strip()) for line in body.split("\n")) > minimum_lines:
        signals.append("long")
    return signals


def repository_files(root):
    try:
        # Git already leaves out ignored build output; only vendored trees need excluding.
        listed = [p for p in git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard").decode().split("\0") if p]
        skipped = VENDORED
    except (ValueError, FileNotFoundError):
        listed, skipped = [], SKIP_DIRS
        for folder, folders, names in os.walk(root):
            folders[:] = sorted(d for d in folders if d not in SKIP_DIRS)
            listed.extend((Path(folder) / name).relative_to(root).as_posix() for name in names)
    return sorted(p for p in set(listed) if not skipped.intersection(p.split("/")[:-1]) and (root / p).is_file())


def select(paths, root, selectors):
    chosen = set()
    for selector in selectors:
        contained(root, selector)
        matches = [p for p in paths if p == selector or p.startswith(selector.rstrip("/") + "/") or fnmatch.fnmatchcase(p, selector)]
        if not matches:
            raise ValueError(f"File selection matched no paths: {selector}")
        chosen.update(matches)
    return sorted(chosen) if selectors else paths


def inventory(root, selectors, minimum_body=60, long_lines=50, many_cases=15):
    paths = select(repository_files(root), root, selectors)
    projects = {p.rsplit("/", 1)[0] if "/" in p else "" for p in paths if p.endswith(".csproj")}

    def project(path):
        folder = path.rsplit("/", 1)[0] if "/" in path else ""
        while folder and folder not in projects:
            folder = folder.rsplit("/", 1)[0] if "/" in folder else ""
        return folder if folder in projects else (path.rsplit("/", 1)[0] if "/" in path else "")

    tests, files, sources, bases, declared, without_tests = [], [], {}, {}, set(), []
    for path in paths:
        language = SUFFIXES.get(Path(path).suffix.lower())
        if not language or path.lower().endswith(GENERATED) or (root / path).stat().st_size > MAX_BYTES:
            continue
        text = (root / path).read_text(encoding="utf-8", errors="replace")
        structure = mask(text, language)
        rules = LANGUAGES[language]
        cases = list(PARSERS[language](text, structure, language)) if candidate(path, language) else []
        lines = text.count("\n") + 1
        declared.update(re.findall(r"\bclass\s+(\w+)", structure))
        for derived in rules["bases"].finditer(structure) if "bases" in rules else ():
            parents = [re.match(r"\s*([\w.]*)", part).group(1).split(".")[-1] for part in derived.group(2).split(",")]
            bases.setdefault(derived.group(1), ([parent for parent in parents if parent], path))
        if not cases:
            without_tests.append((path, language, lines))
            continue
        offsets = [found.start() for found in re.finditer("\n", text)]
        level = next((name for name, pattern in rules.get("levels", []) if pattern.search(structure)), "isolated" if "levels" in rules else None)
        entry = {"path": path, "language": language, "lines": lines, "tests": len(cases),
                 "doubles": len(rules["doubles"].findall(structure)),
                 "signals": sorted(name for name, pattern in rules.get("file_leads", {}).items() if pattern.search(structure))}
        if level:
            entry["level"] = level
        files.append(entry)
        sources[path] = language
        for case in cases:
            start, end = case["span"]
            body = structure[start:end]
            exact, shape = normalize(text[start:end], language)
            rows = max(1, len(rules["rows"].findall(case["attributes"] if language != "go" else body))) if "rows" in rules else 1
            signals = leads(case, body, language, long_lines)
            if rows >= many_cases:
                signals.append("many-cases")
            line = bisect_right(offsets, case["start"]) + 1
            tests.append({"id": f"{path}::{case['owner'] + '.' if case['owner'] else ''}{case['name']}", "file": path, "line": line,
                          "class": case["class"], "lines": text.count("\n", start, end) + 1, "cases": rows, "signals": signals,
                          "_exact": exact if len(exact) >= minimum_body else None, "_shape": shape if len(shape) >= minimum_body else None})

    def fingerprint(*parts):
        return hashlib.sha256("\0".join(parts).encode()).hexdigest()

    exact, shaped = defaultdict(list), defaultdict(list)
    for test in tests:
        if test["_exact"]:
            exact[fingerprint(sources[test["file"]], test["_exact"])].append(test)
        if test["_shape"]:
            shaped[fingerprint(test["file"], test["class"], test["_shape"])].append(test)
    duplicates = []
    for kind, groups in (("exact-duplicate", exact), ("literal-variant", shaped)):
        for group in groups.values():
            # Tests that differ only in literals are one parameterized test; identical ones are already reported.
            if len(group) < 2 or (kind == "literal-variant" and len({test["_exact"] for test in group}) < 2):
                continue
            duplicates.append({"kind": kind, "tests": [test["id"] for test in group], "locations": [f"{test['file']}:{test['line']}" for test in group]})
            for test in group:
                test["signals"].append(kind)
    duplicates.sort(key=lambda group: (-len(group["tests"]), group["kind"], group["tests"]))

    roots = {project(entry["path"]) for entry in files if entry["language"] == "csharp"}
    support = [{"path": path, "lines": lines} for path, language, lines in without_tests
               if (language == "csharp" and project(path) in roots) or (language != "csharp" and (
                   SUPPORT_DIRS & set(path.split("/")[:-1]) or path.endswith(("_test.go", "conftest.py"))))]
    chains = []
    for owner, file in sorted({(test["class"], test["file"]) for test in tests if test["class"]}):
        chain = [owner]
        while chain[-1] in bases and len(chain) < 12:
            parent = next((name for name in bases[chain[-1]][0] if name in declared and name not in chain), None)
            if not parent:
                break
            chain.append(parent)
        if len(chain) >= 3:
            chains.append({"class": owner, "file": file, "chain": chain})
    for test in tests:
        del test["_exact"], test["_shape"]
        test["signals"] = sorted(set(test["signals"]))
    levels = Counter()
    for entry in files:
        if "level" in entry:
            levels[entry["level"]] += entry["tests"]
    summary = {"test_files": len(files), "tests": len(tests), "cases": sum(test["cases"] for test in tests),
               "test_file_lines": sum(entry["lines"] for entry in files),
               "support_files": len(support), "support_lines": sum(entry["lines"] for entry in support),
               "by_language": dict(sorted(Counter(entry["language"] for entry in files for _ in range(entry["tests"])).items())),
               "signals": dict(sorted(Counter(signal for test in tests for signal in test["signals"]).items())),
               "file_signals": dict(sorted(Counter(signal for entry in files for signal in entry["signals"]).items())),
               "duplicate_groups": dict(sorted(Counter(group["kind"] for group in duplicates).items())),
               "deep_fixture_chains": len(chains)}
    if levels:
        summary["csharp_tests_by_level_heuristic"] = dict(sorted(levels.items()))
    return {"schema_version": 1, "root": str(root), "commit": commit(root), "notice": NOTICE, "summary": summary, "duplicates": duplicates,
            "fixture_chains": chains, "files": files, "support_files": sorted(support, key=lambda entry: (-entry["lines"], entry["path"])),
            "tests": tests}


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def removed(root, args):
    """Compare executed test identities of two gate results against the approved removal list."""
    before, after = load(contained(root, args.baseline)), load(contained(root, args.current))
    if before.get("schema_version") != 1 or after.get("schema_version") != 1:
        raise ValueError("Removed-test reconciliation needs structured gate results (baseline.json and latest.json)")
    previous = {gate["id"]: gate for gate in before.get("gates", [])}
    gates, gone, unknown = {}, set(), []
    for gate in after.get("gates", []):
        old = previous.pop(gate["id"], None)
        if not old or not (old.get("evidence") or gate.get("evidence")):
            continue
        if not old.get("evidence") or not gate.get("evidence"):
            unknown.append(gate["id"])
            continue
        was, now = set(old["evidence"]["identities"]), set(gate["evidence"]["identities"])
        gates[gate["id"]] = {"removed": sorted(was - now), "added": sorted(now - was), "before": len(was), "after": len(now)}
        gone.update(was - now)
    unknown.extend(sorted(id_ for id_, gate in previous.items() if gate.get("evidence")))
    present = {identity for gate in after.get("gates", []) if gate.get("evidence") for identity in gate["evidence"]["identities"]}
    result = {"gates": gates, "removed": sorted(gone), "gates_without_comparable_identities": unknown}
    if not gates and not unknown:
        raise ValueError("Neither result carries test identities; configure a structured report for the test gate")
    if args.approved:
        patterns = [line.strip() for line in Path(args.approved).read_text(encoding="utf-8").splitlines() if line.strip() and not line.lstrip().startswith("#")]
        if not patterns:
            raise ValueError("The approved removal list is empty")

        def matches(pattern, identity):
            return pattern == identity or fnmatch.fnmatchcase(identity, pattern)

        result["unapproved_removals"] = sorted(i for i in gone if not any(matches(p, i) for p in patterns))
        result["approved_but_still_executed"] = sorted(p for p in patterns if any(matches(p, i) for i in present))
        result["approved_but_never_executed"] = sorted(p for p in patterns if not any(matches(p, i) for i in gone | present))
        problems = result["unapproved_removals"] or result["approved_but_still_executed"] or result["approved_but_never_executed"]
        result["status"] = "UNKNOWN" if unknown else "MISMATCH" if problems else "MATCH"
    else:
        result["status"] = "UNKNOWN" if unknown else "UNCHECKED"
    return result, int(result["status"] in {"MISMATCH", "UNKNOWN"})


def relative(root, name, sources=()):
    """Report keys relative to the repository when the tool recorded an absolute or source-relative path."""
    name = name.replace("\\", "/")
    for base in ("", *sources):
        path = Path(base.replace("\\", "/")) / name if base else Path(name)
        if path.is_absolute():
            try:
                return path.resolve().relative_to(root).as_posix()
            except ValueError:
                continue
    return name


def cobertura(root, paths):
    lines, branches = {}, {}
    for path in paths:
        tree = ET.parse(path).getroot()
        if tree.tag != "coverage":
            raise ValueError(f"Not a Cobertura report: {path}")
        sources = [source.text or "" for source in tree.iter("source")]
        for owner in tree.iter("class"):
            file = relative(root, owner.get("filename", ""), sources)
            for line in owner.iter("line"):
                key = (file, int(line.get("number")))
                lines[key] = max(lines.get(key, 0), int(float(line.get("hits", "0"))))
                taken = re.search(r"\((\d+)/(\d+)\)", line.get("condition-coverage", ""))
                if taken:
                    branches[key] = max(branches.get(key, 0), int(taken.group(1)))
    if not lines:
        raise ValueError("Coverage report lists no lines")
    return lines, branches


def coverage_diff(root, args):
    (old_lines, old_branches), (new_lines, new_branches) = cobertura(root, args.before), cobertura(root, args.after)
    lost = defaultdict(list)
    for (file, number), hits in sorted(old_lines.items()):
        if hits and not new_lines.get((file, number), 0):
            lost[file].append(number)
    fewer = defaultdict(list)
    for (file, number), taken in sorted(old_branches.items()):
        if new_branches.get((file, number), 0) < taken:
            fewer[file].append(number)

    def totals(lines):
        return {"lines": len(lines), "covered": sum(bool(hits) for hits in lines.values())}

    result = {"before": totals(old_lines), "after": totals(new_lines), "lines_no_longer_covered": dict(lost),
              "lines_with_fewer_branches_covered": dict(fewer), "status": "LOSS" if lost or fewer else "NO_LOSS",
              "limit": "Equal coverage is necessary, not sufficient: a covered line may no longer be asserted on."}
    return result, int(result["status"] == "LOSS")


def mutants(root, path):
    report = load(path)
    if not isinstance(report.get("files"), dict):
        raise ValueError(f"Not a mutation-testing-elements JSON report: {path}")
    found = {}
    for file, entry in report["files"].items():
        for mutant in entry.get("mutants", []):
            spot = mutant["location"]
            key = "{}:{}:{}-{}:{} {} {}".format(relative(root, file), spot["start"]["line"], spot["start"]["column"], spot["end"]["line"],
                                                spot["end"]["column"], mutant["mutatorName"], mutant.get("replacement", "")).rstrip()
            found[key] = mutant["status"]
    return found


def mutation_diff(root, args):
    before, after = mutants(root, args.before), mutants(root, args.after)
    detected, undetected = {"Killed", "Timeout"}, {"Survived", "NoCoverage"}
    lost = sorted(key for key, status in before.items() if status in detected and after.get(key) in undetected)
    unmatched = sorted(key for key, status in before.items() if status in detected and after.get(key) not in detected | undetected)

    def score(found):
        valid = [status for status in found.values() if status in detected | undetected]
        return {"detected": sum(status in detected for status in valid), "valid": len(valid)}

    result = {"before": score(before), "after": score(after), "no_longer_detected": lost, "detected_before_but_unmatched_after": unmatched,
              "status": "LOSS" if lost else "UNKNOWN" if unmatched else "NO_LOSS"}
    return result, int(result["status"] != "NO_LOSS")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", default=".", help="repository root")
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("inventory", help="list test cases, duplicate groups, and per-test leads")
    listing.add_argument("--files", action="append", default=[], help="path, directory, or glob to include (repeatable)")
    listing.add_argument("--output", default=".quality-pass/test-inventory.json", help="full inventory path inside the repository")
    listing.add_argument("--min-body", type=int, default=60, help="shortest normalized body compared for duplication (default: 60 characters)")
    gone = commands.add_parser("removed", help="list tests that no longer execute and check them against the approved removals")
    gone.add_argument("--baseline", default=".quality-pass/baseline.json")
    gone.add_argument("--current", default=".quality-pass/latest.json")
    gone.add_argument("--approved", help="text file: one exact identity or glob per line; # starts a comment")
    covered = commands.add_parser("coverage-diff", help="lines and branches covered before a test change but not after (Cobertura XML)")
    killed = commands.add_parser("mutation-diff", help="mutants detected before a test change but not after (Stryker JSON)")
    for command, many in ((covered, "+"), (killed, None)):
        command.add_argument("--before", required=True, nargs=many)
        command.add_argument("--after", required=True, nargs=many)
    args = parser.parse_args(argv)
    root = Path(args.dir).resolve()
    try:
        if args.command == "inventory":
            if args.min_body < 1:
                raise ValueError("--min-body must be positive")
            found = inventory(root, args.files, args.min_body)
            if args.output.startswith(".quality-pass/"):
                state_directory(root)
            write_json(contained(root, args.output), found)
            output, code = {"inventory": args.output, "notice": NOTICE, "summary": found["summary"], "duplicates": found["duplicates"][:20],
                            "fixture_chains": found["fixture_chains"][:20], "largest_support_files": found["support_files"][:10]}, 0
        else:
            output, code = {"removed": removed, "coverage-diff": coverage_diff, "mutation-diff": mutation_diff}[args.command](root, args)
        print(json.dumps(output, indent=2, sort_keys=True))
        return code
    except (ValueError, OSError, KeyError, TypeError, json.JSONDecodeError, ET.ParseError) as error:
        print(f"audit-tests: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
