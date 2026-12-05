#!/usr/bin/env python3
"""Assert every enabled insecure/TLS-skip flag carries an inline justification.

Issue #204 set this acceptance criterion: `grep -rE 'insecure|allowInsecureAuth'
argocd/` must produce no enabled result without a justification comment. That
criterion was declared and then closed with nothing enforcing it, so the tree
drifted straight back to bare `insecure: true` values. This script is the
enforcing layer; the criterion is not real without it.

The check is deliberately textual, not YAML-parsed: `yaml.safe_load` discards
comments, and comments are the entire subject here. It therefore also covers
Helm templates (`*/templates/*`), where flags appear as container args such as
`- --insecure` and where a YAML parser would choke on Go template directives.

A flag is accepted when a justification is reachable from its line:

  1. a trailing comment on the flag's own line, or
  2. a comment block above it, within JUSTIFICATION_WINDOW lines, indented at
     least as far as the flag (i.e. a comment on the same mapping block, not an
     unrelated one from an outer scope),

*and* that comment text is substantive: at least MIN_JUSTIFICATION_CHARS long
and containing an issue reference or one of JUSTIFICATION_KEYWORDS. The keyword
bar is what separates a justification ("acceptable here because X") from a
restatement ("# insecure mode"), which is the distinction #204 asked for.

This checks the git half of the invariant. It cannot tell you whether the
insecure path is still *needed* — that requires testing the service. A passing
run means every flag is accounted for, not that every flag should exist.

Usage:
    check-insecure-flags-justified.py [FILE ...]     # defaults to argocd/
    check-insecure-flags-justified.py --quiet
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

# Mapping keys whose truthy value disables or downgrades transport security.
# Matched case-insensitively against the bare key, so `server.insecure` (an
# ArgoCD Helm param) and `insecure` both hit the `insecure` entry.
INSECURE_KEYS = (
    "insecure",
    "allowinsecureauth",
    "insecureskipverify",
    "insecureskiptlsverify",
    "skiptlsverify",
    "skipverify",
    "tlsskipverify",
    "plaintext",
    "disabletls",
)

# Container args / CLI flags with the same effect. Matched as a whole token on
# a YAML sequence item, e.g. `- --insecure` or `- --skip-tls-verify`.
INSECURE_ARGS = (
    "--insecure",
    "--insecure-skip-tls-verify",
    "--skip-tls-verify",
    "--no-verify-tls",
    "--plaintext",
)

TRUTHY = {"true", "yes", "on", "enabled", '"true"', "'true'"}

JUSTIFICATION_WINDOW = 10
MIN_JUSTIFICATION_CHARS = 60
# Calibrated against the justifications already present in the tree on
# 2026-08-19 (grafana sidecar's "safe to skip ... in-cluster", agent-b's
# "Required to bind 0.0.0.0"). When a legitimate new justification trips this
# gate, widen the list here rather than weakening MIN_JUSTIFICATION_CHARS - the
# length floor is what keeps "# insecure mode" from passing.
JUSTIFICATION_KEYWORDS = (
    "intentional",
    "deliberate",
    "acceptable",
    "required",
    "necessary",
    "safe to skip",
    "pending removal",
    "terminates tls",
    "no tls",
    "plain http",
    "in-cluster",
    "cluster-internal",
    "self-signed",
)
ISSUE_RE = re.compile(r"#\d+")

# `key: value` with an optional trailing comment. The key may be dotted
# (ArgoCD `server.insecure`) or quoted.
KEY_RE = re.compile(
    r"""^(?P<indent>\s*)
         (?P<quote>["']?)(?P<key>[A-Za-z0-9_.\-]+)(?P=quote)
         \s*:\s*
         (?P<value>[^#]*?)
         \s*(?:\#(?P<comment>.*))?$
    """,
    re.VERBOSE,
)

# `- --flag` sequence item with an optional trailing comment.
ARG_RE = re.compile(
    r"""^(?P<indent>\s*)-\s*
         (?P<quote>["']?)(?P<arg>--[A-Za-z0-9\-]+)(?P=quote)
         \s*(?:\#(?P<comment>.*))?$
    """,
    re.VERBOSE,
)


def is_substantive(text: str) -> bool:
    """A justification must be long enough and read as a reason, not a label."""
    stripped = text.strip()
    if len(stripped) < MIN_JUSTIFICATION_CHARS:
        return False
    if ISSUE_RE.search(stripped):
        return True
    lowered = stripped.lower()
    return any(kw in lowered for kw in JUSTIFICATION_KEYWORDS)


def justification_for(lines: list[str], index: int, indent: int) -> str | None:
    """Collect the comment justifying the flag on `lines[index]`, if any.

    Walks upwards over the flag's own mapping block, gathering the nearest
    contiguous comment run. Stops at a blank line, at a dedent below the flag,
    or after JUSTIFICATION_WINDOW lines - so a comment belonging to an outer
    scope or a different block cannot be borrowed as cover.
    """
    collected: list[str] = []
    for offset in range(1, JUSTIFICATION_WINDOW + 1):
        i = index - offset
        if i < 0:
            break
        line = lines[i]
        if not line.strip():
            break
        line_indent = len(line) - len(line.lstrip())
        if line_indent < indent:
            break
        stripped = line.strip()
        if stripped.startswith("#"):
            collected.insert(0, stripped.lstrip("#").strip())
        elif collected:
            # Comment run ended and a config line separates it from the flag.
            break
    return " ".join(collected) if collected else None


def check_file(path: Path) -> list[str]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        return [f"{path}:1: cannot read manifest: {exc}"]

    errors: list[str] = []
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        name: str | None = None
        trailing: str | None = None
        indent = 0

        match = KEY_RE.match(line)
        if match and match.group("key").split(".")[-1].lower() in INSECURE_KEYS:
            if match.group("value").strip().lower() not in TRUTHY:
                continue
            name = match.group("key")
            trailing = match.group("comment")
            indent = len(match.group("indent"))
        else:
            match = ARG_RE.match(line)
            if match and match.group("arg").lower() in INSECURE_ARGS:
                name = match.group("arg")
                trailing = match.group("comment")
                indent = len(match.group("indent"))

        if name is None:
            continue

        if trailing and is_substantive(trailing):
            continue
        above = justification_for(lines, index, indent)
        if above and is_substantive(above):
            continue

        errors.append(
            f"{path}:{index + 1}: `{name}` is enabled with no justification. "
            f"Add a comment on this line or directly above it saying why the "
            f"insecure path is acceptable and what would remove it, including "
            f"an issue reference. Prefer deleting the flag."
        )
    return errors


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("paths", nargs="*", help="files or directories to check")
    ap.add_argument("--quiet", action="store_true", help="only print failures")
    args = ap.parse_args()

    roots = [Path(p) for p in args.paths] or [Path("argocd")]
    files: list[Path] = []
    for root in roots:
        if root.is_dir():
            files.extend(
                p for ext in ("*.yaml", "*.yml") for p in sorted(root.rglob(ext))
            )
        elif root.suffix in (".yaml", ".yml"):
            files.append(root)

    errors: list[str] = []
    for path in files:
        errors.extend(check_file(path))

    if not files:
        errors.append("argocd:1: no YAML files checked")
    for err in errors:
        location = err.split(": ", 1)[0]
        file_part, _, line_part = location.rpartition(":")
        print(f"::error file={file_part},line={line_part}::{err}")

    if not args.quiet:
        print(f"checked {len(files)} YAML file(s) for enabled insecure flags")
        if not errors:
            print("every enabled insecure flag carries a justification")

    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
