# Incident: the Kyverno CI gate silently stopped evaluating anything

**Date discovered:** 2026-08-20
**Window:** 2026-06-01 → 2026-08-20 (81 days), plus a second manifestation of
the same blindness on 2026-08-23
**Severity:** security control failure (no user-facing outage, no data loss)
**Status:** fixed in this PR

## Summary

The `Kyverno policy check (fail-on-violation)` step of
`.github/workflows/agent-pr-validation.yml` invoked the CLI with a
**directory** argument:

```
kyverno apply argocd/kyverno/kyverno/resources/ "${targets[@]}" --policy-report --audit-warn
```

`kyverno apply <dir>` recurses into subdirectories. On 2026-06-01, PR #549
(commit `7a180f26`, "feat(validate): add kyverno test harness + add-job-ttl
test suite") added `argocd/kyverno/kyverno/resources/add-job-ttl.tests/`
inside that same directory. From that commit on, the CLI's policy loader hit
the suite's `kind: Test` manifest and its fixture Pods, loaded **zero
policies**, and exited **0**.

The step therefore passed every PR without evaluating a single rule for 81
days. `validate` stayed green, so nothing anywhere signalled the loss.

Causal chain: policy tests were placed *inside* the policy directory → the
loader treats non-policy YAML as a fatal load condition → it yields an empty
policy set → an empty policy set produces zero findings → zero findings is
indistinguishable from "compliant" to a gate that only checks the exit code.

## Impact

- **97 merged PRs** touched `argocd/*/*/resources/*.yaml` between 2026-06-01
  and 2026-08-20 (`git log origin/main --since=2026-06-01 --format=%s --
  'argocd/*/*/resources/*.yaml' | grep -o '(#[0-9]*)' | sort -u | wc -l`).
  Every one of them merged without the Kyverno gate examining the manifest.
- **62 policy rules** were skipped per run (the number the same command loads
  once the `*.tests/` directory is excluded).
- What was **not** affected:
  - In-cluster admission control. The Kyverno controller kept enforcing the
    same ClusterPolicies against real API-server traffic; four of them remain
    `validationFailureAction: Audit`, and the Enforce ones (e.g.
    `hostpath-allowlist`, `require-resource-limits`) were live throughout.
    This was a loss of *pre-merge* feedback, not of runtime enforcement.
  - The `Kyverno policy tests` step. It calls `kyverno test <dir>` per
    `*.tests/` directory, which is a different code path and kept working —
    that is precisely why the failure was invisible: the job log was full of
    healthy-looking Kyverno output ("Applying 1 policy to 6 resources",
    "Test Summary: 6 tests passed").
  - gitleaks, yamllint, kubeconform, helm-template, the app.yaml schema check,
    `check-database-volumes-retain.py`, `check-insecure-flags-justified.py`.
    All unaffected; #745 was correctly failed by the insecure-flags check
    during this same window.

## Timeline (UTC)

| When | What |
|---|---|
| 2026-06-01 | PR #549 merges `add-job-ttl.tests/` into `argocd/kyverno/kyverno/resources/`. The gate goes dead the same commit. |
| 2026-06-30 12:11 | Run `28443231382` (PR #744) — the step runs with a non-empty `--resource` list and emits **no output at all**: no "Applying N policy rule(s)", no report, no "no policy-relevant files changed". First recorded evidence, unnoticed at the time. |
| 2026-06-01 → 2026-08-20 | 97 PRs touching policy-relevant manifests merge with the gate returning success unconditionally. |
| 2026-08-20 | Found while reviewing the 82 open PRs: a reviewer agent auditing the kyverno-test PRs (#648/#649/#650) noticed the apply step could not be producing findings, and reported it. |
| 2026-08-20 | Reproduced locally with kyverno CLI v1.19.0 (the version CI resolves from `releases/latest`), fixed, assertion added. |
| 2026-08-23 15:06 | Run `32647457853` (PR #610, which adds `inject-media-security-context.tests/`) fails the same step with `panic: pods "media-bare-pod" already exists`, exit 2. The first fix disarmed the policy **loader** and left the `--resource` **selector** armed against the very same `*.tests/` directories. Second manifestation, three days later, on the branch that was supposed to have fixed this. |
| 2026-08-23 | Reproduced locally, both remaining readers of `*.tests/` disarmed on this branch before it merged. |

## Root cause

Two layers, and the second is the one that matters.

1. **Proximate:** a directory argument to `kyverno apply` that silently
   changed meaning when a sibling directory of non-policy YAML appeared next
   to the policies. #549 was reviewed and merged as a pure test-harness
   addition; nobody re-ran the *other* Kyverno step to see what the new
   directory did to it.

2. **Underlying:** the gate had no way to fail correctly. It asserted only on
   the CLI's exit status, and "loaded no policies" and "found no violations"
   both produce exit 0 with no output. This is the repository's own recurring
   trap — *declared configuration is not enforced behaviour* — in CI form: the
   workflow declared a policy check, and nothing verified the check had
   actually evaluated anything. Compare `retentionPolicy: 30d` that never
   deleted a backup, and the PodMonitors Prometheus never selected.

## The fix

`.github/workflows/agent-pr-validation.yml`:

1. Pass explicit policy **files** built with `find -maxdepth 1 -name '*.yaml'`,
   never the directory, so a future `*.tests/` (or any other non-policy YAML
   dropped in that dir) cannot change what the loader sees.
2. Fail the job when zero policy files are found.
3. **Assert the gate did work:** sum the `summary:` counters of the emitted
   policy report and fail if the total is 0. `--policy-report` suppresses the
   "Applying N policy rule(s)" progress line, so the report's own counts are
   the observable. This is the part that cannot silently rot — any future
   change that stops policies loading now turns the job red.

## Second manifestation: the loader was not the only reader

Three days after the fix above was written, PR #610 added a second test suite
(`inject-media-security-context.tests/`) and the same step failed again — this
time loudly, with a Go panic and exit 2:

```
panic: pods "media-bare-pod" already exists
  k8s.io/client-go/dynamic/fake.NewSimpleDynamicClientWithCustomListKinds
  kyverno/pkg/clients/dclient.NewFakeClient
  kyverno/cmd/cli/kubectl-kyverno/commands/apply.createFakeClientFromResources
```

The `--resource` list is built by a shell `case` over the changed-file list:

```bash
case "$f" in
  argocd/*/*/resources/*.yaml|resources/*.yaml|resources/**/*.yaml)
```

**`case` globs are not path-aware.** Unlike a shell filename expansion, `*` in
a `case` pattern matches `/` freely, so `argocd/*/*/resources/*.yaml` also
matches `argocd/kyverno/kyverno/resources/<policy>.tests/resource.yaml`. Every
fixture file in a suite was being handed to `kyverno apply` as if it were a
cluster manifest. A suite that asserts `patchedResources` *must* describe the
same object twice — once as input, once as expected output — and kyverno's fake
dynamic client panics on the duplicate rather than returning an error. #549's
suite had a single resource file, so it never tripped it; #610's did.

Two things this says about the first fix:

- Its own stated lesson was *"a test harness is a change to the build, and it
  needs the same 'what else reads this directory?' question as any other
  change."* That question was then not asked of the fix itself. Four steps read
  those paths; one was fixed.
- The report-summary assertion — billed as "the generic disarm" — does not cover
  this. It fires when the gate evaluated *nothing*; here the gate evaluated the
  *wrong things*, and worse, a fixtures-only PR would have satisfied the
  assertion with synthetic test data. "It evaluated something" is a weaker
  claim than "it evaluated the changed manifests".

Also disarmed in this PR, same fault, found by asking the question properly:

- **`kubeconform validate raw manifests`** used the identical `case` glob and
  was schema-validating fixtures. Benign today; a fixture written to be
  *schema*-invalid (the natural way to test a `validate` policy) would have
  turned an unrelated PR red.
- **`scripts/check-image-tags-exist.py`** declared
  `SKIP_PATH_FRAGMENTS = ("/docs/", "/templates/", …)` but applied it only in
  the `rglob` walk branch of `iter_yaml_files()`. CI invokes the script with an
  argv of changed files (`xargs -0 … check-image-tags-exist.py`), which takes
  the `root.is_file()` branch — so **none** of the declared skips were enforced
  on the path CI actually uses. Declared configuration, unenforced behaviour,
  again. The predicate now runs on both branches and `.tests/` is in the list.

## Verification

Reproduce the fault (kyverno CLI v1.19.0, on `main`):

```bash
R=argocd/ai/claude-bridge/resources/deployment.yaml

# Old form — directory argument. Loads nothing, exits 0.
kyverno apply argocd/kyverno/kyverno/resources/ --resource="$R" --audit-warn
# Applying 0 policy rule(s) to 1 resource(s)...
# pass: 0, fail: 0, warn: 0, error: 0, skip: 0

# Same directory with the test suite removed — the policies were always fine.
rm -rf /tmp/kyv && mkdir -p /tmp/kyv && cp -R argocd/kyverno/kyverno/resources /tmp/kyv/res
rm -rf /tmp/kyv/res/*.tests
kyverno apply /tmp/kyv/res/ --resource="$R" --audit-warn
# Applying 62 policy rule(s) to 1 resource(s)...
# pass: 9, fail: 0, warn: 0, error: 0, skip: 3
```

Confirm the fixed form, and that the new assertion fires:

```bash
# Fixed form: 14 policy files, 12 results.
policies=(); while IFS= read -r -d '' p; do policies+=("$p"); done \
  < <(find argocd/kyverno/kyverno/resources -maxdepth 1 -type f -name '*.yaml' -print0 | sort -z)
kyverno apply "${policies[@]}" --resource="$R" --policy-report --audit-warn \
  | awk '/^summary:/{f=1;next} f && /^  [a-z]+:[[:space:]]*[0-9]+$/{s+=$2} END{print s+0}'
# 12

# Negative control: swap the file list back for the directory -> 0 -> job fails.
kyverno apply argocd/kyverno/kyverno/resources/ --resource="$R" --policy-report --audit-warn \
  | awk '/^summary:/{f=1;next} f && /^  [a-z]+:[[:space:]]*[0-9]+$/{s+=$2} END{print s+0}'
# 0
```

Post-merge, on the next PR that touches `argocd/*/*/resources/*.yaml`, the step
log must contain `kyverno apply produced N policy result(s)` with `N > 0`.

### Second manifestation

Confirm `case` globs cross `/` (this is the whole bug):

```bash
f=argocd/kyverno/kyverno/resources/inject-media-security-context.tests/resource.yaml
case "$f" in argocd/*/*/resources/*.yaml) echo MATCHED ;; *) echo no ;; esac
# MATCHED     <- a fixture, selected as a cluster manifest
```

Reproduce the panic (needs PR #610's fixtures in the tree; kyverno v1.19.0):

```bash
T=argocd/kyverno/kyverno/resources/inject-media-security-context.tests
kyverno apply argocd/kyverno/kyverno/resources/*.yaml \
  --resource="$T/resource.yaml" --resource="$T/patched-resource.yaml" --audit-warn
# panic: pods "media-bare-pod" already exists
# exit 2
```

Confirm the fixed step, running the workflow's own shell body:

```bash
# 1. Fixtures-only changeset (exactly PR #610) -> gate has nothing to do.
#    "no policy-relevant files changed", exit 0. Was: panic, exit 2.
#
# 2. Mixed changeset (fixture + argocd/media/radarr/resources/radarr-migrate-db.yaml)
#    -> fixture dropped, real manifest still gated:
#    "kyverno apply produced 15 policy result(s)", exit 0.
#
# 3. The fixtures are still covered, by the step that owns them:
kyverno test argocd/kyverno/kyverno/resources/add-job-ttl.tests                  # 6/6 pass
kyverno test argocd/kyverno/kyverno/resources/inject-media-security-context.tests # 10/10 pass
```

Confirm the image-tag skip list is now enforced on the argv path, and that no
real image ref was lost by enforcing it:

```bash
git ls-files -z '*.yaml' '*.yml' \
  | xargs -0 python3 scripts/check-image-tags-exist.py --strict | tail -4
# Checked 29 refs across 20 unique (repo,tag) pairs in 1 registry.  OK: 29
# Identical counts before and after the change: the skips only drop
# docs/templates/fixtures, which contained no audited refs.
```

## Why review and monitoring missed it

- **The step is silent when it succeeds.** With `--policy-report` and no
  findings, a *working* run and a *dead* run look nearly identical in the log.
  There was no positive signal to lose.
- **Neighbouring noise.** The `Kyverno policy tests` step printed plenty of
  cheerful Kyverno output in the same job, and a reader scanning for "kyverno"
  found it.
- **No alert can see this.** The agent-loop probe watches PR/issue activity and
  cluster state, not per-step CI semantics. A green `validate` is the only
  signal branch protection consumes, and it was green.
- **The gate was added and then never re-tested against a violating manifest.**
  There is still no PR fixture in this repo that a policy is expected to
  reject; if there were, #549 would have turned it red on day one.

## Prevention

Landed in this PR:

- Explicit policy-file arguments (removes this specific failure mode).
- Hard failure when no policy files are found.
- Report-summary assertion: the gate fails if it evaluated nothing. Narrower
  than first billed — it catches an empty *policy* set, and says nothing about
  whether the *resources* fed in were the right ones (see "Second
  manifestation").
  Third manifestation (2026-10-22): the assertion also fired on PRs whose
  changed `resources/*.yaml` were all kinds no policy matches — a ConfigMap
  (#730), a GlobalNetworkPolicy (#732), RoleBindings (#744) — because such
  resources legitimately produce 0 report rows. The gate now always feeds a
  compliant canary Pod (`.github/kyverno/canary-pod.yaml`) alongside the
  changed files, so 0 rows can only mean the policies did not load.
- `*.tests/` fixtures excluded from **both** remaining readers of those paths
  (the `--resource` selector and `kubeconform`), with the reason — `case` globs
  match `/` — written at each `case` arm so the next editor cannot re-derive the
  bug from the pattern alone.
- `scripts/check-image-tags-exist.py`: skip predicate hoisted into
  `_is_skipped()` and applied to explicitly named files as well as walked ones,
  so the declared skip list is enforced on the path CI actually uses.
- Audited every path-shaped `case` pattern in `.github/workflows/`. The only
  other one is `argocd/*/*/app.yaml` in the app.yaml-schema step, which is not
  armed (no nested `app.yaml` exists) and deliberately left alone: a nested
  `app.yaml` appearing is a mistake that should produce a loud schema error,
  not be silently skipped.

Landed later:

- **#947** (2026-10-27) — the gate now proves it *rejects*, every run. Step
  "Kyverno gate rejects violating fixtures" runs
  `scripts/check-kyverno-rejects-violations.py`, which applies all policies to
  one deliberately violating fixture per Enforce-mode validate rule
  (`.github/kyverno/violating/`, 14 fixtures for 14 rules, outside every
  ApplicationSet glob and the gate's `--resource` selector) and fails unless
  each fixture draws a `fail` from exactly its own rule. It parses the policy
  report rather than the exit code and fails closed on a missing, empty or
  unparseable report, a kyverno crash, or an Enforce rule with no fixture.
  Verified against the two regressions `kyverno test` passes on the pinned
  v1.13.5: `default` added to `require-resource-limits`' exclude (suite 14/14
  green, every row `Excluded`) and `disallow-privileged`'s pattern turned
  into `=(privileged): "*"` (suite 8/8 green with two rows reading "Want
  fail, got pass") — the new step fails on both. `kyverno test` on v1.13.5
  therefore cannot be relied on for the negative direction at all, not only
  for `Excluded`.

Still open, tracked as issues:

- **#948** — audit the other `validate` steps for the same shape: a check whose
  only failure signal is a non-zero exit from a tool that can no-op.
  `kubeconform`, the `helm template` loop and `gitleaks` on stale-base PRs are
  the first candidates.
- **#949** — related finding from the same review pass: `add-default-resources`
  (mutate, `+(memory)`) shadows `require-resource-limits` (validate) at
  admission, so the latter cannot block a Pod on memory; neither policy reaches
  `initContainers`.

## Lessons

- **A gate that cannot fail correctly is not a gate.** Same rule as "a probe
  that cannot fail correctly is not evidence": before trusting a green check,
  confirm it can produce a red one. Assert on the check's *work product*, not
  its exit code.
- **Adding tests next to the thing under test can break the thing under test.**
  A test harness is a change to the build, and it needs the same "what else
  reads this directory?" question as any other change.
- **Fixing one caller is not fixing the bug.** The first pass fixed the policy
  loader and shipped a "generic disarm" that did not cover the sibling reader
  ten lines above it, in the same step. When a shared assumption about a path is
  wrong, grep for every consumer of that path before calling it prevented.
- **A glob in `case` is not a glob in the shell.** `*` matches `/` in a `case`
  pattern, so `a/*/*/b/*.yaml` silently selects arbitrarily deep paths. Any
  path-shaped `case` pattern in this repo's CI should be read as "…and anything
  nested below".
- **The bug was found by reading a tool's output for what it did not say.** The
  absent "Applying N policy rule(s)" line was the whole signal. Empty output
  from a step that is supposed to report is a finding, not a pass.
