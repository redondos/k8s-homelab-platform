#!/usr/bin/env python3
"""Decide the "Kyverno policy check (fail-on-violation)" CI step from its report.

The step used to trust `kyverno apply --audit-warn`'s exit code: Enforce
violations exited non-zero, Audit ones did not. With the CEL policy types
(#2077) kyverno 1.19 exits 1 on every violation and, under --audit-warn,
labels Deny and Audit violations alike as `warn`. So the verdict is taken from
the report instead:

  * a `fail` or `warn` row from a ValidatingPolicy whose validationActions
    include Deny fails the step; Audit-only policies stay advisory;
  * an `error` row fails the step (a policy that cannot evaluate is not a
    pass);
  * a report with no results fails the step: the policies did not load
    (docs/operations/incident-2026-08-20-kyverno-apply-gate-dead.md).

Usage: scripts/kyverno-apply-verdict.py REPORT POLICY_FILE...
REPORT is the captured stdout of `kyverno apply ... --policy-report`.
"""

from __future__ import annotations

import sys
from pathlib import Path

import yaml

REPORT_MARKERS = ("apiVersion: openreports.io/", "apiVersion: wgpolicyk8s.io/")


def main() -> int:
    if len(sys.argv) < 3:
        print(__doc__.strip().splitlines()[-2])
        return 2
    out = Path(sys.argv[1]).read_text()
    deny = {
        doc["metadata"]["name"]
        for f in sys.argv[2:]
        for doc in yaml.safe_load_all(Path(f).read_text())
        if doc
        and doc.get("kind") == "ValidatingPolicy"
        and "Deny" in ((doc.get("spec") or {}).get("validationActions") or [])
    }
    start = min((i for i in map(out.find, REPORT_MARKERS) if i >= 0), default=-1)
    report = yaml.safe_load(out[start:]) if start >= 0 else None
    rows = (report or {}).get("results") or []
    if not rows:
        print(
            "::error::kyverno apply produced 0 policy results even for the canary pod"
            " — policies failed to load, the gate is not evaluating anything"
        )
        return 1
    status = 0
    for row in rows:
        result, policy = row.get("result"), row.get("policy", "")
        names = ", ".join(
            f"{r.get('kind')}/{r.get('namespace', '')}/{r.get('name')}"
            for r in row.get("resources") or []
        )
        if result == "error" or (result in ("fail", "warn") and policy in deny):
            print(f"::error::{policy}: {result} on {names}: {row.get('message', '')}")
            status = 1
        elif result in ("fail", "warn"):
            print(f"::warning::{policy} (audit): {names}: {row.get('message', '')}")
    print(
        f"kyverno apply produced {len(rows)} policy result(s); "
        f"{'Deny violations or errors found' if status else 'no Deny violations'}"
    )
    return status


if __name__ == "__main__":
    sys.exit(main())
