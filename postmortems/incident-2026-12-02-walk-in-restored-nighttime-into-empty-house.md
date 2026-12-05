# Incident 2026-12-02: walking into an empty house restored Nighttime instead of Normal

## Summary

One evening the owner came home to an empty house and the living room came on
at about 3% (spots, bar and lamps barely lit), not the Normal scene he
expected. The causal chain (T+0 = the departure that emptied the house):

1. T+0: the owner left, the entrance counter went to 0, and
   `occupancy_night_scenes` ("last out") correctly set Nighttime: most living
   room lights at about 3%.
2. T+25 min: the room had been empty for 10 minutes, so
   `living_room_lights_off_when_empty` saved the room
   (`scene.living_room_before_auto_off`) and switched it off. What it saved
   was Nighttime.
3. Some hours later: the owner walked in. The entrance counter **did not
   count the entry** (#2296), so `people_home` stayed 0 and the first-in
   Normal never ran. Normal running would have deleted the snapshot.
4. The presence sensors saw him, and `living_room_lights_on_when_entered`
   restored the snapshot: Nighttime.
5. One minute after the arrival: Normal was activated (by hand, most likely
   the owner; the metrics do not record the source).

No data lost. Degraded for about one minute, on arrival.

## Impact

- One arrival got Nighttime in the living room instead of Normal. The other
  rooms were not changed by the automations: they stayed in the last-out
  Nighttime until Normal was activated a minute after the arrival.
- Not affected: departures. Last-out Nighttime at T+0 and the automatic off
  at T+25 min were correct, because the house really was empty (owner,
  2026-12-02).
- Latent since the snapshot restore went in (2026-11-13). Any missed entry at
  night would have done the same, because the counter's first-in Normal was
  the only thing that cleared a Nighttime snapshot before an arrival.

## Timeline (relative)

From the Home Assistant Prometheus export (`homeassistant_light_brightness_percent`,
`homeassistant_binary_sensor_state`, `homeassistant_input_number_state`,
`homeassistant_sensor_state`, `homeassistant_automation_triggered_count_total`),
30 s resolution. Times are relative to the departure (T+0) and, for the
second half, to the arrival (A+0), which came some hours later.

| Time | Event |
|---|---|
| T-1 min | Presence group on; walk-in sets the room to Normal levels (bar ceiling 45%, lamps 40%) |
| T-1 min to T+0 | Entrance counter: entered 25->26, left 25->27; `people_home` 1->0 |
| T+0 | `occupancy_night_scenes` runs: Nighttime, living room lights to about 3% |
| T+0, T+4 min | "Occupied but nobody home" shadow alert: the FP2s still saw someone as he was leaving |
| T+15 min | Presence group off |
| T+25 min | `living_room_lights_off_when_empty`: snapshot saved (the Nighttime levels), room off |
| A-2 min to A+0 | Spot 5 briefly reports on at 3% |
| A+0 | Presence group on. Entrance counter unchanged (entered still 26, `people_home` 0). Walk-in restores the snapshot: spots 2-6, bar, Moroccan and pool-table lamps at about 3% |
| A+1 min | Normal activated (bar 45%, lamps 40%); LED wall and kitchen scene followers run |
| A+11 min | Room empty 10 min, automatic off |
| ~A+11 min | Owner reports it |

## Root cause

The enforcing layer is the walk-in automation's `choose`. A snapshot existed,
so it restored it with no regard to whether anyone was home. Its design
(2026-11-13) left Normal for a return home to the entrance counter's
first-in and to "Lights normal at sunset", and relied on any scene activation
deleting the snapshot. That holds only if the counter counts every entry. When
it misses one, the snapshot left by the last out, which is always Nighttime at
night, is what an arrival gets.

Contributing: the entrance counter missed the arrival. Why is not known
(#2296). `occupancy_entrance_stream_down` did not fire.

## Fix

Owner's decision (2026-12-02): walking into an empty house gets Normal, and
the restore stays for when someone is home.

`living_room_lights_on_when_entered`
(`argocd/home-assistant/home-assistant/values/microk8s.yaml`) gets a first
branch: if `input_number.people_home` is 0, run `scene.turn_on` on
`scene.normal` (whole house). `living_room_snapshot_discard_on_scene` sees
that call and deletes the snapshot. An unavailable counter reads -1 and keeps
the old behaviour.

- Counter counts the entry first: its Normal runs and the snapshot is gone, so
  the walk-in finds lights on and does nothing. No change.
- Presence fires first, or the counter misses the entry: the walk-in sets
  Normal.
- Someone home: restore as before.

Trade-off, accepted: after a missed entry the counter reads 0 with someone
home, so living room walk-ins give Normal instead of a restore until it is
corrected. The walk-in does not write 1 into the counter, because writing 1
into a home that was really empty caused
[incident 2026-11-06](incident-2026-11-06-floor-correction-stale-presence.md).

Doc: [home-assistant-living-room-presence.md](../services/home-assistant-living-room-presence.md#on-living_room_lights_on_when_entered).

## Why it was missed

- The 2026-11-13 design discussion considered "Normal after an hour away" and
  set it aside because "Normal is already set by the first person home". That
  assumed the counter never misses an entry, which the occupancy docs already
  record it doing (incident 2026-08-20).
- A restore that runs successfully looks like success: no trace error, no
  alert. Only the owner can tell it was the wrong scene.

## Operator errors (agent)

- The first diagnosis said the T+0 exit count was "wrong" because the FP2s
  still saw someone, and proposed requiring both FP2s to be clear before
  last-out Nighttime. The house was in fact empty; the FP2s simply clear slowly
  (on until T+15 min). That fix would have blocked Nighttime on most departures.
  The owner corrected it before any code was written.
- The investigation first read the primary checkout, which was stale (it
  lacked #2249 and #2257), and a `git fetch` on the default remote hung and
  timed out. It was redone over HTTPS, and the cluster's sync revision was
  checked before drawing conclusions.

## Verification

After the merge has rolled out (HA restarts):

```bash
# Running config carries the empty-house branch (expect 1)
KUBECONFIG=$HOME/.kube/config.microk8s kubectl -n home-assistant get configmap -o yaml \
  | grep -c "states('input_number.people_home') | float(-1) == 0"
```

Live, at night with the house empty (counter 0): walk into the living room
without the counter seeing you (or set `people_home` to 0 from the dashboard
while out of the room and the lights off), and the whole house goes to Normal.
With `people_home` at 1 or more, leaving the room for 10 minutes and walking
back in still restores what was showing.

## Prevention

Landed (this PR):

- The walk-in's empty-house branch, so a missed entry no longer turns an
  arrival into Nighttime.

Open:

- #2296: find why the entrance counter missed the arrival.
