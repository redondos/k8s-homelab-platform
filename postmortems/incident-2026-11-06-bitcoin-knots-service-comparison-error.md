# Incident 2026-11-06: bitcoin-knots Service change could not be compared

**Severity:** near miss. One Application had no working GitOps comparison for
about 17 minutes. The workload runs 0 replicas, so nothing served traffic, and
no data was involved.
**Status:** resolved by hand; follow-up PR removes the ineffective sync option.

## Summary

#1850 (fixes #1724) changed the `bitcoin-knots` Service from a LoadBalancer,
pending for 310 days, to ClusterIP. The cosmicrocks/bitcoin chart renders
ClusterIP as headless (`clusterIP: None`). `spec.clusterIP` is immutable, so the
live Service (`10.152.183.181`) could not be updated in place.

The pre-merge server-side dry run showed exactly this error. To get past it, I
(the agent that wrote #1850) added
`argocd.argoproj.io/sync-options: Force=true,Replace=true` to the Service,
assuming Argo would delete and recreate it. That assumption was wrong for this
Application:

1. `apps-from-helm` Applications use `ServerSideApply=true`, so Argo computes
   the **diff** by dry-run-applying the desired object. That dry run fails on
   the immutable field before any sync option is consulted. `Replace`/`Force`
   only change how a **sync** applies resources, and with no diff there is no
   auto-sync.
2. Worse, the Application first reported `Synced` against the merge revision
   with the old LoadBalancer still live, from a stale comparison (the #937
   shape). Only a hard refresh surfaced the real state: `Unknown`, with a
   `ComparisonError`.

## Impact

- `bitcoin-knots` (0 replicas) had no working comparison or self-heal for
  16:14:46Z-16:31:53Z. No pods, no traffic, no data affected. The bitcoin PVC
  list was identical before and after (`kubectl -n bitcoin get pvc -o name`).
- Not affected: `bitcoin-core`, its P2P LoadBalancer `192.0.2.157`, and every
  other Application.
- The live Service object was deleted and recreated (new UID). A Service holds
  no state.

## Timeline (UTC)

| Time | Event | Evidence |
|---|---|---|
| 2026-11-06 ~15:55 | #1850 opened. Server-side dry run of an in-place apply fails with `spec.clusterIPs[0]: Invalid value: ["None"]: may not change once set`; annotation added | PR body |
| 16:14:46 | #1850 merged (`bc101299`) | `gh pr view 1850 --json mergedAt` |
| 16:29:18 | Application reconciled at `bc101299`, `Synced`, live Service still `LoadBalancer` | `.status.sync.revisions`, `.status.reconciledAt`, `kubectl get svc` |
| 16:30:19 | Noticed: Service unchanged 15 min after merge. My first watch read `.status.sync.revision`, which is empty on a multi-source app, so it could never fire | agent watch output |
| 16:31:20 | Hard refresh (`argocd.argoproj.io/refresh=hard` on the Application) -> sync `Unknown`, `ComparisonError: ... serverSideDiff error ... may not change once set` | `.status.conditions` |
| ~16:31:45 | `kubectl -n bitcoin delete service bitcoin-knots` (by name) | command log |
| 16:31:52-53 | Automated sync: `service/bitcoin-knots created`, `ClusterIP None`; Application `Synced`/`Healthy`, no conditions | `.status.operationState`, Service `creationTimestamp` |

## Root cause

At the enforcing layer: Argo CD's server-side diff runs a server-side dry-run
apply of each desired object. For a change to an immutable field, that dry run
is rejected, the comparison fails, and automated sync never starts. The
`Replace=true`/`Force=true` per-resource sync option declares behaviour of the
sync step only, which never runs.

## Fix

```bash
export KUBECONFIG=$HOME/.kube/config.microk8s
kubectl -n bitcoin delete service bitcoin-knots          # by name; Argo recreates it
kubectl -n argocd annotate application bitcoin-knots argocd.argoproj.io/refresh=normal --overwrite
```

Follow-up PR: removes the ineffective annotation from
`argocd/bitcoin/bitcoin-knots/values/microk8s.yaml` and corrects the comment
and `docs/services/bitcoin.md`.

## Why it was missed

- The pre-merge dry run reported the right error, and I treated a sync option
  as the answer without checking the comparison path. I never tested the
  combination of server-side diff and Replace.
- The stale `Synced` status looked like success. I first watched the wrong
  status field (`.status.sync.revision` instead of `.status.sync.revisions[]`
  on a multi-source app), so the watch was a probe that could not fire.

## Verification

```bash
export KUBECONFIG=$HOME/.kube/config.microk8s
kubectl -n bitcoin get svc bitcoin-knots                 # ClusterIP None
kubectl -n argocd get application bitcoin-knots \
  -o jsonpath='{.status.sync.status} {.status.health.status} [{.status.conditions}]{"\n"}'
# expect: Synced Healthy []
```

## Prevention

- **Landed:** this write-up; the comment in the values file and the service doc
  now say that an immutable-field change under server-side diff needs a manual
  delete, and that Replace does not help.
- **Landed:** comment on #1245 correcting its "path 2" (`Replace=true,Force=true`
  on the `batch` PriorityClass). `apps-resources` also uses server-side diff, so
  that path would hit the same ComparisonError.
- **Landed:** runbook note in `docs/infrastructure/argocd.md` (Chart gotchas).
- **Open:** none. The general detection gap (an Application reporting Synced
  against a stale comparison) is #937.
