# Home Assistant — Kitchen ceiling lights

How the two kitchen ceiling lamps decide their brightness and colour, why it
works this way, and how to inspect, tune, or revert it. This is the narrative
explainer; the YAML-level reference (trigger table, brightness map, race notes,
revert data) lives next to the automation in
[`argocd/home-assistant/home-assistant/automations/README.md`](../../argocd/home-assistant/home-assistant/automations/README.md#kitchen-ceiling-lamps--match-brightness-to-active-scene-id-1780177200000).
Introduced in PR [#1398](https://github.com/example/homelab/pull/1398) (2026-10-26).

## The rule in one paragraph

**While the sun is up, the kitchen is 100 % at 5000 K (daylight white) — no
matter which scene the house is in. After actual sunset it follows the house:
the brightness matching the most recently activated scene, always at 2732 K
(warm white).** One automation, `Kitchen ceiling lamps - match brightness to
active scene` (id `1780177200000`), is the only thing that sets the lamps. No
scene contains them.

## Quick answers

| Situation | What the kitchen does |
|---|---|
| Daytime, you walk in | 100 % @ 5000 K |
| Daytime, someone taps any scene (Dim, Movie time…) | Stays / goes to 100 % @ 5000 K |
| 15 min before sunset, the house switches to **Normal** (only if someone is home; otherwise on the first arrival) | Nothing visible — stays at daylight |
| Actual sunset, lamps on | Fade over 60 s to the night value for the last scene (after Normal: 100 % @ 2732 K) |
| Night, you walk in | Last scene's value @ 2732 K (table below) |
| Night, someone taps a scene with the kitchen lit | Kitchen changes to that scene's value within 0.5 s |
| Night, **Movie time** | Kitchen turns **off** (the lamps stay powered) |
| Night, after Movie time someone taps Lights up | Kitchen comes back on at 100 % |
| 10 min before sunrise, the house switches to **Lights out** | Powered kitchen (lit, or switched off by Movie time) goes to 40 % warm |
| Sunrise, lamps on | Fade over 60 s to 100 % @ 5000 K |
| Kitchen empty for ~10 min | Motion sensor cuts power; HA shows the lamps `unavailable` (normal) |

### Night brightness by last activated scene

| Last activated scene | Kitchen |
|---|---|
| Lights up (`scene.lights_up`) | 100 % |
| Normal (`scene.normal`), Sunset (`scene.sunset`), or no tracked scene ever activated | 100 % |
| Dim (`scene.dim`) | 40 % |
| Lights out (`scene.lights_out`) | 40 % |
| Nighttime (`scene.nighttime`) | 15 % |
| Movie & dinner (`scene.movie_dinner`) | 15 % |
| Bedtime (`scene.bedtime`) | 3 % |
| Movie time (`scene.movie_time`) | off |

"Last activated" is literal: every scene's HA state is the timestamp of its
last activation, and the automation picks the newest of the nine tracked
scenes — the same calculation the Scenes dashboard uses to highlight the
active tile. **Untracked scenes are ignored**: tapping one (e.g. Resident B Chills)
neither runs the automation nor counts as "last", so the kitchen keeps the
value of the newest tracked scene.

## The hardware

| Piece | What it is | What HA sees |
|---|---|---|
| `light.kitchen_ceiling_lamp_left` / `_right` | Philips Hue bulbs, via the Hue Bridge | Full control (brightness, colour temperature) — **only while powered** |
| Lutron Caseta motion sensor | Wired into the kitchen ceiling circuit; cuts power after ~10 min without motion | **Not in HA at all.** HA only sees the bulbs disappear (`unavailable`) and come back (`on`) |
| `light.kitchen_ceiling_lamps` | HA `group` helper of the two bulbs (dashboard "Kitchen" tile) | Mirrors the members; the automation never targets it |

The consequence that drives most of the design: **a lamp has three states,
not two.**

| HA state | Meaning | Can HA change it? |
|---|---|---|
| `unavailable` | Motion sensor has cut power | No — it is off at the wall |
| `off` | Powered, but switched off by HA (Movie time, a UI tap) | Yes |
| `on` | Powered and lit | Yes |

When someone walks in, power returns, the bulb boots at its own power-on
default, joins Zigbee, and reports `on`; the automation then sets the right
value within about half a second. That brief first flash is the bulb, not HA,
and cannot be removed from this side.

## The moving parts

```mermaid
flowchart LR
  subgraph sun["Sun-driven house automations"]
    LOS["Lights out at sunrise<br/>sunrise −10 min"] --> SLO[scene.lights_out]
    LNS["Lights normal at sunset<br/>sunset −15 min"] --> SN[scene.normal]
  end
  TAP["Scene tapped<br/>(dashboard, Apple Home…)"] --> SC[any tracked scene]
  SLO & SN & SC -- "scene trigger" --> K
  MOT["Motion sensor restores power<br/>lamp unavailable → on"] -- "power_on trigger" --> K
  SUNX["sun.sun crosses horizon<br/>(actual sunrise / sunset)"] -- "sun trigger" --> K
  RUN["Run by hand"] -- "manual" --> K
  K["Kitchen automation<br/>1780177200000"] --> L["Kitchen lamps"]
```

Scenes still drive the **rest** of the house exactly as before; they just do
not contain the kitchen. The kitchen automation reads *which* scene was
activated, never what the scene holds.

### What each trigger acts on

| Trigger | Fires when | Lamps it sets | Fade |
|---|---|---|---|
| `power_on` | a lamp goes `unavailable`/`off`/`unknown` → `on` | only that lamp | 0.5 s |
| `scene` | one of the nine tracked scenes is activated | every **powered** lamp (`on` *or* `off`) | 0.5 s |
| `sun` | `sun.sun` → `above_horizon` / `below_horizon` | only lamps that are `on` | 60 s |
| manual | someone runs the automation | every powered lamp (`on` or `off`) | 0.5 s |

Then one decision, whatever the trigger:

```mermaid
flowchart TD
  A[Trigger] --> B{"Any target lamps?"}
  B -- no --> X[stop]
  B -- yes --> C{"sun.sun == above_horizon?"}
  C -- yes --> D["100 % @ 5000 K"]
  C -- no --> E["last activated tracked scene"]
  E --> F{"brightness_map value"}
  F -- "0 (Movie time)" --> G["turn off"]
  F -- "1–100 (default 100)" --> H["that % @ 2732 K"]
```

## A full day

Times are relative to the day's sunrise and sunset.

| Time | Event | Kitchen (if lit / powered) |
|---|---|---|
| sunrise −10 min | `Lights out at sunrise` → `scene.lights_out`; sun still down | 40 % @ 2732 K |
| sunrise | Sunrise (`sun` trigger) | Fades to 100 % @ 5000 K over 60 s |
| daytime | Motion, scene taps | 100 % @ 5000 K, every time |
| sunset −15 min | `Lights normal at sunset` → `scene.normal`; sun still up | 100 % @ 5000 K — **no change** |
| sunset | Sunset (`sun` trigger) | Fades to 100 % @ 2732 K (Normal) over 60 s |
| evening | Tap Dim / Nighttime / Bedtime | 40 % / 15 % / 3 % @ 2732 K |
| evening | Tap Movie time, later Lights up | off, then 100 % @ 2732 K |
| any time | Kitchen empty ~10 min, then someone walks in | Lamp powers on → value for the current time and last scene |

Between sunset −15 min and sunset the rest of the house is already warm while
the kitchen is still at daylight. That is deliberate (see below).

## Why it is built this way

**Daylight until actual sunset, not until the house switches.** Owner's call
(2026-10-26): 15 minutes before sunset it is still bright enough outside that
dimmed, warm bulbs read as dark against the windows — the eye cannot adapt to
the contrast. `sun.sun` changes state at the real sunset, so the automation
keys off that, not off the house's sunset −15 automation.

**No scene holds the kitchen.** Before 2026-10-26 the scenes carried kitchen
entries, and a scene applied while the lamps were lit set them directly,
bypassing the automation's rules. Those entries had been captured by accident
and disagreed with the brightness map (Dim set ~1 % where the map says 40 %;
Movie time set ~1 % where the map says off; Normal held three contradictory
values). Moving every kitchen decision into one automation means one table to
read and tune. The HA-upkeep cron never re-adds them: `upkeep.py` skips
`MOTION_LIGHTS` (both lamps) and every group helper.

**Scene changes also reach powered-off lamps; sunrise/sunset do not.** Movie
time switches the lamps *off*, but while people are around the motion sensor
keeps them powered, so no `power_on` will ever come. The next scene must be
able to switch them back on — the old scene blocks used to do exactly that.
Sunrise and sunset, by contrast, are not something anyone did; they only
re-tune lamps that are already lit and never switch on a light someone turned
off.

**Unpowered lamps are left alone.** An `unavailable` lamp cannot be set; it
picks up the correct value on its next power-on, because the automation reads
the time of day and the last scene at that moment.

### Alternatives considered and rejected

| Alternative | Why not |
|---|---|
| Move `Lights normal at sunset` to offset 0 | Changes the whole house to fix one room |
| Let the scene dim the kitchen, then have the automation restore it | A visible dim-then-bright flash every evening; two owners fighting |
| Treat "house is in Lights out" as daytime | Tapping Lights out at night to go to bed would give the kitchen 100 % daylight |
| Day = sunrise −10 → sunset −15 (mirror the house offsets) | Exactly the opposite of what the owner wanted: warm kitchen while still bright outside |

## History: the 2026-10-26 "orange kitchen"

The owner saw the kitchen come on at full brightness and then dim to orange
while it was still light out. From HA's own traces and logbook:

| Time (S = sunset) | Event |
|---|---|
| S −16 min | Right lamp `unavailable` → `on` (motion). Old automation, daytime branch: 100 % @ 5000 K |
| S −16 min (+2 s) | Left lamp, same |
| S −15 min | `Lights normal at sunset` fires — sunset −15 min, while `sun.sun` still reads `above_horizon` (elevation 1.6°) |
| S −15 min (+2 s) | `scene.normal`'s kitchen entries apply: left 3 @ 2000 K, right 255 @ 2732 K, then the group at 129 @ 2366 K — both lamps end at **~51 % @ ~2369 K** |
| about 40 min after sunset | This design deployed (scenes stripped of kitchen entries, automation rewritten); manual run → 100 % @ 2732 K (night, Normal) |
| 7 min later | Review fix deployed: scene/manual runs also target powered-off lamps |

Two things made it confusing: HA reported the sun as *above* the horizon while
a "sunset" automation had already fired (offsets fire relative to sunset, the
`sun.sun` state flips at sunset itself), and the logbook does not record
brightness-only changes — the culprit was found by matching the lamp change's
timestamp to the `Lights normal at sunset` logbook entry two seconds earlier.
The live `scenes.yaml` had also drifted far from the git snapshot (+4940/−1900
lines), so the repo copy showed the kitchen as a no-op in Normal while the live
scene set it.

## Operating

### Where the config lives

Both files are **live state on the HA config PVC**, not deployed by ArgoCD:
`/config/automations.yaml` and `/config/scenes.yaml`. The copies in
`argocd/home-assistant/home-assistant/{automations,scenes}/` are snapshots.
Edit the live file (HA UI, or copy-in + reload as in the
[automations README](../../argocd/home-assistant/home-assistant/automations/README.md#restore-from-git-disaster-recovery)),
then refresh the snapshot in a PR. Diff live vs git before copying anything in
— the 2026-10-26 drift would have been silently overwritten otherwise. Avoid
editing scenes in HA's scene editor: it applies the scene to the house while
you edit.

### See what happened

- **Traces (best):** Settings → Automations & scenes →
  *Kitchen ceiling lamps - match brightness to active scene* → ⋮ → Traces. Each run shows the
  trigger (`power_on` / `scene` / `sun`, or none for a manual run), the
  `targets` list, which branch ran, `last_scene`, and the exact `light.turn_on`
  data. HA keeps the last 5 runs only.
- **Something else changed the lamps?** Logbook, filtered to the kitchen and
  to automations, around the time it happened. Brightness-only changes are not
  logged — match timestamps.
- **From a shell** (token via stdin, never printed):

```bash
kubectl get secret -n home-assistant home-assistant-prometheus-token \
  -o go-template='{{ index .data "token" }}' | base64 -d |
kubectl exec -i -n home-assistant deploy/home-assistant -c home-assistant -- sh -c '
  read -r T
  for e in sun.sun light.kitchen_ceiling_lamp_left light.kitchen_ceiling_lamp_right \
           automation.kitchen_ceiling_lamps_match_brightness_to_active_scene; do
    curl -s -H "Authorization: Bearer $T" http://127.0.0.1:8123/api/states/$e; echo
  done' |
jq -c '{e: .entity_id, s: .state, b: .attributes.brightness, k: .attributes.color_temp_kelvin,
        next_setting: .attributes.next_setting, last: .attributes.last_triggered}'
```

  Brightness is 0–255 (255 = 100 %, 102 = 40 %, 38 = 15 %, 8 = 3 %).

- **Which scene counts as "last":**

```bash
kubectl get secret -n home-assistant home-assistant-prometheus-token \
  -o go-template='{{ index .data "token" }}' | base64 -d |
kubectl exec -i -n home-assistant deploy/home-assistant -c home-assistant -- sh -c '
  read -r T; curl -s -H "Authorization: Bearer $T" http://127.0.0.1:8123/api/states' |
jq -r '.[] | select(.entity_id | startswith("scene.")) | "\(.state)  \(.entity_id)"' | sort
```

  The newest timestamp among the nine tracked scenes wins.

- **Resync now:** run the automation (UI "Run", or `automation.trigger`). It
  re-applies the current day/night value to every powered lamp.

### Tune it

| Want to change | Where (in the automation) |
|---|---|
| A scene's night brightness | `brightness_map` (percent; `0` = off; missing = 100) |
| Daytime level or colour | the first `choose` branch: `brightness_pct: 100`, `color_temp_kelvin: 5000` |
| Night colour | `color_temp_kelvin: 2732` in the last `light.turn_on` |
| Sunrise/sunset fade | `fade` variable (`60` for `sun`, `0.5` otherwise) |

Then `automation.reload`, check the automation still reads `on` (an invalid
config shows `unavailable`), and refresh the git snapshot.

### Add or rename a house scene

Update **three** lists or the kitchen silently ignores it:

1. the `scene` trigger's `entity_id` list (otherwise tapping it does not
   re-apply the kitchen);
2. `tracked_scenes` (otherwise it never counts as "last");
3. the Scenes dashboard's `&scene_tile` list (the highlight). The dashboard is
   **not** on the PVC: `/config/dashboards/` is a read-only ConfigMap mount
   built from `configmap.dashboards.data."scenes-dashboard.yaml"` in
   `argocd/home-assistant/home-assistant/values/microk8s.yaml`, so this one is
   a PR, deployed by ArgoCD (the staging dashboard's `&scene_tile_staging` is a
   fourth copy, optional);

plus a `brightness_map` entry if 100 % is not right for it. **Do not add the
kitchen lamps or `light.kitchen_ceiling_lamps` to the new scene** — see
[home-assistant-scenes.md → 2b](home-assistant-scenes.md#2b-motion-automated-lights--never-in-a-scene).

### Revert

The pre-2026-10-26 behaviour (scenes set the kitchen; automation only on
power-on) is preserved: per-scene values in the
[automations README → Revert](../../argocd/home-assistant/home-assistant/automations/README.md#revert-to-the-pre-2026-10-26-kitchen-behaviour),
byte-exact files on the PVC as `/config/{automations,scenes}.yaml.bak-20261026-pre-kitchen`,
and in git as the first commit of #1398 (`git fetch origin pull/1398/head`).

## Known limits

- **Power-on flash.** The bulb shows its own power-on default for a moment
  before HA sets it. What that default is lives in the Hue app (per-bulb
  "power-on behavior"), not in this repo.
- **A UI dim sticks** until the next scene change, sunrise/sunset, or power
  cycle; a UI *switch-on* is overridden immediately (it is a `power_on`).
- **The scene list is written twice** in the automation (trigger and
  `tracked_scenes`) because HA state triggers cannot take a template.
- **Sunrise side effect.** `Lights out at sunrise` used to switch a powered
  kitchen off at sunrise −10; it now sets it (lit, or switched off by Movie
  time) to 40 % warm until sunrise ten minutes later.
- **Not yet observed live at the time of writing:** a real scene tap, a
  sunrise/sunset crossing, and a motion power-on under the new automation
  (each path was checked by rendering its templates in HA and by a manual
  run). The first trace of each confirms it.

## Related

- [automations README — kitchen section](../../argocd/home-assistant/home-assistant/automations/README.md#kitchen-ceiling-lamps--match-brightness-to-active-scene-id-1780177200000) — trigger/race reference and revert data
- [home-assistant-scenes.md](home-assistant-scenes.md) — scene conventions; 2b covers motion-automated lights
- [home-assistant-dashboards.md](home-assistant-dashboards.md) — the Downstairs dashboard's Kitchen tiles
- [agent-reader.md → HA-upkeep cron](agent-reader.md#ha-upkeep-cron-scene--light-naming--dashboard-sync) — why upkeep never re-adds the kitchen lamps
