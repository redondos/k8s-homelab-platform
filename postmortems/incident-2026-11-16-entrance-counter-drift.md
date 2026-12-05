# Incident: entrance counter drifted three above the true occupancy

**Date:** 2026-11-15 to 2026-11-16
**Duration:** `people_home` was wrong for about 22 h: one too high from the first window (W1) on 11-15, three too high from the last (W5), until the owner reset it the next day.
**Data loss:** none.

Crossing windows are labelled W1-W5 in the order they happened; counts are
given relative to the true occupancy.

## Summary

The entrance counter (`argocd/home-assistant/entrance-counter`, image 0.1.2)
counted one exit too few in W1, invented one entry in W3, and counted only
the return half of a walk to the door in W5. Home Assistant mirrored the
count into `input_number.people_home`, which ended three above the number of
people actually home. The "implausible count" alert fired about 15 minutes
after W5 and reached the owner, who reset the count the next day.

All three errors have one root cause. The counter decided direction with a
vertical line at normalized x = 0.565, but the camera looks *down* the
hallway: the door is at the far end, and walking out means moving away from
the camera, not sideways. Next to the camera the line runs through the
middle of the hallway, and at the door people barely reach the line's band.

## Impact

- `people_home` was 1-3 higher than the truth for about 22 h.
- Anything keyed on the count saw the wrong value. By the automation's logic,
  `occupancy_night_scenes` could not fire: `scene.nighttime` needs a `left`
  that makes the count 0 (the home emptied in W3 with the count still at 2),
  and `scene.normal` needs an `entered` that makes it 1 (the W4 arrival
  started from 2, not 0). HA's history was not checked to confirm what the
  lights did.
- Not affected: Frigate, recordings, the n8n pushes (one per counted
  crossing, so they matched the wrong count), and every other automation.

## Ground truth

From the recorded footage (1 fps contact sheets of each window) and the
owner's account.

| Window (11-15) | What happened | True change | Counter | Error |
|---|---|---|---|---|
| W1 | A man walks out. A woman walks out, comes back in, walks out again. | -2 | -1 | +1 |
| W2 | Two people come in, one at a time. | +2 | +2 | 0 |
| W3 | Someone walks to the door and back, crouches next to the camera for ~30 s, goes inside. Then two people leave, one after a trip back for something. | -2 | -1 | +1 |
| W4 | Two people come in together. | +2 | +2 | 0 |
| W5 | Three walks to the door and straight back. | 0 | +1 | +1 |

The errors sum to +3: the count was right before W1 and ended three too high.

## Timeline

| When | Evidence | What happened |
|---|---|---|
| 11-15, before W1 | Prometheus `homeassistant_number_state{entity="number.entrance_counter_people_home"}` | Count correct. |
| W1, T+0 | counter log `left (track 3)` | The man's exit counts. The woman's first exit does not: her track dies mid-hallway (foot y 0.72) and she reappears at the door as a new track, born on the door side. |
| W1, T+68 s and T+83 s | counter log | Her return and second exit count. Error +1. |
| W2 (two entries 11 min apart) | counter log | Two real entries. Error +1. |
| W3, first 26 s | counter log `left (track 0)`, `entered (track 0, conf 0.19)`, `entered (track 2, conf 0.63)` | The walk to the door and back counts left + entered. Then a person crouching next to the camera, across the middle of the frame, crosses x = 0.565: one invented `entered`. |
| W3, about 90 s later | counter log | Two exits and a round trip count. Error +2; home actually empty. |
| W4 (two entries 1 s apart) | counter log | Two real entries. Error +2. |
| W5, T+0 | counter log `entered (track 0)` | The walk out is not counted (x peaks at 0.64, inside the 0.615 band edge for too few frames at 7-8 fps), the walk back is. Error +3. |
| W5, T+78 s to T+125 s | counter log | Two more round trips, each counted both ways. Error +3. |
| ~15 min after W5 | owner | `occupancy_implausible_count` push received (count above the expected occupancy for 10 min). |
| 11-16 | Prometheus, both entities | Owner resets `input_number.people_home` to the true count; the reverse sync sets the counter to match. |

The counter's log has no other crossings on 11-15. Stream-gap track resets
(222 in 30 h, #2086) did not fall in any of these windows.

## Root cause

**The counting geometry did not match the camera.** 0.1.2 counted a crossing
when a box's horizontal centre moved across x = 0.565 and held beyond a
+/- 0.05 band (0.515 / 0.615) for 2 frames. The x-geometry was inherited from
the n8n counter, whose gates were fitted on Frigate `path_data` x values.
In this camera's perspective, x only stands in for depth along the walking
line from the camera (bottom left) to the door (top centre):

- Next to the camera, x = 0.565 is the middle of the hallway. Someone
  crouching or moving across there crosses the line without going anywhere
  (W3).
- At the door, people stand at x 0.60-0.65, just past the 0.615 band edge.
  Whether a walk out counts depends on a few frames of timing, so the same
  footage replayed at a steady 10 fps counted the W5 walk out, while live
  at 7-8 fps it did not.
- A track's first side came from its position. A person lost while walking
  away and re-found at the door was born on the door side, so their exit
  never counted (W1).

## Fix

Image 0.2.0 (`docker/entrance-counter/counter.py`, `ZoneCounter`) uses depth:
the box's foot point (bottom edge / frame height). The door zone is foot
y <= 0.68 (people at the door stand at 0.52-0.65) and the interior zone is foot
y >= 0.80 (anyone next to the camera touches the bottom edge, 0.92-1.0).
Moving between the zones counts, with 3 frames of confirmation. Nothing in
between counts. A track lost between the zones leaves its side to a new track
that starts close to it within 12 s, but only if it was seen for 10+ frames in
its own zone, so tracker ghosts cannot pass a side along.

Rollout: build `docker/entrance-counter/build.sh 0.2.0`, merge the PR that
bumps `deployment.yaml` (one Application, `home-assistant-entrance-counter-resources`).
The retained MQTT state keeps the current count across the restart.

## Verification

- Replay of ten recorded clips through the real detector and tracker in a
  throwaway pod, scored against ground truth from the footage: the five
  2026-11-15 windows above, plus the four retained 2026-11-05/06 validation
  clips (a person lingering at the door, two short approaches, a group of two
  arriving, a single exit). 0.1.2: 8/10 windows right in replay (W1 and
  W3 wrong; live also got W5 wrong). 0.2.0: 10/10.
- Settings were swept on the recorded tracks: all ten are right for `NEAR_Y`
  0.76-0.84 x `FAR_Y` 0.66-0.70 x `MIN_CROSSING_FRAMES` 2-4.
- `test_counter.py` (run by the image build) pins each failure shape:
  movement across the frame next to the camera, a door round trip, an exit
  lost mid-hallway and re-found at the door, and a short ghost that must not
  hand off its side.
- Deploy: #2087 merged 2026-11-16 (`8321916b`). The Application
  went Synced/Healthy at that revision, the pod runs 0.2.0 and logs the zone
  config (`door zone foot y <= 0.68, interior foot y >= 0.80`), the first
  stats minute ran at 7.4 fps, and no control-plane alert fired.
- During the handover the old 0.1.2 pod counted four crossings in about
  90 s (left, left, entered, left), net -2, while one person actually left
  (net -1). HA corrected the count about 90 s later, and the owner confirmed
  the corrected number. Open: the first live crossings on 0.2.0.

## Why it was missed

- 0.1.2's validation (2026-11-06) replayed only door-area cases (a lingerer,
  a group, single exits) and took its ground truth from HA history and the
  n8n count, not from watching the footage. No case had someone moving across
  the frame next to the camera, or an exit whose track died halfway.
- Nobody checked the x-geometry against a frame of the current view. The
  2026-10-25 switch to the native 1080p stream noted that "the zone pixels and
  the n8n counter's normalized gates still hold", which was true of the gates
  and said nothing about whether x was the right axis.
- During this investigation the agent's own first reconstruction from
  Frigate's event metadata read W1 as one exit, not two, and could not
  account for the third extra person. Watching the footage settled it. Ground
  truth for this counter has to come from the footage.

## Prevention

| Item | Status |
|---|---|
| Depth-zone counting, orphan hand-off, regression tests | Landed in this PR (0.2.0) |
| Replay procedure: record tracks once, sweep settings, score against footage | Documented in `docs/services/entrance-counter.md` (Replay) |
| `occupancy_implausible_count` alert (count above the expected occupancy for 10 min) | Already in place; fired and was received this time |
| Stream gaps reset tracking (222 in 30 h); a reset mid-walk can still drop or invent a count | Open: #2086 |
| `person.owner` read `home` while the apartment was empty | Open: #1867 (evidence added) |
