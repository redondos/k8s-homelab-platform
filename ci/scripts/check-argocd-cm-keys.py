#!/usr/bin/env python3
"""Assert the argo-cd chart renders the argocd-cm keys this repo depends on.

On 2026-11-06 a `configs.rbac` block was inserted in the middle of `configs.cm`
in argocd/argocd/argocd/values/microk8s.yaml (#1790). The two keys after it were
re-parented into `argocd-rbac-cm`, where ArgoCD never reads them. YAML stayed
valid, `helm template` and kubeconform passed, and the Application synced
Healthy. See docs/operations/incident-2026-11-06-argocd-cm-keys-under-rbac.md
and #1829.

This script renders the chart pinned in app.yaml with the repo values and checks
the enforcing layer, the rendered ConfigMaps:

  1. argocd-cm carries every key in REQUIRED_CM_KEYS, with its expected content
  2. argocd-rbac-cm holds only `policy.*` and `scopes` keys

Usage:
    check-argocd-cm-keys.py                     # helm template (needs helm + network)
    check-argocd-cm-keys.py --rendered FILE     # check an already-rendered manifest
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    print("PyYAML is required: pip install --user pyyaml", file=sys.stderr)
    raise SystemExit(2)

REPO_ROOT = Path(__file__).resolve().parent.parent
APP_YAML = REPO_ROOT / "argocd/argocd/argocd/app.yaml"
KUBE_VERSION = "1.35.5"  # same as the validate workflow's helm template

# key -> substring its value must contain ("" = presence only)
REQUIRED_CM_KEYS = {
    "resource.exclusions": "velero.io",
    "resource.customizations.health.isindir.github.com_SopsSecret": "",
}


def render() -> str:
    app = yaml.safe_load(APP_YAML.read_text())
    cmd = [
        "helm",
        "template",
        app["name"],
        app["chart"],
        "--repo",
        app["helmRepo"],
        "--version",
        str(app["version"]),
        "--namespace",
        app["namespace"],
        "--kube-version",
        KUBE_VERSION,
        "-f",
        str(REPO_ROOT / app["valuesPath"]),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        print(f"helm template failed:\n{result.stderr}", file=sys.stderr)
        raise SystemExit(2)
    return result.stdout


def configmaps(manifest: str) -> dict[str, dict]:
    found = {}
    for doc in yaml.safe_load_all(manifest):
        if isinstance(doc, dict) and doc.get("kind") == "ConfigMap":
            found[doc["metadata"]["name"]] = doc.get("data") or {}
    return found


def check(cms: dict[str, dict]) -> list[str]:
    errors = []
    for name in ("argocd-cm", "argocd-rbac-cm"):
        if name not in cms:
            errors.append(f"rendered chart has no ConfigMap {name}")
    if errors:
        return errors

    cm = cms["argocd-cm"]
    for key, needle in REQUIRED_CM_KEYS.items():
        if key not in cm:
            errors.append(
                f"argocd-cm is missing '{key}' (misplaced under another configs.* block?)"
            )
        elif needle and needle not in cm[key]:
            errors.append(f"argocd-cm '{key}' does not contain '{needle}'")

    for key in cms["argocd-rbac-cm"]:
        if not (key.startswith("policy.") or key == "scopes"):
            errors.append(
                f"argocd-rbac-cm has '{key}': ArgoCD reads only policy.* and scopes there; "
                f"this key probably belongs under configs.cm"
            )
    return errors


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--rendered", type=Path, help="rendered manifest to check instead of helm")
    args = ap.parse_args()

    manifest = args.rendered.read_text() if args.rendered else render()
    errors = check(configmaps(manifest))
    for err in errors:
        print(f"::error file={APP_YAML.relative_to(REPO_ROOT)}::{err}")
    if errors:
        return 1
    print(f"argocd-cm keys OK ({len(REQUIRED_CM_KEYS)} required keys, argocd-rbac-cm clean)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
