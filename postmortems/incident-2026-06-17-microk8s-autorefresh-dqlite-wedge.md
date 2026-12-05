# Incident: MicroK8s snap auto-refresh wedged dqlite, node NotReady, Cloudflare "bad gateway" (2026-06-17)

## Summary

A MicroK8s **snap auto-refresh** (to revision `8978`, `v1.35.5`) restarted the
control-plane daemons on the single node `node1` at **13:55 UTC**. The
post-refresh `k8s-dqlite` datastore came up in a wedged state — kubelite's gRPC
connection to `kine.sock` kept dropping and writes failed with `database is
locked`. The kubelet could not renew its `kube-node-lease`, so the node went
**NotReady** ("Kubelet stopped posting node status") at **13:58 UTC**.

Workload pods kept running, but the degraded node stopped reprogramming
kube-proxy NAT for the ingress LoadBalancer externalIP (`192.0.2.154`). That
broke the **cloudflared pod → MetalLB VIP** hairpin, so every `*.example.com`
host that routed through the VIP (tautulli and the wildcard fallback, plus
argocd) returned **Cloudflare "bad gateway"**. `media.example.com` stayed up
because it routes to a pod IP over the overlay, not the VIP.

Discovered ~09:37 local (15:37 UTC) when `tautulli.example.com` was reported
inaccessible. Recovered at ~23:12 UTC by restarting the datastore and kubelite.

## Impact

- **Scope**: All `*.example.com` hosts routed via the MetalLB VIP
  `192.0.2.154` — tautulli + everything on the wildcard fallback, and argocd.
  Public access only; LAN access (`*.example.home`, direct VIP) was unaffected.
- **Not affected**: `media.example.com`, `grafana`, `immich`, `home-assistant`,
  and other hosts that cloudflared routes directly to an in-cluster Service DNS
  name (pod overlay path).
- **Duration**: ~13:58 UTC (node NotReady) → 23:12 UTC (node Ready). ~9h, though
  the box itself never went down (uptime 11 days).
- **Data loss**: None. dqlite recovered cleanly on restart.

## Timeline (UTC)

| Time | Event |
|------|-------|
| 13:55 | snap auto-refresh of `microk8s` → rev `8978` (`snap changes` #826). systemd stops/starts `daemon-k8s-dqlite` then `daemon-kubelite`. |
| 13:55–13:57 | dqlite restart; flood of `error in txn: ... context canceled` as the old connections tear down. |
| 13:58 | kubelet stops posting node status → node `Ready=Unknown`, `reason=NodeStatusUnknown`. |
| 14:15+ | dqlite `error in txn: ... database is locked` (`try: 500`) begins; recurs hourly through 23:00. kubelite `kine.sock` `use of closed network connection` flapping (115 errors / 10 min). |
| 15:31 | cloudflared: `Unable to reach the origin service ... dial tcp 192.0.2.154:80: i/o timeout` for `tautulli.example.com`. |
| 15:37 | Reported: `tautulli.example.com` returns Cloudflare "bad gateway". Investigation starts. |
| 23:12 | `systemctl restart snap.microk8s.daemon-k8s-dqlite` then `daemon-kubelite`. Node `Ready` within ~25s; `database is locked` → 0. |
| 23:13 | calico-node / multus / whereabouts (stuck Pending 9h) schedule and go Running. |
| 23:14 | VIP path verified: `curl -H "Host: tautulli.example.com" http://192.0.2.154/` → `HTTP 303`; cloudflared errors stop. |

## Root Cause

**MicroK8s snap auto-refresh restarted the control plane into a wedged dqlite
state.** Evidence:

- `snap changes microk8s` shows change #826 `Auto-refresh snap "microk8s"`
  Done at 13:55 UTC — exactly when the daemons restarted and the node went
  NotReady. Three revision dirs were present (`8475`, `8612`, `8978`), confirming
  recent refreshes.
- `journalctl -u snap.microk8s.daemon-k8s-dqlite` after the restart: continuous
  `error in txn: update transaction failed for key /registry/leases/
  kube-node-lease/node1: ... database is locked` (`try: 500`).
- `journalctl -u snap.microk8s.daemon-kubelite`: repeated
  `grpc: addrConn.createTransport failed to connect to
  unix:///var/snap/microk8s/8978/var/kubernetes/backend/kine.sock:12379 ...
  use of closed network connection`.
- Node condition: `Ready=Unknown ... reason=NodeStatusUnknown` ("Kubelet
  stopped posting node status").

**Not** the cause: disk latency was healthy (`w_await` ~1–5 ms via `iostat -x`),
DB dir only ~494 MB, and the OOM kills seen in `dmesg` were an unrelated
burstable app pod (python3), not the datastore.

### Why this surfaced as a Cloudflare "bad gateway" on tautulli only

The traffic path differs per host by **cloudflared routing choice**, not policy:

```
media.example.com   → http://media-...svc:32400        (pod IP, overlay)      ✅ stayed up
tautulli (wildcard)  → http://192.0.2.154            (MetalLB VIP, NAT)     ❌ broke
argocd.example.com → https://192.0.2.154           (MetalLB VIP, NAT)     ❌ broke
```

The VIP is the ingress LoadBalancer externalIP. Reaching it from inside the
cluster is a pod → externalIP **hairpin** that depends on kube-proxy NAT being
maintained on the node. A NotReady node stops reprogramming that NAT, so the VIP
black-holes (`i/o timeout`) while the pod-overlay path keeps working. Every
wildcard host shares the broken VIP hop, so the whole wildcard appeared down.

The Calico `cloudflared-allow` policy explicitly permitted `192.0.2.154:80/443`
and was **not** the cause (verified — a dropped-by-policy packet would be a
reset/refused, not the `i/o timeout` seen).

## Resolution

Ordered restart of the datastore then the control plane on the node:

```bash
ssh node1
sudo systemctl restart snap.microk8s.daemon-k8s-dqlite
sleep 8
sudo systemctl restart snap.microk8s.daemon-kubelite
```

Node returned to `Ready` in ~25s; `database is locked` cleared to 0; the stuck
networking DaemonSet pods scheduled; the VIP datapath and cloudflared recovered.

> Note: `sudo microk8s stop && sudo microk8s start` is the documented equivalent
> and is preferred when `microk8s status` itself hangs. Here `microk8s status`
> timed out (it talks to the same wedged datastore), so the per-daemon
> `systemctl restart` was used directly.

## Remediation

### 1. Hold MicroK8s snap auto-refresh (addresses the trigger)

The auto-refresh was the proximate trigger. Held indefinitely so refreshes only
happen during a deliberate maintenance window:

```bash
ssh node1 "sudo snap refresh --hold microk8s"
# verify: snap info microk8s  →  "installed: ... (8978) ... classic,held" / "hold: forever"
```

To upgrade later, on purpose: `sudo snap refresh --unhold microk8s` then follow
[microk8s-upgrade.md](microk8s-upgrade.md). See that doc's
"Disable auto-refresh" section.

### 2. Route the wildcard + argocd off the VIP (addresses the blast radius)

PR #707 repointed the `*.example.com` wildcard and `argocd.example.com` from
the MetalLB VIP to the in-cluster ingress-nginx Service DNS so they ride the pod
overlay (like media/grafana/immich/home-assistant already do):

```yaml
# argocd/cloudflared/cloudflared/values/microk8s.yaml
*.example.com → http://ingress-nginx-controller.ingress.svc.cluster.local:80
argocd          → https://ingress-nginx-controller.ingress.svc.cluster.local:443
```

cloudflared forwards the original `Host` header, so nginx vhost-routing is
unchanged; `originServerName` keeps the TLS SNI correct for the argocd cert. This
required a matching `cloudflared-allow` Calico egress rule for the `ingress`
namespace (TCP 80 + 443) — see
`argocd/cloudflared/cloudflared/resources/global-network-policy.yaml`.

## Detection / Diagnosis Cheatsheet

```bash
# 1. Is it node-level? (NotReady + stale heartbeat = yes)
kubectl get nodes
kubectl get node node1 -o jsonpath='{range .status.conditions[?(@.type=="Ready")]}{.status} {.reason} {.lastHeartbeatTime}{"\n"}{end}'

# 2. Was it a snap auto-refresh? (look for a Done change at the NotReady time)
ssh node1 "snap changes microk8s | tail"

# 3. Is the datastore wedged? (database is locked / kine.sock errors = yes)
ssh node1 "journalctl -u snap.microk8s.daemon-k8s-dqlite --since '20 min ago' | grep -c 'database is locked'"
ssh node1 "journalctl -u snap.microk8s.daemon-kubelite --since '10 min ago' | grep -c kine.sock"

# 4. Confirm it's the VIP hairpin, not tautulli/ingress/policy:
#    LAN path works, VIP path from outside works, but cloudflared (in-cluster) times out.
curl -s -o /dev/null -w '%{http_code}\n' -H 'Host: tautulli.example.com' http://192.0.2.154/   # 303 = ingress fine
kubectl logs -n cloudflared deploy/cloudflared --since=5m | grep '192.0.2.154'                    # i/o timeout = VIP hairpin
```

## Lessons / Follow-ups

- **Single-node MicroK8s should never auto-refresh.** A snap refresh restarts the
  whole control plane with no second node to absorb it; if the datastore comes
  back wedged, the cluster is down until a human restarts it. (Hold applied — #1.)
- **Avoid the pod → LoadBalancer-VIP hairpin for in-cluster clients.** Route
  cloudflared (and any in-cluster consumer of an ingress) to the Service DNS
  name, not the externalIP. (Done for the wildcard + argocd — #2.)
- **Stale pod status during a NotReady node is misleading.** `kubectl get pods`
  showed tautulli `Running` the whole time; the truth was in the node conditions
  and the dqlite/kubelite journals.
- **Open question**: add an external alert for `Ready=Unknown` lasting > ~3 min.
  The 9h gap here was only caught by a human noticing a 502. See
  [single-node-resilience.md](single-node-resilience.md) external-monitoring
  section.

## Related

- [single-node-resilience.md](single-node-resilience.md) — recovery after restart, the dqlite-wedge failure mode
- [microk8s-upgrade.md](microk8s-upgrade.md) — deliberate upgrades, auto-refresh hold
- [cloudflared.md](../infrastructure/cloudflared.md) — tunnel routing, in-cluster Service vs VIP
- [incident-2026-03-13-calico-rbac-dns-outage.md](incident-2026-03-13-calico-rbac-dns-outage.md) — another control-plane-drift → datapath outage
- PR #707 — route wildcard + argocd via in-cluster ingress Service
