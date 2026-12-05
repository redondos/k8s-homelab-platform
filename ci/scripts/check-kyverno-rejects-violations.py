#!/usr/bin/env python3
"""Prove the Kyverno CI gate rejects what it must reject (#947).

The "Kyverno policy check (fail-on-violation)" step asserts that it evaluated
*something*. That says nothing about whether a policy still denies: widen an
`exclude:` block to cover `default`, or turn a check into a no-op, and every
compliant resource keeps passing. `kyverno test` cannot catch it either: on
v1.13.5 it accepted any declared result when the actual one was Excluded, and
reported "Want fail, got pass" as a *pass*.

So this script feeds the policies a set of deliberately violating fixtures
(.github/kyverno/violating/*.yaml) and asserts on the report, not on the exit
code:

  * every validation of a Deny-mode ValidatingPolicy has a fixture
    (annotation `ci.example.com/expect-fail: <policy>/<index>`, the
    position in spec.validations; legacy Enforce ClusterPolicies use
    `<policy>/<rule>`), and every annotation names such a validation;
  * for every fixture the report holds a `fail` row for exactly that
    policy/rule, and no other Enforce-mode `fail` and no `error`;
  * the report exists, parses, is a ClusterReport (ClusterPolicyReport
    before kyverno 1.15) and has rows --
    anything else fails closed (docs/operations/incident-2026-08-20-kyverno-apply-gate-dead.md).

All policy files are applied together, as at admission: mutate policies run
first, so a fixture that a mutation would repair (add-default-resources
injecting memory limits) is not a violation and the fixture must avoid it.

Usage: scripts/check-kyverno-rejects-violations.py [--kyverno PATH]
Run from the repository root. Needs the kyverno CLI and PyYAML.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

POLICY_DIR = Path("argocd/kyverno/kyverno/resources")
FIXTURE_DIR = Path(".github/kyverno/violating")
ANNOTATION = "ci.example.com/expect-fail"
# kyverno >= 1.15 prints an openreports.io ClusterReport, older releases a
# wgpolicyk8s.io ClusterPolicyReport.
REPORT_MARKERS = ("apiVersion: openreports.io/", "apiVersion: wgpolicyk8s.io/")
REPORT_KINDS = ("ClusterReport", "ClusterPolicyReport")


def fail(msg: str) -> None:
    print(f"::error::{msg}")


def load_docs(path: Path) -> list[dict]:
    return [d for d in yaml.safe_load_all(path.read_text()) if d]


def enforce_validate_rules(policy_files: list[Path]) -> set[str]:
    """policy/<index> for every validation of a Deny-mode ValidatingPolicy, and
    policy/rule for every validate rule of a legacy policy whose effective
    action is Enforce."""
    rules: set[str] = set()
    for f in policy_files:
        for doc in load_docs(f):
            spec = doc.get("spec") or {}
            if doc.get("kind") == "ValidatingPolicy":
                if "Deny" in (spec.get("validationActions") or []):
                    name = doc["metadata"]["name"]
                    rules.update(f"{name}/{i}" for i in range(len(spec.get("validations") or [])))
                continue
            if doc.get("kind") not in ("ClusterPolicy", "Policy"):
                continue
            default = str(spec.get("validationFailureAction", "Audit"))
            for rule in spec.get("rules") or []:
                validate = rule.get("validate")
                if not validate:
                    continue
                action = str(validate.get("failureAction") or default)
                if action.lower() == "enforce":
                    rules.add(f"{doc['metadata']['name']}/{rule['name']}")
    return rules


def load_fixtures(files: list[Path]) -> dict[tuple[str, str], str] | None:
    """(kind, name) -> expected policy/rule. None on a malformed fixture."""
    fixtures: dict[tuple[str, str], str] = {}
    ok = True
    for f in files:
        for doc in load_docs(f):
            meta = doc.get("metadata") or {}
            key = (doc.get("kind", ""), meta.get("name", ""))
            expect = (meta.get("annotations") or {}).get(ANNOTATION)
            if not all(key) or not expect:
                fail(f"{f}: document {key} lacks kind, name or the {ANNOTATION} annotation")
                ok = False
            elif key in fixtures:
                fail(f"{f}: duplicate fixture {key[0]}/{key[1]} (names must be unique per kind)")
                ok = False
            else:
                fixtures[key] = expect
    return fixtures if ok else None


def run_kyverno(kyverno: str, policies: list[Path], fixtures: list[Path]) -> dict | None:
    with tempfile.TemporaryDirectory() as mutated:
        # -o diverts the mutated resources to files; without it they are
        # interleaved with the report on stdout.
        cmd = [kyverno, "apply", *map(str, policies),
               *(f"--resource={f}" for f in fixtures),
               "--policy-report", "--audit-warn", "-o", mutated]
        proc = subprocess.run(cmd, capture_output=True, text=True)
    # 1 is the expected exit code (the fixtures violate); anything other than
    # 0/1 is a crash (e.g. 2 on a panic), never a verdict.
    if proc.returncode not in (0, 1):
        fail(f"kyverno apply exited {proc.returncode}\n{proc.stderr[-2000:]}")
        return None
    # The report follows "Mutation has been applied successfully." on the
    # same line (no newline), so locate it by its apiVersion, not by line.
    start = min((i for i in map(proc.stdout.find, REPORT_MARKERS) if i >= 0), default=-1)
    if start < 0:
        fail("kyverno apply printed no policy report")
        return None
    try:
        report = yaml.safe_load(proc.stdout[start:])
    except yaml.YAMLError as e:
        fail(f"kyverno policy report does not parse: {e}")
        return None
    if not isinstance(report, dict) or report.get("kind") not in REPORT_KINDS:
        fail(f"kyverno output after the report marker is not one of {REPORT_KINDS}")
        return None
    if not report.get("results"):
        fail("kyverno policy report has no results -- the policies evaluated nothing")
        return None
    return report


def deny_policies(policy_files: list[Path]) -> set[str]:
    """Names of the ValidatingPolicies whose validationActions include Deny."""
    return {doc["metadata"]["name"] for f in policy_files for doc in load_docs(f)
            if doc.get("kind") == "ValidatingPolicy"
            and "Deny" in ((doc.get("spec") or {}).get("validationActions") or [])}


def is_rejection(row: dict, deny: set[str]) -> bool:
    """kyverno >= 1.19 reports a CEL violation as `warn` under --audit-warn
    whatever the policy's action, so a `warn` row from a Deny policy is a
    rejection too."""
    result = row.get("result")
    return result == "fail" or (result == "warn" and row.get("policy") in deny)


def row_rule(row: dict) -> str:
    """policy/rule of a report row. CEL policies have no named rules; a fail
    row carries the failing validation's position instead."""
    rule = row.get("rule") or (row.get("properties") or {}).get("cel.validationIndex", "")
    return f"{row['policy']}/{rule}"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--kyverno", default="kyverno", help="kyverno CLI binary")
    args = ap.parse_args()

    policy_files = sorted(POLICY_DIR.glob("*.yaml"))
    fixture_files = sorted(FIXTURE_DIR.glob("*.yaml"))
    if not policy_files:
        fail(f"no policy files under {POLICY_DIR}")
        return 1
    if not fixture_files:
        fail(f"no fixtures under {FIXTURE_DIR}")
        return 1

    required = enforce_validate_rules(policy_files)
    if not required:
        fail(f"no Enforce-mode validate rules found under {POLICY_DIR} -- policy parsing broke")
        return 1
    fixtures = load_fixtures(fixture_files)
    if fixtures is None:
        return 1

    status = 0
    declared = set(fixtures.values())
    for rule in sorted(required - declared):
        fail(f"Deny/Enforce validation {rule} has no violating fixture in {FIXTURE_DIR}")
        status = 1
    for rule in sorted(declared - required):
        fail(f"a fixture expects {rule}, which is not a Deny/Enforce validation")
        status = 1

    report = run_kyverno(args.kyverno, policy_files, fixture_files)
    if report is None:
        return 1
    deny = deny_policies(policy_files)

    rows: dict[tuple[str, str], list[dict]] = {k: [] for k in fixtures}
    for row in report["results"]:
        for res in row.get("resources") or []:
            key = (res.get("kind", ""), res.get("name", ""))
            if key in rows:
                rows[key].append(row)

    for (kind, name), expect in sorted(fixtures.items(), key=lambda kv: kv[1]):
        mine = rows[(kind, name)]
        label = f"{kind}/{name}"
        fails = {row_rule(r) for r in mine if is_rejection(r, deny)}
        errors = [f"{row_rule(r)}: {r.get('message', '')}"
                  for r in mine if r.get("result") == "error"]
        problems = []
        if expect not in fails:
            got = [r.get("result") for r in mine if row_rule(r) == expect]
            problems.append(
                f"expected a fail from {expect}, got {got[0] if got else 'no result row'}"
                + ("" if got and got[0] != "skip" else " (resource excluded or not matched?)"))
        if fails - {expect}:
            problems.append(f"also fails {sorted(fails - {expect})} -- fixture must violate one rule only")
        if errors:
            problems.append(f"errors {errors}")
        if problems:
            fail(f"{label}: " + "; ".join(problems))
            status = 1
        else:
            print(f"ok    {expect:<75} rejects {label}")

    print(f"{len(fixtures)} fixture(s), {len(required)} Enforce validate rule(s), "
          f"report summary {report.get('summary')}")
    if status == 0:
        print("every Enforce-mode validate rule rejected its violating fixture")
    return status


if __name__ == "__main__":
    sys.exit(main())
