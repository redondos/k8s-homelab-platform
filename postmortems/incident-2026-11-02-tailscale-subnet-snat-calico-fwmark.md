# Incident 2026-11-02: Tailscale subnet router never SNATed — every LAN host except node1 unreachable from the tailnet

## Summary

node1 advertises `192.0.2.0/24` and `198.51.100.0/24` to the tailnet,
and `docs/infrastructure/tailscale.md` has said since its creation
(2026-04-17) that this reaches the NAS (`smb://192.0.2.4`), the routers and
every LAN host. It never did, for any host that is not node1 itself.
tailscaled's subnet-router MASQUERADE rule matches only packets carrying
fwmark `0x40000`; Calico uses the same bit and clears it in
`mangle POSTROUTING`, which runs before `nat POSTROUTING`, so forwarded
packets left `enp4s0` with their `100.x` tailnet source address and the LAN
host replied to its default gateway (upstream
[tailscale/tailscale#591](https://github.com/tailscale/tailscale/issues/591),
open since 2020). `192.0.2.3`, the MetalLB IPs and `198.51.100.3` kept
working because node1 terminates or DNATs those locally, and those are
the only paths anyone used from the tailnet — so nothing was ever noticed.
Found on 2026-11-02 while evaluating a second subnet router on the NAS, by
one `nc` from the laptop that the first reply of the session had already
asserted would work. Fixed the same hour with an unconditional
`-s 100.64.0.0/10 -o enp4s0|enp3s0 -j MASQUERADE` in front of tailscaled's
rule, persisted as `tailscale-subnet-snat.service`. No data involved; the
loss was remote reachability of the NAS, both routers and every other LAN
device over Tailscale, for the full life of the subnet router.

## Impact

- **Scope**: from any tailnet client off the LAN, TCP/UDP to any
  `192.0.2.0/24` or `198.51.100.0/24` address that node1 does not own:
  the NAS (DSM, SMB, NFS, SSH :33000, the SABnzbd/qBittorrent/calibre
  containers), the ISP router (`.254`), the GL-iNet router (`198.51.100.1`),
  the Google WiFi mesh, cameras, Shelly/Hue hubs — everything the subnet
  route exists for except the cluster.
- **Not affected**: `ssh node1` / Tailscale SSH, `kubectl` via
  `198.51.100.3` or `192.0.2.3`, every MetalLB IP (ingress `.150`, ArgoCD
  `.154`, Pi-hole `.155`, media server, …), split DNS for `*.example.com`. Those
  are node1's own addresses or kube-proxy DNATs on node1, so the
  reply rides conntrack back without any SNAT. Cloudflare Tunnel paths were
  never involved.
- **Duration**: 199 days — node1's tailnet registration is
  `Created: 2026-04-17T15:46:44Z` (`tailscale status --json | jq .Self.Created`),
  the same day the doc was written, and Calico's mark handling has not
  changed since, so the route was broken for the whole life of the subnet
  router. Ended 2026-11-02
  ~16:33Z. The only hard measurement is the counter window since the 10-24
  boot: 918,551 packets marked by `ts-forward`, 107 matched by the
  MASQUERADE rule (those were to local DNAT targets that happened to keep
  the mark).
- **Data**: none. Nothing was exposed or lost; the LAN hosts simply
  received packets they could not answer.

## Timeline

| Time (UTC) | Event | Evidence |
|---|---|---|
| 2026-04-17 15:46:44 | node1 registered on the tailnet (`.Self.Created`); `tailscale.md` created the same day with "NAS: `smb://192.0.2.4` or NFS mounts" under *What It Provides* | `tailscale status --json`; `git log --diff-filter=A -- docs/infrastructure/tailscale.md` → `4be380c1` |
| 2026-10-24 19:01:15 | tailscaled last (re)start after the kernel-panic reboot; `ts-*` chains and counters recreated | `systemctl show tailscaled -p ActiveEnterTimestamp` |
| 2026-11-02 ~16:10 | Session evaluating a NAS Tailscale install states, from the doc, that "the NAS can already be reached from the whole tailnet through node1's route" — untested | this session's first reply |
| ~16:14 | First test from the laptop (tailnet `100.64.0.10`, LAN not on-link): `192.0.2.3:22` and `192.0.2.154:443` open; `192.0.2.4:445/5001/33000` time out. From node1, `192.0.2.4:33000` is open | `nc -z -G 4 …`; `ssh node1 'bash -c "</dev/tcp/192.0.2.4/33000"'` |
| ~16:17 | `192.0.2.254:80` also times out from the laptop; node1 prefs `NoSNAT: false`, `ip_forward = 1`, `FORWARD` policy ACCEPT — forwarding is not the problem | `tailscale debug prefs`, `sysctl`, `iptables -S FORWARD` |
| 16:20:04 | `tcpdump -ni any host 192.0.2.254` on node1: SYN arrives on `tailscale0` and leaves `enp4s0` as `100.64.0.10.59157 > 192.0.2.254.80` — not SNATed, retransmitted 1 s later | tcpdump output |
| ~16:22 | `nat/ts-postrouting`: `-m mark --mark 0x40000/0xff0000 -j MASQUERADE`, counters `107 7216`; `filter/ts-forward` MARK rule counters `918551 63841721` | `iptables -t nat -v -S ts-postrouting`, `iptables -v -S ts-forward` |
| ~16:25 | `mangle/cali-POSTROUTING` rule 2: `MARK --set-xmark 0x0/0xf0000`, 3.79 G packets; `raw/cali-PREROUTING` sets `0x40000/0x40000` for its own RPF skip. Root cause identified | `iptables -t mangle -v -S cali-POSTROUTING`, `-t raw -v -S` |
| ~16:33 | Owner: "ok do it". Two rules inserted at the top of `nat POSTROUTING`: `-s 100.64.0.0/10 -o enp4s0 -j MASQUERADE`, same for `enp3s0` | `iptables -t nat -I POSTROUTING 1 …` |
| ~16:34 | From the laptop: `192.0.2.4:33000`, `192.0.2.4:445`, `192.0.2.254:80`, `198.51.100.1:80` all open; new rules' counters `4 256` / `2 128` | `nc -z -G 4 …`; `iptables -t nat -v -S POSTROUTING` |
| 16:36:30 | `/usr/local/sbin/tailscale-subnet-snat` + `tailscale-subnet-snat.service` installed and enabled; idempotent re-run leaves exactly 2 rules | `systemctl status tailscale-subnet-snat.service` |
| 16:37–16:39 | Tailscale 1.104.4 DSM 7 SPK installed and started on the NAS, `tailscale up --advertise-routes=192.0.2.0/24 --accept-dns=false --hostname=nas` printed the owner's login URL (#1654) | `synopkg install` / `start` JSON, `tailscale up` output |
| 16:41:32 | Updated textfile collector on node1 exports `tailscale_subnet_snat_rule_present{dev="enp4s0"} 1`, `{dev="enp3s0"} 1` | `scripts/setup-tailscale-metrics.sh` run output |

## Root Cause

Two netfilter users on one host share packet-mark bit `0x40000`, and the one
that clears it runs before the one that reads it.

1. tailscaled (`--netfilter-mode=on`, `NetfilterMode: 2`) implements subnet
   SNAT as two rules: `filter/ts-forward` marks every packet that enters from
   `tailscale0` (`-i tailscale0 -j MARK --set-xmark 0x40000/0xff0000`), and
   `nat/ts-postrouting` masquerades only marked packets
   (`-m mark --mark 0x40000/0xff0000 -j MASQUERADE`). This avoids an
   interface- or source-based rule so the same chain works for exit nodes.
2. Calico (`iptablesMarkMask` default `0xffff0000`) allocates its own bits
   from the same mask — `0x10000` accept, `0x20000`, `0x40000` for the
   RPF-check skip (`raw/cali-PREROUTING -i cali+ … --set-xmark
   0x40000/0x40000`) — and, so its marks never leak out of the host, its
   `mangle/cali-POSTROUTING` chain does `MARK --set-xmark 0x0/0xf0000` on
   every packet that is not already carrying its accept bit.
3. Netfilter traversal for a forwarded packet is `raw → mangle PREROUTING →
   nat PREROUTING → FORWARD (filter) → mangle POSTROUTING → nat POSTROUTING`.
   `ts-forward` sets the mark in step 4; Calico clears it in step 5;
   `ts-postrouting` looks for it in step 6 and finds `0x0`. The packet leaves
   `enp4s0` with source `100.64.0.10`.
4. The NAS and the routers have no route to `100.64.0.0/10`; they send the
   SYN-ACK to `192.0.2.254`, which has none either. The client retransmits
   and times out.

Why node1's own services survived: a packet to `192.0.2.3` is
delivered locally (`INPUT`, no `POSTROUTING`), and a packet to a MetalLB
`LoadBalancer` IP is DNATed by kube-proxy in `nat PREROUTING` to a pod on the
node; the reply matches the conntrack entry and is un-DNATed on the way back,
no SNAT required. Those two classes are everything the cluster's own
documentation tells you to reach over Tailscale.

The layer that declares behaviour (`tailscale status` shows the routes
approved and `Subnet router: Yes`; the doc lists the NAS) and the layer that
enforces it (`nat POSTROUTING` counters) disagreed for seven months and
nobody read the second one.

## Fix Applied

On node1 (host state, not GitOps):

```bash
sudo iptables -t nat -I POSTROUTING 1 -s 100.64.0.0/10 -o enp4s0 -m comment --comment "tailscale subnet SNAT (calico clears fwmark)" -j MASQUERADE
sudo iptables -t nat -I POSTROUTING 2 -s 100.64.0.0/10 -o enp3s0 -m comment --comment "tailscale subnet SNAT (calico clears fwmark)" -j MASQUERADE
```

then persisted with `scripts/setup-tailscale-subnet-snat.sh`, which installs
`/usr/local/sbin/tailscale-subnet-snat` (idempotent `-C || -I`) and
`tailscale-subnet-snat.service` (oneshot, `After=tailscaled.service`,
`WantedBy=multi-user.target`). The rule is source- and interface-based, so it
does not depend on any mark; it sits in front of `ts-postrouting`, which is
left in place. tailscaled only rewrites its own `ts-*` chains on restart and
Calico only its `cali-*` chains, so neither removes it.

Alternatives rejected: `tailscale set --snat-subnet-routes=false` (breaks the
route outright — it removes the one SNAT path, it does not add one);
changing Calico's `iptablesMarkMask` via `FelixConfiguration` (renumbers every
Calico rule on a live single node; a much larger blast radius than two nat
rules for a Tailscale quirk).

Same session, same fix family: Tailscale installed on the NAS as a standby
router for `192.0.2.0/24` (#1654) — see
[tailscale.md → NAS standby subnet router](../infrastructure/tailscale.md#nas-standby-subnet-router).

## Why It Wasn't Caught Earlier

- **Nobody used the path.** The two habitual tailnet uses — `ssh node1`
  and the `198.51.100.3` kubeconfig — both terminate on node1, as the
  10-14 post-mortem already records. The 10-14 incident itself was found
  because *those* broke; a dead route to everything else never produced a
  symptom.
- **The doc was written from the design, not from a test.** "NAS:
  `smb://192.0.2.4` or NFS mounts" went in on 2026-04-17 with the rest of
  *What It Provides*; `git log -S` finds no later commit touching it, and the
  2026-08-21 and 2026-10-21 Tailscale sessions both verified only node1
  paths (UDP GRO throughput to node1, key-expiry recovery).
- **The monitoring measured the declaring layer.** `tailscale_backend_running`,
  `tailscale_self_online` and the key expiry say the daemon is happy; nothing
  looked at `nat POSTROUTING` or at a connection through the route.
- **The operator repeated the doc.** The first reply in this session said the
  NAS "can already be reached from the whole tailnet through node1's
  route" — a claim from `tailscale.md`, not from a test, in a session whose
  whole subject was the reliability of that route. One `nc` disproved it two
  tool calls later. CLAUDE.md's "verify cheap, verify first" applies to the
  repo's own documentation as much as to the user's premises.

## Verification

From a tailnet client that is **not on the LAN** (on the LAN the route is
not used, so the test proves nothing):

```bash
for t in 192.0.2.4:445 192.0.2.4:33000 192.0.2.254:80 198.51.100.1:80; do
  nc -z -G 4 ${t%:*} ${t#*:} >/dev/null 2>&1 && echo "$t open" || echo "$t fail"
done
# expected: four lines ending in "open"
```

On node1:

```bash
sudo iptables -t nat -v -S POSTROUTING | head -3
# expected: two MASQUERADE rules for 100.64.0.0/10 (enp4s0, enp3s0) ahead of -j ts-postrouting, counters > 0
systemctl is-enabled tailscale-subnet-snat.service    # enabled
sudo tcpdump -ni enp4s0 -c 2 'host 192.0.2.254 and tcp port 80'   # while a client connects
# expected source: 192.0.2.3; a 100.x source means the rule is gone
grep snat /var/lib/node_exporter/textfile_collector/tailscale.prom
# expected: tailscale_subnet_snat_rule_present{dev="enp4s0"} 1 / {dev="enp3s0"} 1
```

In Prometheus: `tailscale_subnet_snat_rule_present == 1` for both devices;
`TailscaleSubnetSnatRuleMissing` inactive.

## Prevention

Landed in this change:

- `scripts/setup-tailscale-subnet-snat.sh` + `tailscale-subnet-snat.service`
  on the host; [bare-metal-recovery step 14](bare-metal-recovery.md).
- `scripts/setup-tailscale-metrics.sh` now exports
  `tailscale_subnet_snat_rule_present{dev}` (checks the rule with
  `iptables -C` every minute) and, for the NAS standby router,
  `tailscale_peer_router_online` / `tailscale_peer_router_primary_route`.
- Alerts (`infra.node`): `TailscaleSubnetSnatRuleMissing` (critical, 10 min),
  `TailscaleStandbyRouterOffline` (warning, 30 min),
  `TailscaleSubnetRoutePrimaryNotNode1` (warning, 15 min).
- `tailscale.md`: the SNAT section, the NAS standby section, and *What It
  Provides* now states that the NAS and router entries depend on the SNAT
  rule; `network-topology.md` and `alerting.md` updated.

Still open:

- #1654 — NAS standby router: authorised, route approved, key expiry off,
  failover tested the same day (NAS primary → stop → node1 primary in
  ~15–20 s → start → no failback). Approving the NAS's route made it the
  primary immediately, contrary to Tailscale's "oldest wins" doc, so for ~25
  min every tailnet→LAN connection, MetalLB IPs included, went through the
  DS920+'s userspace stack; `TailscaleSubnetRoutePrimaryNotNode1` was
  written for exactly this and would have fired at 15 min. Remaining: the DSM
  auto-update task (owner); the `198.51.100.0/24` route has no standby.
- The SNAT metric proves the rule exists, not that a connection through the
  route completes. An end-to-end probe would need a tailnet client off the
  LAN (a cloud VM or a phone), which this cluster does not have; the NAS, once
  on the tailnet, could probe `198.51.100.1` *through node1's route* — but
  Synology cannot `--accept-routes`, so it cannot. Left as a known gap, noted
  in #1654.
- `tailscale-udp-gro@enp4s0.service` is not enabled (only `enp3s0` is), so
  UDP GRO forwarding is tuned on the VPN link and not on the LAN link that
  now actually carries tailnet→LAN traffic. Found while reading the unit as
  a template; not changed here (performance, not correctness). Noted in
  #1654.

## Related

- #1653 (this incident), #1654 (NAS standby router)
- [tailscale/tailscale#591](https://github.com/tailscale/tailscale/issues/591) — upstream Calico mark collision
- [docs/infrastructure/tailscale.md](../infrastructure/tailscale.md)
- [incident-2026-10-14-tailscale-node-key-expired.md](incident-2026-10-14-tailscale-node-key-expired.md) — same route, the other failure mode, same blind spot (only node1 paths were ever exercised)
- [incident-2026-03-13-calico-rbac-dns-outage.md](incident-2026-03-13-calico-rbac-dns-outage.md) — the previous time Calico's dataplane and the declared config disagreed
