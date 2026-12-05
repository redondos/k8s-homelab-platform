# Incident 2026-11-06: CNPG database backups never had an off-site copy

**Severity:** near miss (a DR path was missing for every Postgres database; no
data lost, nothing was down)
**Status:** fixed by `fix(velero): send cnpg barman backups to b2`; restore
drill open (#1860)

## Summary

All six CNPG clusters (`ai/langfuse-psql`, `buzz/buzz-psql`,
`home-assistant/home-assistant-psql`, `onecli/onecli-psql`, `media/psql`,
`tools/n8n-psql`) archive base backups and WAL to MinIO,
`s3://cnpg-backups/<ns>/<cluster>`. Their PGDATA is on
`microk8s-hostpath-retain`, which velero's node-agent refuses. So the barman
store in MinIO is the only backup of every database.

None of the three off-site legs carried that store to B2:

1. **velero** excludes MinIO's data volume (`backup.velero.io/backup-volumes-excludes: export`,
   #559, 2026-06-01). That was sensible while velero *wrote into* MinIO. After
   #1152 (2026-10-20) moved velero's storage location to B2, nobody revisited it.
2. **nas-b2-backup** (#1137, 2026-10-20) reads only
   `/volume1/data/backups/microk8s`. MinIO's PV is under
   `/volume1/data/microk8s/nfs-provisioner/`.
3. **velero-b2-mirror** only ever mirrored the `velero-backups` bucket, and has
   been suspended since 2026-10-20.

The NAS itself pushes nothing to B2 (owner, 2026-11-06). Losing the NAS volume
that holds MinIO's PV would have lost every database backup. Losing the NAS
together with node1's disk would have lost the databases.

## Impact

- **No data lost.** The MinIO leg was healthy throughout: every cluster's
  `status.lastSuccessfulBackup` was within ~24 h on 2026-11-06.
- **Exposure window:** since each cluster started archiving to MinIO. The
  oldest prefixes (`ai`, `media`, `tools`) date from 2026-03-24. The cluster
  never had an off-site copy, so nothing "broke"; the path never existed.
- Not affected: everything velero backs up through fs-backup (NFS PVCs), the
  NAS backup tree, and immich. Those reach B2.

## Timeline (UTC)

| Time | Event | Evidence |
|---|---|---|
| 2026-03-24 | `cnpg-backups/{ai,media,tools}` prefixes created in MinIO | directory mtimes on the NAS |
| 2026-06-01 04:02 | #559: velero defaults to fs-backup, excludes MinIO's `export` volume | `git log -S 'backup-volumes-excludes: export'` (b838c51c6) |
| 2026-10-20 05:01 | #1137: nas-b2-backup, scoped to the NAS backups tree | `git log --diff-filter=A` (b9bfd2a1c) |
| 2026-10-20 13:01 | #1152: velero backs up directly to B2; MinIO exclusion unchanged | 9ce2d7058 |
| 2026-11-01 | #1607 opened: "CNPG barman -> MinIO -> B2?" listed as an unverified lead | issue body |
| 2026-11-06 ~21:45 | Traced read-only: 0 PodVolumeBackups for ns `minio`, MinIO's PV outside the nas-b2-backup mount | [#1607 comment](https://github.com/example/homelab/issues/1607#issuecomment-6696442773) |
| 2026-11-06 | Owner confirms the NAS has no B2 backup of its own | conversation |

## Root cause

At the enforcing layer, three separate scopes each excluded the bucket for a
local reason, and nothing checked the union:

- velero's per-pod volume exclusion (correct when MinIO was the BSL, stale after),
- nas-b2-backup's single NFS mount path,
- velero-b2-mirror's single-bucket mirror.

The docs encouraged the belief that it was covered: b2-offsite-backup.md
listed velero's B2 copy as covering "Postgres CNPG cluster data", which is
true only for NFS-backed PGDATA, and none remains.

## Fix

A new CronJob `velero/cnpg-b2-backup` (09:00 UTC, uid 1000) mounts MinIO's
PV read-only over NFS and runs
`restic backup /minio/cnpg-backups /minio/.minio.sys/buckets/cnpg-backups`
into its own repo `b2:homelab-backups:/cnpg-backups`, then forget/prune
and check. It fails fast if the PV path moved. No new credentials or network
path (the NFS mount is made by kubelet, not the pod).

Sized first, after a mistake (below): the bucket is 866 GiB / 178k files, of
which 715 GiB is `media/psql/psql/`, the frozen pre-2026-08-17 lineage the
current media cluster was recovered from (it writes `psql-v2`; barman
retention never touches the old serverName), and 4.5 GiB is `yatai-system/`
(cluster gone). Both are excluded; the live set is ~147 GiB.

**My mistake while fixing it:** the first version of the PR added the leg as
an init container inside `nas-b2-backup`, using the same repo, on per-prefix
sizes that were still arriving (~61 GiB so far). With 866 GiB that seed could
not finish in the 48 h deadline and would have blocked the NAS-tree backup
behind it for days. I caught it when the media figure landed, converted the
PR to draft and moved the leg into its own job and repo before review.

## Why it was missed

- Each leg was reviewed on its own, and each exclusion was right in its own PR.
- No inventory asked "for each database, which bytes reach B2?". #1607 asked
  it on 2026-11-01 for hostpath PVCs, which is how this was found.
- No alert or check compares the set of backup sources with what lands in B2.

## Verification

After the next 09:00 UTC run:

```bash
export KUBECONFIG=$HOME/.kube/config.microk8s
J=$(kubectl -n velero get jobs -l app.kubernetes.io/name=cnpg-b2-backup \
  --sort-by=.metadata.creationTimestamp -o name | tail -1)
kubectl -n velero logs $J | tail -20    # "snapshot <id> saved" (seed may need >1 night)
kubectl -n velero get $J -o jsonpath='{.status.succeeded}{"\n"}'   # 1
# From a pod with the job's env: the snapshot list shows the cnpg path group
RESTIC_REPOSITORY=b2:homelab-backups:/cnpg-backups restic snapshots --host cnpg-backups
```

## Prevention

- **Landed:** the `cnpg-b2-backup` CronJob, and the corrected
  b2-offsite-backup.md (workload table, "Restoring CNPG backups", the DR line
  that claimed velero restores CNPG data).
- **Open (owner decision):** whether to keep `media/psql/psql/` (715 GiB on the
  NAS, recovery source of 2026-08-17) and `yatai-system/` in MinIO. Not
  deleted, not sent off-site.
- **Open:** #1860, a restore drill from the B2 copy (an untested backup is a
  hypothesis).
- **Open:** #1607, the per-PVC inventory of which bytes reach B2, of which this
  was one line.
- **Open:** #1190, moving barman off MinIO entirely, which would retire this leg.
