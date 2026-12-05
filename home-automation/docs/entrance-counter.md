# Entrance Counter (YOLO + ByteTrack + depth zones)

Counts people entering and leaving through the apartment entrance with the
standard people-counting pipeline: detect people in every sampled frame, keep
identities with a multi-object tracker, count each track that moves between
a door zone and an interior zone.
It replaces the post-hoc direction heuristics in the
[n8n occupancy workflow](n8n-frigate-occupancy.md), which counts groups as one
person (Known Limitations 4 there).

**Status: live (cut over 2026-11-06).** It owns the occupancy count. HA
mirrors it into `input_number.people_home`, which every automation, scene and
dashboard keeps reading; n8n no longer writes it. See [Cutover](#cutover).

| | |
|---|---|
| Manifests | `argocd/home-assistant/entrance-counter/resources/` (Application `home-assistant-entrance-counter-resources`) |
| Image | `docker/entrance-counter/` -> `docker.example.home/entrance-counter:<tag>` (in-cluster buildah, `build.sh <tag>`) |
| Input | `rtsp://go2rtc.home-assistant.svc.cluster.local:8554/entrance_cam` (1920x1080 @ 20 fps H.264) |
| Output | MQTT on `mosquitto.home-assistant:1883`, Home Assistant MQTT discovery |
| Compute | CPU only (onnxruntime, 4 threads), sampled at 10 fps |

## Why

The n8n workflow reads Frigate's saved `path_data` after each event ends and
guesses direction from those sparse points. Groups break it in two ways:

1. Its dedupe stage keeps only one of several same-direction tracks whose
   door-line crossings are under 3 s apart, because Frigate sometimes makes
   duplicate tracks of one person. Two people walking together look exactly
   like that.
2. Frigate's tracker is built for NVR events, not counting; people who overlap
   in the side view often become one event.

Line crossing with a counting-grade tracker is the off-the-shelf answer
(Roboflow `supervision.LineZone`, Ultralytics `ObjectCounter`). ByteTrack in
particular keeps low-confidence boxes in a second association stage, which is
how it holds on to a partly hidden person instead of guessing about
duplicates afterwards.

The camera angle is still the limit: a side view down the hallway cannot
separate people who fully hide each other. Overhead mounting or presence
sensors (Aqara FP2, on order) are the long-term fix for "is anyone home".

## Pipeline

```
go2rtc RTSP -> decode every frame (reader thread keeps the newest)
            -> 10 fps sample -> YOLO11s ONNX, person class, conf >= 0.1, NMS 0.7
            -> ByteTrack (roboflow `trackers`)
            -> depth zones on the box's foot point: door y <= 0.68, interior y >= 0.80
               (3-frame confirmation, orphan hand-off)
            -> MQTT state + crossing events
```

- **Geometry**: the camera looks down the entrance hallway. The apartment side
  is next to the camera; the door and the elevator are at the far end, near
  the top centre of the frame. Walking out means walking *away* from the
  camera, so depth, not horizontal position, tells the two apart. Depth is the
  box's foot point (bottom edge / frame height): a person waiting at the door
  stands at 0.52-0.65, and anyone next to the camera touches the bottom edge
  (0.92-1.0).
- **Zones** (`FAR_Y` 0.68, `NEAR_Y` 0.80): a track's side is the zone it was
  last in. Holding the other zone for `MIN_CROSSING_FRAMES` (3) counts:
  interior -> door is `left`, door -> interior is `entered`. Nothing counts in
  the dead band between them, so waiting at the door, stopping halfway down the
  hallway, or moving around next to the camera never counts, and a walk to the
  door and back counts `left` + `entered` (net zero).
- **Orphan hand-off** (`ORPHAN_*`): someone walking away shrinks and the
  detector can lose them mid-hallway; the tracker then starts a new track at
  the door. A track lost in the dead band leaves an orphan with its side; a new
  track that starts within 0.15 (normalized distance) of it in the next 12 s
  takes that side over, so the exit still counts once. Only tracks seen for at
  least 10 frames and observed in their own zone leave orphans, so short
  tracker ghosts cannot pass a stale side along.
- **History**: up to 0.1.2 the counter used a vertical line at x = 0.565 with
  a +/- 0.05 band, inherited from the n8n counter's x-gates. That works for a
  straight walk but not here: next to the camera the line runs through the
  middle of the hallway, and at the door people only just reach the band edge
  (x 0.615). See the [2026-11-16 drift post-mortem](../operations/incident-2026-11-16-entrance-counter-drift.md).
- **Tracker settings**: `HIGH_CONF` 0.5 and `ACTIVATION_CONF` 0.45 (a new track
  needs a fairly confident box on 3 consecutive frames), lost-track buffer 3 s.
  Detections between 0.1 and 0.5 only extend existing tracks.
- **Stream gaps** over 5 s reset tracker and line state, so a stale track cannot
  be matched to whoever appears after a reconnect.
- **The model** (YOLO11s, COCO) is exported to ONNX in the image's first build
  stage; the runtime image has no torch. Ultralytics models are AGPL-3.0.

All knobs are environment variables in `counter.py` (`Config`).

## Home Assistant entities

Device **Entrance counter** (MQTT discovery, retained configs under
`homeassistant/*/entrance_counter/*/config`):

| Entity | Type | Meaning |
|---|---|---|
| `number.entrance_counter_people_home` | number (settable) | The occupancy count, mirrored into `input_number.people_home`. Setting either one reconciles the count. |
| `sensor.entrance_counter_entered` | `total_increasing` | Crossings counted as entered |
| `sensor.entrance_counter_left` | `total_increasing` | Crossings counted as left |
| `event.entrance_counter_crossing` | event (`entered`/`left`) | One event per crossing, with `tracker_id`, `confidence`, `occupancy` |
| `sensor.entrance_counter_processed_fps` | diagnostic | Frames processed per second over the last minute |

State lives in the retained topic `entrance_counter/state`
(`{"occupancy", "entered_total", "left_total"}`) and is restored from the
broker at start, so a restart keeps the count. Mosquitto persists retained
messages on its `data` PVC.

## Network

`home-assistant-allow-entrance-counter` (order 44) lets the pod reach go2rtc on
8554, which `home-assistant-deny-private` (order 50) would otherwise drop.
Mosquitto (1883) and DNS are already allowed for the whole namespace.

## Operations

```bash
export KUBECONFIG=$HOME/.kube/config.microk8s
kubectl -n home-assistant logs deploy/entrance-counter --since=1h | grep -E 'entered|left|stats'
kubectl -n argocd get application home-assistant-entrance-counter-resources \
  -o jsonpath='{.status.sync.status} {.status.health.status} {.status.sync.revision}{"\n"}'
```

Expected log lines: `stream opened`, `mqtt connected`, `restored state ...` (or
`starting from zero` on first run), `frame 1920x1080, door zone foot y <= 0.68,
interior foot y >= 0.80`, then one `stats` line a minute with `fps` near 10.

New image: bump the tag, run `docker/entrance-counter/build.sh <tag>` (it runs
`test_counter.py` inside the build), update `deployment.yaml`, then delete the
builder pod (`kubectl -n arc-runners delete pod entrance-counter-builder`).

## Cutover

Done on 2026-11-06, the same day as the shadow deploy: the owner chose to test
it by letting the real automations run on it. Wiring after the cutover:

| Piece | Where | What it does |
|---|---|---|
| `occupancy_mirror_entrance_counter` | HA package `frigate_occupancy.yaml` | Copies `number.entrance_counter_people_home` into `input_number.people_home` on every change and on HA start (the counter keeps counting while HA is down). Reads the current value, not the trigger's, so queued crossings cannot roll it back. |
| `occupancy_push_to_entrance_counter` | same | Any other write to `people_home` (backstop floor correction, the one-tap reset, a manual edit, a UI automation) is sent to the counter with `number.set_value`, so it sticks. The mirror's own writes are equal and skip. |
| `occupancy_night_scenes` | same | `scene.normal` on an `entered` crossing that makes the count 1, `scene.nighttime` on a `left` that makes it 0, only from sunset -15 min (when `Lights normal at sunset` fires) until sunrise (`sun` condition `after: sunset, after_offset: -00:15:00` OR `sun.sun` `below_horizon`; before 2026-11-07 it was `below_horizon` only, which left an arrival in the last 15 min before sunset with no scene once the sunset automation skips an empty home). Moved from n8n; driven by crossings only, not by manual edits. |
| n8n workflow `wJlVGINPgh1vfUZG` | repo JSON, applied live | Notifications only, triggered by `entrance_counter/crossing`: one push per counted crossing, direction and "People home" from the crossing ([#1844](https://github.com/example/homelab/issues/1844), since 15:31:35Z). Its counter and scene nodes are gone. |

The backstops (floor correction, implausible-count alert, 10:00 reconcile
prompt, stream-down alert) still act on `input_number.people_home`, and the
push automation carries their writes to the counter. Since 2026-11-06 the
floor correction fires only on a reported arrival of `person.owner`, not
on "counter 0 while person home"; see the changelog.

**Rollback:** n8n first, then HA, or both counters write for the minutes in
between. Put the pre-cutover workflow back on the live n8n workflow:
`git show b6e800ca^:argocd/tools/n8n/resources/workflow-frigate-smart-notifications.json`,
`PATCH /rest/workflows/wJlVGINPgh1vfUZG` with its nodes and connections, and
**publish** it (`POST /rest/workflows/wJlVGINPgh1vfUZG/activate` with the new
`versionId`; a PATCH alone changes only the draft, see the n8n doc). Then
revert #1839. To undo only the crossing-driven notifications, restore the
workflow from `50cb2df9` the same way.

## Tuning

Fitted on ten recorded clips (2026-11-05/06 validation set and the 2026-11-15
drift windows): every clip counts correctly for `NEAR_Y` 0.76-0.84, `FAR_Y`
0.66-0.70 and `MIN_CROSSING_FRAMES` 2-4; the defaults sit in the middle. If
walks that stop short of the door count as exits, lower `FAR_Y`; if real exits
are missed, raise it (`FAR_Y` 0.72 already missed one). If group members are
missed, lower `ACTIVATION_CONF`. If the camera is moved or re-aimed, refit the
zones. Check a change against recorded clips first (see Replay). Compare against who was actually
home with the HA history of `number.entrance_counter_people_home` and the
`entered`/`left` totals.

## Replay

To test a change against real footage without touching HA: fetch clips from
Frigate's API (`/api/entrance_cam/start/<ts>/end/<ts>/clip.mp4`, through a
port-forward: in-cluster pods in `ai` cannot reach Frigate's 5000), copy them
into a throwaway pod running the image, and feed frames to `PersonDetector` and
`LineCounter` at the 10 fps sample rate. Several `LineCounter`s with different
`Config` values can share one detector pass. Delete the pod and the local clips
afterwards; footage is user content and needs the owner's consent.

Faster for tuning: record the tracker output once (per-frame `tracker_id` and
box per clip) and run `ZoneCounter`'s logic over it with different settings;
the zone logic does not change what ByteTrack produces. Confirm the final
settings with one full detector pass. Ground truth comes from watching the
clips (1 fps contact sheets with `ffmpeg -vf fps=1,scale=400:-1,tile=6x10`
are enough), not from the counter or Frigate's events.

## Changelog

| Date | Change |
|---|---|
| 2026-11-16 | Deployed 0.2.0: #2087 merged 19:05:32Z (`8321916b`), pod up 19:06:53Z. Verified: Application Synced/Healthy at the merge revision, restored state carried the totals, `frame 1920x1080, door zone foot y <= 0.68, interior foot y >= 0.80` in the log, first stats minute 7.4 fps at 41.9 ms/frame, no control-plane alerts. The old 0.1.2 pod's last four crossings (left, left, entered, left, within about 90 s) netted -2 against a true -1; HA corrected the count shortly after, and the owner confirmed the corrected number. Not yet exercised: a live crossing on 0.2.0. |
| 2026-11-16 | 0.2.0: depth zones on the foot point instead of the x = 0.565 line, plus orphan hand-off. On 2026-11-15 the count ended three above the true occupancy: one exit lost when its track died mid-hallway (W1), someone crouching next to the camera crossing the line (W3), and a door round trip counted only on the way back (W5). Replay of ten clips with ground truth from the footage: 0.1.2 got 8/10 windows right (live it also missed W5), 0.2.0 10/10. [Post-mortem](../operations/incident-2026-11-16-entrance-counter-drift.md). |
| 2026-11-06 | First real night scene, and it failed: the floor correction set the count to 1 while the home was empty. The phone had sent no location for about 85 minutes, so `person.owner` stayed `home`. The owner's entry a few minutes later then made the count 2, and `scene.normal` (count exactly 1) did not fire. The counter itself counted every crossing correctly. Fix: floor correction triggers only on an arrival (`not_from` home/unknown/unavailable -> `home`, 10 min); five `notify.persistent_notification` calls with an invalid top-level `notification_id` became `persistent_notification.create`. [Incident](../operations/incident-2026-11-06-floor-correction-stale-presence.md); follow-ups #1867, #1868, #1869. |
| 2026-11-06 | n8n pushes now come from this counter's crossings (#1844): one push per counted crossing, so the push and the count agree. Published live 15:31:35Z. |
| 2026-11-06 | Cutover: the counter owns `input_number.people_home` through two HA sync automations, night scenes moved from n8n to HA, n8n `Update Counter` and `Activate Scene` disabled. Seeded from the counter (set to the real occupancy by the owner; n8n's count was one lower). Order and evidence: live n8n workflow checked identical to git, then PATCHed 15:06:19Z, which changed only the n8n draft: the old counting version kept running until it was published at 15:30:19Z. No crossing happened in that window, so nothing double-counted ([incident](../operations/incident-2026-11-06-n8n-draft-not-published.md)). #1839 merged 15:06:31Z (`b6e800ca`); HA up 15:12Z with no config errors and all eight occupancy automations available; `people_home` took the seeded value when HA started (the mirror's HA-start trigger). Not yet exercised: a real crossing through the mirror, the reverse path, a night scene; tracked in [#1843](https://github.com/example/homelab/issues/1843) with the open overnight `left`. |
| 2026-11-06 | Deployed in shadow mode: #1836 merged 14:42:59Z (`f197d65c`), pod up 14:45Z on 0.1.2. Verified: Application Synced/Healthy at the merge revision, `stream opened` (the order-44 Calico allow to go2rtc works), MQTT connected, first stats minute 8 fps at 38.6 ms/frame, all five entities registered in HA. The count started from 0 (no retained state): set `number.entrance_counter_people_home` to the real occupancy once to begin the comparison. Open from the replay: an overnight `left` on 2026-11-06 that neither the owner's account nor n8n has; check it during the shadow week. |
| 2026-11-06 | 0.1.2: hysteresis band around the line instead of `LineZone`, after a replay of 2026-11-05's clips showed one person lingering on the line counted 7 times. Same replay: a group arrival counts 2 entered (n8n counted 1). |
| 2026-11-06 | PR #1836 opened with image 0.1.1 (superseded by 0.1.2 before merge; never ran in production). Verification and smoke-test numbers: [reports/2026-11-06-home-assistant-entrance-counter-pr-1836.html](../../reports/2026-11-06-home-assistant-entrance-counter-pr-1836.html). |
