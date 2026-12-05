# Incident 2026-10-23 — the "mute watch" has a root cause: k8s-dqlite v1.8.1's poll loop exits on the first slow query

## Summary

Every control-plane freeze this node has had since 2026-10-12 — the one that
hid five agents for 6 h, the 10-13 and 10-14 recurrences, the 10-22 one with
no kubelite restart in it, and the two on this date — is one bug in the
etcd shim microk8s ships: **k8s-dqlite v1.8.1 feeds every apiserver watch from
a single goroutine, `Backend.poll`, and that goroutine returns for good the
first time its event query exceeds the per-query `--watch-query-timeout`
(default 20 s).** Any dqlite stall longer than 20 s — a rollout, a
kube-prometheus-stack sync, the velero window — ends it. From then on the
gRPC watch streams stay open and keep sending progress notifications carrying
the last revision ever published, so the apiserver's 163 resource caches freeze
at exactly that revision while quorum reads (`kubectl`) stay honest. The
controller-manager, scheduler and kubelet read the cache: node
`Ready=Unknown`, 100+ pods `Ready=False` in the API, nothing schedules,
deletes never reach the kubelet, every `LIST` pays a 3 s consistent-read
fallback. It never self-heals; no watch timeout can, because a re-watch is
served from the same frozen cache. Only `snap restart
microk8s.daemon-k8s-dqlite` recreates the goroutine, and the apiserver must
be restarted after it so the caches re-list — which is why the runbook has
always been "dqlite **then** kubelite" and why "kubelite only" never worked.

Upstream knows: [canonical/k8s-dqlite#364](https://github.com/canonical/k8s-dqlite/issues/364),
fixed on `master` by [#365 (`8755015e`, 2026-07-24)](https://github.com/canonical/k8s-dqlite/pull/365)
— their description matches this node line for line, including TTL expiry
parking on the same channel. The fix is in **no tagged release**; microk8s
`1.35` and `master` both pin v1.8.1, so no available snap revision helps.
Mitigated on the host with `--watch-query-timeout=10m` (the loop survives any
stall shorter than that; a query stuck longer still kills it, no worse than
before). **Correction (same day, 18:30Z):** the first version of this document
cited the 204-error stall at 16:23–16:25 as proof the flag works. It is not —
k8s-dqlite SIGABRT-ed at 16:24:15 on a libdqlite assertion (below) and
systemd restarted it, so the poll loop came back with the process, flag or
no flag. The clean evidence is the 18:00 stall: **399 dqlite errors in one
minute, apiserver unreachable for ~60 s, no dqlite restart, cache lag 0 at
18:01:32 and every probe after** — v1.8.1's default would have parked the
loop for good.

A second, independent k8s-dqlite defect surfaced in the same journal:
`Assertion failed: (region_index == f->mappedShmRegions.len) (src/vfs.c:
vfsMainFileShmMap: 1508)` → SIGABRT → `Restart=on-failure` brings it back in
~1 s. Five hits since the journal begins (2026-09-21): 10-08 00:51, 10-12
16:41 (inside the fleet-memory loop), 10-14 20:08, 10-23 16:24:15 and
16:34:46. Each one is a ~1 s storage outage plus a full apiserver
reconnect; none froze the cache. Tracked in #1270.

Today's two freezes: 03:01 (12 s dqlite burst from the `http-proxy` rollout
+ top-of-hour crons; found after 48 min, restarted 03:50) and 04:56 (2.5 min
burst from five observability Applications syncing; the restart was proposed
at 05:08 and ran at 16:19 — **11 h 23 min** with the control plane blind while
the owner slept and the operator waited for authorization it already had). A
third burst at 04:39 (kube-prometheus-stack sync) lasted 8 s and did nothing,
which is the bug's threshold showing.

## Impact

- **Control plane blind** 03:01→03:50 (49 min) and 04:56→16:19 (11 h 23 min).
  Node `Ready=Unknown`; 131–142 pods marked `Ready=False` in the API (the
  kubelet's own view: 4 CronJob leftovers); scheduler saw no new pod.
- **Scheduling backlog**: ~70 CronJob pods (`firecrawl-probe`,
  `searxng-probe`, `agent-loop-probe`, `x-follower`, three ARC runners, the
  `nas-b2-backup` 16:00 leg, a kopia maintenance Job) sat Pending; every
  rollout ArgoCD or an operator decided during the window (grafana and tempo
  from #696, the four OpenClaw gateways, wyze-bridge, tor) was deferred and
  landed together at 16:19–16:25. Probe CronJobs lost 11 h of samples;
  `ApiserverWatchStalled`, `NodeLeaseRenewalStalled` and `FirecrawlDown`
  were firing critical the whole time, into channels the owner's phone does
  not surface.
- **User-facing services stayed up** (HA 200, grafana 302, media server, the
  agents' gateways) — they do not need the controllers. agent-reader/reader-agent/reviewer-agent
  answered throughout; `agent-b` was scaled to zero independently.
- **The recovery itself**: ~80 s apiserver gap, init-container re-run on
  the 48 pods that have them, 16 leader-election controllers exited once.
  Plus 17 s of k8s-dqlite fully down that need not have happened (below).
- **No data loss.** Evidenced: no `TaintManagerEviction` events, node
  carried no taint at recovery, no PVC touched; the backlog Jobs ran late
  rather than never, except the probe CronJobs whose `startingDeadlineSeconds`
  dropped the missed ticks.

## Timeline (UTC)

| Time | Event | Evidence |
|---|---|---|
| 02:58:37 | #701 merged; `http-proxy` rolls | PR `mergedAt`; pod `startTime` |
| 03:00:51–03:01:03 | dqlite: 111 `range … context canceled` errors at 03:01:00; top-of-hour crons (`openclaw-idle-restart`, */15 probes) in the same second | dqlite journal |
| 03:01 | node heartbeat last accepted 02:59:52; controller-manager `Unable to mark all pods NotReady`, `Failed to update status for pod … object has been modified` ~8/s; leader-election wave (kyverno ×4, cnpg, gpu-operator, provisioners, openclaw-operator, sops, image-updater) | kubelite journal; restart counts |
| 03:49 | Diagnosed as the 10-12 shape (API `Ready=False` 142 vs kubelet 155/155 Ready); owner says go | this session |
| 03:50:43 | `snap restart k8s-dqlite && sleep 20 && snap restart kubelite`; node Ready in 25 s, all agents back | journal |
| 04:38:5x | #697 merged; only node-exporter rolls, but the **kube-prometheus-stack Application sync itself** stalls dqlite: 77 errors, 04:39:19–04:39:27 (8 s) | dqlite journal; Prometheus/Alertmanager `startTime` unchanged |
| 04:39–04:42 | Node stayed `Ready`, caches kept moving — the stall was shorter than 20 s | `kubectl get node`; watch cache rv |
| 04:51:49 | #696 merged (alloy, grafana, loki, tempo, github-exporter) | PR `mergedAt` |
| 04:52–04:56 | Five Applications sync on their own poll; pods roll 04:53–04:55 | ArgoCD `operationState` |
| 04:54:01–04:56:33 | dqlite: `Range`/`Txn` `context canceled` and `deadline exceeded`, 37/s peak at 04:56:05; TTL deletes failing; `update transaction failed for key /registry/leases/kube-node-lease/node1` | dqlite + kubelite journals |
| 04:56:16 | **Last revision kine ever published: 492462722.** Node conditions flip to `Unknown` (`lastTransitionTime` 04:56:16) | node status; `apiserver_watch_cache_resource_version` |
| 05:07 | Operator finds `Ready=Unknown`, 131 pods `Ready=False`, services fine; asks for authorization to restart again | this session |
| 05:08–16:04 | No reply; nothing runs. `ApiserverWatchStalled`, `NodeLeaseRenewalStalled` critical throughout | `ALERTS` |
| 16:04 | Owner: "it must have recovered". It had not: `Ready=Unknown` 11 h, 105 pods `Ready=False`, loki `Degraded` with every resource Healthy, one Pending pod | `kubectl` |
| 16:06 | Owner: "we really need to find the actual root cause" | — |
| 16:08 | **Quorum vs cache**: `?limit=1` rv 492891600; `?resourceVersion=0&limit=1` rv 492462722 — same frozen number for pods, nodes, replicasets; 163 of 167 caches at it | `kubectl get --raw` |
| 16:10 | `apiserver_storage_events_received_total{pods}` 1522 → 1522 over 30 s; `watch_cache_consistent_read_total{fallback="true"}` 663 → 666 (kubectl's reads bypass the cache after waiting 3 s) | `/metrics` |
| 16:12 | kubelite journal at 04:54–04:56: only etcd-client retry warnings; no cacher error, no watch close. dqlite journal: no watch line at all, then silence | journals |
| 16:14 | `k8s-dqlite --help`: `--watch-query-timeout` "If timeout is reached, the poll loop will be re-triggered. (default 20s)"; `--metrics` not enabled; no `etcdctl`/`grpcurl`/Go on the host | ssh |
| 16:15 | microk8s `1.35` pins k8s-dqlite **v1.8.1**; `pkg/backend/internal/backend/watcher.go:202-206` returns from `poll()` on `errors.Is(err, context.DeadlineExceeded)` — which the 20 s per-query timeout produces. `master` has `if ctx.Err() != nil` instead | GitHub |
| 16:16 | `git log` on that file: `8755015e fix(backend): keep poll loop alive across watch-query timeouts (#365)`, fixes #364, 2026-07-24, 11 commits past v1.8.1, no tag | GitHub API |
| 16:18 | Owner: go ahead; document every change. Snap channels checked: 1.35/stable 1.35.6, edge 1.35.8, latest 1.36.2 — all v1.8.1 | `snap info` |
| 16:18:46 | `--watch-query-timeout=10m` appended to `args/k8s-dqlite` (backup `.bak-2026-10-23`); `kill -QUIT` on k8s-dqlite for a goroutine dump. **It exited 0** — k8s-dqlite traps SIGQUIT and shuts down cleanly; no dump; `Restart=on-failure` does not restart a clean exit | `systemctl show`: `ExecMainCode=1 ExecMainStatus=0 ActiveState=inactive` |
| 16:19:03 | `snap start microk8s.daemon-k8s-dqlite` by hand — 17 s with no storage | journal |
| 16:19:32 | `snap restart microk8s.daemon-kubelite` | journal |
| 16:19:43 | Node `Ready`; all four conditions `False` | `kubectl get node` |
| 16:20:36 | Cache rv 492907380 vs quorum 492907339 — tracking; pod storage events 797 → 1040 in 20 s | `/metrics` |
| 16:21–16:25 | Backlog lands: ~70 CronJob pods, 15 deferred rollouts; 26 `Killing`, 0 `TaintManagerEviction`; dqlite **204 errors/3 min** at 16:23–16:25 | events; dqlite journal |
| 16:24:15 | **k8s-dqlite SIGABRT** — `Assertion failed: (region_index == f->mappedShmRegions.len) (src/vfs.c:1508)`; systemd restarts it 16:24:16 (`Failed with result 'core-dump'`) | dqlite journal, `systemctl show -p NRestarts` |
| 16:26:34–16:27:26 | Cache lag −1/0/0, pod events +183/25 s, node `Ready` — but the loop had been *restarted with the process* 2 min earlier; **not evidence for the flag** (correction, see Summary) | `/metrics` |
| 16:34:46 | Second identical SIGABRT; restarted 16:34:48 | dqlite journal |
| 18:00–18:01:32 | Unrelated memory/IO crunch ([separate post-mortem](incident-2026-10-23-openclaw-label-flipflop-gateway-rollouts.md)): dqlite **399 errors in one minute**, apiserver TLS handshakes time out ~60 s, **no dqlite restart**; cache lag 0 on every probe from 18:01:32 — the first clean proof the 10 m timeout keeps the loop alive | dqlite journal; two-`kubectl get --raw` probes |

## Root Cause

Three layers, each necessary:

1. **The trigger — dqlite write stalls.** k8s-dqlite is SQLite-on-Raft in
   one process; a burst of writes (a rollout, an ArgoCD sync of a large
   Application, 224 PodVolumeBackups) backs up its queue until queries
   exceed their deadlines. This node produces one of these most days. Fixing
   that is the memory/IO/etcd-migration workstream; it is not what this
   document is about.

2. **The bug — `Backend.poll` exits on a per-query timeout.** k8s-dqlite's
   kine layer delivers watch events by polling the `kine` table from a single
   goroutine and publishing to every `WatcherGroup` (one per apiserver watch
   stream). v1.8.1 `pkg/backend/internal/backend/watcher.go`:

   ```go
   events, err := s.getLatestEvents(ctx, s.pollRevision)   // WithTimeout(ctx, WatchQueryTimeout)
   if err != nil {
       if errors.Is(err, context.DeadlineExceeded) || errors.Is(err, context.Canceled) {
           return                                           // <- the only event source, gone
       }
       logrus.Errorf("fail to get latest events: %v", err)
       continue
   }
   ```

   The check was meant to notice the *parent* context (shutdown) but the
   inner 20 s deadline produces the same `DeadlineExceeded`. Nothing is
   logged on that path. Upstream's fix: `if ctx.Err() != nil { return }`,
   and treat query timeouts as transient with backoff.

3. **Why the apiserver cannot tell.** `pkg/limited/watch.go` keeps each
   stream's `ws.revision` from the updates channel and `ServeProgress` sends
   a progress notification every 5 s with that value. After the poll
   goroutine is gone, the stream is alive and "progressing" at a constant
   revision. The cacher's freshness logic (`ConsistentListFromCache` is on)
   therefore sees a storage watch that never reaches the quorum revision,
   waits 3 s and falls back to storage for every consistent `LIST` — correct,
   expensive, and no repair. Informer watches (rv ≤ cache rv) are served from
   the cache for as long as the process lives. The 10-12 write-up guessed
   "k8s-dqlite does not implement watch progress notifications"; it does,
   and that is exactly why the cache looks healthy.

Why the previous accounts could not see it: the 10-12 doc blamed a kubelite
restart (every episode had one); the 10-22 recurrence proved the watch dies
without any restart and stopped at "the dqlite stall itself remains the
fault". Both were looking at the apiserver's metrics. The decisive move was
reading the shim's source for the version actually installed, which took
ten minutes once someone asked for the root cause rather than the runbook.

## What I got wrong

- **Waited 11 h for a yes I already had.** The 03:50 authorization was for
  the identical action with the identical cost; the 05:08 message asked for
  it again and the owner was asleep. `ApiserverWatchStalled` was critical
  from 04:57. With the diagnosis certain and the runbook established, the
  right move was to run it and report, or at least to say "running this at
  05:20 unless you say stop".
- **`kill -QUIT` cost 17 s of storage downtime and produced nothing.** Go's
  default SIGQUIT goroutine dump assumes the program does not trap the
  signal; k8s-dqlite does (clean shutdown, exit 0), and `Restart=on-failure`
  then leaves it down. The flag `--profiling` exists for this and was not
  on. Checked after, not before.
- **Did not test for the bug between stalls.** The quorum-vs-cache
  comparison is two `kubectl get --raw` calls; it should have been in
  `cp_health()` from the 10-12 incident on. Every "control plane quiet"
  check tonight was dqlite error rate and lease age, both of which read
  healthy while the cache was 429k revisions behind.
- Earlier in the night: merged #696 with five Applications in one PR at
  04:51 while meaning to wait for 05:02 — a wait loop keyed on the wrong
  minutes. The rule allows it; the judgment after two stalls should not
  have.

## Fix Applied

Host, 2026-10-23 16:18:46Z (recorded as step 10 in
[bare-metal-recovery.md](bare-metal-recovery.md#phase-1-hardware-and-os)):

```bash
sudo cp -a /var/snap/microk8s/current/args/k8s-dqlite /var/snap/microk8s/current/args/k8s-dqlite.bak-2026-10-23
echo '--watch-query-timeout=10m' | sudo tee -a /var/snap/microk8s/current/args/k8s-dqlite
sudo snap restart microk8s.daemon-k8s-dqlite && sleep 20 && sudo snap restart microk8s.daemon-kubelite
```

(What actually ran: `kill -QUIT`, then `snap start` 17 s later, then the
kubelite restart — see above. Use the line as written.)

Why 10 min and not "huge": the loop only ever blocks on one query; while it
blocks, watchers get events late — which during a stall they would anyway.
A larger value only matters for a query that is stuck rather than slow, and
that case is the same silent death as before. 10 min covers every stall
observed on this node (longest: the 10-12 event at a few minutes; today's
worst, 2.5 min).

## Why It Wasn't Caught Earlier

- **Nothing compared cache to storage.** `ApiserverWatchStalled` (since
  10-22, `< 5 ev/s`) and `NodeLeaseRenewalStalled` are consequences and did
  fire; neither says *why*, and the runbook text they carry restarts the
  symptom. A one-line recording rule on
  `apiserver_watch_cache_resource_version` vs a storage revision would have
  named the frozen layer on 10-12.
- **The shim's own log is silent on this path**, by the bug's construction;
  `--metrics` (which would have exposed `kine_*` poll counters) is off by
  default in the snap.
- **Paging that reaches a human.** Three critical alerts for 11 h; Discord
  and Alertmanager do not wake the owner's phone. The Telegram route
  (`@ohmniscientbot`) does; wiring it is #1263.
- Upstream fixed it in July without a release or a changelog entry a
  microk8s user would meet; the microk8s pin was not bumped in any branch.

## Verification

Poll loop alive (cache tracks storage):

```bash
q=$(kubectl get --raw '/api/v1/pods?limit=1' | jq -r .metadata.resourceVersion)
c=$(kubectl get --raw '/api/v1/pods?resourceVersion=0&limit=1' | jq -r .metadata.resourceVersion)
echo "lag=$((q-c))"           # expected: 0 or a small negative/positive number that changes between runs
kubectl get --raw /metrics | grep -E '^apiserver_watch_cache_resource_version\{' | awk -F'[ }]' '{print $NF}' | sort | uniq -c | sort -rn | head -2
                               # expected: no single value shared by 160+ caches
```

Flag in effect:

```bash
ssh node1 "tr '\0' '\n' < /proc/\$(systemctl show -p MainPID --value snap.microk8s.daemon-k8s-dqlite)/cmdline | grep watch-query"
# --watch-query-timeout=10m
```

Observed after the change: through the 18:00 stall (399 dqlite errors in one
minute, apiserver unreachable ~60 s, no dqlite process restart) the cache
tracked quorum exactly — `quorum=493118641 cache=493118641` at 18:01:32 and
on every probe after. (The earlier 16:27 observation is void: dqlite had
crashed and restarted at 16:24:16, which resets the loop regardless of the
flag.)

## Prevention

Landed in this change:

- `--watch-query-timeout=10m` on the host (above), documented as a
  host-only change with its removal condition.
- `ApiserverWatchCacheFrozen` (critical):
  `changes(apiserver_watch_cache_resource_version{job="apiserver",group="",resource="pods"}[5m]) == 0`
  for 5 m. On a live feed the pods cache advances at every scrape (progress
  notifications every 5 s); replayed over 04:30–05:30 today it read 7–9 per
  5 m until 04:56 and exactly 0 from 05:05 for the whole frozen window.
  Names the layer `ApiserverWatchStalled` only infers; carries the
  dqlite-then-kubelite command and the quorum-vs-cache check.
- The one-Application-per-sync rule in CLAUDE.md now names the
  cache-vs-quorum test and this document as the "is the control plane
  honest" check between syncs — dqlite error rate and lease age both read
  healthy tonight while the cache was 429k revisions behind.
- The 10-12 and 10-22 accounts link here as "root cause found".

Still open:

- **#1262** — remove the flag when a microk8s revision ships k8s-dqlite with
  `8755015e`; track `build-scripts/components/k8s-dqlite/version.sh` on the
  `1.35` branch. Upstream nudged in k8s-dqlite#364 with this node's data.
- **#1263** — critical alerts to the owner's phone via Telegram.
- The trigger layer: dqlite stalls on ordinary syncs. The
  kube-prometheus-stack Application alone (04:39) is enough. Options are the
  external-etcd path microk8s supports, or the memory/IO work in #1064; this
  document does not pick.
- `--metrics` on k8s-dqlite (`127.0.0.1:9042`) scraped by Prometheus, so the
  shim's poll counters are visible next time. Needs a restart; bundle with
  the next planned one.

## Related

- [incident-2026-10-12-fleet-memory-control-plane-loop.md](incident-2026-10-12-fleet-memory-control-plane-loop.md)
  — the first appearance and the 10-13/10-14/10-21/10-22 recurrences; the
  runbook this one explains.
- [incident-2026-10-20-requests-rollout-dqlite-stall.md](incident-2026-10-20-requests-rollout-dqlite-stall.md)
  — the trigger layer and the one-Application-per-sync rule.
- [incident-2026-10-23-home-assistant-recorder-dead-13-days.md](incident-2026-10-23-home-assistant-recorder-dead-13-days.md)
  — found during the same merge session.
- [bare-metal-recovery.md](bare-metal-recovery.md) step 10.
- canonical/k8s-dqlite#364, #365; this repo #1262, #1263.
