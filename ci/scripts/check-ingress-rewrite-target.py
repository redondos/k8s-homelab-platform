#!/usr/bin/env python3
"""Reject question marks in ingress-nginx rewrite-target annotations.

CVE-2026-42945 (NGINX Rift) is a heap overflow in ngx_http_rewrite_module,
exploited in the wild. It needs a rewrite with an unnamed PCRE capture and a
replacement containing `?`. Upstream ingress-nginx is retired; controller
v1.15.1 ships NGINX 1.27.1 and will never receive a fix (#1281).

rewrite-target is the only way an Ingress in this repo produces a rewrite:
snippet annotations are disabled controller-side. A `?` in that annotation
would re-arm the bug, so reject it before merge. Scan text, not parsed YAML,
to cover Helm values and */templates/* as well as plain manifests.

Usage:
    python3 scripts/check-ingress-rewrite-target.py [FILE ...]
    python3 scripts/check-ingress-rewrite-target.py --quiet

Defaults to YAML files under argocd/ and resources/.
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

KEY_RE = re.compile(
    r"""^\s*(?P<quote>["']?)nginx\.ingress\.kubernetes\.io/rewrite-target(?P=quote)
        \s*:\s*(?P<value>"(?:\\.|[^"\\])*"|'(?:''|[^'])*'|.*?)(?:\s+\#.*)?$
    """,
    re.VERBOSE,
)


def check_file(path: Path) -> list[str]:
    """Return path:line diagnostics for unsafe rewrite replacements."""
    errors: list[str] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        match = KEY_RE.match(line)
        if match and "?" in match.group("value"):
            errors.append(
                f"{path}:{number}: rewrite-target contains `?`, "
                "which can re-arm CVE-2026-42945 (NGINX Rift)"
            )
    return errors


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("paths", nargs="*", help="files or directories to check")
    ap.add_argument("--quiet", action="store_true", help="only print failures")
    args = ap.parse_args()

    roots = [Path(p) for p in args.paths] or [Path("argocd"), Path("resources")]
    files: list[Path] = []
    for root in roots:
        if root.is_dir():
            files.extend(p for ext in ("*.yaml", "*.yml") for p in sorted(root.rglob(ext)))
        else:
            files.append(root)

    errors = [error for path in files for error in check_file(path)]
    for error in errors:
        print(error)
    if not args.quiet:
        print(f"checked {len(files)} file(s) for unsafe ingress rewrite targets")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
