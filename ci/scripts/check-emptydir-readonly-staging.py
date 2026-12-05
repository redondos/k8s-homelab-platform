#!/usr/bin/env python3
"""Assert every init container that stages a read-only file unlinks it first.

The bug this exists to make unrepeatable, three times over:

    cp  /usr/local/bin/buzz /buzz-bin/buzz   # or `cat ... > /ca-bundle/...`
    chmod 0555 /buzz-bin/buzz

An `emptyDir` belongs to the pod SANDBOX, not to the container. Its medium is
irrelevant: `medium: Memory` is wiped when the sandbox goes away, not when a
container restarts. So whenever kubelet re-runs the init sequence in a surviving
sandbox -- a kubelite restart (unattended-upgrades does this on openssl
upgrades), a container kill, any later init failure -- the second run meets its
own previous output. A mode without the owner-write bit cannot be opened for
writing even by its owner (only root bypasses that), so `cp`/`cat` fails with
EACCES, the init container exits non-zero, and the WHOLE pod sits in
Init:CrashLoopBackOff with no self-recovery. Only `kubectl delete pod` (a fresh
sandbox) clears it.

    2026-08-14  hermes install-buzz   ~14 min down
    2026-08-25  hermes tirith-local   19.5 min down
                docs/operations/incident-2026-08-25-unclean-reboot-tirith-crashloop.md
    2026-08-27  hermes ca-bundle      11h50m down, every cron job dead behind it
                docs/operations/incident-2026-08-27-hermes-ca-bundle-crashloop.md

The 2026-08-25 fix audited the tree by hand and declared the fault armed at
exactly one site. That audit used "medium: Memory" as its exclusion criterion,
which is the wrong layer -- `ca-bundle` was armed, tmpfs and all, and took hermes
down two days later. This script is the enforcing layer.

The check is deliberately TEXT-level, not YAML-level: the site that actually
failed lives in a Helm template (argocd/hermes/.../deployment.yaml), which no
YAML parser will load. A checker that silently skips the file where the bug lived
is not evidence of anything.

Rule: for every `chmod <mode> <target>` whose mode omits the owner-write bit,
the same file must unlink `<target>` at an earlier position (`rm -f`, `rm -rf`).
`install -m` is exempt -- coreutils install unlinks the destination before
opening it, which is why openclaw-ops' `install -m 0444` into a PVC has never
failed.

Usage:
    check-emptydir-readonly-staging.py [FILE ...]   # defaults to argocd/**/*.yaml
    check-emptydir-readonly-staging.py --quiet
"""

from __future__ import annotations

import argparse
import glob
import re

# `chmod 0555 /buzz-bin/buzz`, `chmod 444 "$DST"`, `chmod a-w $F`.
CHMOD_RE = re.compile(
    r"""\bchmod\s+(?P<mode>[0-7]{3,4}|[augo]*-w|[augo]*=[rx]+)\s+(?P<target>\S+)"""
)
UNLINK_RE = re.compile(r"""\brm\s+-[a-zA-Z]*f[a-zA-Z]*\s+(?P<target>\S+)""")


def strips(token: str) -> str:
    """Normalise a shell word enough to compare two spellings of one path."""
    return token.strip().strip("\"'").rstrip(";&")


def owner_can_write(mode: str) -> bool:
    """True when the mode leaves the owner-write bit set (so a rewrite works)."""
    if re.fullmatch(r"[0-7]{3,4}", mode):
        return bool((int(mode, 8) >> 6) & 0o2)
    # Symbolic: `a-w`, `u-w`, `=rx`, `a=rx` all clear owner write.
    return False


def check_text(text: str, path: str) -> list[str]:
    errors: list[str] = []
    unlinked: list[tuple[int, str]] = [
        (m.start(), strips(m.group("target"))) for m in UNLINK_RE.finditer(text)
    ]
    for m in CHMOD_RE.finditer(text):
        mode = m.group("mode")
        if owner_can_write(mode):
            continue
        target = strips(m.group("target"))
        if any(pos < m.start() and tgt == target for pos, tgt in unlinked):
            continue
        line = text.count("\n", 0, m.start()) + 1
        errors.append(
            f"{path}:{line}: `chmod {mode} {target}` with no earlier "
            f"`rm -f {target}`. An emptyDir survives a container restart, so a "
            f"re-run of this init container cannot overwrite its own read-only "
            f"output and the pod wedges in Init:CrashLoopBackOff. Add "
            f"`rm -f {target}` before the write, or stage it with `install -m`."
        )
    return errors


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("files", nargs="*", help="manifests to check")
    ap.add_argument("--quiet", action="store_true", help="only print failures")
    args = ap.parse_args()

    files = args.files or sorted(
        glob.glob("argocd/**/*.yaml", recursive=True)
        + glob.glob("argocd/**/*.yml", recursive=True)
    )

    errors: list[str] = []
    checked = 0
    for path in files:
        try:
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
        except OSError as exc:
            errors.append(f"{path}: cannot read manifest: {exc}")
            continue
        checked += 1
        errors.extend(check_text(text, path))

    if not checked:
        errors.append("argocd: no manifests scanned")
    for err in errors:
        print(f"::error file={err.split(':')[0]}::{err}")

    if not args.quiet:
        print(f"scanned {checked} manifest(s)")
        if not errors:
            print("every read-only staged file is unlinked before it is written")

    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
