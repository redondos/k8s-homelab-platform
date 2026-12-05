#!/usr/bin/env python3
"""
Preflight check that every image tag pointing at a registry under audit
actually exists in that registry.

Motivation
----------
Commit da60aee3 bumped openclaw-claude-bridge:2026.5.7-cb1 → 2026.5.29-cb2
in three manifests, but the corresponding image was never built and pushed
to docker.example.home. CI passed (yamllint + kubeconform + helm
template do not check registries) and ArgoCD happily synced the change,
leaving the ai/claude-bridge Deployment and the agent-b sidecar
in ImagePullBackOff for hours.

This script extracts every image reference whose registry is on the
audit list, queries each registry's Docker Registry V2 manifest API,
and fails (exit 1) if any tag is missing. Designed to be called from
CI on every PR, but works ad-hoc against the local checkout too.

What it scans
-------------
Both image-ref shapes used in this repo:

  1) Direct, in any YAML/JSON:
         image: docker.example.home/foo:v1.2.3
         image: "docker.example.home/foo:v1.2.3"

  2) Helm/Argo split, where `repository:` and `tag:` are sibling keys in
     the same mapping (the same indentation level):
         image:
           repository: docker.example.home/foo
           tag: "v1.2.3"

Files matched: every *.yaml / *.yml under the repo, except:
  - docs/**, README*, CHANGELOG (documentation may legitimately reference
    historical tags that are no longer in the registry).
  - **/templates/** (Helm templates with `{{ .Values.image.tag }}` —
    can't be resolved without rendering).
  - .git/.

Audited registries
------------------
Default: docker.example.home (the only internally-managed registry).
Override with --registry (repeatable) or REGISTRY_AUDIT_LIST env var
(comma-separated).

Network
-------
Probes each registry once at startup with a HEAD on `/v2/`. If the
registry is unreachable (DNS, TCP, TLS), the script exits 0 with a
warning -- we don't want a transient network blip on the ARC runner to
block every PR. Use --strict to convert unreachable registries into
hard failures.

For reachable registries, each (repo, tag) pair is HEAD'd against
  GET /v2/{repo}/manifests/{tag}
with the OCI/Docker manifest Accept headers. 200/302 = present, 404 =
missing. Anything else is logged and treated as inconclusive (exit 0
in non-strict mode, exit 1 in strict).

Probe URL overrides (--registry-url / $REGISTRY_AUDIT_URLS): the host
name in `image:` refs ("docker.example.home") is sometimes not
reachable from where this script runs -- the canonical example is the
ARC runners on this cluster, which can't hit the LAN ingress LB IP at
all (single-node MetalLB L2 hairpin) but can reach the registry pod via
its in-cluster Service at http://docker-registry.tools.svc:5000. In that
case pass `--registry-url docker.example.home=http://docker-registry.tools.svc:5000`
(or set REGISTRY_AUDIT_URLS to the same). The override changes ONLY the
probe URL; manifests continue to reference the public hostname.

Usage
-----
  scripts/check-image-tags-exist.py                       # scan whole repo
  scripts/check-image-tags-exist.py path/a.yaml path/b.yaml
  scripts/check-image-tags-exist.py --registry docker.example.home \\
                                    --registry my.other.registry
  scripts/check-image-tags-exist.py --strict              # CI mode
  REGISTRY_AUDIT_LIST=docker.example.home \\
    scripts/check-image-tags-exist.py
  REGISTRY_AUDIT_URLS=docker.example.home=http://docker-registry.tools.svc:5000 \\
    scripts/check-image-tags-exist.py --strict
"""
from __future__ import annotations

import argparse
import os
import re
import ssl
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Iterable

try:
    import yaml
except ImportError:
    print("FATAL: PyYAML not installed. `pip install pyyaml`.", file=sys.stderr)
    sys.exit(2)


# Default audited registries. Internal/single-source-of-truth only.
# Public registries (docker.io, ghcr.io, quay.io) are deliberately not in
# this list -- they have their own auth, rate limits, and lifecycle that
# would make this check flaky.
DEFAULT_REGISTRIES: tuple[str, ...] = ("docker.example.home",)

ACCEPT_MANIFEST = ", ".join((
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
))

# Skip docs (historical refs are fine there), Helm templates (unrendered),
# and Kyverno CLI test suites (`*.tests/` fixtures are synthetic inputs to
# `kyverno test`, never deployed, so their image refs need not resolve).
SKIP_PATH_FRAGMENTS = (
    "/docs/",
    "/templates/",
    "/.git/",
    "/node_modules/",
    ".tests/",
)
SKIP_FILE_PREFIXES = ("README", "CHANGELOG")

# Strip an optional surrounding pair of quotes ("foo" or 'foo' -> foo).
# Leave unbalanced quotes alone so we don't mask malformed YAML.
_QUOTED = re.compile(r'^(["\'])(.*)\1$')


def _unquote(s: str) -> str:
    m = _QUOTED.match(s.strip())
    return m.group(2) if m else s.strip()


def _parse_image_ref(ref: str) -> tuple[str, str, str] | None:
    """Split 'registry/repo:tag' into (registry, repo, tag).

    Returns None if there is no tag (digest-only refs like
    'registry/repo@sha256:...' are out of scope -- they're already
    immutable). Returns None for refs we can't confidently parse.
    """
    ref = _unquote(ref)
    if "@" in ref:
        # Digest pin -- the registry will resolve it or reject it at
        # pull time; nothing useful for us to verify here.
        return None
    if "/" not in ref:
        return None
    first, _, rest = ref.partition("/")
    if "." not in first and ":" not in first and first != "localhost":
        # No registry hostname -- defaults to docker.io, which we don't audit.
        return None
    registry = first
    repo_tag = rest
    if ":" not in repo_tag:
        # Implicit :latest. Conservatively accept (registries always
        # have a 'latest', and this script is about *bumped* tags).
        return None
    repo, _, tag = repo_tag.rpartition(":")
    if not repo or not tag:
        return None
    return registry, repo, tag


# Direct match: any line of the form `image: <ref>` (with optional quotes).
# We deliberately do not require the file to be valid YAML for this regex
# pass -- it's cheap and catches the dominant case.
_IMAGE_LINE_RE = re.compile(
    r'^\s*image:\s*(?P<ref>\S+)\s*(?:#.*)?$',
    re.MULTILINE,
)


def _walk_yaml(node, into: list[tuple[str, str, str]]) -> None:
    """Walk a parsed YAML tree collecting image refs.

    Two shapes:
      - {"image": "registry/repo:tag"}
      - {"image": {"repository": "registry/repo", "tag": "..."}}
      - {"repository": "registry/repo", "tag": "..."}  (top-level Helm values)

    Refs that don't look like they live in an audited registry are filtered
    later by the caller; here we just collect candidates.
    """
    if isinstance(node, dict):
        # Shape A: scalar image
        img = node.get("image")
        if isinstance(img, str):
            parsed = _parse_image_ref(img)
            if parsed:
                into.append(parsed)
        # Shape B: image: {repository, tag}
        elif isinstance(img, dict):
            repo = img.get("repository")
            tag = img.get("tag")
            if isinstance(repo, str) and (
                isinstance(tag, str) or isinstance(tag, (int, float))
            ):
                parsed = _parse_image_ref(f"{repo}:{tag}")
                if parsed:
                    into.append(parsed)
        # Shape C: top-level {repository, tag} pair (Helm values.yaml)
        repo = node.get("repository")
        tag = node.get("tag")
        if isinstance(repo, str) and (
            isinstance(tag, str) or isinstance(tag, (int, float))
        ):
            parsed = _parse_image_ref(f"{repo}:{tag}")
            if parsed:
                into.append(parsed)
        for v in node.values():
            _walk_yaml(v, into)
    elif isinstance(node, list):
        for v in node:
            _walk_yaml(v, into)


def extract_refs_from_file(path: Path) -> list[tuple[str, str, str, int]]:
    """Return list of (registry, repo, tag, approx_lineno) found in one file.

    Two passes:
      1) YAML parse + tree walk -- catches both image-as-scalar and
         image-as-mapping cases robustly.
      2) Regex over the raw bytes -- catches refs in files that fail YAML
         parsing (Helm templates being the obvious culprit, but those are
         skipped at the caller level), and also lets us recover a useful
         line number for error messages. The two passes are union'd and
         deduplicated.
    """
    refs: list[tuple[str, str, str, int]] = []
    seen: set[tuple[str, str, str]] = set()

    raw = path.read_text(encoding="utf-8", errors="replace")

    # Pass 1: YAML
    try:
        for doc in yaml.safe_load_all(raw):
            collected: list[tuple[str, str, str]] = []
            _walk_yaml(doc, collected)
            for triple in collected:
                if triple not in seen:
                    seen.add(triple)
                    refs.append((*triple, 0))  # lineno unknown from tree
    except yaml.YAMLError:
        pass  # rely on the regex pass

    # Pass 2: regex (for line numbers, and recovery on non-parseable YAML)
    for m in _IMAGE_LINE_RE.finditer(raw):
        ref = m.group("ref")
        parsed = _parse_image_ref(ref)
        if not parsed:
            continue
        lineno = raw.count("\n", 0, m.start()) + 1
        if parsed not in seen:
            seen.add(parsed)
            refs.append((*parsed, lineno))
        else:
            # Upgrade an earlier lineno=0 entry with the real line number.
            for i, (rg, rp, tg, ln) in enumerate(refs):
                if (rg, rp, tg) == parsed and ln == 0:
                    refs[i] = (rg, rp, tg, lineno)
                    break

    return refs


def _is_skipped(p: Path) -> bool:
    """True when a YAML file is out of scope for image-ref auditing."""
    posix = "/" + p.as_posix().lstrip(".").lstrip("/")
    if any(frag in posix for frag in SKIP_PATH_FRAGMENTS):
        return True
    return any(p.name.startswith(pref) for pref in SKIP_FILE_PREFIXES)


def iter_yaml_files(roots: Iterable[Path]) -> Iterable[Path]:
    """Yield every YAML file under roots, excluding skipped paths.

    The skip list applies to explicitly named files too, not just to files
    discovered by the directory walk. CI invokes this script with an argv of
    changed files (`xargs -0 ... check-image-tags-exist.py`), so a skip list
    enforced only on the walk branch is a skip list that never runs.
    """
    for root in roots:
        if root.is_file():
            if root.suffix in (".yaml", ".yml") and not _is_skipped(root):
                yield root
            continue
        for p in root.rglob("*"):
            if not p.is_file():
                continue
            if p.suffix not in (".yaml", ".yml"):
                continue
            if _is_skipped(p):
                continue
            yield p


def _registry_reachable(host: str, base_url: str, timeout: float = 5.0) -> bool:
    """Probe `<base_url>/v2/` with a short timeout. We do not verify TLS:
    the in-house registry uses a self-signed cert, and the in-cluster
    bypass URL is plain HTTP anyway."""
    url = f"{base_url.rstrip('/')}/v2/"
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
            return r.status in (200, 401, 403)
    except urllib.error.HTTPError as e:
        # 401 means the registry is up but requires auth -- still reachable.
        return e.code in (401, 403)
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def _manifest_exists(host: str, base_url: str, repo: str, tag: str,
                     timeout: float = 10.0) -> int:
    """Return HTTP status from HEAD `<base_url>/v2/{repo}/manifests/{tag}`,
    or 0 on connection error. 200 = present, 404 = missing, anything else
    = inconclusive."""
    url = f"{base_url.rstrip('/')}/v2/{repo}/manifests/{tag}"
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    req = urllib.request.Request(
        url,
        method="HEAD",
        headers={"Accept": ACCEPT_MANIFEST},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except (urllib.error.URLError, TimeoutError, OSError):
        return 0


def _parse_url_overrides(values: Iterable[str]) -> dict[str, str]:
    """Parse `host=base_url` strings into a {host: base_url} map.

    Used for both --registry-url CLI flags and the
    $REGISTRY_AUDIT_URLS comma-separated env var. Invalid entries
    (missing '=', empty host, empty url) are skipped with a stderr
    warning so the run doesn't die on a typo in CI config.
    """
    out: dict[str, str] = {}
    for raw in values:
        raw = raw.strip()
        if not raw:
            continue
        if "=" not in raw:
            print(f"WARN: ignoring malformed --registry-url/REGISTRY_AUDIT_URLS "
                  f"entry {raw!r}: expected host=url", file=sys.stderr)
            continue
        host, _, base = raw.partition("=")
        host = host.strip()
        base = base.strip()
        if not host or not base:
            print(f"WARN: ignoring empty registry-url override {raw!r}",
                  file=sys.stderr)
            continue
        out[host] = base
    return out


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Verify every image tag pointing at an audited registry "
                    "actually exists in that registry."
    )
    ap.add_argument(
        "paths", nargs="*", type=Path,
        help="Files or directories to scan. Default: current directory.",
    )
    ap.add_argument(
        "--registry", action="append", default=None,
        help="Registry host to audit. Repeatable. Default: docker.example.home "
             "(or $REGISTRY_AUDIT_LIST, comma-separated).",
    )
    ap.add_argument(
        "--registry-url", action="append", default=None, metavar="HOST=URL",
        help="Override the base URL used to probe a registry. Format: "
             "host=base_url, e.g. "
             "docker.example.home=http://docker-registry.tools.svc:5000 . "
             "Repeatable. Also: $REGISTRY_AUDIT_URLS (comma-separated). "
             "Use when the audited host is unreachable from where this "
             "script runs (e.g. ARC runners can't reach the LAN ingress LB "
             "but can reach the in-cluster registry Service). The host part "
             "still matches against `image:` refs in manifests; only the "
             "probe URL changes.",
    )
    ap.add_argument(
        "--strict", action="store_true",
        help="Treat unreachable registry as a hard failure (CI mode). "
             "Default: warn and continue.",
    )
    ap.add_argument(
        "--quiet", action="store_true",
        help="Suppress per-image OK lines; print only summary and failures.",
    )
    args = ap.parse_args()

    # Registry list: --registry > $REGISTRY_AUDIT_LIST > default.
    if args.registry:
        registries = tuple(args.registry)
    elif os.environ.get("REGISTRY_AUDIT_LIST"):
        registries = tuple(
            r.strip() for r in os.environ["REGISTRY_AUDIT_LIST"].split(",") if r.strip()
        )
    else:
        registries = DEFAULT_REGISTRIES

    # Per-registry probe URL overrides: --registry-url > $REGISTRY_AUDIT_URLS.
    # The default for any registry without an explicit override is the
    # plain `https://<host>` HTTPS endpoint.
    url_overrides: dict[str, str] = {}
    if args.registry_url:
        url_overrides.update(_parse_url_overrides(args.registry_url))
    if os.environ.get("REGISTRY_AUDIT_URLS"):
        url_overrides.update(_parse_url_overrides(
            os.environ["REGISTRY_AUDIT_URLS"].split(",")
        ))
    registry_url: dict[str, str] = {
        r: url_overrides.get(r, f"https://{r}") for r in registries
    }

    paths = args.paths or [Path(".")]

    # 1) Collect every (registry, repo, tag, file, line) tuple.
    findings: list[tuple[str, str, str, Path, int]] = []
    scanned = 0
    for f in iter_yaml_files(paths):
        scanned += 1
        for registry, repo, tag, lineno in extract_refs_from_file(f):
            if registry in registries:
                findings.append((registry, repo, tag, f, lineno))

    print(f"Scanned {scanned} eligible YAML file(s) for audited image refs")
    if not findings:
        print(f"No image refs found pointing at audited registries: {registries}")
        return 0

    # 2) Probe each registry once.
    reachable: dict[str, bool] = {}
    for r in registries:
        reachable[r] = _registry_reachable(r, registry_url[r])
        if not reachable[r]:
            msg = (f"registry {r}: unreachable via {registry_url[r]} "
                   f"(TCP/TLS failure or DNS)")
            if args.strict:
                print(f"ERROR: {msg} -- failing in --strict mode", file=sys.stderr)
            else:
                print(f"WARN: {msg} -- skipping checks against it (use --strict to fail)", file=sys.stderr)
        elif registry_url[r] != f"https://{r}" and not args.quiet:
            print(f"INFO: registry {r}: probing via override {registry_url[r]}",
                  file=sys.stderr)

    # 3) For reachable registries, HEAD each manifest. Cache by (repo,tag)
    #    so the same image referenced N times is only probed once.
    cache: dict[tuple[str, str, str], int] = {}
    missing: list[tuple[str, str, str, Path, int]] = []
    inconclusive: list[tuple[str, str, str, Path, int, int]] = []
    ok_count = 0

    for registry, repo, tag, f, lineno in findings:
        if not reachable[registry]:
            if args.strict:
                inconclusive.append((registry, repo, tag, f, lineno, 0))
            continue
        key = (registry, repo, tag)
        if key not in cache:
            cache[key] = _manifest_exists(registry, registry_url[registry], repo, tag)
        status = cache[key]
        if status == 200:
            ok_count += 1
            if not args.quiet:
                print(f"OK   {registry}/{repo}:{tag}")
        elif status == 404:
            missing.append((registry, repo, tag, f, lineno))
        else:
            inconclusive.append((registry, repo, tag, f, lineno, status))

    # 4) Report.
    print()
    print(f"Checked {len(findings)} refs across {len(cache)} unique (repo,tag) "
          f"pairs in {len(registries)} registr{'y' if len(registries)==1 else 'ies'}.")
    print(f"  OK:           {ok_count}")
    print(f"  Missing:      {len(missing)}")
    print(f"  Inconclusive: {len(inconclusive)}")

    if missing:
        print("\nMISSING IMAGES (tag does not exist in registry):", file=sys.stderr)
        for registry, repo, tag, f, lineno in missing:
            loc = f"{f}:{lineno}" if lineno else str(f)
            print(f"  ::error file={f},line={lineno or 1}::"
                  f"image {registry}/{repo}:{tag} referenced in {loc} "
                  f"does not exist in {registry}. Build and push the image "
                  f"BEFORE merging this PR (see docs for the build pipeline).",
                  file=sys.stderr)

    if inconclusive and args.strict:
        print("\nINCONCLUSIVE (treated as failure in --strict mode):", file=sys.stderr)
        for entry in inconclusive:
            registry, repo, tag, f, lineno, status = entry
            loc = f"{f}:{lineno}" if lineno else str(f)
            reason = f"HTTP {status}" if status else "registry unreachable"
            print(f"  ::error file={f},line={lineno or 1}::"
                  f"image {registry}/{repo}:{tag} at {loc}: {reason}",
                  file=sys.stderr)

    exit_code = 0
    if missing:
        exit_code = 1
    if args.strict and inconclusive:
        exit_code = 1
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
