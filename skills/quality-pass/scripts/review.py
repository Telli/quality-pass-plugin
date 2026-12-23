#!/usr/bin/env python3
"""Persist review scope, reproducible findings, approvals, and gated progress."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fnmatch
import json
import os
from pathlib import Path
import sys

from common import commit, contained, digest, file_hash, git, source_fingerprint, state_directory, untracked_files, write_file, write_json
from report import SEVERITIES, merge, render

STATUSES = {"suspected", "demonstrated", "rejected", "needs-reverification"}
# Fields that describe a finding without changing what was approved.
DESCRIPTIVE = {"title", "severity", "impact", "fix_size", "locations", "related_files"}
# Fields this tool owns; values supplied in a finding document are ignored.
MANAGED = {"id", "reviewed_commit", "watched", "watched_clean", "approved", "lapsed_approval", "disposition", "updated_at", "completed_fixes", "decisions"}
LISTED_FILES = 100
DIMENSIONS = {"slop", "bugs", "security", "performance", "dead-code", "architecture", "tests"}


def now():
    return datetime.now(timezone.utc).isoformat()


def tracked_files(root):
    return [p for p in git(root, "ls-files", "-z").decode().split("\0") if p]


def selected_files(root, selectors):
    files = tracked_files(root) + untracked_files(root)
    selected = set()
    for selector in selectors:
        contained(root, selector)
        matches = [p for p in files if p == selector or p.startswith(selector.rstrip("/") + "/") or fnmatch.fnmatchcase(p, selector)]
        if not matches:
            raise ValueError(f"File selection matched no repository files: {selector}")
        selected.update(matches)
    return sorted(selected)


def scope(root, args):
    current = commit(root)
    if not current:
        raise ValueError("Review scope requires a Git checkout with a commit")
    files = set(selected_files(root, args.files))
    base_commit = None
    if args.base:
        base_commit = git(root, "merge-base", args.base, "HEAD").decode().strip()
        files.update(p for p in git(root, "diff", "--name-only", "-z", base_commit, "HEAD").decode().split("\0") if p)
        files.update(p for p in git(root, "diff", "--name-only", "-z", "HEAD").decode().split("\0") if p)
        files.update(untracked_files(root))
    if args.feature and not (args.files or args.base):
        raise ValueError("Resolve the feature to explicit --files or --base before recording its scope")
    mode = args.mode or ("standard" if args.files or args.base else "full")
    if mode == "full" or not (args.files or args.base):
        files.update(tracked_files(root) + untracked_files(root))
    dimensions = sorted(set(args.dimension)) or (["bugs", "security"] if mode == "quick" else sorted(DIMENSIONS))
    if not set(dimensions) <= DIMENSIONS:
        raise ValueError("Unknown review dimension; choose from " + ", ".join(sorted(DIMENSIONS)))
    reviewed = "Only " + ", ".join(dimensions) if args.dimension else "All seven dimensions"
    return {"reviewed_commit": current, "source_fingerprint": source_fingerprint(root), "base": args.base,
            "base_commit": base_commit, "feature": args.feature, "mode": mode, "files": sorted(files),
            "untracked_files": sorted(files.intersection(untracked_files(root))),
            "dimensions": dimensions, "coverage": {
                "quick": ("Only " + ", ".join(dimensions) + " in selected" if args.dimension else "Selected")
                         + " changes plus direct callers, tests, authorization boundaries, and contracts; other dimensions not reviewed",
                "standard": reviewed + " within selected changes and affected callers, tests, authorization boundaries, and contracts; unrelated code excluded",
                "full": reviewed + " across the repository; record any unread areas and unrun measurements",
            }[mode], "created_at": now()}


def new_state(root):
    return {"schema_version": 1, "reviewed_commit": commit(root), "scope": None, "findings": {}, "gate_results": [], "history": []}


def load_state(root):
    path = root / ".quality-pass/state.json"
    state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else new_state(root)
    if state.get("schema_version") != 1:
        raise ValueError("Unsupported review state version")
    return state


@contextmanager
def state_lock(root):
    path = state_directory(root) / "state.lock"
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        raise ValueError("Review state is locked; check for an active writer before removing a stale state.lock")
    try:
        os.close(fd)
        yield
    finally:
        path.unlink()


def event(state, action, id_=None, **details):
    state["history"].append({"at": now(), "action": action, "finding_id": id_, **details})


def watched(root, files):
    snapshots = {}
    for path in sorted(set(files)):
        resolved = contained(root, path)
        raw = root / path
        snapshots[path] = digest({"path": str(resolved), "content": file_hash(resolved),
                                  "symlink": os.readlink(raw) if raw.is_symlink() else None})
    return snapshots


def unmodified(root, files):
    """True when Git can vouch for every watched file: committed as is, not untracked, ignored, or edited."""
    try:
        return bool(commit(root)) and not git(root, "--literal-pathspecs", "status", "--porcelain", "--ignored",
                                              "--untracked-files=all", "--", *sorted(set(files))).strip()
    except (ValueError, FileNotFoundError):
        return False


def refresh(root, state):
    """Open findings whose files changed; return the IDs that this call opened."""
    opened = []
    for id_, finding in state["findings"].items():
        if finding["watched"] != watched(root, finding["watched"]):
            if finding["verification"]["status"] != "needs-reverification" or finding["disposition"] != "open":
                finding["verification"]["status"] = "needs-reverification"
                # The change may be the approved fix itself; complete() can still prove that from Git.
                finding["lapsed_approval"] = bool(finding["approved"] and finding["disposition"] == "open")
                finding["approved"] = False
                finding["disposition"] = "open"
                event(state, "invalidate", id_, reason="Relevant files changed")
                opened.append(id_)
    return opened


def record(root, state, data):
    for field in ("dimension", "title", "file", "anchor", "verification"):
        if field not in data or not data[field]:
            raise ValueError(f"Finding requires {field}")
    if data["dimension"] not in DIMENSIONS:
        raise ValueError("Unknown review dimension")
    if data.get("severity"):
        data = {**data, "severity": str(data["severity"]).upper()}
        if data["severity"] not in SEVERITIES:
            raise ValueError("Unknown severity; choose from " + ", ".join(SEVERITIES))
    verification = data["verification"]
    if not isinstance(verification, dict) or verification.get("status") not in STATUSES:
        raise ValueError("Finding requires a valid verification status")
    if not verification.get("evidence") or not verification.get("observed_result"):
        raise ValueError("Each finding requires verification evidence and an observed result, including rejected claims")
    if verification["status"] == "demonstrated" and (not verification.get("validation_commands") or not verification.get("reproduction")):
        raise ValueError("Demonstrated findings require reproduction steps and validation commands")
    if verification["status"] != "rejected" and not contained(root, data["file"]).is_file():
        raise ValueError(f"Finding file does not exist: {data['file']}; correct the path, or record the claim as rejected")
    id_ = "QP-" + digest({"dimension": data["dimension"], "file": data["file"], "anchor": data["anchor"]})[:12]
    previous = state["findings"].get(id_)
    files = [data["file"], *data.get("related_files", [])]
    snapshot = watched(root, files)
    # Repeated claims with unchanged evidence retain approval/dismissal and do not create duplicate history.
    if previous and previous["watched"] == snapshot and previous["verification"] == verification:
        changed = {key: value for key, value in data.items() if key not in MANAGED and previous.get(key) != value}
        if changed:
            previous.update(changed, updated_at=now())
            if previous["disposition"] == "open" and set(changed) - DESCRIPTIVE:
                previous["approved"] = False
            event(state, "update", id_, fields=sorted(changed))
        return id_
    disposition = "dismissed" if verification["status"] == "rejected" else "open"
    # Rewording the evidence does not take back the user's decision; a different status is a different claim.
    if (previous and previous["disposition"] in {"dismissed", "deferred"} and previous["watched"] == snapshot
            and previous["verification"]["status"] == verification["status"]):
        disposition = previous["disposition"]
    finding = {**data, "id": id_, "reviewed_commit": commit(root), "watched": snapshot,
               "watched_clean": unmodified(root, files), "approved": False, "lapsed_approval": False,
               "disposition": disposition,
               "updated_at": now(),
               "completed_fixes": previous.get("completed_fixes", []) if previous else [],
               "decisions": previous.get("decisions", []) if previous else []}
    state["findings"][id_] = finding
    event(state, "record", id_, verification_status=verification["status"])
    return id_


def approve(state, ids):
    for id_ in ids:
        finding = state["findings"].get(id_)
        if not finding or finding["verification"]["status"] != "demonstrated" or finding["disposition"] != "open":
            raise ValueError(f"Only open, demonstrated findings may be approved: {id_}")
    for id_ in ids:
        state["findings"][id_]["approved"] = True
        event(state, "approve", id_)


def decide(root, state, args, changed):
    """Record the user's decision to leave findings unfixed, or to take that decision back."""
    decision = {"dismiss": "dismissed", "defer": "deferred", "reopen": "reopened"}[args.command]
    reason = args.reason.strip()
    if not reason:
        raise ValueError("A decision requires a reason")
    ids = list(dict.fromkeys(args.ids))
    for id_ in ids:
        finding = state["findings"].get(id_)
        if not finding:
            raise ValueError(f"Unknown finding: {id_}")
        if finding["verification"]["status"] == "rejected":
            raise ValueError(f"Finding was rejected on verification; record it again with new evidence: {id_}")
        if finding["disposition"] == "completed":
            raise ValueError(f"Finding is already completed: {id_}")
        if decision == "reopened" and finding["disposition"] == "open":
            raise ValueError(f"Finding is already open: {id_}")
        if decision != "reopened" and id_ in changed:
            raise ValueError(f"Files behind this finding changed since it was last shown; run status or report, then confirm the decision: {id_}")
    for id_ in ids:
        finding = state["findings"][id_]
        # The decision applies to the code as it is now; a later change to it opens the finding again.
        finding.update(disposition="open" if decision == "reopened" else decision, approved=False, lapsed_approval=False,
                       watched=watched(root, finding["watched"]), updated_at=now())
        finding.setdefault("decisions", []).append({"decision": decision, "reason": reason, "commit": commit(root), "at": now()})
        event(state, args.command, id_, reason=reason)
    return {decision: ids}


def saved_gate(root, name):
    path = root / ".quality-pass" / name
    if not path.is_file():
        return None
    result = json.loads(path.read_text(encoding="utf-8"))
    return summarize(result) if result.get("gates") else result


def report(root, state, output):
    latest = saved_gate(root, "latest.json")
    fingerprint = (latest or {}).get("source_fingerprint")
    generated = render(state, root.name, now()[:10], commit(root), saved_gate(root, "baseline.json"), latest,
                       fingerprint == source_fingerprint(root) if fingerprint else None)
    if not output:
        return generated
    path = contained(root, output)
    text = merge(path.read_text(encoding="utf-8") if path.exists() else None, generated)
    write_file(path, text.encode("utf-8"))
    return {"report": output, "unrated_findings": sorted(id_ for id_, f in state["findings"].items() if not f.get("severity"))}


def summarize(result):
    """Decision-relevant part of a gate result; test identities and failure details stay in the run's results.json."""
    summary = {key: result.get(key) for key in ("commit", "created_at", "configuration_hash", "source_fingerprint", "comparison", "results")}
    if result.get("source_changed_during_run"):
        summary["source_changed_during_run"] = True
    if not summary["results"] and summary["created_at"]:
        summary["results"] = f".quality-pass/logs/{summary['created_at']}/results.json"
    summary["gates"] = [{"id": g["id"], "status": g["status"], "exit_code": g.get("exit_code"),
                         "counts": g.get("counts") or (g.get("evidence") or {}).get("counts")} for g in result["gates"]]
    return summary


def brief_scope(value):
    """Scope for display; long file lists stay in state.json."""
    if not value:
        return value
    brief = {**value, "file_count": len(value["files"])}
    for key in ("files", "untracked_files"):
        if len(value.get(key, [])) > LISTED_FILES:
            brief[key] = f"{len(value[key])} files; see scope.{key} in .quality-pass/state.json"
    return brief


def only_changed_by(root, finding, fix_commit):
    """Whether the watched files stayed as reviewed until the fix commit itself changed them."""
    if not finding.get("watched_clean") or not finding.get("reviewed_commit"):
        return False
    try:
        return not git(root, "--literal-pathspecs", "diff", "--name-only", finding["reviewed_commit"], fix_commit + "^", "--", *finding["watched"]).strip()
    except ValueError:
        return False


def complete(root, state, args):
    ids = list(dict.fromkeys(args.ids))
    result = json.loads(Path(args.gate_result).read_text(encoding="utf-8"))
    if result.get("schema_version") != 1 or not result.get("gates"):
        raise ValueError("Completion requires a gate result with executed gates")
    if (result.get("root") != str(root) or result.get("commit") != commit(root)
            or not result.get("source_fingerprint") or result["source_fingerprint"] != source_fingerprint(root)
            or result.get("source_changed_during_run")):
        raise ValueError("Gate result is stale or belongs to another checkout; rerun gates")
    comparison = result.get("comparison", {}).get("status")
    if comparison in {"REGRESSION", "UNKNOWN"}:
        raise ValueError("Baseline comparison is not verified; resolve it before completion")
    unresolved = [g for g in result["gates"] if g["status"] not in {"PASS", "SKIP"}]
    # Only failures the gate identified as the baseline's own may remain.
    if unresolved and (comparison not in {"EQUIVALENT", "IMPROVED"} or any(g["status"] != "FAIL" for g in unresolved)):
        raise ValueError("Completion requires passing gates, or failures identified as equivalent to the baseline")
    fix_commit = git(root, "rev-parse", "--verify", args.fix_commit + "^{commit}").decode().strip()
    if fix_commit != commit(root):
        raise ValueError("Fix commit must be current HEAD, with gates run after committing")
    # Check every finding before changing any; the fix's own edits are expected, so nothing is refreshed first.
    for id_ in ids:
        finding = state["findings"].get(id_)
        if finding and finding["disposition"] == "completed":
            raise ValueError(f"Finding is already completed; inspect saved history rather than recording it twice: {id_}")
        approved = finding and finding["approved"] and finding["verification"]["status"] == "demonstrated"
        lapsed = finding and finding.get("lapsed_approval") and only_changed_by(root, finding, fix_commit)
        if not approved and not lapsed:
            raise ValueError(f"Completion requires an approved, demonstrated finding; re-verify stale findings first: {id_}")
        if git(root, "diff", "--name-only", "HEAD", "--", *finding["watched"]).strip():
            raise ValueError(f"Relevant fix files have uncommitted edits: {id_}")
    summary = summarize(result)
    if not summary["results"] or not (root / summary["results"]).is_file():
        summary["results"] = args.gate_result
    remaining = {g["id"]: sorted(g["evidence"]["failures"]) for g in unresolved}
    for id_ in ids:
        finding = state["findings"][id_]
        finding.update(disposition="completed", approved=True, lapsed_approval=False, watched=watched(root, finding["watched"]))
        finding["verification"]["status"] = "demonstrated"
        finding["completed_fixes"].append({"commit": fix_commit, "gate_result": summary["results"], "completed_at": now(),
                                           "remaining_failures": {gate: len(failures) for gate, failures in remaining.items()}})
        state["gate_results"].append({"finding_id": id_, "result": summary})
        event(state, "complete", id_, commit=fix_commit)
    refresh(root, state)
    return {"completed": ids, "remaining_baseline_failures": remaining}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", default=".")
    commands = parser.add_subparsers(dest="command", required=True)
    selection = commands.add_parser("scope", help="record branch/diff/file/feature scope and coverage")
    selection.add_argument("--base")
    selection.add_argument("--files", action="append", default=[])
    selection.add_argument("--feature")
    selection.add_argument("--mode", choices=["quick", "standard", "full"])
    selection.add_argument("--dimension", action="append", default=[], help="review only this dimension (repeatable), e.g. tests")
    entry = commands.add_parser("record", help="record a finding JSON document")
    entry.add_argument("--input", required=True)
    approval = commands.add_parser("approve", help="record approval already given by the user")
    approval.add_argument("ids", nargs="+")
    for name, text in (("dismiss", "record the user's decision not to fix findings"), ("defer", "record the user's decision to fix findings later"),
                       ("reopen", "take back a dismissal or deferral")):
        decision = commands.add_parser(name, help=text)
        decision.add_argument("ids", nargs="+")
        decision.add_argument("--reason", required=True)
    reporting = commands.add_parser("report", help="write saved findings and decisions as Markdown")
    reporting.add_argument("--output", help="repository path to create, or whose generated part to update (default: print)")
    completion = commands.add_parser("complete")
    completion.add_argument("ids", nargs="+", help="every finding fixed by the commit")
    completion.add_argument("--fix-commit", required=True)
    completion.add_argument("--gate-result", default=".quality-pass/latest.json")
    commands.add_parser("status", help="invalidate changed findings and show saved progress")
    args = parser.parse_args(argv)
    root = Path(args.dir).resolve()
    try:
        with state_lock(root):
            state = load_state(root)
            changed = refresh(root, state) if args.command != "complete" else []
            if args.command == "scope":
                state["scope"] = scope(root, args)
                state["reviewed_commit"] = state["scope"]["reviewed_commit"]
                event(state, "scope", mode=state["scope"]["mode"])
                output = brief_scope(state["scope"])
            elif args.command == "record":
                data = json.loads(Path(args.input).read_text(encoding="utf-8"))
                output = {"id": record(root, state, data)}
                missing = [p for p in data.get("related_files", []) if not (root / p).exists()]
                if missing:
                    output["missing_related_files"] = missing
            elif args.command == "approve":
                approve(state, args.ids)
                output = {"approved_findings": args.ids}
            elif args.command in {"dismiss", "defer", "reopen"}:
                output = decide(root, state, args, changed)
            elif args.command == "report":
                output = report(root, state, args.output)
            elif args.command == "complete":
                # Resolve relative result paths against the selected repository.
                args.gate_result = str(contained(root, args.gate_result))
                output = complete(root, state, args)
            else:
                output = {**state, "scope": brief_scope(state["scope"]),
                          "gate_results": [{**entry, "result": summarize(entry["result"])} for entry in state["gate_results"]]}
            write_json(root / ".quality-pass/state.json", state)
            if isinstance(output, str):
                sys.stdout.buffer.write(output.encode("utf-8"))  # Markdown, independent of the console's encoding
            else:
                print(json.dumps(output, indent=2, sort_keys=True))
        return 0
    except (ValueError, OSError, KeyError, TypeError) as error:
        print(f"review: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
