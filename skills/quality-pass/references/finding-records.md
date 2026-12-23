# Evidence records and saved progress

The coordinator records every claim, including suspected and rejected claims, in `.quality-pass/state.json`. Reviewers remain read-only. This state is local; keep human reports in the team's chosen location and do not store secrets or sensitive payloads in reproductions.

Stable IDs are `QP-` plus a hash of dimension, repository-relative primary file, and a stable symbol/contract anchor. Line numbers and wording are excluded, so moving lines does not rename a finding. Use the same anchor when rechecking it. Status is `suspected`, `demonstrated`, `rejected`, or `needs-reverification`. Only demonstrated findings are actionable and eligible for approval. Zero rejected claims is valid; every claim still needs its own verification record. The primary `file` must exist unless the claim is rejected; `missing_related_files` in the output lists related paths that do not exist, so check them for typos.

Recording a finding again with unchanged evidence updates its other fields. A new title, severity, impact, fix size, or location list keeps the approval; a change to anything else, such as the proposed fix, needs approval again. `severity` is `CRITICAL`, `HIGH`, `MEDIUM`, or `LOW`; reports rank by it and list findings without one last.

Example JSON input for `scripts/review.py record --input /path/to/finding.json`:

```json
{
  "dimension": "security",
  "title": "Export does not restrict tenant ownership",
  "severity": "HIGH",
  "impact": "Any tenant can download another tenant's reports",
  "fix": "Add the tenant predicate to the export query",
  "fix_size": "S",
  "file": "src/export.py",
  "anchor": "export_report:tenant-ownership",
  "locations": ["src/export.py:42"],
  "related_files": ["src/auth.py", "tests/test_export.py", "pyproject.toml"],
  "verification": {
    "status": "demonstrated",
    "evidence": "The query filters report_id but has no tenant predicate",
    "reproduction": ["Create a report for tenant A in a local fixture", "Request it as tenant B"],
    "validation_commands": ["pytest tests/test_export.py -k cross_tenant"],
    "observed_result": "Tenant B receives tenant A's report; expected 403"
  }
}
```

For suspected findings, say what remains untested. A code inspection can demonstrate a deterministic defect when the precise inputs, execution path, expected/actual result, and repeatable inspection or diagnostic command are recorded. Performance findings need the actual measured output, environment, and command. A failed reproduction rejects or narrows the claim; never invent a rejection or a measurement.

Test-suite findings use dimension `tests` with the test file as `file` and the test's identity as `anchor`. A deletion candidate is demonstrated only by its survivor proof: `reproduction` holds the mutation applied (production `file:line`) and `observed_result` holds the candidate's and the named survivor's results against it. List the production file and the surviving test's file in `related_files` so a change to either reopens the finding.

## Decisions and reports

When the user decides not to fix a finding, record it with `review.py ... dismiss QP-<id> [QP-<id> ...] --reason "<their reason>"`; use `defer` for work postponed. Like `approve`, these record a decision the user made; never dismiss a finding on your own judgment. A claim that proved wrong is not dismissed but recorded as `rejected`. Decided findings cannot be approved or completed, and recording the same claim again does not bring them back, even with reworded evidence. A changed verification status, such as `suspected` becoming `demonstrated`, does. If a watched file changed since the finding was last shown, `dismiss` and `defer` refuse until `status` or `report` has shown that; confirm the decision with the user. `reopen --reason` takes a decision back, after which the finding needs approval again. When a watched file changes, the finding opens for re-verification with its earlier reason kept, so show that reason when asking again.

`review.py ... report` prints the saved scope, gates, findings by severity, execution plan, fixes, and decisions as Markdown. `--output docs/quality-pass/<date>.md` writes it to a repository file between two marker comments. Write everything else outside the markers: running the command again replaces only the generated part. A file without the markers, or with a second one on a line of its own, is never overwritten. Markers inside fenced code are ignored. The report is a file change like any other, so a gate run from before it no longer matches the checkout: run `complete` first, then write the report.

## Resume

1. Run `python scripts/review.py --dir /path/to/app status` and inspect the working diff before continuing. The helper hashes primary and related files, invalidates affected approvals when they change, and marks findings `needs-reverification`. `lapsed_approval: true` means the finding was approved until that change. If the change is the approved fix itself, commit it and run `complete`, which checks that; anything else needs re-verification and new approval. Long file lists and full gate results are summarized; `results` names the file with test identities. It cannot infer unlisted dependencies: update related files whenever scope expands.
2. Match the reviewed commit and scope to the saved report. Recheck affected evidence and record a fresh finding before requesting or reusing approval. Unchanged accepted/dismissed findings retain their IDs and disposition; do not report them as new.
3. After approval already given by the user, record it with `review.py ... approve QP-<id>`. This command records authorization; running it does not grant authorization.
4. Implement a bug's regression test alongside its fix. Show the test failing against the original bug and passing with the fix. Restore temporary mutations and run the full gate before committing.
5. After the fix commit, run the gates again against that commit. Then `review.py ... complete QP-<id> [QP-<id> ...] --fix-commit HEAD --gate-result .quality-pass/latest.json` records the commit and links the gate run. Name every finding the commit fixes; either all are completed or none. Completion requires a fresh gate run whose required gates pass, or whose only failures the baseline comparison identified as the baseline's own (`EQUIVALENT` or `IMPROVED`). Those are returned as `remaining_baseline_failures` and counted on the fix. Do not complete a finding whose own validation is among them: it is not fixed. A lapsed approval is accepted only when the watched files were committed when recorded and stayed unchanged until the fix commit.
6. A changed watched file reopens a completed, dismissed, or deferred finding for re-verification while retaining its prior fixes and decision history. Unrelated changes leave the decision intact.

The state writer is atomic and uses a lock. If interrupted while holding `state.lock`, confirm no writer remains before removing the lock; never overwrite or discard saved progress to get past it.
