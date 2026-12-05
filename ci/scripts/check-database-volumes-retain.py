#!/usr/bin/env python3
"""Assert every CNPG Postgres cluster requests a Retain-policy StorageClass.

On 2026-08-17 an ArgoCD prune deleted the media/psql Cluster. CNPG deleted the
PVC, the PV carried `reclaimPolicy: Delete` because that is what
`microk8s-hostpath` provisions, and 13 databases were gone from disk. See
docs/operations/incident-2026-08-17-media-psql-pruned.md

Two things have to stay true for that to be unrepeatable, and this script checks
the half that lives in git:

  1. every `kind: Cluster` (postgresql.cnpg.io) asks for a class in RETAIN_CLASSES
  2. no CNPG manifest silently reverts to a Delete-policy class

The other half is the live PV objects, which this script cannot see. Check those
with argocd/storage/update-pv-reclaim-policy.sh or:

    kubectl get pvc -A -l cnpg.io/cluster -o json | ...  # see the incident doc

A StorageClass's reclaimPolicy is IMMUTABLE. Adding a class to RETAIN_CLASSES
is therefore not enough on its own - confirm the live class actually reports
Retain, because two classes in this repo (`nfs`, `openebs-lvm-default`) once
declared Retain in git while reporting Delete in the cluster (#925).

Usage:
    check-database-volumes-retain.py [FILE ...]      # defaults to argocd/**/psql*.yaml
    check-database-volumes-retain.py --quiet
"""

from __future__ import annotations

import argparse
import glob
import sys

try:
    import yaml
except ImportError:  # pragma: no cover
    print("PyYAML is required: pip install --user pyyaml", file=sys.stderr)
    raise SystemExit(2)

# Classes whose reclaimPolicy is Retain. Verified live 2026-08-18:
#   kubectl get sc -o custom-columns=NAME:.metadata.name,RECLAIM:.reclaimPolicy
# `nfs` and `openebs-lvm-default` are deliberately absent: both are Delete
# (they once declared Retain in git without it ever applying, #925).
RETAIN_CLASSES = {"microk8s-hostpath-retain"}

CNPG_API_PREFIX = "postgresql.cnpg.io"


def check_document(doc: dict, path: str) -> list[str]:
    if not isinstance(doc, dict):
        return []
    if not str(doc.get("apiVersion", "")).startswith(CNPG_API_PREFIX):
        return []
    if doc.get("kind") != "Cluster":
        return []

    name = (doc.get("metadata") or {}).get("name", "<unnamed>")
    storage = (doc.get("spec") or {}).get("storage") or {}
    cls = storage.get("storageClass")

    if cls is None:
        return [
            f"{path}: Cluster/{name} does not set spec.storage.storageClass, so it "
            f"inherits the cluster default, which is a Delete-policy class. Set one "
            f"of: {', '.join(sorted(RETAIN_CLASSES))}"
        ]
    if cls not in RETAIN_CLASSES:
        return [
            f"{path}: Cluster/{name} uses storageClass '{cls}', which does not "
            f"retain volumes on PVC deletion. A prune or an instance replacement "
            f"would destroy the database. Use one of: "
            f"{', '.join(sorted(RETAIN_CLASSES))}"
        ]
    return []


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("files", nargs="*", help="manifests to check")
    ap.add_argument("--quiet", action="store_true", help="only print failures")
    args = ap.parse_args()

    files = args.files or sorted(glob.glob("argocd/**/psql*.yaml", recursive=True))

    errors: list[str] = []
    checked = 0
    for path in files:
        try:
            with open(path, encoding="utf-8") as fh:
                docs = list(yaml.safe_load_all(fh))
        except (yaml.YAMLError, OSError) as exc:
            errors.append(f"{path}: cannot check manifest: {exc}")
            continue
        for doc in docs:
            found = check_document(doc, path)
            if (
                isinstance(doc, dict)
                and str(doc.get("apiVersion", "")).startswith(CNPG_API_PREFIX)
                and doc.get("kind") == "Cluster"
            ):
                checked += 1
            errors.extend(found)

    if not checked:
        errors.append("argocd: no CNPG Cluster manifests checked")
    for err in errors:
        print(f"::error file={err.split(':')[0]}::{err}")

    if not args.quiet:
        print(f"checked {checked} CNPG Cluster manifest(s) in {len(files)} file(s)")
        if not errors:
            print("all database volumes request a Retain-policy StorageClass")

    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
