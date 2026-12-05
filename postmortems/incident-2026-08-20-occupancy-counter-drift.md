# Incident: people_home counter drift — direction-logic hardening silently reverted

**Date discovered:** 2026-08-20
**Duration of fault:** 2026-08-06 → 2026-08-20 (counter actively drifting); the
underlying regression armed since 2026-03-19
**Impact:** `input_number.people_home` read 7–9, far above the true occupancy
(error +6..+8). Occupancy-driven scenes (`scene.normal` on first arrival
at night, `scene.nighttime` on last exit) could never fire on their 0→1 / 1→0
transitions because the counter never touched 0. Entry/exit push and Telegram
notifications carried wrong direction labels for a fraction of events.
**Data loss:** none. Frigate recordings, detections, and events were correct
throughout — only the derived counter and its dependents were wrong.

## Summary / causal chain

1. **2026-03-19** — `Determine Direction` was hardened (`path_data_strict`,
   commits `59db7df8` + `cb4cdd92`) and the changelog recorded it as applied.
   No artifact proves it ever ran live; n8n executes the workflow row in its
   PostgreSQL, not the repo JSON.
2. **2026-05-12 → 2026-08-06** — every HTTP call in the workflow was
   blackholed by the PR #468 network-policy bug (fixed in PR #778). The
   counter was frozen; the strict logic — even if it had been PATCHed live —
   was never exercised.
3. **2026-08-06** — PR #778 restored HTTP. Counting resumed under the **old
   v0 algorithm** (endpoint dx ±0.03 anywhere in frame, `likely_left`
   fallback), which had been the live version all along.
4. **2026-08-06** — commit `c81f943a` (vision/base64 fix) followed the
   documented "export live workflow back to the repo" flow. Because the live
   workflow still held v0, the export **erased the strict version from git
   too**. From this point repo, DB, and docs disagreed: docs described v1,
   repo+DB held v0.
5. **2026-08-06 → 2026-08-20** — v0 counted ordinary indoor movement as
   entries. Systematic asymmetry (entries over-observed, exits
   under-observed; `input_number` `min: 0` clamps decrements but not
   increments) turned symmetric noise into monotone upward drift: 7 by
   the afternoon of 2026-08-20, 9 about 90 minutes later.

## What was NOT affected

- Frigate: recordings, detections, snapshots, face recognition — all correct.
- The n8n workflow's non-counting outputs (vision summaries, snapshot
  delivery) worked whenever their upstream services did.
- Other n8n workflows, HA itself, all other cluster services.

## Timeline (from evidence; 2026-08-20 rows relative to the first phantom event, T+0)

| When | Evidence | What happened |
|------|----------|---------------|
| 2026-03-19 | commits `59db7df8`, `cb4cdd92` | v1 `path_data_strict` lands in repo JSON + changelog |
| 2026-05-12 | PR #468 (per PR #778 write-up) | n8n egress blackholed; workflow HTTP dead, MQTT alive — executions look green |
| 2026-08-06 | PR #778; changelog row | HTTP restored; v0 resumes counting |
| 2026-08-06 | `git show c81f943a` | Export-back clobbers v1 in the repo with the live v0 |
| 08-20 T+0 | execution `1720323`; `core.restore_state` `last_changed` | Someone pacing indoors (5-point, 0.7 s track, x 0.47→0.11) counted as "entered"; counter 6→7 |
| 08-20 ~T+6 min to T+91 min | `Get People Count` = 9.0 in execution `1723483` | Two more phantom increments under v0 |
| 08-20 T+90 min | `PATCH /rest/workflows/wJlVGINPgh1vfUZG` response | v2 "crossing" algorithm live |
| 08-20 T+91 min | execution `1723482` | Replay of the T+0 phantom event: rejected (`few_points`) |
| 08-20 T+91 min | execution `1723483` | Replay of a real Aug 13 exit: counted (`path_crossing`), full pipeline, counter 9→8 |
| 08-20 ~T+106 min | last entrance event `1787246049…`; go2rtc `discovery timeout` bursts | wyze-bridge TUTK stream for entrance_cam wedges; Frigate `camera_fps=0`, watchdog restarts ffmpeg in a loop |
| 08-20 about six hours later | building camera person events | A real arrival (the building camera sees it); entrance_cam blind — **no event, no count, no notification** |
| 08-20 five minutes after that | wyze-bridge logs: `camera connected successfully` | `rollout restart deploy/wyze-bridge` recovers the stream; `camera_fps` 0 → 13.9 |

## Root cause (at the enforcing layer)

The executing artifact is the **workflow row in n8n's PostgreSQL**, mutable
only through the application layer (`PATCH /rest/workflows/`, UI save). The
repo JSON is an unenforced copy. The documented round-trip ("edit live, then
export back") is lossy in exactly one direction: any repo-side change that
was never PATCHed live is silently reverted by the next export. Nothing
compared the two; nothing alerted on divergence.

Secondary root cause (why the drift was fast once armed): v0 counted net
x-displacement ≥ 38 px anywhere in frame as a transit, on a camera whose
frame is mostly apartment interior, with `min: 0` clamping converting
symmetric errors into upward-only drift.

## Why monitoring and review missed it

- **No plausibility check on the counter.** `people_home` climbing to 7 raised
  nothing (fixed: `occupancy_implausible_count`).
- **HA recorder has been dead since ~2026-06-02** — configured postgres DB
  has zero tables, old SQLite stale, corrupt sibling from 2026-05-31 — so
  there was no state history to eyeball the drift in (issue #943).
- **All n8n executions report `success`.** Misclassification is not an
  error; nothing in the pipeline can fail when the direction is wrong.
- **The changelog asserted enforcement that never happened.** Same failure
  class as the barman retention / Calico ipset / PodMonitor lessons:
  declared configuration is not enforced behaviour. The doc *claiming* the
  strict algorithm was applied is what sent this investigation to the DB and
  execution data first.

## Operator mistakes during this investigation (2026-08-20)

- **Trusted a snapshot as ground truth for a whole track.** Initially blamed
  an Aug 15 "+2" on a wall-shadow false positive because the event
  snapshot showed an 81% person box on a shadow. Trajectory forensics showed
  both tracks were genuine single-file entries; the shadow only corrupted the
  track's tail *after* its real door crossing. Frigate snapshots show one
  (late) frame, not the counted motion. The claim reached a delivered report
  and had to be retracted.
- **Nearly shipped a backstop unsafe for untracked visitors.** The first
  backstop design auto-reset the counter overnight when no *tracked* device
  was home. Visitors have no HA accounts; device-tracker absence proves nothing. The user caught
  it. Final design auto-writes only the provable floor (tracked person home
  while counter reads 0 → set 1) and routes everything else through a
  human-confirmed one-tap reset.

## Fix (applied 2026-08-20)

1. **v2 "crossing" direction algorithm**, live via the documented flow:

   ```bash
   # login → fetch → modify Determine Direction + add Get Concurrent Events → PATCH
   curl -s -X POST "$N8N/rest/login" -H 'Content-Type: application/json' \
     -H "browser-id: $BID" -d '{"emailOrLdapLoginId":"…","password":"…"}'
   # NOTE: the n8n-auth cookie is Secure; over http pass it manually:
   #   -H "Cookie: n8n-auth=$TOKEN" -H "browser-id: $BID"
   curl -s -X PATCH "$N8N/rest/workflows/wJlVGINPgh1vfUZG" … -d @payload.json
   ```

   Algorithm: track-quality filters (≥6 points, ≥2 s, teleport rejection) →
   temporal door-plane crossing → exit recovery (exits are born mid-frame and
   die at the door; median birth x 0.41, median death x 0.64) →
   crossing-time dedupe (same direction, crossings < 3 s apart → smallest
   event id wins). Replay over the Jul 22 – Aug 20 corpus (100 events, true
   net ≈ 0): **v0 +13, v1 +10, v2 0**. Details:
   `docs/services/n8n-frigate-occupancy.md`.

2. **Backstop automations** in
   `configmap.wyze-automations.data.frigate_occupancy.yaml`:
   `occupancy_floor_correction` (auto-fix provable undercount),
   `occupancy_implausible_count` (alert above the expected occupancy for 10 min),
   `occupancy_reconcile_prompt` + `occupancy_reset_action` (daily
   human-confirmed reset with a notification action button).

3. **Repo/live drift check**: `scripts/n8n-verify-workflow-sync.sh` compares
   the repo JSON's Code nodes against the live workflow. Run it after any
   workflow edit, before and after any export-back.

## Verification

```bash
# 1. Live workflow runs v2 (not just the DB copy — check an execution):
kubectl exec -n tools n8n-psql-1 -c postgres -- psql -U postgres -d n8n -At \
  -c "select nodes::text from workflow_entity where id='wJlVGINPgh1vfUZG';" \
  | jq -r '.[] | select(.name=="Determine Direction") | .parameters.jsCode' \
  | grep -c path_crossing   # ≥ 1

# 2. Replay a known-phantom event; expect NO counter change (method few_points):
#    see "Manual Testing" in docs/services/n8n-frigate-occupancy.md

# 3. Repo and live agree:
N8N_EMAIL=… N8N_PASSWORD=… scripts/n8n-verify-workflow-sync.sh

# 4. Backstop automations registered:
curl -s -H "Authorization: Bearer $HA_TOKEN" \
  http://home-assistant.example.home/api/states \
  | jq -r '.[].entity_id' | grep '^automation.occupancy'
```

## Prevention

**Landed in this PR:**
- v2 algorithm + dedupe (removes the drift-rate root cause)
- backstop automations (bound residual error lifetime to ≤ 1 day)
- `scripts/n8n-verify-workflow-sync.sh` (makes repo↔live divergence a
  one-command check instead of an archaeology session)
- `sensor.frigate_entrance_camera_fps` (REST poll of `/api/stats`) +
  `occupancy_entrance_stream_down` alert — same-day addendum: the entrance
  stream died silently ~15 min after the counter reset and stayed dead 6+
  hours; a real walk-in produced zero events. The occupancy
  pipeline's availability now alerts instead of failing silent (the daily
  wyze-bridge restart cron only bounds the outage to 24 h; it does not
  surface it)
- docs rewritten to describe what actually runs; changelog row records the
  regression itself

**Deferred (issues filed):**
- #943 — HA recorder dead since ~June 2 (no state history; also hid this
  drift)
- #944 — Frigate entrance_cam zone/mask/threshold redesign (mirror sits in a
  detection zone; wall shadow tracked as person at 81%)
