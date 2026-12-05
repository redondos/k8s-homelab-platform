#!/usr/bin/env python3
"""Fail a PR whose pod-template inputs change in more than one ArgoCD Application.

On this single node a pod rollout is a control-plane event: k8s-dqlite is one
SQLite-on-Raft process, and N rollouts in one sync are N write bursts at once.

    2026-10-20  #1164 changed requests.memory in 14 Applications; 16 pods
                recreated in one minute, dqlite errors 8 -> 160/min, node
                NotReady 3 min, every leader-election controller exited.
                docs/operations/incident-2026-10-20-requests-rollout-dqlite-stall.md
    2026-10-21  #1225 rolled four Deployments across four Applications in 33 s
                the day after the rule was written: eighth kubelite death,
                4 h 25 min frozen control plane.
                docs/operations/incident-2026-10-12-fleet-memory-control-plane-loop.md

CLAUDE.md -> "Roll out gradually -- one Application per sync" was a paragraph
with nothing behind it (#1229). This script is the enforcing layer.

What maps to an Application (derived from the head tree, never guessed):

  * argocd/<ns>/<app>/app.yaml -> Application `.name` (apps-from-helm when it
    has `helmRepo`, apps-from-local-charts when it has `chartPath`). Inputs:
    the app.yaml itself, its `valuesPath`, and for local charts every file of
    `chartPath` plus its `file://` dependencies (argocd/_shared/library).
  * argocd/<ns>/<app>/resources/ with a `.argocd-managed` marker ->
    `<ns>-<app>-resources` (apps-resources). Inputs: top-level `*.yaml`.
  * hand-written `kind: Application` manifests anywhere under argocd/
    (application.yaml, velero's) -> `.metadata.name`. Inputs: chart dir +
    `valueFiles` for Helm sources, top-level `*.yaml` for directory sources.
  * secrets/ (apps-secrets) carries SopsSecrets only: never a pod template.

What counts as a pod-template input:

  * app.yaml (any change: chart, version, values path, chart path);
  * values files -- statically we cannot tell whether a values change reaches
    a pod template, so every values change counts, except the top-level keys
    in INERT_VALUES_KEYS (kube-prometheus-stack's alert rules);
  * local-chart files: values.yaml, Chart.yaml (its version is the
    `helm.sh/chart` pod label), files/, charts/, non-manifest templates
    (`_helpers.tpl`), and manifest templates that render a workload or are
    `.Template.BasePath`-included (the checksum-annotation pattern);
  * raw manifests that contain a workload kind (WORKLOAD_KINDS below).

Not counted: docs, *.md, NOTES.txt, raw manifests without a workload kind
(NetworkPolicy, GlobalNetworkPolicy, PrometheusRule, ConfigMap, CronJob,
Kyverno ClusterPolicy, Service, Ingress, ...), SopsSecrets, files no
Application reads, and any non-template YAML whose parsed content is unchanged
(comment-only edits).

Override: the PR label `rollout-batch-approved` turns the failure into a
warning. It is for inseparable batches only -- a shared chart such as
hermes-agent-chart (hermes-agent + reader-agent) or argocd/_shared/library. Every
Application auto-syncs, so merging such a PR rolls all of them at once: merge
it in a quiet window and watch the CLAUDE.md step-2 health checks before
anything else merges.

Usage:
    check-one-app-per-sync.py --base <sha> --head <sha> [--labels a,b,c]

`--base`/`--head` are compared three-dot (merge-base...head), the PR's own
diff. The Application map is built from `--head`, so the script works against
any historical commit without a checkout:

    c=$(gh pr view 1225 --json mergeCommit --jq .mergeCommit.oid)
    check-one-app-per-sync.py --base "$c^" --head "$c"
"""

from __future__ import annotations

import argparse
import functools
import os
import posixpath
import re
import subprocess
import sys
from collections import defaultdict

import yaml

OVERRIDE_LABEL = "rollout-batch-approved"
RULE = 'CLAUDE.md -> "Roll out gradually -- one Application per sync"'

# Top-level values keys, per upstream chart, that render no pod template. Only
# keys whose whole subtree becomes non-workload objects belong here.
# kube-prometheus-stack: both render PrometheusRule CRs, which the operator
# hot-reloads into Prometheus via rule ConfigMaps (the StatefulSet changes only
# if the rule set crosses a ConfigMap shard boundary, ~0.5 MiB -- rare). The
# prometheus values file is edited by most alerting PRs, so without this every
# "app change + its alert" PR would fail.
INERT_VALUES_KEYS: dict[str, frozenset[str]] = {
    "kube-prometheus-stack": frozenset({"additionalPrometheusRulesMap", "defaultRules"}),
}

# Kinds whose change (re)creates pods. `Tor`/`OnionService`/`OnionBalancedService`
# are tor-controller's; `Application` is an Argo CD child app whose spec change
# re-renders the child. CronJob is deliberately absent: changing one starts no
# pod until its next scheduled run.
WORKLOAD_KINDS = (
    "Deployment",
    "StatefulSet",
    "DaemonSet",
    "ReplicaSet",
    "ReplicationController",
    "Pod",
    "Job",
    "OpenClawInstance",
    "Pooler",
    "Tor",
    "OnionService",
    "OnionBalancedService",
    "Prometheus",
    "Alertmanager",
    "Application",
)
WORKLOAD_RE = re.compile(
    r"^kind:\s*[\"']?(" + "|".join(WORKLOAD_KINDS) + r")[\"']?\s*$", re.MULTILINE
)
# Kinds whose name is ambiguous across API groups: count only for the group
# that renders pods, checked within the same YAML document.
#   Cluster       postgresql.cnpg.io  CNPG instances (not e.g. a Cluster API one)
#   ClusterPolicy nvidia.com          gpu-operator rolls the device-plugin and
#                                     dcgm DaemonSets on a spec edit; Kyverno's
#                                     ClusterPolicy (kyverno.io) must NOT count
GROUPED_WORKLOAD_KINDS = {
    "Cluster": "postgresql.cnpg.io/",
    "ClusterPolicy": "nvidia.com/",
}
KIND_LINE_RE = re.compile(r"^kind:\s*[\"']?([A-Za-z]+)[\"']?\s*$", re.MULTILINE)
API_LINE_RE = re.compile(r"^apiVersion:\s*[\"']?(\S+?)[\"']?\s*$", re.MULTILINE)
DOC_SPLIT_RE = re.compile(r"^---", re.MULTILINE)
APPLICATION_GREP = r"^kind:[[:space:]]*Application[[:space:]]*$"
APP_YAML_RE = re.compile(r"^argocd/[^/]+/[^/]+/app\.yaml$")
MARKER_RE = re.compile(r"^argocd/([^/]+)/([^/]+)/resources/\.argocd-managed$")


def git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], check=True, capture_output=True, text=True
    ).stdout


@functools.lru_cache(maxsize=None)
def show(ref: str, path: str) -> str | None:
    proc = subprocess.run(
        ["git", "show", f"{ref}:{path}"], capture_output=True, text=True
    )
    return proc.stdout if proc.returncode == 0 else None


_MISSING = object()


def load_yaml(ref: str, path: str):
    """Parsed single-document YAML at ref:path; _MISSING if absent/unparseable."""
    text = show(ref, path)
    if text is None:
        return _MISSING
    try:
        docs = list(yaml.safe_load_all(text))
    except yaml.YAMLError:
        return _MISSING
    return docs[0] if len(docs) == 1 else docs


def same_yaml(base: str, head: str, path: str) -> bool:
    """A comment- or formatting-only edit renders byte-identical manifests."""
    if not path.endswith((".yaml", ".yml")) or "/templates/" in path:
        return False
    old, new = load_yaml(base, path), load_yaml(head, path)
    return old is not _MISSING and new is not _MISSING and old == new


def has_workload(text: str | None) -> bool:
    if not text:
        return False
    if WORKLOAD_RE.search(text):
        return True
    for doc in DOC_SPLIT_RE.split(text):
        api = API_LINE_RE.search(doc)
        for kind in KIND_LINE_RE.findall(doc):
            group = GROUPED_WORKLOAD_KINDS.get(kind)
            if group and api and api.group(1).startswith(group):
                return True
    return False


class AppMap:
    """Which Application reads which path, as of one commit."""

    def __init__(self, ref: str):
        self.ref = ref
        self.tree = set(
            p for p in git("ls-tree", "-r", "-z", "--name-only", ref, "--", "argocd").split("\0") if p
        )
        # path -> {app names}; prefix (dir + "/") -> {app names}
        self.files: dict[str, set[str]] = defaultdict(set)
        self.charts: dict[str, set[str]] = defaultdict(set)
        # raw-manifest dir (no trailing slash) -> {app names}, non-recursive
        self.raw_dirs: dict[str, set[str]] = defaultdict(set)
        # values file -> upstream chart names that read it (app.yaml `chart`)
        self.values_charts: dict[str, set[str]] = defaultdict(set)
        self._build()

    # -- builders ---------------------------------------------------------

    def _load(self, path: str) -> list[dict]:
        text = show(self.ref, path)
        if text is None:
            return []
        try:
            return [d for d in yaml.safe_load_all(text) if isinstance(d, dict)]
        except yaml.YAMLError:
            return []

    def _add_chart(self, chart_dir: str, app: str, seen: set[str] | None = None) -> None:
        chart_dir = posixpath.normpath(chart_dir)
        seen = seen if seen is not None else set()
        if chart_dir in seen:
            return
        seen.add(chart_dir)
        self.charts[chart_dir + "/"].add(app)
        for doc in self._load(f"{chart_dir}/Chart.yaml"):
            for dep in doc.get("dependencies") or []:
                repo = str((dep or {}).get("repository") or "")
                if repo.startswith("file://"):
                    self._add_chart(posixpath.join(chart_dir, repo[len("file://"):]), app, seen)

    def _add_source(self, src: dict, app: str) -> None:
        helm = src.get("helm") or {}
        path = src.get("path")
        if path and path != ".":
            path = posixpath.normpath(path)
            if f"{path}/Chart.yaml" in self.tree:
                self._add_chart(path, app)
            elif not helm:
                self.raw_dirs[path].add(app)
        for vf in helm.get("valueFiles") or []:
            vf = str(vf)
            if vf.startswith("$values/"):
                values_ref = vf[len("$values/"):]
            elif path:
                values_ref = posixpath.normpath(posixpath.join(path, vf))
            else:
                continue
            self.files[values_ref].add(app)

    def _build(self) -> None:
        for path in sorted(self.tree):
            if APP_YAML_RE.match(path):
                for doc in self._load(path):
                    name = doc.get("name")
                    if not name:
                        continue
                    self.files[path].add(name)
                    if doc.get("valuesPath"):
                        values = posixpath.normpath(doc["valuesPath"])
                        self.files[values].add(name)
                        self.values_charts[values].add(str(doc.get("chart") or ""))
                    # apps-from-local-charts: no helmRepo, chartPath is the source.
                    if not doc.get("helmRepo") and doc.get("chartPath"):
                        self._add_chart(doc["chartPath"], name)
            m = MARKER_RE.match(path)
            if m:
                self.raw_dirs[posixpath.dirname(path)].add(f"{m[1]}-{m[2]}-resources")

        # Hand-written Applications (application.yaml, velero's, app-openllm).
        # Whether the manifest itself reaches the cluster does not matter here:
        # once the Application exists, its sources are reconciled from main.
        grep = subprocess.run(
            ["git", "grep", "-l", "-E", APPLICATION_GREP, self.ref, "--", "argocd"],
            capture_output=True, text=True,
        )
        for hit in grep.stdout.splitlines():
            path = hit.split(":", 1)[1]
            for doc in self._load(path):
                if doc.get("kind") != "Application":
                    continue
                spec = doc.get("spec") or {}
                if not (spec.get("syncPolicy") or {}).get("automated"):
                    continue
                name = (doc.get("metadata") or {}).get("name")
                sources = ([spec["source"]] if spec.get("source") else []) + list(spec.get("sources") or [])
                for src in sources:
                    if name and isinstance(src, dict):
                        self._add_source(src, name)

    # -- classification ---------------------------------------------------

    def classify(self, path: str, base: str) -> set[str]:
        """Applications whose pod template `path` may change."""
        if path.endswith(".md") or same_yaml(base, self.ref, path):
            return set()
        apps: set[str] = set()
        if path in self.files and (
            APP_YAML_RE.match(path) or not self._values_inert(path, base)
        ):
            apps |= self.files[path]

        parent = posixpath.dirname(path)
        if parent in self.raw_dirs and path.endswith(".yaml") and not posixpath.basename(path).startswith("."):
            if has_workload(show(self.ref, path)) or has_workload(show(base, path)):
                apps |= self.raw_dirs[parent]

        for prefix, chart_apps in self.charts.items():
            if path.startswith(prefix) and self._chart_file_counts(prefix, path[len(prefix):], base):
                apps |= chart_apps
        return apps

    def _values_inert(self, path: str, base: str) -> bool:
        """True when only keys in INERT_VALUES_KEYS changed for every reader."""
        old, new = load_yaml(base, path), load_yaml(self.ref, path)
        if not isinstance(old, dict) or not isinstance(new, dict):
            return False
        changed = {k for k in old.keys() | new.keys() if old.get(k) != new.get(k)}
        return all(
            changed <= INERT_VALUES_KEYS.get(chart, frozenset())
            for chart in self.values_charts.get(path, {""})
        )

    def _chart_file_counts(self, prefix: str, rel: str, base: str) -> bool:
        # Chart metadata and decoration never reach a rendered manifest.
        if (
            rel in (".helmignore", "LICENSE", "templates/NOTES.txt")
            or rel.startswith((".github/", "templates/tests/"))
            or rel.endswith((".png", ".webp", ".jpg", ".jpeg", ".gif", ".svg", ".ico"))
        ):
            return False
        if not rel.startswith("templates/"):
            return True  # values.yaml, Chart.yaml, files/**, charts/**
        if not rel.endswith((".yaml", ".yml")):
            return True  # _helpers.tpl and friends feed every template
        if has_workload(show(self.ref, prefix + rel)) or has_workload(show(base, prefix + rel)):
            return True
        # checksum/config: include (print $.Template.BasePath "/configmap.yaml")
        needle = "/" + rel[len("templates/"):]
        for p in self.tree:
            if p.startswith(prefix + "templates/") and p != prefix + rel:
                text = show(self.ref, p) or ""
                if "Template.BasePath" in text and needle in text:
                    return True
        return False


def changed_paths(base: str, head: str) -> list[str]:
    out = git("diff", "--name-only", "--no-renames", "-z", f"{base}...{head}")
    return sorted(p for p in out.split("\0") if p)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--base", required=True)
    ap.add_argument("--head", required=True)
    ap.add_argument("--labels", default="", help="comma-separated PR label names")
    args = ap.parse_args()

    merge_base = git("merge-base", args.base, args.head).strip()
    amap = AppMap(args.head)
    per_app: dict[str, list[str]] = defaultdict(list)
    for path in changed_paths(args.base, args.head):
        for app in amap.classify(path, merge_base):
            per_app[app].append(path)

    if len(per_app) <= 1:
        if per_app:
            (app, files), = per_app.items()
            print(f"ok: pod-template inputs change in one Application ({app}, {len(files)} file(s))")
        else:
            print("ok: no pod-template inputs change")
        return 0

    approved = OVERRIDE_LABEL in {l.strip() for l in args.labels.split(",") if l.strip()}
    lines = [
        f"Pod-template inputs change in {len(per_app)} ArgoCD Applications; "
        f"{RULE} allows one per sync.",
        "",
    ]
    for app in sorted(per_app):
        lines.append(f"  {app}")
        lines.extend(f"    {f}" for f in per_app[app])
    lines += [
        "",
        "Values files count even if the change may not reach a pod template: that",
        "cannot be known statically. Split the PR into one PR per Application.",
        "Only for an inseparable batch (a shared chart such as hermes-agent-chart ->",
        "hermes-agent + reader-agent, or argocd/_shared/library) add the label",
        f"`{OVERRIDE_LABEL}`. Every Application auto-syncs, so merging it rolls all",
        "of them at once: merge in a quiet window, then watch the step-2 health checks",
        "(dqlite error count, the two resourceVersion reads) before anything else merges.",
    ]
    report = "\n".join(lines)
    print(report)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write("### One Application per sync\n\n```\n" + report + "\n```\n")
    if approved:
        print(
            f"::warning title=one Application per sync::{len(per_app)} Applications change; "
            f"`{OVERRIDE_LABEL}` is set -- merge in a quiet window and watch the step-2 health checks"
        )
        return 0
    print(
        f"::error title=one Application per sync::{len(per_app)} Applications' pod templates change "
        f"({', '.join(sorted(per_app))}); split the PR, or for an inseparable batch add `{OVERRIDE_LABEL}`"
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
