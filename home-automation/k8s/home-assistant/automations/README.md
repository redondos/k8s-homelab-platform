# Home Assistant automations — version-controlled snapshot

`automations.yaml` here is a **snapshot** of the live Home Assistant
automations file (`/config/automations.yaml` on the HA config PVC). It is
tracked in git for **version control, review, and disaster recovery** —
it is **NOT auto-deployed**.

## Why a snapshot (not a ConfigMap mount)

The HA **UI Automation editor** writes to `/config/automations.yaml` on the
PVC. Mounting this file from a (read-only) ConfigMap would break that editor.
By design the **PVC is the source of truth** and the UI stays editable; this
file is a periodically-refreshed copy so the automations are recoverable and
diffable in git. Same pattern as
[`../scenes/`](../scenes/README.md).

## Validate before merge

Run `python3 scripts/check-home-assistant-services.py` from the repo root before
submitting automation changes. CI runs this check for changes under
`argocd/home-assistant/`, including these snapshots. It uses the pinned HA
release's service schemas; see
[coverage and limits](../../../../docs/services/home-assistant-conventions.md#service-data-validation-before-merge).

## Refresh the snapshot after editing automations in the UI

```bash
POD=$(kubectl get pod -n home-assistant -l app.kubernetes.io/name=home-assistant -o name | head -1 | cut -d/ -f2)
kubectl exec -n home-assistant "$POD" -c home-assistant -- cat /config/automations.yaml \
  > argocd/home-assistant/home-assistant/automations/automations.yaml
git add argocd/home-assistant/home-assistant/automations/automations.yaml
git commit -m "chore(home-assistant): refresh automations.yaml snapshot"
```

## Restore from git (disaster recovery)

```bash
POD=$(kubectl get pod -n home-assistant -l app.kubernetes.io/name=home-assistant -o name | head -1 | cut -d/ -f2)
# back up the current live file first
kubectl exec -n home-assistant "$POD" -c home-assistant -- \
  cp /config/automations.yaml /config/automations.yaml.bak-$(date +%Y%m%d-%H%M%S)
# push the git copy in, then reload
kubectl cp argocd/home-assistant/home-assistant/automations/automations.yaml \
  home-assistant/"$POD":/config/automations.yaml -c home-assistant
# automation.reload (token in secret home-assistant/home-assistant-prometheus-token, key: token)
TOKEN=$(kubectl get secret -n home-assistant home-assistant-prometheus-token \
  -o go-template='{{ index .data "token" }}' | base64 -d)
printf '%s' "$TOKEN" | kubectl exec -i -n home-assistant deploy/home-assistant -c home-assistant -- sh -c '
  read -r T; curl -s -o /dev/null -w "%{http_code}\n" -X POST \
    -H "Authorization: Bearer $T" http://127.0.0.1:8123/api/services/automation/reload'
```

## Automations currently snapshotted

### `Lights out at sunrise` (id `1765064795504`)
Sun-event trigger 10 min before sunrise → activates `scene.lights_out`.

### `Lights normal at sunset` (id `1765064837620`)
Sun-event trigger 15 min before sunset → activates `scene.normal`, **only if
someone is home** (`input_number.people_home` above 0, the entrance-counter
count; added 2026-11-07). It deliberately does not use `person.owner`: that
is the phone's last report and can stay `home` for over an hour after the owner
leaves (`docs/operations/incident-2026-11-06-floor-correction-stale-presence.md`).
An empty home stays dark; the first arrival from sunset -15 min on gets
`scene.normal` from `occupancy_night_scenes` (values/microk8s.yaml).

### `Kitchen ceiling lamps — match brightness to active scene` (id `1780177200000`)
> How it all fits together (hardware, day timeline, rationale, debugging):
> [`docs/services/home-assistant-kitchen-lights.md`](../../../../docs/services/home-assistant-kitchen-lights.md).
> This section is the YAML-level reference.

**Sole owner of the kitchen ceiling lamps** (`light.kitchen_ceiling_lamp_left`
/ `_right`). Since 2026-10-26 no scene contains them or the
`light.kitchen_ceiling_lamps` group — see
[Revert](#revert-to-the-pre-2026-10-26-kitchen-behaviour) for what they did
before. The lamps sit behind a **Lutron Caseta motion sensor** that cuts
their power after ~10 min without motion, so they read `unavailable` at rest
(see [`docs/services/home-assistant-scenes.md`](../../../../docs/services/home-assistant-scenes.md#2b-motion-automated-lights--never-in-a-scene)).

| Trigger (`id`) | Fires when | Acts on | Fade |
|---|---|---|---|
| `power_on` | a lamp goes `off` / `unavailable` / `unknown` → `on` (motion sensor restores power, or a UI tap) | that lamp only | 0.5 s |
| `scene` | one of the 9 tracked scenes is activated (its state, the activation timestamp, changes) | every powered kitchen lamp, `on` or `off` | 0.5 s |
| `sun` | `sun.sun` → `above_horizon` (sunrise) or `below_horizon` (sunset) | the kitchen lamps that are `on` | 60 s |
| manual (`automation.trigger`, "Run" in the UI) | someone runs it | every powered kitchen lamp, `on` or `off` | 0.5 s |

Then, whichever trigger fired:

**Day (`sun.sun == above_horizon`)** — **100 % at 5000 K**, whatever the
scene. Day ends at *actual* sunset: `Lights normal at sunset` fires 15 min
earlier and activates `scene.normal`; that runs the `scene` trigger, which
lands in this branch and leaves the kitchen at full daylight. The `sun`
trigger then fades it to the night value at sunset. Owner's call
(2026-10-26): 15 min before sunset it is still too bright outside for warm,
dimmed bulbs. Manual scene taps during the day do not dim the kitchen either.

**Night (`sun.sun == below_horizon`)** — brightness from the **most recently
activated** tracked scene, at **2732 K**:

| Last activated scene | Kitchen lamp brightness |
|----------------------|-------------------------|
| `scene.lights_up`    | 100% |
| `scene.dim`          | 40% |
| `scene.lights_out`   | 40% |
| `scene.nighttime`    | 15% |
| `scene.movie_dinner` | 15% |
| `scene.bedtime`      | 3% |
| `scene.movie_time`   | 0% (lamp turned **off** — `light.turn_off`, since `brightness_pct: 0` is undefined for `light.turn_on`) |
| no tracked scene ever activated | 100% |

The "last activated scene" calculation reuses the same scene list and the
same `as_timestamp(states(s), 0)` algorithm used by the **Scenes dashboard**
to highlight the active scene tile (the `&scene_tile` anchor in
`configmap.dashboards.data."scenes-dashboard.yaml"`,
`values/microk8s.yaml`, mounted read-only at `/config/dashboards/`). The list
appears **twice** in the automation (the `scene` trigger's `entity_id` and
`tracked_scenes`); keep both and the dashboard in sync when scenes are added
or removed. Untracked scenes are ignored entirely. A scene in
`tracked_scenes` but missing from the trigger list still counts as "last" but
does not re-apply the kitchen when tapped.

#### Why these values (rationale)

The mapping is keyed off "**what mood was the rest of the house just put
into**, so what brightness is appropriate in the kitchen?" The scenes
themselves carry no kitchen values.

| Scene | Map → | Why |
|-------|-------|-----|
| `scene.lights_up` | 100% | "All on, full brightness" cue. Kitchen matches. |
| `scene.dim` | 40% | Wind-down evening setting. 40% is "low but you can still cook". |
| `scene.lights_out` | 40% | Fires automatically 10 min before sunrise (`Lights out at sunrise`); the `sun` trigger takes lit lamps to 100 % 5000 K at sunrise itself. After sunset (tapped to send everyone to bed) 40 % is the "low but functional" kitchen level. |
| `scene.nighttime` | 15% | Late-evening wind-down. Low enough to not wake anyone, bright enough to navigate. |
| `scene.movie_dinner` | 15% | Movie + dinner combo — kitchen visible at a snack-run level without lighting the TV. |
| `scene.bedtime` | 3% | Just-before-bed. |
| `scene.movie_time` | 0% (off) | During a movie the kitchen should be **dark**; the lamp is turned off rather than dimmed. |
| `scene.normal`, `scene.sunset`, tracked scenes without a map entry | 100% (fall-through) | Default "normal house" → full kitchen. |

#### Trigger behavior and race notes

* **`targets`** is `[trigger.entity_id]` for `power_on`; the lamps that are
  `on` for `sun`; and the lamps that are `on` **or `off`** for `scene` and
  manual runs. An empty list stops the run at the template condition.
  * `off` matters because the motion sensor keeps a lamp **powered** while it
    sees motion: a lamp that Movie time (or a UI tap) switched off reads `off`,
    not `unavailable`, and no `power_on` will come. The next scene must turn it
    back on — before 2026-10-26 the scenes' own kitchen blocks did that.
  * `sun` leaves `off` lamps alone, so sunrise/sunset never switches on a
    light someone turned off.
  * An **unpowered** lamp (`unavailable`) is never touched; it gets the right
    value on its next power-on.
* **UI taps:** turning a lamp on from the UI is a `power_on` and is forced
  to the day/night value. Dimming or switching off a lamp from the UI
  sticks until the next scene change or power cycle (dimming: also the next
  sunrise/sunset).
* **`scene.reload` does not fire the `scene` trigger**: reload takes each
  scene timestamp → `unavailable` → timestamp, and `unavailable` is in both
  `not_from` and `not_to` (verified 2026-10-26: `last_triggered` unchanged
  across a reload, scene timestamps kept). `unknown` is only in `not_to`, so
  the **first** activation of a never-used scene (`unknown` → timestamp)
  does count.
* **The `sun` trigger ignores attribute updates** (elevation/azimuth change
  every few minutes): a state trigger with `to:` fires only on a state change.
* **Night branch pins 2732 K** so a lamp never keeps a colored `xy` from an
  earlier state.
* **No pre-action delay** on `power_on`: the brief power-on flash is bounded
  by the Hue bulb's boot + Zigbee join + first Bridge → HA state push, not by
  this automation.
* **`mode: parallel, max: 4`** — left and right lamps powering on together
  are two runs, each acting on its own lamp.
* **Resync by hand:** run the automation — it re-applies the current
  day/night value to every powered lamp (`on` or `off`).

To tune the brightness values, edit the `brightness_map` block in the
automation and **reload**:

```sh
TOKEN=$(kubectl get secret -n home-assistant home-assistant-prometheus-token \
  -o go-template='{{ index .data "token" }}' | base64 -d)
printf '%s' "$TOKEN" | kubectl exec -i -n home-assistant deploy/home-assistant -c home-assistant -- sh -c '
  read -r T; curl -s -o /dev/null -w "%{http_code}\n" -X POST \
    -H "Authorization: Bearer $T" http://127.0.0.1:8123/api/services/automation/reload'
```

#### Revert to the pre-2026-10-26 kitchen behaviour

Before 2026-10-26 the automation had only the `power_on` trigger (day
branch: `sun.sun == above_horizon`, same values), and the scenes set the
kitchen themselves whenever they were applied with the lamps on. What the
live scenes carried (left / right / `light.kitchen_ceiling_lamps` group;
brightness 0–255):

| Scene | Kitchen entries before removal |
|---|---|
| `scene.lights_up` | L, R: on 255 @ 2732 K |
| `scene.sunset` | L, R: `unavailable` (no-op) |
| `scene.lights_out` | L, R: off |
| `scene.nighttime` | L, R, group: `unavailable` (no-op) |
| `scene.bedtime` | L, R, group: on 3 @ 2732 K |
| `scene.movie_time` | L, R, group: on 3 @ 2732 K |
| `scene.dim` | L, R: on 3 @ 2732 K |
| `scene.movie_dinner` | L, R: on 255 @ 2732 K |
| `scene.normal` | L: on 3 @ 2000 K; R: on 255 @ 2732 K; group: on 129 @ 2366 K. The group, applied last, put both lamps at ~51 % orange when `Lights normal at sunset` fired (sunset −15 min) — the reason for the change |
| `scene.resident_b_chills` | L, R: off |

Exact pre-change files:

* on the HA config PVC: `/config/automations.yaml.bak-20261026-pre-kitchen`
  and `/config/scenes.yaml.bak-20261026-pre-kitchen`;
* in git: the first commit of PR #1398
  (`chore(home-assistant): refresh scenes.yaml snapshot from live HA`) is the
  live `scenes.yaml`; the automation is `main`'s version before #1398. PR
  commits outlive the squash merge: `git fetch origin pull/1398/head`.

To revert: back up the current live files, copy the two `.bak-…` files over
`/config/automations.yaml` and `/config/scenes.yaml`, call `scene.reload` and
`automation.reload` (as in [Restore from git](#restore-from-git-disaster-recovery)),
then refresh both snapshots here.

### `Pool table button` (id `pool_table_button`)
ZHA **device triggers** from the Tuya `TS0041` button (device
`66f0a364f4f4309a5d13e339be50a63f`, ieee `<zigbee-ieee>`), all on
`button_1`: `remote_button_short_press` → `light.living_room_pool_table_lamp`
on at 100 % / 6500 K; `remote_button_double_press` → on at 30 % / 2700 K;
`remote_button_long_press` → off. `mode: single`. Created through
`POST /api/config/automation/config/pool_table_button`, not the UI, so the id
is a slug rather than a timestamp. If the button is ever re-paired as a *new*
HA device the `device_id` in all three triggers must be updated — see
[`docs/services/zigbee-pool-table-button.md`](../../../../docs/services/zigbee-pool-table-button.md).

### `ZHA coordinator link watchdog` (id `zha_coordinator_link_watchdog`)
Self-heal for the Wi-Fi-attached Zigbee coordinator. ZHA reaches the SLZB-06
as `socket://198.51.100.224:6638`; when Wi-Fi hiccups the TCP socket can stay
`ESTABLISHED` while the ZNP session behind it is dead — the config entry still
reports `loaded`, `nc` still connects, and nothing recovers (2026-10-14
02:16 → 05:07, three hours of dead button). The only component that notices is
zigpy's 30 s `SYS.Ping` watchdog, which logs `WARNING … Watchdog failure`.

Triggers on `system_log_event` with `name: zigpy.application` and that message
(HA's `system_log` integration mirrors every WARNING+ record onto the event
bus), waits **60 s** so zigpy's own reconnect gets its chance, then calls
`homeassistant.reload_config_entry` on the ZHA entry
(`01M4VF8NW58RHGTKJ9EG7WPV6E`) and raises a `zha_watchdog_reload`
notification. `mode: single` plus a trailing 10-minute delay caps it at one
reload per 10 min while Wi-Fi flaps; `max_exceeded: silent` keeps the log
clean. Total recovery ≈ 90–100 s versus an indefinite hang.

**The entry id is environment-specific** — if the ZHA integration is ever
removed and re-added, update it (`.storage/core.config_entries`, domain
`zha`). Background: [`docs/services/zigbee-pool-table-button.md`](../../../../docs/services/zigbee-pool-table-button.md).

See [`docs/services/home-assistant-scenes.md`](../../../../docs/services/home-assistant-scenes.md)
for the broader scene conventions and the `scenes.yaml` snapshot pattern.
