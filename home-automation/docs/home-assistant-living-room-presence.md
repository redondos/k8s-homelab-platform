# Home Assistant: living room presence (Aqara FP2)

Presence sensing for the living room with two Aqara FP2 mmWave sensors. It
sends three Telegram notifications ("shadow mode", they switch nothing) and,
since 2026-11-13, drives two automations that switch the living room lights.
The lights automations are an experiment: see
[Before the lights automations](#before-the-lights-automations-and-how-to-go-back)
for what the house did without them and how to go back.

## Hardware and pairing

- FP2 #1: `Presence-Sensor-FP2-B0DC`, model PS-T02E, firmware 1.3.6, on the
  Nest Wifi network. Wall-mounted at 2 m (Aqara recommends 1.4-1.8 m; the owner
  chose to keep 2 m).
- Paired to HA through the HomeKit Device integration (`homekit_controller`)
  after removal from Apple Home. Zones are still edited in the Aqara app.
- HA device "Living room presence - entrance", area `living_room`. It is
  mounted in a corner and cannot see the far end of the room (about 10 m long).
- FP2 #2: `Presence-Sensor-FP2-B5E2`, model PS-T02E, firmware 1.3.3 (older than
  #1), added 2026-11-13. HA device "Living room presence - piano". It is at
  the other end of the same wall as #1. It was first added to Apple Home,
  where HA could not see it: an FP2 accepts one HomeKit controller, so it had
  to be removed from Apple Home and paired to HA with its HomeKit code.
- Placement rule for two FP2s: neither should be inside the other's detection
  range, or they produce ghost presence. Here each is inside the other's
  120 degree wedge but beyond the 8 m range. If the group shows phantom
  presence, check this first.
- Both feed the group `binary_sensor.living_room_presence` ("Living room
  presence"), defined in the `living_room_presence.yaml` package. Automations
  use the group, never a single sensor.

## Entities

| Entity | What it is |
|---|---|
| `binary_sensor.living_room_presence` | Group: on when either FP2 reports presence. The whole-room signal. |
| `binary_sensor.living_room_presence_entrance` | FP2 #1 whole-sensor presence (HomeKit "Presence Sensor 1") |
| `binary_sensor.living_room_presence_entrance_pool_table` | FP2 #1 zone: pool table |
| `binary_sensor.living_room_presence_entrance_bar` | FP2 #1 zone: bar |
| `binary_sensor.living_room_presence_entrance_side_couch` | FP2 #1 zone: side couch |
| `sensor.living_room_presence_entrance_light_level` | FP2 #1 illuminance |
| `binary_sensor.living_room_presence_piano` | FP2 #2 whole-sensor presence |
| `binary_sensor.living_room_presence_piano_bar` | FP2 #2 zone: bar (its only zone; the bar is zoned from both sensors) |
| `sensor.living_room_presence_piano_light_level` | FP2 #2 illuminance |

Zone display names are `<sensor name> - <zone> zone`, for example "Living room
presence - piano - bar zone". The sensor is named after where it is mounted,
so "piano bar" without the separator reads as one thing. Entity IDs cannot
carry the separator and stay `..._<sensor>_<zone>`.

Deleting a zone in the Aqara app removes its entity from HA. Drawing it again
brings the entity back with the same entity ID and name: the side couch zone
was deleted and re-created by the owner on 2026-11-13 and needed no rename.

How zones reach HA (verified 2026-11-13):

- A Detection Zone drawn in the Aqara app appears in HA on its own within
  minutes as "Presence Sensor N", numbered in creation order. No reload or
  re-pair is needed, and a reload changes nothing.
- "Exits and Entrances", "Edge" and "Interference Source" are painted layers,
  one of each per sensor, and export no entity.
- New zone entities arrive with the doubled
  `binary_sensor.living_room_living_room_presence_entrance_presence_sensor_fp2_b0dc_presence_sensor_N`
  ID, `name: null` and `has_entity_name: false`. Rename both the entity ID and
  the full display name through the websocket API
  (`config/entity_registry/update`); see
  [conventions](home-assistant-conventions.md#renaming-entities--mechanism-and-what-does-not-follow-the-rename).
- The sensor tracks several people internally, but HomeKit exports only on/off
  per zone. There is no people count in HA.

Only zone an area if an automation would act on it. Walkways and open floor stay
unzoned: the whole-sensor entity already covers them, and walkway zones flap.

## Shadow-mode notifications

Package `living_room_presence.yaml` in
`argocd/home-assistant/home-assistant/values/microk8s.yaml`.

| Automation (`id`) | Fires when | Why |
|---|---|---|
| `living_room_presence_clear_notify` | The group goes `on` -> `off` after at least 10 minutes on | If someone is still in the room when the message arrives, the sensor dropped a still person |
| `living_room_presence_nobody_home_notify` | The group is on for 2 minutes, or `input_number.people_home` has been 0 for 5 minutes, and both hold together | Either the sensor sees a ghost or the entrance counter drifted to 0 ([incident 2026-11-06](../operations/incident-2026-11-06-floor-correction-stale-presence.md)) |
| `living_room_presence_empty_but_people_home_notify` | The group has been off for 13 hours and `input_number.people_home` is above 0 | The counter is stuck above 0 in an empty house. The owner's most common counter fault: several people leave at once and the camera counts fewer |

Limits of the 13 hour alert:

- The sensors only cover the living room. Someone who is home for 13 hours
  without passing through it sets it off too.
- It fires once, when the 13 hours are reached, and only if the counter is
  above 0 at that moment. It does not repeat while the house stays empty.
- An HA restart restarts the 13 hours, and every merge that touches the HA
  values restarts HA.
- It needs both FP2s to report `off`, so a dropped sensor cannot set it off.

Why the stuck counter matters: nothing in the config uses the number itself,
only whether it is zero, plus "first in" (a crossing brings it to exactly 1)
and "last out" (exactly 0). With the counter stuck above 0 in an empty house,
Nighttime is not set on leaving and Normal is not set on the next arrival.

Zone changes do not notify. The pool table and bar zones flip constantly.

Until 2026-11-13 both automations watched FP2 #1 alone. The first real "went
clear" message (that day, after 28 min 45 s on) was delivered; whether
it was a true clear is not known. The 3-4 day trial restarts from the day the
group went live.

The owner chose to start the lights automations on 2026-11-13 without waiting
out the trial. The notifications stay on: a "went clear" message 10 minutes
before the lights go off is the record of whether the clear was real.

## Lights automations

Same package, `living_room_presence.yaml`. Two automations and one script.

Both automations are **night only**, and that is the first condition each one
checks: from 15 minutes before sunset until sunrise, the same window as
"Lights normal at sunset". By day neither does anything. In particular the
kitchen lamps also come on during the day, and that signal is ignored.

### Off: `living_room_lights_off_when_empty`

Turns off every light in the Living Room area except the entry light
(`light.turn_off` on the area's lights, listed when it runs, so a light added
to the area later is included). See [Entry light](#entry-light-ceiling-spot-1).

- Runs when the presence group has been off for 10 minutes, when a kitchen
  ceiling lamp stops being `on`, or once at 10 minutes before sunset. The last
  one exists because "Lights normal at sunset" lights the house 5 minutes
  earlier, and a room that is already empty gives the other two triggers
  nothing to fire on.
- Every time it requires all of: it is night, the group off for at least 10
  minutes, both FP2s reporting `off`, and neither kitchen ceiling lamp `on`.
- The kitchen has no presence sensor in HA. Its two ceiling lamps
  (`light.kitchen_ceiling_lamp_left` / `_right`, Hue) are powered by a
  standalone motion sensor with a 10 minute hold, so "lamps on" stands for
  "someone is in the kitchen". The second trigger is why the living room goes
  dark the moment the kitchen lamps go off, with no second 10 minute wait.
- The group reads `off` when one FP2 is `off` and the other is `unavailable`.
  That is why the condition checks both sensors and not only the group: a
  dropped sensor must not switch the lights off.
- It runs under any scene, Bedtime and Nighttime included.

Not verified: how long HA takes to stop reporting the kitchen lamps as `on`
after the motion sensor cuts their power. They are Hue bulbs, so the bridge has
to notice they are unreachable first. Until then the living room lights stay
on, which is the safe direction.

### On: `living_room_lights_on_when_entered`

Runs when the group goes `off` -> `on` at night.

What it turns on:

| Case | Result |
|---|---|
| The entrance counter says nobody is home (`input_number.people_home` is 0) | The whole-house **Normal** scene (`scene.normal`), which also discards any snapshot. Someone walked into an empty house and the counter missed the entry; had it counted it, its first-in Normal would already be showing. Owner decision 2026-12-02 ([incident](../operations/incident-2026-12-02-walk-in-restored-nighttime-into-empty-house.md)). An unavailable counter is treated as not empty. |
| Someone is home, and the off automation switched the lights off, and since then nobody has walked in and no scene has run | Exactly what was showing when they went off, lights dimmed by hand included. Under any scene, Bedtime and Nighttime included, and however long ago. **Whatever else is on**: a bulb that came back from `unavailable` reporting `on` no longer blocks it (owner decision 2026-12-02, #2248). |
| Nothing to restore (HA restarted since, a scene ran since, or the lights were switched off by hand), and every Living Room area light but the entry light is off | The living room part of Normal: every Living Room area light at the state Normal stores for it |
| Nothing to restore and some light is on, dimmed included | Nothing. So without a snapshot it never overrides a scene that is showing. |

Until #2248 the "every light off" check guarded both cases. Spot 2 drops to
`unavailable` several times a day, and a bulb that reconnects reporting `on`
blocked the walk-in for the rest of the evening, silently.

`living_room_snapshot_discard_on_scene` deletes the snapshot whenever any
scene is activated (it matches the `scene.turn_on` service call, so it covers
scenes added in the UI later and excludes the walk-in's own restore). Without
it, the snapshot from an overnight auto-off would survive into the next evening and
override the Normal that sunset or the entrance counter set. With it, "a
snapshot exists" still means "the last thing that happened to these lights was
an automatic off".

This is the owner's split (2026-11-13): the presence sensors pause and resume
the room, and the entrance counter resets it. Normal for a return home
is the job of `automation.occupancy_night_scene_on_first_in_last_out` and
"Lights normal at sunset", which activate the Normal scene and so also refresh
what the next automatic off will remember. Two other rules were designed the
same day and set aside; see
[Ideas set aside](#ideas-set-aside-may-be-revisited).

- Just before switching the lights off, the off automation saves the state of
  every available Living Room area light but the entry light as
  `scene.living_room_before_auto_off`
  (`scene.create` with `snapshot_entities`).
- The snapshot is deleted once it has been restored, and whenever a scene
  runs, so it is used at most once, and "a snapshot exists" means "the last
  thing that happened to these lights was an automatic off".
- It is not stored in `scenes.yaml` and does not survive an HA restart. After
  a restart the next walk-in gets Normal.
- The off automation does nothing when every living room light is already
  off (the entry light aside), so a dark room never overwrites the snapshot.
- Lights switched off by hand are not snapshotted. Walking in after that gets
  Normal.
- The on automation does not run by day, so a snapshot taken at night can
  outlive the day. The next automatic off replaces it. It would only be
  restored stale if the lights were then switched off by hand before any
  automatic off, and someone walked in at night.
- Arriving home at night: the entrance crossing sets Normal for the whole
  house. If the presence sensor fires first, the counter still reads 0, so the
  walk-in sets Normal too and the counter's Normal repeats it. If the counter
  misses the entry altogether, the walk-in's Normal is the only one
  (2026-12-02: before that branch existed, a missed entry restored the
  last-out Nighttime at about 3%).
- While a missed entry leaves the counter at 0 with someone home, every
  walk-in gives Normal instead of a restore, until the counter is right again
  (the next counted crossing, or a correction from the dashboard or the
  daily reconcile prompt). The walk-in deliberately does not write 1 into the
  counter: writing 1 into a home that was really empty is what suppressed the
  first-in scene in
  [incident 2026-11-06](../operations/incident-2026-11-06-floor-correction-stale-presence.md).

### Entry light: ceiling spot 1

`light.living_room_ceiling_spot_1` is inside the apartment but wired to the
building's hallway circuit. When the doorman switches the hallway lights on
in the evening the bulb gets power and comes on at 100%; when they go off in the
morning it becomes `unavailable`. That cannot be rewired for now.

The owner wants it on (2026-12-01): coming in from outside, the sensors only
see someone once they are past spot 3, and spot 1 means the room is not dark
until then. So none of the presence automations reads or switches it:

- It does not count as "a light is on" for the walk-in check, and not as "the
  room is lit" for the off check. Before this, spot 1 coming back at 100% made
  the walk-in automation do nothing all evening
  ([incident 2026-12-01](../operations/incident-2026-12-01-living-room-walk-in-blocked-by-hallway-spot.md)).
- The off automation leaves it on, it is not in the saved room, and the
  Normal fallback does not set it.
- `light.living_room_ceiling_spots` (the group of all six spots) is excluded
  too, because it reads `on` whenever spot 1 is on, and switching it would
  switch spot 1. Spots 2-6 are still handled one by one.
- Scenes and the dashboard still control spot 1 as before. A scene that turns
  it off leaves it off until the hallway power cycles or a scene turns it on.

The exclusion is the list
`['light.living_room_ceiling_spot_1', 'light.living_room_ceiling_spots']`,
repeated in each template of the package. To exclude another light, add it
to every copy of the list.

### How the living room part of a scene is applied

Normal is a UI scene covering the whole house (41 entities, 21 of them living
room lights). Activating it from this automation would change other rooms.

`script.living_room_apply_scene_lights` instead reads the scene's stored
states from `/config/scenes.yaml` at the moment it runs
(`shell_command.living_room_scene_states`, read-only), keeps the living room
lights, and passes them to `scene.apply`.

- There is no "Living room normal" scene. Editing Normal in the UI is picked
  up on the next run, and nothing here can write back to Normal.
- `scene.apply` does not activate a scene, so the "last scene" stays what it
  was and the kitchen brightness automation does not fire.
- A light the scene stored as `unavailable` is skipped.
- The scene is looked up by id (Normal is `1776392017298`). Deleting and
  re-creating it in the UI gives it a new id; the script then stops with an
  error in its trace, and the id in the package needs updating.

### Known consequences, and the owner's decision on them

- Bedtime leaves 14 living room lights on dim and Nighttime leaves 10. Ten
  minutes after the room empties, the off automation turns those off too. The
  next person to walk in gets those dim lights back, if someone is home; walking
  into an empty house gets Normal.
- Nighttime is what the house is set to when the last person leaves at night.
  With this change the living room goes fully dark 10 minutes later.
- Part of the reason Nighttime left lights on was so that people who cannot
  control the smart home could see when they walk in. The owner accepted
  losing that on 2026-11-13: with the presence sensors the lights come back
  when someone walks in. The owner said this may be revisited. To restore it, make
  the off automation skip when the last scene is Bedtime or Nighttime.
- Movie time and Dim: while someone is in the room and the sensor sees them,
  nothing turns off. If the room reads empty for 10 minutes anyway (everyone
  left for a while, or the sensor lost a person sitting still), the lights go
  off, and walking back in restores what was showing. A
  "went clear" message with someone still on the couch is the sign of the
  second case.
- By day nothing here runs, so lights left on in an empty room during the day
  stay on, as before.

### Ideas set aside, may be revisited

Both were written and rendered on 2026-11-13 and removed before the first
merge. The owner may want either back. The code is in the branch history of
the pull request that added the lights automations (commits "switch the living
room lights from presence" and "restore the living room lights when back
within the hour").

- **Spots only after Bedtime or Nighttime.** When the most recently activated
  scene was Bedtime or Nighttime, walking in turned on only the six ceiling
  spots, at the levels that scene stores for them, instead of restoring the
  room. The "last scene" is the scene entity with the newest state, since a
  scene's state is its last activation time. Dropped because the owner sets
  those scenes on purpose when going to bed, so restoring them is what is
  wanted. It would come back as the first branch of the on automation.
- **Normal after an hour away.** Walking in restored the snapshot only if the
  lights had gone off less than an hour earlier, and applied the living room
  part of Normal after that. The age was read from the snapshot entity's
  `last_changed`, which is the time of the automatic off because
  `scene.create` removes and re-adds the entity. Dropped because Normal is
  already set by the sunset automation and by the first person home, so the
  remembered state is never older than that evening. It would come back as an
  age check on the restore branch.

## Before the lights automations, and how to go back

Until 2026-11-13 nothing switched living room lights because of presence. What
controlled them, and still does, unchanged:

| Automation | What it does |
|---|---|
| `automation.lights_normal_at_sunset` | 15 minutes before sunset, if `input_number.people_home` is above 0: scene Normal |
| `automation.lights_out_at_sunrise` | 10 minutes before sunrise: scene Lights out |
| `automation.occupancy_night_scene_on_first_in_last_out` | At night, on an entrance crossing: first person in sets Normal, last person out sets Nighttime |
| `automation.kitchen_ceiling_lamps_match_brightness_to_active_scene` | Sets the kitchen ceiling lamps to the active scene's brightness when they power on or a scene changes |
| Scenes dashboard and manual control | Everything else |

Between those events the lights stayed as the last scene left them, whether or
not anyone was in the room.

The lights automations add to this and change none of it. To go back:

- **Now, no deploy:** in HA, Settings -> Automations, turn off "Living room
  lights — off when the room is empty" and "Living room lights — on when
  someone walks in at night". HA remembers the switch across restarts. This is
  the whole revert: the script and the shell command do nothing unless the
  "on" automation calls them.
- **For good:** revert the commit that added them. It touches only the
  `living_room_presence.yaml` package and this page.
  `git log --oneline --grep "living room lights" -- argocd/home-assistant/home-assistant/values/microk8s.yaml`
  finds it. Merging the revert restarts Home Assistant.

The two "(shadow)" notification automations are separate and are not part of
the revert.

### Delivery: Telegram

Messages go to the same bot (`@homelab_bot`) and chat as the n8n entrance
alerts ([n8n-frigate-occupancy.md](n8n-frigate-occupancy.md)).

- The bot token is the SopsSecret
  `argocd/home-assistant/home-assistant/secrets/telegram-bot-credentials.yaml`,
  injected into the HA pod with `envFrom` as `TELEGRAM_BOT_TOKEN`.
- The sender is a `shell_command` that runs `curl`, not a `rest_command`. HA
  logs the full URL of a failed `rest_command`, and the Telegram Bot API takes
  the token in the URL path, so a timeout would write the token to the log.
- A `shell_command` only goes through a shell (and so only expands
  `${TELEGRAM_BOT_TOKEN}`) when its text has no template. That is why each
  message is its own static command. Do not add `{{ ... }}` to them.
- Egress needs no new rule: `home-assistant-allow` already permits external
  TCP 443.

Send a test from Developer Tools -> Actions: `shell_command.telegram_living_room_clear`.
A non-zero `returncode` in the response means the send failed; `22` is an HTTP
error from Telegram (for example 401 after a token revoke).

### Rotating the bot token

See the header of `telegram-bot-credentials.yaml.example`. The same bot is used
by n8n, so update the n8n Telegram credential in the same sitting. The HA pod
must restart to pick up a new value.
