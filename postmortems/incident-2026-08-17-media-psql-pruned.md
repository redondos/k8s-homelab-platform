# Incident: ArgoCD Pruned the media/psql Database, and a Calico Bug Blocked the Restore (2026-08-17)

## Summary

Moving the `media/psql` CNPG Cluster between two ArgoCD Applications caused the
*old* Application to prune it, even though ownership had already transferred.
CNPG deleted the instance pod and its PVC, and because the PV's
`reclaimPolicy` was `Delete`, the data volume was reclaimed. The database behind
the whole `*arr` stack was destroyed.

The barman archive was intact, so this should have been a ~10 minute restore.
Instead it took roughly two hours, because the restore job could not reach MinIO:
Calico/Felix was programming the `minio-allow` policy's `media` rule against an
ipset belonging to a *different* namespace, so media was silently denied while
every manifest read as allowed. The `onecli` rule was mis-programmed too, but
with a narrower effect — see [Corrections](#corrections), which records a claim
this document originally got wrong.

Final data loss: **~35 seconds** of writes.

## Impact

- **Scope**: `media` namespace — the Postgres serving radarr, sonarr, bazarr,
  prowlarr, readarr and seerr
- **Duration**: 20:47Z destruction → 22:10Z instance Ready → 22:13Z first new
  base backup. ~1h23m of `*arr` downtime
- **Data loss**: ~35 seconds. The newest surviving row is `20:47:07Z`; Postgres
  shut down cleanly at `20:47:42Z`
- **Collateral (recovered, no loss)**: a `kubectl -n media delete pvc --all` during
  cleanup marked all 23 media PVCs for deletion; they survived only because
  running pods held the pvc-protection finalizer
- **Latent, still-standing hazard**: the same defect left the `onecli` rule
  pointing at an ipset containing only that namespace's long-lived psql pod, so
  **newly created pods there were denied**. CNPG runs every backup and restore in
  a fresh pod, so scheduled backups can fail while the database itself archives
  normally. `onecli`'s archiving was *not* broken (see Corrections)
- **Not affected**: all other CNPG clusters kept archiving normally throughout
  (`buzz` archived at 21:47Z, `tools` at 21:50Z, mid-incident)

## Timeline

| Time (UTC) | Event |
|---|---|
| 2026-08-14 | `onecli-psql` created. A `minio-allow` ingress rule for the namespace was added the same day. Whether that namespace suffered an archiving stall is **unverifiable** — CNPG metrics were not scraped until 2026-08-15 00:59Z |
| 2026-08-17 ~20:20 | PR #910 (phase 1) adds `argocd/media/psql/resources/` — add-only. Verified live objects' `argocd.argoproj.io/tracking-id` flipped `media-media-resources` → `media-psql-resources` |
| 20:43:54 | PR #911 (phase 2) merged, removing the duplicate manifests from `argocd/media/media/resources/` |
| ~20:46 | `media-media-resources` syncs and **prunes Cluster/psql** despite the tracking-id having flipped |
| 20:47:42 | Postgres container exits cleanly (exit 0); final WAL segments archived |
| 20:47:45 | Pod `deletionTimestamp` set; CNPG deletes the PVC; PV `reclaimPolicy: Delete` reclaims the volume |
| ~20:54 | ArgoCD re-applies the git manifest (still `bootstrap.initdb`) → CNPG creates a **brand-new empty cluster** archiving a fresh timeline into the *same* destinationPath |
| 21:06:17 | PR #912 merged: recovery manifest (`bootstrap.recovery` + `externalClusters` from `serverName: psql`, new backups to `serverName: psql-v2`) |
| 21:20–21:35 | Recovery job fails repeatedly: `barman-cloud-check-wal-archive` → `Connect timeout on endpoint URL http://minio.minio.svc.cluster.local:9000` |
| ~21:36 | **Misdiagnosis**: health probes run *inside* the MinIO pod appear to fail. The image has no `wget`/`grep`, so these were false negatives. MinIO restarted twice for nothing, interrupting a recovery attempt |
| 21:47–21:50 | `buzz` and `tools` archive successfully → proves MinIO is healthy and that **media is uniquely blocked** |
| ~21:55 | Temporary Calico ingress allow by CIDR restores media → MinIO (`http=200`, 0.6 ms), confirming a policy-layer block |
| 22:00:41 | Recovery job had exhausted `backoffLimit: 6`; Cluster deleted and re-created to force a new job |
| 22:10:40 | `psql-1` Ready. All 13 databases and 7 roles restored |
| 22:13:48 | First base backup into `psql-v2`; `firstRecoverabilityPoint` established |
| 22:15–22:28 | Root cause isolated: mapped every ipset in chain `cali-pi-default/minio-allow` back to its members' namespaces |
| 22:23:38 | A probe pod in `onecli` reaches MinIO for the first time. Its psql pod had been archiving normally all along; only *new* pods there were denied |
| 22:30:42 | media WAL archiving verified working through the git-tracked fix |
| 22:34:09 | PR #914 merged (`minio-allow-supplement`); issue #915 filed for the Calico defect |

## Root Cause

### 1. ArgoCD pruned a resource whose ownership had already transferred

The two-phase move was deliberately designed to be safe: phase 1 adds the
manifests to the new Application, phase 2 removes them from the old one. The
tracking-id annotation was verified to have flipped to `media-psql-resources`
between the phases. **That was not sufficient.** When `media-media-resources`
synced after phase 2, it pruned `Cluster/psql` anyway.

Two independent safeguards were missing on the object itself:

- no `argocd.argoproj.io/sync-options: Delete=false,Prune=false`
- `persistentVolumeReclaimPolicy: Delete` on the PV, which converted a
  control-plane mistake into permanent data loss

### 2. Calico/Felix programmed `minio-allow` against the wrong ipsets

`minio-allow` (order 100) grants 13 namespaces access to MinIO's S3 API on
:9000. All 13 rules were present and correctly shaped in both the CRD and the
iptables chain. But resolving each rule's `--match-set cali40s:<hash>` back to
the namespaces its member IPs actually belong to showed:

| CRD rule | ipset actually contains | Effect |
|---|---|---|
| `== 'media'` | velero pods | **every media pod denied** |
| `== 'onecli'` | only that namespace's long-lived psql pod | **new onecli pods denied**; the psql pod itself unaffected |
| `== 'minio'` | a pihole pod | harmless — pod-to-self hairpin is not policy-evaluated |

The other ten (ingress, velero, ai, buzz, tools, home-assistant, openclaw\*,
agent-d, midas, observability) mapped correctly, which is why the failure
looked inexplicable.

The `onecli` row is the more insidious shape, and worth internalising: a stale
ipset that still contains a long-lived pod's IP lets that pod work forever while
**every new pod in the namespace is denied**. CNPG runs backups and restores in
fresh pods, so this presents as "the database is fine but its scheduled backup
failed" — and it is precisely how the media restore Job died six times.

This is deterministic and content-dependent, not stale state. All of the
following reproduce the identical wrong mapping:

- `kubectl rollout restart ds/calico-node`
- delete and re-apply `minio-allow`
- re-create it under a different name

Whereas the **same selector in a small separate policy maps correctly** — which
is the basis of the workaround. Tracked in issue #915.

## Fix Applied

```bash
# 1. Restore, once MinIO was reachable from media.
#    (Cluster had to be recreated: CNPG will not retry past backoffLimit 6.)
kubectl -n media delete cluster psql
kubectl apply -f argocd/media/psql/resources/psql.yaml   # bootstrap.recovery

# 2. First base backup into the NEW lineage, so the restored cluster is
#    independently recoverable and can never overwrite its own source archive.
kubectl create -f - <<'Y'
apiVersion: postgresql.cnpg.io/v1
kind: Backup
metadata: {generateName: psql-postrestore-, namespace: media}
spec: {method: barmanObjectStore, cluster: {name: psql}}
Y

# 3. Calico workaround (PR #914): minio-allow-supplement, order 30, three rules.
#    See argocd/minio/minio/resources/global-network-policy.yaml

# 4. Protect every CNPG data volume (all six were reclaimPolicy: Delete,
#    including the freshly restored media volume).
kubectl patch pv <vol> -p '{"spec":{"persistentVolumeReclaimPolicy":"Retain"}}'

# 5. Add Delete=false,Prune=false to the other five CNPG Clusters in git.
```

The recovery manifest deliberately keeps `bootstrap.recovery` and
`externalClusters` in git: CNPG only reads them at creation, and they document
how this instance came to exist.

## Why It Wasn't Caught Earlier

- **The prune was invisible in review.** Phase 2 was a pure deletion of files
  that were verified duplicates, and the tracking-id had already moved. Nothing
  in the diff hinted that the old Application would still prune.
- **No CNPG Cluster carried `Prune=false`.** ArgoCD was free to delete any
  database in the estate; only `media/psql` has the annotation now (5 more added
  in this change).
- **PVs were provisioned `Delete`.** 57 of 92 PVs at the time of the incident,
  including all six CNPG database volumes. `argocd/storage/update-pv-reclaim-policy.sh`
  exists to fix this but is interactive and had not kept up with newly
  provisioned volumes.
- **The Calico defect is silent by construction.** The CRD, `kubectl get`, and
  even the iptables chain all look correct; only ipset *membership* is wrong.
  Worse, when the stale ipset still contains a long-lived pod, the workload keeps
  working and only new pods fail — so the symptom surfaces as an unrelated Job
  failure.
- **Detection was not actually the gap here; diagnosis was.** `KubeJobFailed`
  fired for the failing recovery Jobs. What no signal said was *why*, and the
  first two hypotheses (MinIO wedged, then stale Calico state) were both wrong.
- **MinIO had no monitoring until earlier the same day** (#889), and its image
  has no `wget`/`grep`, so ad-hoc in-pod probes return false negatives — which
  produced a confident but wrong "MinIO is wedged" conclusion mid-incident.

## Corrections

Recorded because this document asserted things that later evidence refuted. Both
errors were mine, and both were made *after* the incident was over, while
writing it up.

**1. "onecli WAL archiving stalled tonight, 96 failed archives, resumed when the
policy landed" — WRONG.** I read `cnpg_pg_stat_archiver_failed_count = 96` as an
active outage. It is a *cumulative lifetime* counter. Queried over the incident
window it shows `archived_count` climbing steadily (~12/hour, 628 → 664) and
`failed_count` moving 95 → 96 — a single failure all evening. onecli's archiving
was never broken. What *was* real: a newly created pod in that namespace could
not reach MinIO, which is the narrower and more insidious effect now described in
Root Cause.

This claim reached a merged PR (#914), a policy comment, and issue #915 before
being caught. All three have been corrected.

**2. "The 2026-08-14 onecli stall was caused by this defect" — UNVERIFIABLE, and
I stated it as fact.** CNPG metrics were not scraped until 2026-08-15 00:59Z, so
there is no data for 08-14 either way. The claim was inherited from an earlier
note and repeated without checking.

**3. A near-miss worth recording: `seconds_since_last_archival` looks like a
breakage signal and is not one.** While looking for further victims I found
`ai` at 11.9h and `home-assistant` at 23.9h since last archival and briefly
believed two more databases were broken. `archive_timeout: 5min` only forces a
WAL switch when something was actually written, so an idle database is
indistinguishable from a broken one by that metric. The decisive check is the
pending-segment backlog:

```bash
kubectl -n <ns> exec <cluster>-1 -c postgres -- \
  sh -c 'ls /var/lib/postgresql/data/pgdata/pg_wal/archive_status/ | grep -c "\.ready$"'
# 0 = nothing pending; the cluster is idle, not broken
```

Both were at 0 pending with `last_archived_wal` exactly one segment behind
current — the normal healthy steady state. **Do not build an alert on
`seconds_since_last_archival`**; on this estate it would be permanent wallpaper
for every low-traffic database.

**4. The existing `CNPGWALArchivingStuck` rule is weaker than it looks.** Its
expression compares `last_failed_time > last_archived_time`, which is only true
while the *most recent* attempt was a failure. Measured over 24h it was true for
3 samples on `tools` and 1 on `buzz`, and never for onecli despite real
failures. Background failure rates on this estate are 3–9 per 30 min per cluster
(MinIO's NFS drive stalls, #890), so any threshold-on-rate alert must sit above
that. A candidate replacement — failures rising while `archived_count` is flat —
was tested against tonight's data and *also* would not have fired, so it was not
shipped. Left open deliberately rather than shipping an untested rule.

## Verification

```bash
# Database restored and healthy
kubectl -n media get cluster psql -o jsonpath='{.status.phase}{"\n"}'
# Expected: Cluster in healthy state

kubectl -n media exec psql-1 -c postgres -- psql -U postgres -c "\l"
# Expected: 13 databases (sonarr-main, radarr-main, bazarr, seerr, ...)

# Independently recoverable on the new lineage
kubectl -n media get cluster psql \
  -o jsonpath='{.status.lastSuccessfulBackup} {.status.firstRecoverabilityPoint}{"\n"}'

# WAL archiving works and is not accumulating failures
kubectl -n media exec psql-1 -c postgres -- psql -U postgres -t -A -F'|' \
  -c "select archived_count, last_archived_time, failed_count from pg_stat_archiver"

# MinIO reachable from an allowed namespace (do NOT trust the policy text)
kubectl -n media run minio-reach --image=curlimages/curl:8.11.1 --restart=Never -- \
  curl -sS -m 10 -o /dev/null -w '%{http_code}\n' \
  http://minio.minio.svc.cluster.local:9000/minio/health/live
# Expected: 200

# Every CNPG data volume is protected
kubectl get pvc -A -l cnpg.io/cluster \
  -o custom-columns=NS:.metadata.namespace,PVC:.metadata.name,VOL:.spec.volumeName --no-headers |
  while read -r ns pvc vol; do
    printf '%-16s %-24s %s\n' "$ns" "$pvc" \
      "$(kubectl get pv "$vol" -o jsonpath='{.spec.persistentVolumeReclaimPolicy}')"
  done
# Expected: Retain for all six
```

## Prevention

Done in this change:

- [x] `Delete=false,Prune=false` on all six CNPG Clusters (was only `media/psql`)
- [x] All six CNPG data volumes patched to `reclaimPolicy: Retain` — including
      the freshly restored media volume, which was provisioned `Delete` and so
      made this incident immediately repeatable
- [x] `minio-allow-supplement` workaround for the Calico defect (#914), with a
      comment warning that its three rules must not be reordered or extended
      without re-verifying reachability
- [x] Calico defect filed with full evidence (#915)

Open:

- [ ] **Probe reachability from a fresh pod, and do not infer it from policy
      text.** The demonstrated hazard is that a stale ipset keeps long-lived pods
      working while denying new ones, and CNPG runs every backup and restore in a
      new pod. A probe that reuses an existing pod would have passed while the
      restore Job was failing. Probe per namespace, from a pod created for the
      purpose, and alert on that (#915)
- [ ] **Make the CNPG archiving alert actually sensitive.** See Corrections item
      4: the shipped expression only catches "the most recent attempt failed",
      and a candidate replacement failed retrospective validation. Needs a rule
      derived from measured behaviour — background failures run 3–9 per 30 min
      per cluster — and validated against the incident window before shipping
- [ ] Audit the remaining ~51 `Delete`-policy PVs, and decide whether the
      `microk8s-hostpath` / `nfs` StorageClasses should default to `Retain` so
      new volumes are born protected (StorageClass `reclaimPolicy` is immutable —
      this means recreating the class, and both are addon/provisioner-managed)
- [ ] Never move a stateful resource between Applications again without first
      adding `Delete=false,Prune=false` **and** confirming the PV is `Retain`.
      Tracking-id verification alone is not a safeguard
- [ ] Upgrade Calico and re-verify the ipset mapping, then retire the supplement
      (#915). The node also logs `felix/vxlan_mgr.go 717: Failed to set vxlan
      tunnel device MTU error=invalid argument` every 10s
- [ ] Consider a guard that refuses `kubectl delete pvc --all` style
      namespace-wide deletions; the pvc-protection finalizer was the only thing
      that saved 23 unrelated volumes

## Related

- Issue #915 — Calico programs `minio-allow` rules against the wrong ipset
- Issue #909 — CNPG 1.29 removes in-tree `barmanObjectStore`; operator is 1.27.1
  and all six clusters depend on it, so an operator bump breaks every backup path
- Issue #890 — MinIO's backup substrate is on NFS and drops its only drive ~84x/day
- PRs #904, #905 — the same day: retention had never been enforced since March
  (trailing slash in `destinationPath` broke `barman-cloud-backup-delete`), and
  WAL was being stored uncompressed
- [docs/operations/velero-backup.md](velero-backup.md) — estate backup and DR
- [docs/operations/bare-metal-recovery.md](bare-metal-recovery.md) — RTO/RPO per tier
- [docs/services/media.md](../services/media.md) — the `*arr` stack this database serves
