# Incident 2026-10-23 — Home Assistant recorder dead for 13 days (no history, logbook, energy), unalerted

## Summary

Home Assistant's `recorder` integration failed to start on **2026-10-10 06:56Z**
(the pod restart after the WiFi-NIC-hang reboot,
[incident](incident-2026-10-07-wifi-nic-firmware-hang.md)) with
`psycopg2.OperationalError: fe_sendauth: no password supplied`, and with it
`history`, `logbook`, `energy`, `usage_prediction` and `default_config`. HA
itself stayed up, served the UI, ran automations and HomeKit, so nothing
user-visible broke except that every graph and log view was empty — and
nobody looked for 13 days. It was found on 2026-10-23 04:21Z only because
PR #378 restarted the pod and this session read the startup log.

Causal chain: the recorder was migrated from SQLite to CNPG Postgres in June
(#545). The chart's own `init` container rewrites `recorder.db_url` from the
`HA_PSQL_PASSWORD` environment variable, but **nothing ever injected that
variable into the init container**: the `secretRef` stanza written for it in
June was placed on `containers.main` (the wrong container), then commented
out in #605 because the SopsSecret had not been encrypted yet, and never
revisited. The Postgres URL — password included — lived only as a line in
the on-PVC `/config/configuration.yaml`, written once by hand or by an early
init run. Every start since then logged `WARN: HA_PSQL_PASSWORD is empty or
placeholder; leaving recorder on SQLite default` (10-07, 10-08, 10-10, 10-23
in Loki) and left the file alone. At some point before 10-10 06:56Z that line
lost its password portion (`postgresql://homeassistant:@…`); the exact
rewrite that did it is not in any log. From that start on the recorder could
not authenticate.

Data loss: **13 days of recorder history (states, events, statistics) were
never written.** They cannot be recovered; HA keeps nothing outside the
recorder. The energy dashboard has a 13-day hole. Automations, HomeKit,
MQTT, cameras were unaffected.

## Impact

| | |
|---|---|
| Window | 2026-10-10 06:56Z → 2026-10-23 ~04:45Z (fix merged) |
| Affected | `recorder`, `history`, `logbook`, `energy`, `usage_prediction`, `default_config` (HA log: `Setup failed for 'default_config': Could not setup dependencies: energy, history`) |
| Not affected | HA core, UI, automations, HomeKit bridge, Lutron, ZHA, MQTT, Frigate integration, Matter |
| Data loss | all recorder rows for the window; long-term statistics not computed for it |
| Detection | none. No alert reads HA integration setup state; `up` for HA stayed 1; the CNPG side only saw its own exporter connection |

## Timeline (dates UTC; 10-23 rows relative to the #378 merge, T+0)

| Time | Event | Evidence |
|---|---|---|
| 2026-06-01 | #545 migrates the recorder to CNPG; #605 comments the `secretRef` out because the SopsSecret was still a placeholder, leaving the Postgres URL only in the PVC file | `git log -S'# - secretRef:'` |
| 2026-10-07, 2026-10-08 | pod restarts; init logs the `HA_PSQL_PASSWORD is empty` warning; recorder still works (URL in file intact) | Loki `container="home-assistant-init-init"` |
| 2026-10-10 | post-reboot start; `fe_sendauth: no password supplied` ×9, then `Setup failed for 'recorder'` about a minute later | Loki `container="home-assistant"` |
| 10-10 → 10-23 | 13 days: HA up, recorder dead, zero `OperationalError` lines (no retry after setup failure), no alert | Loki daily counts 0 |
| 2026-10-23 T+0 | #378 merged (trusted_proxies); pod restarts | `gh pr view 378` |
| T+1 min | same error reproduced; this session reads the startup log and finds `pwlen=0` in the file's `db_url` | this doc |
| T+10 to T+20 min | Loki search shows the identical failure on 10-10; `cnpg_backends_total{datname="homeassistant"}` 12 h/24 h/3 d ago shows only the `postgres` exporter session, no `homeassistant` client | Prometheus |
| ~T+25 min | fix merged: `envFrom: secretRef home-assistant-psql-user` on `workload.main.podSpec.initContainers.init`; pod restarts; init logs `Updating database URL to Postgres`; recorder connects | this PR |

## Root Cause

At the layer that enforces behaviour: the process that writes `db_url`
(`init.sh` in the chart's `init` container, image `go-yq`) never had
`HA_PSQL_PASSWORD` in its environment. The TrueCharts chart defines that
container at `workload.main.podSpec.initContainers.init`; our values only ever
mentioned the secret under `containers.main.envFrom`, which is a different
container. So the "migration to Postgres" was really "a hand-written line in a
file on a PVC", with no reconciliation. Once that line lost its password the
system had no way back.

Why the line lost its password is not established. Nothing in the current
`init.sh` writes an empty password, `go-yq` 4.53.2 round-trips the URL intact
(verified in a throwaway pod), and the 10-07/10-08 starts were fine. The
candidates are an operator edit on the PVC between 10-08 and 10-10, or the
unclean 10-10 reboot truncating a half-written file; neither is logged.

## Fix Applied

```yaml
# argocd/home-assistant/home-assistant/values/microk8s.yaml
workload:
  main:
    podSpec:
      initContainers:
        init:
          envFrom:
            - secretRef:
                name: home-assistant-psql-user   # key HA_PSQL_PASSWORD
                expandObjectName: false
```

The Secret is the CNPG bootstrap secret for the `homeassistant` role, so the
value is the live password. The stale commented stanza on `containers.main`
was removed. On the next start `init.sh` rewrites `db_url` unconditionally
from the variable (it already did so when the variable was set), so the PVC
file can no longer drift away from the Secret.

## Why It Wasn't Caught Earlier

- No signal reads HA's integration setup state. `up{job="home-assistant"}`
  stayed 1; the HA Prometheus endpoint kept exporting entity metrics.
- The CNPG metrics do show it (`cnpg_backends_total` had no `homeassistant`
  client) but nothing alerts on "the application that owns this database is
  not connected".
- HA logs the failure once at startup and never again — `OperationalError`
  count over 13 days was 0 after the 10-10 setup failure, so a log-rate alert would
  not have fired either; only a "setup failed" string match at startup
  would.
- The init container's warning (`HA_PSQL_PASSWORD is empty`) has been printed
  on every start since June and was treated as noise.

## Verification

```bash
# init actually rewrote the URL this time
kubectl logs -n home-assistant deploy/home-assistant -c home-assistant-init-init | grep 'Updating database URL'
# recorder came up: no setup failure, history integration loaded
kubectl logs -n home-assistant deploy/home-assistant -c home-assistant | grep -cE "Setup failed for '(recorder|history|logbook)'"   # expect 0
# a homeassistant client session exists on the CNPG primary
curl -sG http://prometheus.example.home/api/v1/query \
  --data-urlencode 'query=cnpg_backends_total{namespace="home-assistant",datname="homeassistant",usename="homeassistant"}'
```

## Prevention

Landed in this change:

- `envFrom` on the chart's `init` container (above); the drift path is closed.
- This document, and the values comment at the stanza naming the wrong
  container trap so the next refactor does not move it back.

Landed later (2026-11-02, #1255):

- `CNPGApplicationNotConnected` (critical, `cnpg.health`): the database is
  up and scraped but one of nine application users — `homeassistant`, `buzz`,
  `onecli`, `langfuse`, `n8n`, and plex's `radarr`/`sonarr`/`prowlarr`/`readarr`
  on their `-main` databases — has held no session for 30 min. The same PR fixed
  `CNPGExporterTargetMissing`'s job regex, which had never matched plex.
- `HomeAssistantIntegrationSetupFailed` (Loki) already existed by then but its
  regex matched only `Setup failed for custom integration`; it now matches
  `Setup failed for 'recorder': …` and the `Setup failed for dependencies:`
  form as well. See [alerting.md](../infrastructure/alerting.md).

## Related

- #545, #605 (the migration and the stanza that was commented out)
- #378 (the restart that surfaced it)
- [incident-2026-10-07-wifi-nic-firmware-hang.md](incident-2026-10-07-wifi-nic-firmware-hang.md) — the reboot after which it broke
- [docs/services/home-assistant-init.md](../services/home-assistant-init.md)
