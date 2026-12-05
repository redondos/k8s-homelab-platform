# Home Assistant Init Containers & HACS

## Overview

Home Assistant uses five init containers that run sequentially before the main container starts. Two are from the TrueCharts chart, three are custom.

Chart: TrueCharts `home-assistant` 33.0.1 (`oci.trueforge.org/truecharts`; the app image stays pinned at 2026.10.4 in `values/microk8s.yaml`, so chart bumps only move chart-owned images such as the go-yq init). Chart 33 moved the bundled Postgres from `cnpg.main` to `dependencies.postgresql` (on by default) and injects `HA_DB_URL` into the init container from that dependency's secret. The values turn both off (`dependencies.postgresql.enabled: false`, `env.HA_DB_URL: null`): the recorder stays on the `home-assistant-psql` cluster in `resources/psql.yaml`, and `init.sh` builds the URL from `HA_PSQL_PASSWORD`. Without that override the chart would create a second 2-instance CNPG cluster and hold HA in init until it answered. Since chart 31 the chart no longer ships `http.default` in the init ConfigMap, so the overridden `init.sh` handles the `http:` block itself with `yq`. Since HA 2026.10 the http settings live in `/config/.storage/http` (Settings → System → Network); an `http:` block in `configuration.yaml` is ignored from then on and raises a repair. So `init.sh` deletes the block when that file exists, and writes `http.use_x_forwarded_for` / `http.trusted_proxies` only on a config that has never booted, where the first start imports them. Without them HA answers 400 to everything that comes through ingress-nginx. The stored `trusted_proxies` (`10.1.0.0/16`, the pod CIDR) is no longer enforced from git and can be changed in the UI.

## Init Container Order

| # | Container | Source | Purpose |
|---|-----------|--------|---------|
| 0 | `configure-homekit-wifi` | Custom (values) | Configures eth1 for mDNS and sets HomeKit advertise IP |
| 1 | `init-init` | Chart (overridden) | Sets up `configuration.yaml`, recorder, http, db URL, include files |
| 2 | `install-hacs` | Custom (values) | Installs HACS if not already present (idempotent) |
| 3 | `register-dashboards` | Custom (values) | Registers YAML dashboards in `configuration.yaml` |
| 4 | `update-routes` | Custom (values) | Adds routes for cluster CIDRs via eth0 |

## HACS Installation

HACS (Home Assistant Community Store) is installed via the `install-hacs` init container. The script is idempotent — it checks for `/config/custom_components/hacs/manifest.json` and skips the download if HACS is already installed on the PVC.

### Chart Default Override

The TrueCharts chart ships a default `init.sh` (in the `configmap.init` ConfigMap) that unconditionally downloads and extracts HACS on every pod startup. This added ~30+ seconds to every restart and was redundant with the `install-hacs` init container.

**Fix**: Override `configmap.init.data.init.sh` in `values/microk8s.yaml` to remove the HACS download section while keeping the useful config setup logic (configuration.yaml scaffolding, recorder, http, database URL, include files).

```yaml
configmap:
  init:
    enabled: true
    data:
      init.sh: |-
        #!/bin/sh
        # ... config setup only, no HACS download
```

### Why Not Use the Chart's Built-in HACS Install?

The chart's `init.sh` is not idempotent — it deletes and re-downloads HACS every time:

```sh
# Chart default (problematic):
wget "https://github.com/hacs/integration/releases/latest/download/hacs.zip"
rm -R "/config/custom_components/hacs"   # always deletes
unzip hacs.zip -d /config/custom_components/hacs
```

The custom `install-hacs` init container is idempotent:

```sh
# Custom (correct):
if [ ! -f "/config/custom_components/hacs/manifest.json" ]; then
  wget -q https://github.com/hacs/integration/releases/latest/download/hacs.zip
  rm -rf /config/custom_components/hacs
  mkdir -p /config/custom_components/hacs
  unzip -q hacs.zip -d /config/custom_components/hacs
fi
```

### NFS Extraction Performance

Extracting HACS (~1500 small files) to NFS is slow — can take 5-10 minutes due to per-file NFS write latency. This is a one-time cost on first install; subsequent restarts skip via the `manifest.json` check.

If the extraction is interrupted (pod killed mid-unzip), the `install-hacs` script handles it correctly: it cleans the stale directory (`rm -rf`) before re-extracting, avoiding `unzip` overwrite prompts that would hang in non-interactive mode.

## Startup Timing (After Fix)

| Init Container | Typical Duration | Notes |
|----------------|-----------------|-------|
| `configure-homekit-wifi` | ~3s | apk install jq, configure network adapter |
| `init-init` | ~1s | Config setup only (no HACS download) |
| `install-hacs` | <1s (skip) / 5-10min (first install) | Idempotent; slow only on first run due to NFS |
| `register-dashboards` | ~3s | apk install jq, register lovelace dashboards |
| `update-routes` | <1s | Add static routes for cluster CIDRs |

## Known Pre-existing Errors

These appear in HA logs on startup and are unrelated to the init containers:

- **Tuya duplicate IDs**: `Platform tuya does not generate unique IDs` — upstream Tuya integration bug, entities still work
- **Wyze API unreachable**: `Cannot connect to host api.wyzecam.com` — Wyze API calls go out the wrong interface (eth1/WiFi) which lacks an internet route
- **DHCP watcher permission denied**: `[Errno 1] Operation not permitted` — missing `CAP_NET_RAW` on the main container

## Tuya Cloud Integration

The Tuya integration (`tuya_sharing`) uses two distinct channels to Tuya's US cloud:

| Channel | Host | Port | Purpose |
|---------|------|------|---------|
| REST API | `apigw.tuyaus.com` | 443 | Auth, device list pull, command send |
| MQTTS | `m1.tuyaus.com` / `m2.tuyaus.com` / `mqe.tuyaus.com` | 8883 | Long-lived push channel for device state + device-list-change events |

Both must be reachable. The MQTTS channel is what tells HA "a new device was paired in the Smart Life app" — without it, newly-paired Tuya devices never show up in HA even though the REST channel is fine.

The `home-assistant-allow` GlobalNetworkPolicy explicitly allows external TCP/443 **and** TCP/8883 (both restricted to non-RFC1918 destinations, so they cannot reach LAN hosts).

Failure signature when MQTTS egress is blocked (the 2026-05-30 incident):

```
ERROR (Thread-XX) [root] Uncaught thread exception
  File "/usr/local/lib/python3.14/site-packages/tuya_sharing/mq.py", line 154, in _start
    mqttc.connect(url.hostname, url.port)
OSError: [Errno 101] Network unreachable
```

The "Network unreachable" message is misleading — it actually appears for both ENETUNREACH (real IPv6 no-route) and connect-timeout cases because `socket.create_connection` reports the last attempted address, which in glibc/musl's address sort happens to be the AAAA record. The real fix is to open egress on 8883 in the network policy; do not chase IPv6 ghosts.

## SMTP Notify Integration

Home Assistant sends email through Brevo's SMTP relay (shared with Seerr and the rest of the cluster).

Since HA 2026.10 SMTP is a UI config entry, not YAML. On 2026-10-26 HA imported the old `email_notify.yaml` package into an entry named `smtp_email` and raised a repair until the YAML was removed. The package and its `envFrom` wiring are gone from `values/microk8s.yaml`.

### Pieces

| Where | Role |
|------|------|
| Settings → Devices & services → SMTP → `smtp_email` | The config entry. It stores server, port, sender, username and password in `/config/.storage`, on the config PVC and in its backups. It has one recipient subentry. |
| `notify.smtp_email` | The notify entity of that recipient. HA created it with the recipient's address in the entity ID; it was renamed in the entity registry on 2026-11-15. |
| `argocd/home-assistant/home-assistant/secrets/smtp-credentials.yaml` | sops-encrypted `SopsSecret`, kept as the record of the values. Nothing reads it any more: the pod no longer mounts it. Keys: `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM`, `SMTP_SENDER_NAME`, `SMTP_RECIPIENT`. |

### Sending mail

```yaml
action: notify.send_message
target:
  entity_id: notify.smtp_email
data:
  title: "HA test"
  message: "If you see this, SMTP works."
```

The entity takes a title and a message, nothing else. The old `notify.smtp_email` *service* came from the YAML platform and goes away with it; automations that send email call the entity.

### Rotation

Rotate the Brevo password, then:

1. Settings → Devices & services → SMTP → `smtp_email` → Reconfigure, and enter the new password. No restart is needed.
2. Update the SopsSecret so the record matches (`scripts/sops-fill.sh`, in your own terminal).

### Rebuilding from nothing

A config PVC restored from backup brings the entry with it. On a config without `.storage` the entry does not exist: add the SMTP integration in the UI with the values from the SopsSecret, add the recipient, and rename the entity to `notify.smtp_email`.

## Related Files

- Home Assistant values: `argocd/home-assistant/home-assistant/values/microk8s.yaml`
- SMTP SopsSecret: `argocd/home-assistant/home-assistant/secrets/smtp-credentials.yaml`
- Dashboard docs: [home-assistant-dashboards.md](home-assistant-dashboards.md)
- Multus networking: [../infrastructure/multus-troubleshooting.md](../infrastructure/multus-troubleshooting.md)
- sops workflow: [../operations/sops-secrets-management.md](../operations/sops-secrets-management.md)
