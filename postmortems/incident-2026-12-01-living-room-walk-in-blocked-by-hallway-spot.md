# Incident 2026-12-01: living room lights did not come on at night (hallway-powered spot)

## Summary

On the evening of 2026-12-01 the owner walked through the dark living room
several times and the lights stayed off. The presence sensors saw him every
time. The walk-in automation (`living_room_lights_on_when_entered`) did nothing
because one of its conditions, "every Living Room area light is off", was
false: `light.living_room_ceiling_spot_1` reported `on` at 100%.

Spot 1 is inside the apartment but wired to the building's hallway circuit. It
is unpowered (`unavailable`) through the day and gets power, coming on at
100%, when the doorman switches the hallway lights on in the evening. That
evening it came back 14 minutes after the off automation had darkened the
room, so from then on the walk-in automation was blocked for the evening.

No data lost. Nothing else was affected: the off automation, the saved room
(`scene.living_room_before_auto_off`) and the other rooms behaved as
designed.

## Impact

- The living room did not light on walk-in from the moment the hallway power
  returned until the owner intervened by hand, about 45 minutes later. He had
  to ask why; nothing reported the block.
- Likely also on 2026-11-30: spot 1 came back one minute after the automatic
  off, and the walk-in automation did not run that evening either (last run
  2026-11-29). Not confirmed: the room was lit by other means that evening
  (the off automation ran twice more later on).
- On 2026-11-29 it worked: spot 1 came back a few minutes before Normal at
  sunset and the automatic off, which then switched spot 1 off with the rest
  of the room, so the next walk-in found every light off.

So whether the walk-in worked depended on whether the hallway power came back
before or after the room's automatic off.

## Timeline (relative)

From the Home Assistant Prometheus export
(`homeassistant_binary_sensor_state`, `homeassistant_light_brightness_percent`,
`homeassistant_entity_available`, `homeassistant_last_updated_time_seconds`).
H+0 is the moment the hallway power returned on 2026-12-01.

| Time | Event |
|---|---|
| Morning | Spot 1 `unavailable` (hallway lights off), as every day since at least 11-28 |
| H-19 min | `lights_normal_at_sunset`: scene Normal (`people_home` was 1) |
| H-14 min | `living_room_lights_off_when_empty`: room empty 10 min, snapshot saved, living room off. Spot 1 still unavailable, so not in the snapshot and not switched |
| H+0 | Spot 1 available again, reporting `on` at 100% |
| H+32 min | Presence group `off` -> `on` (owner walks through). Walk-in automation: light check fails, no action |
| H+40 to H+43 min | Presence group `on` twice more. Same result |
| H+43 min | Spot 2 available again after being unavailable for about six hours |
| ~H+45 min | Owner reports the dark room |

The walk-in automation's `last_triggered` stayed at its 2026-11-29 value
throughout, so it did not run its actions.

## Root cause

The enforcing layer is the walk-in automation's template condition:

```
area_entities('living_room') | select('match', 'light[.]')
  | select('is_state', 'on') | list | count == 0
```

It treats any light that reports `on` as "someone already set this room", and
the rule exists so that walk-in never overrides a scene that is showing. Spot 1
breaks the premise: it reports `on` because the building powered it, not
because anyone set it. This bulb comes on at full brightness when its power
returns, and its power is switched by the doorman on a schedule
the house does not control.

Contributing: the off automation's "room is lit" condition had the mirror
problem. Spot 1 alone counted as lit, so the next automatic off would have
saved "only spot 1 on" as the room, overwritten the real snapshot, and the
next walk-in would have restored just spot 1. It had not happened yet on 12-01
because the presence group's 10-minute off timer did not fire again before the
fix.

## Fix

Owner's decision (2026-12-01): spot 1 stays on as an entry light, because the
sensors only see someone once they are past spot 3. So the presence
automations ignore it rather than switch it off.

In the `living_room_presence.yaml` package
(`argocd/home-assistant/home-assistant/values/microk8s.yaml`), every
`area_entities('living_room')` list now rejects
`light.living_room_ceiling_spot_1` and `light.living_room_ceiling_spots` (the
six-spot group, which reads `on` whenever spot 1 is on, and switching which
would switch spot 1):

- walk-in "every light is off" check;
- off "room is lit" check;
- the snapshot's entity list;
- the off action, now `light.turn_off` on that list instead of `area_id`;
- `script.living_room_apply_scene_lights` (the Normal fallback).

Scenes and the dashboard still control spot 1 as before.

Doc: [home-assistant-living-room-presence.md](../services/home-assistant-living-room-presence.md#entry-light-ceiling-spot-1).

## Why it was missed

- The rule "any light on means hands off" was designed on 2026-11-13 without
  checking which living room lights can turn themselves on. Spot 1's daily
  `unavailable` window was visible in Prometheus all along.
- A failed condition leaves only an automation trace, which nobody reads. No
  notification covers "the presence sensor saw someone at night and nothing
  happened".
- It worked on 11-29 by ordering luck, which is the evening the owner would
  have been checking.

## Operator errors (agent)

- A first `git fetch` in the investigation used SSH and prompted for the key
  passphrase; it was killed and redone over HTTPS, as the repo's standing
  rule says.
- The first proposed fix was to switch spot 1 off whenever it came back into
  a dark room. The owner wants it on as an entry light, which the agent had not
  asked about. Dropped before any code was written.

## Verification

After the merge has rolled out (HA restarts):

```bash
# Running config carries the exclusion (expect 5)
kubectl -n home-assistant get configmap -o yaml | grep -c "reject('in', \['light.living_room_ceiling_spot_1'"
```

Live, in the evening with spot 1 lit by the hallway power: leave the living
room for 10 minutes (the rest of the room goes dark, spot 1 stays on), then walk
in. The room comes back. In Prometheus,
`homeassistant_last_updated_time_seconds{entity="automation.living_room_lights_on_when_someone_walks_in_at_night"}`
moves to the walk-in time.

## Prevention

Landed (this PR):

- Spot 1 and the spots group excluded from every presence-automation light
  list, so a building-powered light can no longer block walk-in or poison the
  saved room.

Open:

- #2248: the same block can come from any bulb that reconnects reporting `on`;
  spot 2 drops out several times a day. Options there: fix spot 2, make the
  check ignore just-reconnected lights, and notify when walk-in is suppressed.
