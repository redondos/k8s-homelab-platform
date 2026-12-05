# n8n Frigate Occupancy & Smart Notifications

n8n workflow that replaces Home Assistant automations for person enter/exit detection, occupancy counting, scene activation, and AI-enhanced notifications via iOS push and Telegram.

> **Since 2026-11-06 this workflow only sends notifications, one per crossing counted by the [entrance-counter](entrance-counter.md)** ([#1844](https://github.com/example/homelab/issues/1844)). It is triggered by `entrance_counter/crossing`, so the push's entered/left and "People home" come from the same crossing that changed the count and cannot disagree with it. Counting, `input_number.people_home` and the night scenes belong to the counter and HA (entrance-counter doc, Cutover). Frigate only supplies the snapshot and the face name. The `path_data` direction logic described further down (Why n8n, Direction Detection Logic) is retired and kept as history.
>
> **n8n 2.x publishes separately from saving.** `PATCH /rest/workflows/{id}` only changes the draft; the trigger keeps running `activeVersion` until you publish (`POST /rest/workflows/{id}/activate` with the new `versionId`, or **Publish** in the UI). See [Updating the Workflow](#updating-the-workflow) and [incident-2026-11-06-n8n-draft-not-published](../operations/incident-2026-11-06-n8n-draft-not-published.md).

## Why n8n Instead of HA Automations

The original HA automations (`frigate_occupancy.yaml`) only inspect the Frigate event at tracking end. If Frigate loses tracking mid-transit (person walks too fast, low FPS, zone inertia), the `entered_zones` field is incomplete and the direction is missed — the counter drifts.

The n8n workflow fixes this by calling the Frigate API on `end` events to retrieve `path_data` — the actual centroid trajectory of the tracked person. The x-coordinate movement (right-to-left = entering, left-to-right = leaving) gives reliable direction detection regardless of zone overlap or tracking gaps.

## Architecture

```
entrance-counter → MQTT (entrance_counter/crossing, qos 1, not retained)
                     {event_type, tracker_id, confidence, occupancy, ts}
              ↓
         n8n Workflow
              ↓
  Parse Crossing        (entered / left, occupancy after the crossing)
  Wait For Frigate      (3 s)
  Find Frigate Event    (GET /api/events?camera=entrance_cam&label=person
                         &after=ts-300&before=ts+5)
  Process Direction     (event overlapping ts → snapshot + face name;
                         none → camera latest.jpg)
              ↓
  Get Snapshot → LiteLLM → Ollama Vision → Get Face Label (late ArcFace name)
              ↓
  ├─ notify.mobile_app_*  (iOS push, tag per crossing)
  └─ Telegram Bot         (text + link)
```

One push per counted crossing: two people arriving together give two pushes
("People home" 1 then 2). The push tag is per crossing, not per Frigate event,
so iOS does not collapse a group that shares one Frigate track. If the counter
is down, nothing notifies; its HA entities go unavailable through the
counter's MQTT availability topic, and `occupancy_entrance_stream_down` still
covers a dead camera.

## Workflow File

`argocd/tools/n8n/resources/workflow-frigate-smart-notifications.json`

This is the **version-controlled source of truth**. n8n's live workflow runs from PostgreSQL, not this file. After editing the live workflow via the REST API or UI, export it back to this file to keep the repo in sync:

```bash
curl -s "http://n8n.example.home/rest/workflows/wJlVGINPgh1vfUZG" \
  -b /tmp/n8n-cookies.txt | python3 -c "
import json, sys
data = json.load(sys.stdin).get('data', {})
# Strip runtime-only fields for clean version control
for key in ['updatedAt', 'createdAt', 'versionId', 'activeVersionId', 'versionCounter', 'triggerCount', 'tags', 'scopes', 'isArchived', 'pinData', 'meta']:
    data.pop(key, None)
print(json.dumps(data, indent=2))
" > argocd/tools/n8n/resources/workflow-frigate-smart-notifications.json
```

For initial import: n8n UI → Workflows → Import from File.

## Setup

### 1. MQTT Credential

In n8n → Settings → Credentials → Add Credential → MQTT:

| Field | Value |
|-------|-------|
| Host | `mosquitto.home-assistant.svc.cluster.local` |
| Port | `1883` |
| Username/Password | (leave empty unless Mosquitto auth is configured) |

Assign to the **Frigate Events** trigger node.

### 2. Home Assistant API Credential

Create a Long-Lived Access Token in HA → Profile → Security → Long-Lived Access Tokens.

In n8n → Settings → Credentials → Add Credential → Header Auth:

| Field | Value |
|-------|-------|
| Name | `Authorization` |
| Value | `Bearer <YOUR_TOKEN>` |

Assign to **all** HTTP Request nodes: Get People Count, Get Sun State, Update Counter, Send iOS Push, Activate Scene.

### 3. iOS Device ID

Update the **Send iOS Push** node URL — replace `mobile_app_YOUR_IPHONE` with your actual device ID.

Find it in HA → Developer Tools → Services → search for `notify.mobile_app_`.

### 4. Telegram Bot

The bot is `@homelab_bot`. Its token is the n8n credential **Telegram homelab_bot**
(type Telegram API), which the Send Telegram node (n8n's Telegram node) uses.
The token is never written in the workflow, this page, or anywhere else in the
repo in plaintext. The chat ID is set in the Build Telegram Message node.

| Field | Value |
|-------|-------|
| Credential | `Telegram homelab_bot` (n8n -> Credentials) |
| Chat ID | `825478207` |

On a fresh n8n: Credentials -> Add Credential -> Telegram API, name it
`Telegram homelab_bot`, paste the token, then open Send Telegram and select it
(the credential ID in the repo JSON will not match a new instance).

The same token is also the SopsSecret
`argocd/home-assistant/home-assistant/secrets/telegram-bot-credentials.yaml`, which
Home Assistant uses for its own Telegram messages. To rotate: BotFather
`/revoke`, update the n8n credential, and re-fill that SopsSecret (its
`.yaml.example` has the commands). Do not put the token in an HTTP Request node
URL: that is how it sat in git in plaintext from 2026-03-03 to 2026-11-13
([incident](../operations/incident-2026-11-13-telegram-bot-token-plaintext.md)).

### 5. HA Service URL

The workflow uses `http://home-assistant.home-assistant.svc.cluster.local:8123`. If this doesn't work:

```bash
# Find the correct service name and port
kubectl get svc -n home-assistant
```

Alternatives:
- `http://home-assistant.example.home` (via ingress)
- `http://<service-name>.home-assistant.svc.cluster.local:<port>`

### 6. Activate the Workflow

Toggle the workflow ON (green) in n8n after setup.

## Updating the Workflow

The canonical workflow lives in `argocd/tools/n8n/resources/workflow-frigate-smart-notifications.json`. n8n stores workflows in PostgreSQL, so file changes don't auto-sync — you must update via the n8n REST API.

**Current workflow ID**: `wJlVGINPgh1vfUZG`

### Via REST API (recommended)

The internal REST API (`/rest/`) uses cookie-based session auth. This is the **only reliable method** for updating workflows programmatically — see [What NOT to Do](#what-not-to-do-lessons-learned) for why.

```bash
WORKFLOW_ID="wJlVGINPgh1vfUZG"
N8N_HOST="http://n8n.example.home"

# 1. Authenticate (get session cookie)
curl -s -X POST "${N8N_HOST}/rest/login" \
  -H "Content-Type: application/json" \
  -d '{"emailOrLdapLoginId":"YOUR_EMAIL","password":"YOUR_PASSWORD"}' \
  -c /tmp/n8n-cookies.txt

# 2. Fetch current workflow
curl -s -X GET "${N8N_HOST}/rest/workflows/${WORKFLOW_ID}" \
  -b /tmp/n8n-cookies.txt \
  -H "accept: application/json" \
  -o /tmp/n8n-workflow.json

# 3. Modify the workflow JSON (example: change the vision model)
python3 -c "
import json
with open('/tmp/n8n-workflow.json') as f:
    wf = json.load(f)
data = wf.get('data', wf)
for n in data.get('nodes', []):
    if n.get('name') == 'Build Vision Request':
        n['parameters']['jsCode'] = n['parameters']['jsCode'].replace(
            \"model: 'OLD_MODEL'\", \"model: 'NEW_MODEL'\")
# Build PUT payload — only fields n8n accepts
payload = {
    'name': data['name'],
    'nodes': data['nodes'],
    'connections': data['connections'],
    'settings': data.get('settings', {}),
    'staticData': data.get('staticData'),
}
payload = {k: v for k, v in payload.items() if v is not None}
with open('/tmp/n8n-workflow-put.json', 'w') as f:
    json.dump(payload, f)
"

# 4. Push the update via PATCH (goes through n8n's application layer)
curl -s -X PATCH "${N8N_HOST}/rest/workflows/${WORKFLOW_ID}" \
  -b /tmp/n8n-cookies.txt \
  -H "Content-Type: application/json" \
  -H "accept: application/json" \
  -d @/tmp/n8n-workflow-put.json | python3 -c "
import json, sys
data = json.load(sys.stdin).get('data', {})
print(f'Updated: {data.get(\"updatedAt\")}')
print(f'Active:  {data.get(\"active\")}')
"

# 5. PUBLISH (n8n 2.x). PATCH only saved a draft; the trigger still runs
#    activeVersion. Publish the draft's versionId, then confirm they match.
VID=$(curl -s "${N8N_HOST}/rest/workflows/${WORKFLOW_ID}" -b /tmp/n8n-cookies.txt \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["data"]["versionId"])')
curl -s -X POST "${N8N_HOST}/rest/workflows/${WORKFLOW_ID}/activate" \
  -b /tmp/n8n-cookies.txt -H "Content-Type: application/json" \
  -d "{\"versionId\":\"$VID\"}" -o /dev/null -w '%{http_code}\n'
curl -s "${N8N_HOST}/rest/workflows/${WORKFLOW_ID}" -b /tmp/n8n-cookies.txt | python3 -c '
import json,sys; d=json.load(sys.stdin)["data"]
print("published" if d["activeVersionId"]==d["versionId"] else "DRAFT NOT PUBLISHED")'

# 6. Cleanup
rm -f /tmp/n8n-cookies.txt /tmp/n8n-workflow.json /tmp/n8n-workflow-put.json
```

Then run `scripts/n8n-verify-workflow-sync.sh`: it compares the repo JSON with
the **published** version and fails on an unpublished draft. New executions
carry `workflowVersionId` in `GET /rest/executions`; it must be the new
`versionId`.

### Via UI

Open n8n at `http://n8n.example.home`, open the workflow, edit the node directly, **Save**, then **Publish**. Save alone leaves the running version unchanged.

For importing the full repo JSON: Workflows → Import from File → select the JSON file.

### REST API Reference

| Operation | Method | Endpoint |
|-----------|--------|----------|
| Login | `POST` | `/rest/login` |
| Get workflow | `GET` | `/rest/workflows/{id}` |
| **Update workflow (draft only)** | **`PATCH`** | **`/rest/workflows/{id}`** |
| **Publish a version** | **`POST`** | **`/rest/workflows/{id}/activate`** body `{"versionId": "…"}` |
| Deactivate (internal) | `POST` | `/rest/workflows/{id}/deactivate` |
| Activate | `POST` | `/api/v1/workflows/{id}/activate` |
| Deactivate | `POST` | `/api/v1/workflows/{id}/deactivate` |
| List executions | `GET` | `/rest/executions?workflowId={id}` |
| Get execution | `GET` | `/rest/executions/{executionId}` |

> **Auth**: The internal API (`/rest/`) uses session cookies from `/rest/login`. The public API (`/api/v1/`) uses `X-N8N-API-KEY` header (keys created in n8n UI → Settings → API).

### What NOT to Do (Lessons Learned)

These approaches **appear to work** (the database updates correctly, exports show the right data) but the n8n runtime **continues executing stale code**:

#### 1. CLI import (`n8n import:workflow`) — DOES NOT WORK

```bash
# DO NOT DO THIS — writes to DB but n8n's runtime ignores the change
kubectl exec -n tools deploy/n8n -- n8n export:workflow --id=wJlVGINPgh1vfUZG --output=/tmp/wf.json
kubectl exec -n tools deploy/n8n -- sed -i "s/old_model/new_model/g" /tmp/wf.json
kubectl exec -n tools deploy/n8n -- n8n import:workflow --input=/tmp/wf.json
```

**Why it fails**: The CLI writes directly to PostgreSQL, bypassing n8n's application layer. n8n caches Code node content in memory and **does not detect DB-level changes**. The workflow definition in the database will show the new value, but executions continue using the old cached code — even after `kubectl rollout restart`.

#### 2. Direct PostgreSQL UPDATE — DOES NOT WORK

```bash
# DO NOT DO THIS — same cache bypass problem
kubectl exec -n tools <cnpg-pod> -- psql -U postgres -d n8n -c "
  UPDATE workflow_entity SET nodes = replace(nodes::text, 'old_model', 'new_model')::json
  WHERE id = 'wJlVGINPgh1vfUZG';
"
```

**Why it fails**: Same reason as CLI import — bypasses n8n's application layer. The database will be correct, `n8n export:workflow` will show the new value, but the runtime keeps executing cached code.

#### 3. Pod restart after DB-only changes — DOES NOT HELP

```bash
# This does NOT force n8n to re-read Code node content from DB
kubectl rollout restart deploy/n8n -n tools
```

**Why it fails**: n8n apparently persists some form of compiled/cached Code node state that survives pod restarts. Only an update through the application layer (`PATCH /rest/workflows/` or saving in the UI) properly invalidates this cache.

#### Why the REST API works

`PATCH /rest/workflows/{id}` goes through n8n's **WorkflowService** which:
1. Validates the workflow structure
2. Updates the database
3. **Invalidates the runtime cache** and recompiles Code nodes

This is the same code path used when you click "Save" in the n8n UI. Since
n8n 2.x it only writes the **draft** (`versionId`); triggers keep running
`activeVersion` (`activeVersionId`) until the publish call above. A PATCH that
returns `active: true` and a GET that shows your change both describe the
draft and prove nothing about what runs.

#### How to verify an update actually took effect

Don't trust the workflow definition — check the **execution data**:

```bash
# After triggering a new execution, check what model was actually sent:
curl -s "http://n8n.example.home/rest/executions?workflowId=wJlVGINPgh1vfUZG&limit=1" \
  -b /tmp/n8n-cookies.txt | python3 -c "
import json, sys
data = json.load(sys.stdin)
results = data.get('data', {}).get('results', [])
if results:
    exec_id = results[0]['id']
    print(f'Latest execution: {exec_id}')
    # Fetch full execution data and grep for model
" 
# Then fetch the execution and search for the model string in the actual sent payload
```

The definitive proof is in the execution's **Ollama Vision** node input — the actual HTTP request body sent to LiteLLM.

## Node Reference

| # | Node | Type | Purpose |
|---|------|------|---------|
| 1 | Entrance Crossings | MQTT Trigger | `entrance_counter/crossing` (credential `Mosquitto MQTT`) |
| 2 | Parse Crossing | Code (all-items) | direction, `occupancy` after the crossing, `ts`, `crossingId`; drops malformed payloads |
| 3 | Wait For Frigate | Wait | 3 s, so Frigate has the person event and a snapshot |
| 4 | Find Frigate Event | HTTP Request | GET `/api/events?camera=entrance_cam&label=person&after=ts-300&before=ts+5`. `alwaysOutputData` + `onError: continueRegularOutput` so an empty answer still notifies |
| 5 | Process Direction | Code (all-items) | Picks the most recently started non-false-positive event whose lifetime overlaps `ts` (start <= ts+1, end null or >= ts-3); none → `latest.jpg`. Builds the vision prompt (face name if any) |
| 6 | Get Snapshot | HTTP Request | GET the event snapshot (or `latest.jpg`) as **binary**. `onError: continueRegularOutput` |
| 7 | Build Vision Request | Code | Reads the bytes with `this.helpers.getBinaryDataBuffer` (n8n stores binaries on disk, so `binary.data.data` is a `filesystem-v2:` reference, not base64) and inlines them as a data URI |
| 8 | Ollama Vision | HTTP Request | POST to LiteLLM → Ollama `qwen3.5:9b` (via `ollama/qwen3.5-9b-nothink`). `onError: continueRegularOutput` |
| 9 | Get Face Label | HTTP Request | Re-GET `/api/events/{eventId}` for a late `sub_label` |
| 10 | Build Notification | Code | iOS payload: title from the crossing, "People home" = crossing `occupancy`, tag `entrance-crossing-<crossingId>` |
| 11 | Send iOS Push | HTTP Request | POST `notify/mobile_app_*` |
| 12 | Build Telegram Message | Code | Title + body + the push's Frigate link |
| 13 | Send Telegram | Telegram | `sendMessage` through the credential `Telegram homelab_bot` |
| 14 | Sticky Note | Note | How it works |

Removed on 2026-11-06 (#1844): Frigate Events, Parse Event, Entrance Person?,
End Event?, Get Event Path, Get Concurrent Events, Determine Direction,
Direction Found?, Get People Count, Get Sun State, Update Counter, Scene
Needed?, Activate Scene. They are in git history before that date.

## Face Recognition Names

Identity comes from **Frigate's ArcFace face recognition**, never from the VLM —
a 9B vision model has no reference photos and will invent a name if asked to
guess. Frigate publishes the recognized name as `sub_label`; the workflow
threads it into both the prompt and the notification, falling back to "Person"
when nothing was recognized.

Prerequisite: **at least one enrolled face**. With an empty library Frigate
never sets `sub_label` and never even saves training crops, so the UI Train tab
stays empty forever — see
[frigate.md](frigate.md#enrolling-faces-chicken-and-egg--read-this-first) and
`scripts/frigate-enroll-face.sh`.

### Why the name is read twice

Face recognition runs in Frigate's *embeddings* process and publishes the
sub_label across a process boundary, so the `end` message on `frigate/events`
often still carries `null`; a late recognition patches the DB row **without
emitting another MQTT message** (`frigate/track/object_processing.py:361-392` at
v0.17.0). The workflow therefore reads the name twice over HTTP:

| Read | Node | Timing | Used for |
|---|---|---|---|
| Early | Find Frigate Event | 3 s after the crossing | the vision prompt |
| Late | Get Face Label | after the vision call (~1-5 s later) | the notification title |

`Build Notification` prefers the late value. Both nodes are
`onError: continueRegularOutput`, so a Frigate hiccup degrades to "Person"
instead of dropping the notification.

Shape gotcha: `/api/events/<id>` returns `sub_label` as a **plain string** plus
`data.sub_label_score`, while the MQTT payload uses a `["Ana", 0.93]` **array**.
The workflow only uses the HTTP form.

### Prompt contract

`Process Direction` appends exactly one identity line to the vision prompt:

- recognized → `Frigate face recognition identified this person as Ana (93% match). Refer to them as Ana.`
- not recognized → `Face recognition did not identify this person. Do not guess or invent a name — call them "someone" and describe what is visible.`

The second line is load-bearing: without it the model fabricates names.

## Direction Detection Logic (v2 "crossing", 2026-08-20)

_Retired on 2026-11-06 (#1844): direction now comes from the entrance-counter's crossing. Kept as the record of what the old workflow did._

On `end` events the workflow fetches `path_data` — `[[x, y], timestamp]`
centroid points — for the ended track (`Get Event Path`) and for all
entrance_cam person tracks that started within the previous 240 s
(`Get Concurrent Events`).

Camera geometry (entrance_cam, normalized x): the camera looks down the
entrance hallway from inside. Apartment interior on the LEFT (`x <= 0.50`),
door + in-apartment elevator band on the RIGHT (`x >= 0.63`). Both egress
paths sit in the same right-hand band, so one rule covers both. The Frigate
`inside`/`outside` zones are display-only for this workflow — the algorithm
uses path_data exclusively.

### Stages (all in `Determine Direction`)

1. **Track quality** — require ≥ 6 path points, ≥ 2 s span, and no teleport
   (`|Δx| > 0.25` between consecutive points `< 1.5 s` apart = tracker ghost
   or identity jump between people).
2. **Full crossing with temporal order** — endpoints are the noisiest part of
   a track (birth/death are when detection is flakiest), so order matters,
   not endpoints: every out-gate (`x ≥ 0.63`) touch strictly before every
   in-gate (`x ≤ 0.50`) touch ⇒ **entered**; the reverse ⇒ **left**;
   interleaved ⇒ ambiguous, dropped.
3. **Exit recovery** — exits are systematically under-observed: the person
   walks *away* from the camera, is detected late (born mid-frame, measured
   median `x0 = 0.41`) and the track dies at the door (median `xN = 0.64`).
   Born `≤ 0.55`, died `≥ 0.60`, net `dx ≥ +0.08`, tail not reversing ⇒
   **left**. Without this stage every variant drifts positive (entries
   confirm easily, exits get dropped).
3b. **Entry recovery** (2026-11-05) — mirror of stage 3. Since the
   2026-10-25 switch to the camera's native 1080p stream, tracks almost never
   reach the door edge (max x p90 0.64, max 0.66), so a person walking in is
   born at `x ≈ 0.59–0.62`, just short of the 0.63 out-gate, and fell through
   as `no_crossing`. Replay of all Oct 25 – Nov 5 entrance events (with
   dedupe): **23 entered vs 55 left**, i.e. most entry notifications
   vanished and `people_home` only ever decremented. Born `≥ 0.60`, died
   `≤ 0.55`, net `dx ≤ −0.08`, head not reversing ⇒ **entered**
   (`method: entry_recovery`). Same replay with this stage: **55 vs 55**.
4. **Dedupe** — duplicate Frigate tracks of ONE person cross the door-band
   midline (`x = 0.565`) within ~3 s of each other; single-file people cross
   ≥ ~4 s apart (measured on the Aug 13/15 ground-truth events). Among
   same-direction events whose crossing times differ by < 3 s, only the
   smallest event id counts — deterministic and race-safe with no shared
   state (each execution recomputes from the Frigate API). Known gap: if the
   duplicate's crossing happens after this event already ended, both count
   (window ≤ 3 s, rare).

### Why not zones / endpoint displacement

Two prior algorithms are retired:

- **v0 (endpoint dx ± 0.03, zone fallback, `likely_left`)** — counted any
  38 px net drift anywhere in frame as a transit; ordinary indoor movement
  incremented the counter.
- **v1 (`path_data_strict`, 2026-03-19)** — endpoint gates at 0.50/0.64.
  Better precision, but the exit-death median (0.64) sits exactly on its
  gate, so it coin-flipped real exits, and endpoint fragility passed
  duplicates.

Replay of all three over the identical Jul 22 – Aug 20 2026 corpus
(100 events, true net ≈ 0):

| algorithm | net counter drift |
|-----------|-------------------|
| v0 endpoint-dx (was live) | +13 |
| v1 path_data_strict | +10 |
| **v2 crossing (current)** | **0** |

v2 verified against ground truth: Aug 13 double-exit → −2 (both people
counted, 4 s apart); Aug 15 single-file double-entry → +2; Aug 5 ghost track
(0.37 teleport) rejected; the 2026-08-20 phantom "+1" (someone pacing
indoors, 5-point 0.7 s track) rejected. Expect **±1–3 counts/month residual**
out-of-sample — bounded by the HA backstop automations
(`occupancy_floor_correction`, `occupancy_implausible_count`,
`occupancy_reconcile_prompt` + one-tap reset in
`configmap.wyze-automations.data.frigate_occupancy.yaml`), which auto-fix
only the provable floor (a tracked person is home while the counter reads 0)
and route everything else through a human — visitors have no HA accounts, so
device-tracker absence proves nothing.


### Scene Activation

_Moved to the HA automation `occupancy_night_scenes` on 2026-11-06 (same rule, driven by the entrance-counter's crossings); `Activate Scene` is disabled._

Scenes activate only at night (`sun.sun` state = `below_horizon`):

| Counter Transition | Scene | Effect |
|-------------------|-------|--------|
| 0 → 1 (first person home) | `scene.normal` | Lights on |
| 1 → 0 (last person left) | `scene.nighttime` | Lights off |

## Backstop Automations (HA)

The counter is an open-loop integral of per-event ±1 decisions; even at v2's
measured accuracy, residual error (~±1–3/month) accumulates forever without
correction. Five guards live in
`configmap.wyze-automations.data.frigate_occupancy.yaml` (HA package). Design
rule: **auto-write only what is provable**. Visitors have no HA accounts, so a
tracked person being home proves ≥1 person present, but everyone-tracked-away
proves nothing.

| Automation | Trigger | Action |
|---|---|---|
| `occupancy_floor_correction` | `person.owner` changes to `home` (not from `unknown`/`unavailable`) and stays 10 min while counter is 0 | set counter to 1 — a missed entry is the only provable state. Only a reported **arrival** counts: a standing `home` can be a phone that stopped reporting, and the old "counter 0 for 10 min while person home" trigger wrote 1 into an empty home on 2026-11-06 ([incident](../operations/incident-2026-11-06-floor-correction-stale-presence.md)) |
| `occupancy_implausible_count` | counter above the expected occupancy for 10 min | push + persistent notification; **never auto-writes** |
| `occupancy_reconcile_prompt` | daily 10:00, counter > 0 and no tracked person home | push with a **Reset to 0** action button — an untracked visitor may be inside, so a human decides |
| `occupancy_reset_action` | `mobile_app_notification_action` = `OCCUPANCY_RESET_ZERO` | executes the one-tap reset |
| `occupancy_entrance_stream_down` | `sensor.frigate_entrance_camera_fps` < 1 or unavailable for 15 min | push + persistent notification — occupancy is blind while the stream is down |

`sensor.frigate_entrance_camera_fps` is a REST sensor polling Frigate's cheap
`/api/stats` every 60 s (deliberately not `/api/metrics`; see
`docs/operations/incident-2026-08-07-frigate-metrics-segv.md`). Motivation:
on 2026-08-20 the wyze-bridge TUTK stream for entrance_cam wedged for 6+
hours — a real walk-in produced zero Frigate events and nothing alerted.
Since 2026-10-25 the entrance stream is the camera's native RTSPS via the
`go2rtc` relay (no wyze-bridge); `kubectl rollout restart deploy/go2rtc -n
home-assistant` is the first lever, and Frigate's watchdog reconnects by itself.

## Notifications

### iOS Push (HA Companion)

- **Title**: `🏠 Ana entered` / `🚶 Ana left` when a face was recognized, else `🏠 Person entered` / `🚶 Person left`
- **Body**: LLM-generated description from Ollama Vision (falls back to metadata if vision fails), with a ` • Ana 93%` suffix on the counter line when a face matched
- **Image**: Frigate snapshot attached to notification
- **Action button**: "View in Frigate" — opens the event in Frigate UI
- **Interruption level**: `time-sensitive` for entries, `active` for exits
- **Grouping**: All notifications grouped under `frigate-occupancy`

### Telegram

- **Text message** with title, LLM description, people count, and a link to the Frigate event
- Uses `sendMessage` (text only) since Frigate's internal URL isn't reachable by Telegram's servers

## Migration from HA Automations

After validating the n8n workflow works correctly:

### Keep (n8n depends on these)

- `input_number.people_home` — n8n reads it for the notification text (since 2026-11-06 the entrance-counter owns it; n8n no longer writes it)
- `scene.normal` and `scene.nighttime` — activated by the HA automation `occupancy_night_scenes` since 2026-11-06
- Basic motion automations (`motion_entrance_cam`, `motion_office_cam`) — independent of Frigate occupancy

### Disable (replaced by n8n)

In `argocd/home-assistant/home-assistant/values/microk8s.yaml`, remove or comment out these automations from `configmap.wyze-automations.data.frigate_occupancy.yaml`:

| Automation ID | Replaced by |
|---------------|-------------|
| `occupancy_person_entered` | Determine Direction + Process Direction (entered) |
| `occupancy_person_left` | Determine Direction + Process Direction (left) |
| `occupancy_person_likely_left` | Determine Direction fallback (likely_left) |
| `occupancy_debug_tracking_end` | n8n execution logs (visible in n8n UI) |
| `occupancy_first_person_home` | Scene Needed? + Activate Scene (scene.normal) |
| `occupancy_last_person_left` | Scene Needed? + Activate Scene (scene.nighttime) |

**Do NOT remove `input_number.people_home`** — it is the occupancy entity every automation reads, mirrored from the entrance-counter.

## Debugging

### n8n does not survive a Postgres restart (2026-10-23)

n8n never rebuilds its TypeORM pool once the database connection drops.
When `n8n-psql-1` was SIGTERMed in the 18:20 UTC container wave (back in
8 s), n8n kept answering `/healthz` with `{"status":"ok"}`, stayed `1/1
Ready`, and logged `Database connection timed out` / `timeout exceeded
when trying to connect` ~15,000 times over 4 h 35 min with every
workflow dead — no notification fired for anything Frigate saw in that
window. Postgres showed **zero** `n8n` sessions the whole time; TCP to
`n8n-psql-rw` was open. Only a pod restart fixes it.

Why nothing alerted: `/healthz` is process-up only; the only external
signal was `/metrics` returning 503, which is `TargetDown` at warning,
in a channel carrying 40+ standing warnings. Since then the liveness and
readiness probes point at `/healthz/readiness`, which checks the DB
connection and migrations, so a dead pool restarts the pod after 60 s
(`argocd/tools/n8n/values/microk8s.yaml`). Check: `kubectl exec -n tools
deploy/n8n -- wget -qO- localhost:5678/healthz/readiness` →
`{"status":"ok"}`, and `select count(*) from pg_stat_activity where
datname='n8n'` on `n8n-psql-1` > 0.

### n8n Execution Log

All workflow executions are visible in n8n → Executions. Each execution shows:
- The MQTT payload received
- Parsed event data
- Frigate API response (with path_data)
- Direction determination (`direction`, `method`: `path_crossing` / `exit_recovery` / `entry_recovery` / `few_points` / `short_track` / `teleport` / `interleaved` / `no_crossing` / `deduped`, and `dedupe`: `survivor` / `suppressed by <id>`)
- HA API responses
- Vision analysis result
- Notification payloads

### Manual Testing

Since 2026-11-06 the trigger is `entrance_counter/crossing`. Publishing a fake
crossing there also lands in HA's `event.entrance_counter_crossing` (and can
fire `occupancy_night_scenes` after dark), so test on a throwaway copy instead:
create it with `POST /rest/workflows` with the trigger swapped for a Webhook
node and `Send iOS Push` / `Send Telegram` disabled, publish it, POST a payload
such as `{"event_type":"entered","tracker_id":1,"confidence":0.8,"occupancy":1,"ts":<inside a real Frigate event>}`
to `/webhook/<path>`, read the execution, then deactivate, archive and delete
it. A message on `body` instead of `message` needs a one-line shim in Parse
Crossing.

The pre-2026-11-06 recipe, for history:

```bash
# Publish a test end event to MQTT (use a real event ID for valid path_data from Frigate API)
REAL_EVENT_ID=$(curl -s "http://frigate.example.home/api/events?limit=1&camera=entrance_cam&label=person" | python3 -c "import json,sys; print(json.load(sys.stdin)[0]['id'])")

kubectl exec -n home-assistant deploy/mosquitto -- \
  mosquitto_pub -t frigate/events -m "{\"type\":\"end\",\"before\":{\"id\":\"$REAL_EVENT_ID\",\"camera\":\"entrance_cam\",\"label\":\"person\",\"top_score\":0.9,\"false_positive\":false,\"current_zones\":[\"inside\",\"outside\"],\"entered_zones\":[\"outside\",\"inside\"],\"has_snapshot\":true,\"start_time\":1700000000,\"end_time\":null,\"stationary\":false},\"after\":{\"id\":\"$REAL_EVENT_ID\",\"camera\":\"entrance_cam\",\"label\":\"person\",\"top_score\":0.9,\"false_positive\":false,\"current_zones\":[\"inside\",\"outside\"],\"entered_zones\":[\"outside\",\"inside\"],\"has_snapshot\":true,\"start_time\":1700000000,\"end_time\":1700000010,\"stationary\":false}}"
```

### Common Issues

| Issue | Cause | Fix |
|-------|-------|-----|
| No direction detected | path_data has <2 points and zones inconclusive | Check Frigate event in API — short events may lack path data |
| Walked in/out, no event at all | entrance stream down — Frigate `camera_fps=0` for entrance_cam | `curl frigate.example.home/api/stats \| jq .cameras.entrance_cam.camera_fps`; if 0: check `NodeWifiUplinkDown`, then `kubectl rollout restart deploy/go2rtc -n home-assistant` ([wyze-cameras.md](wyze-cameras.md#native-rtsp-via-go2rtc-entrance_cam-2026-10-25)). The `occupancy_entrance_stream_down` automation alerts after 15 min |
| Real transit dropped (`no_crossing`/`interleaved`/`few_points`) | track born too late or fragmented — v2 favors precision over recall | inspect `xs` via `/api/events/<id>` `data.path_data`; recurring pattern → tune gates in `Determine Direction` (constants at top) and re-run the corpus replay |
| HA API returns 401 | Token expired or wrong | Regenerate Long-Lived Access Token |
| Vision analysis times out | Ollama busy with another model | Check GPU usage: `kubectl exec -n ai deploy/ollama -- nvidia-smi` |
| Counter always 0 | HA automations still running (competing) | Disable HA automations first |
| No notifications | Wrong device ID or Telegram token | Check `notify.mobile_app_*` in HA Developer Tools; test the `Telegram homelab_bot` credential in n8n (never `curl` the Bot API with the token on a command line) |
| Snapshot not loading in iOS notification | Phone can't reach `frigate.example.home` | Ensure phone is on local network or use HA Frigate integration proxy |
| Telegram photo fails | Internal Frigate URL not reachable | Already mitigated — workflow uses `sendMessage` (text only) for Telegram |

## Design Decisions

1. **Path data over zone tracking**: The original approach tracked `current_zones` across MQTT `update` events using `$getWorkflowStaticData`. This failed because n8n's static data has race conditions when multiple MQTT events trigger near-simultaneous executions (10+ events arrive within seconds for a single person detection). The current approach calls the Frigate API once on `end` events to get `path_data`, which is deterministic and requires no cross-execution state.

2. **Telegram text-only**: Telegram's `sendPhoto` requires a publicly accessible URL or a file upload. Since Frigate's snapshot URLs are internal (`frigate.ai.svc.cluster.local`), we use `sendMessage` with a text caption and a link to the Frigate event page instead.

3. **Vision via LiteLLM (base64, not URL)**: The `Get Snapshot` node fetches the Frigate snapshot as binary from inside the cluster (n8n has egress to `frigate.ai:5000`; the LiteLLM pod does **not**), and `Build Vision Request` inlines it as a `data:image/jpeg;base64,…` URI. LiteLLM's `ollama_chat` provider requires image **bytes** — it does not download remote URLs (a raw `http://…` URL yields `illegal base64 data at input byte 4`). The image goes to Ollama's `qwen3.5:9b` (via `ollama/qwen3.5-9b-nothink`, chain-of-thought disabled for speed), which is multimodal and pinned in VRAM with `keep_alive=-1` for zero swap delay.

## Known Limitations

1. **Conservative by design** — The stricter overlap hysteresis intentionally drops ambiguous transitions instead of guessing. This prioritizes precision (fewer false away events) over recall.
2. **Path data availability** — Very short events (<2s) may have insufficient path_data points for reliable direction detection. The zone-based fallback handles some of these cases.
3. **Vision model contention** — `qwen3.5:9b` (~6.6GB VRAM) is permanently loaded with `keep_alive=-1`, so vision requests have zero model swap delay. The workflow retains a 120s timeout as a safety net.
4. **Groups count as one** — People who cross together are usually counted once. The stage-4 dedupe keeps only one of several same-direction tracks whose crossings fall within 3 s of each other (it assumes those are duplicate tracks of one person), and Frigate often merges people who overlap in the side view into one track. The counter write itself is safe: `input_number.increment`/`decrement` is atomic in HA. Replaced on 2026-11-06 by [entrance-counter](entrance-counter.md) (per-frame ByteTrack + line crossing), which now owns the count.
5. **Night-only approximation** — The workflow uses `sun.sun` state (`below_horizon`), which is close to but not exactly the +15/-10 minute offsets from the original HA automations.
6. **Telegram snapshot** — Telegram receives text-only notifications (no image). iOS push includes the snapshot image.
7. **Names require enrollment** — `sub_label` stays `null` until someone is enrolled in Frigate's face library, and notifications read "Person". See [Face Recognition Names](#face-recognition-names).
8. **Late recognition can miss the push** — if ArcFace only clears `recognition_threshold` after `Get Face Label` ran, that notification says "Person" even though the Frigate event later shows the name. Nothing re-sends.
9. ~~**Push direction can disagree with the count**~~ — fixed the same day it was found (2026-11-06, [#1844](https://github.com/example/homelab/issues/1844)): the workflow is triggered by the counter's crossings, one push per counted crossing.
10. **Snapshot is the overlapping track, not necessarily the person who crossed** — with several people in frame, `Process Direction` takes the most recently started overlapping Frigate event. A group's pushes may show the same picture. With no overlapping event (Frigate missed the person) the push shows the camera's current frame.
11. **No push while the counter is down** — the counter is the only trigger now; its availability topic marks the HA entities unavailable.

## Changelog

| Date | Change | Details |
|------|--------|---------|
| 2026-11-13 | Telegram token moved to an n8n credential (#1797) | `Send Telegram` changed from an HTTP Request node with the bot token in its URL to n8n's Telegram node with the credential `Telegram homelab_bot`; token revoked and reissued. Published 14:45:41Z. See the [incident](../operations/incident-2026-11-13-telegram-bot-token-plaintext.md) |
| 2026-11-06 | Pushes driven by entrance-counter crossings (#1844) | New trigger `entrance_counter/crossing`; the `path_data` direction pipeline, the HA count/sun reads and the disabled counter/scene nodes removed. One push per counted crossing, direction and "People home" from the crossing, snapshot and face name from the overlapping Frigate event (fallback `latest.jpg`), push tag per crossing. Also fixed vision, which had been failing silently with `illegal base64 data at input byte 10`: n8n stores binaries on disk, so `Build Vision Request` was sending the `filesystem-v2:` reference as the image; it now reads the bytes with `getBinaryDataBuffer`. Tested on a throwaway copy (senders disabled) against real Frigate events: match, no-match fallback, vision OK. Published live 15:31:35Z. |
| 2026-11-06 | Cutover: notifications only (not published until 15:30:19Z) | `Update Counter` and `Activate Scene` disabled; `Process Direction` sets `newCount` to the current count (the entrance-counter has already applied the crossing). The count is the entrance-counter's, mirrored into `input_number.people_home`; night scenes are the HA automation `occupancy_night_scenes`. PATCHed at 15:06:19Z, but n8n 2.x keeps running the published version: the old counting version ran until it was published at 15:30:19Z. No crossing happened in between, so nothing was double-counted ([incident](../operations/incident-2026-11-06-n8n-draft-not-published.md)). |
| 2026-11-06 | Shadow replacement deployed | [entrance-counter](entrance-counter.md) counts on every frame with ByteTrack + a line crossing instead of post-hoc `path_data`, publishing `number.entrance_counter_people_home` beside `input_number.people_home`. This workflow is unchanged and still owns the counter until cutover. |
| 2026-11-05 | Entry recovery (stage 3b) | After the 2026-10-25 entrance_cam move to native 1080p, entries were classified 23 vs 55 exits: tracks are born just short of the 0.63 out-gate and only exits had a recovery stage. Added the mirror `entry_recovery` stage; replay balances 55 vs 55. Apply to the live workflow via UI import or `PATCH /rest/workflows/`. |
| 2026-08-20 (evening) | Entrance-stream liveness alert + backstop docs | Acceptance test failed for the right reason: a real walk-in produced zero Frigate events because the wyze-bridge TUTK stream for entrance_cam had silently wedged at ~17:15Z (`camera_fps=0`, go2rtc `discovery timeout`, Frigate watchdog looping). `rollout restart deploy/wyze-bridge` recovered it. Added `sensor.frigate_entrance_camera_fps` (REST poll of Frigate `/api/stats`, 60 s) + `occupancy_entrance_stream_down` alert (0 fps or unavailable for 15 min → push). Documented the five backstop automations, updated the stale `frigate.md` occupancy section (still described v0), and appended the stream-death timeline to the post-mortem. |
| 2026-08-20 | Direction algorithm v2 ("crossing") + concurrent-track dedupe | The 2026-03-19 `path_data_strict` hardening had been silently reverted: it never ran live (the workflow's HTTP calls were blackholed 2026-05-12 → 2026-08-06, PR #778), and commit `c81f943a` (the Aug 6 vision fix) exported the stale live workflow back over the repo JSON, erasing it from git too. Meanwhile the v0 endpoint-dx logic drifted `people_home` to 7+, far above the true occupancy. Replaced with the v2 crossing algorithm (temporal door-plane crossing + track-quality filters + exit recovery + crossing-time dedupe via new `Get Concurrent Events` node; `Determine Direction` now runs in all-items mode and emits one item). Replay over Jul 22–Aug 20 corpus: net drift 0 vs +13 (v0) / +10 (v1). Verified live via MQTT replay of a phantom event (rejected, `few_points`) and a real exit (counted, `path_crossing`, full pipeline to push/Telegram). Backstop automations added in HA (`occupancy_floor_correction`, `occupancy_implausible_count`, `occupancy_reconcile_prompt` + one-tap reset). Post-mortem: `docs/operations/incident-2026-08-20-occupancy-counter-drift.md`. |
| 2026-08-07 | Face names in prompt + notifications | Added `Get Face Label` (re-GET `/api/events/<id>` after the vision call) and threaded Frigate's `sub_label` through `Determine Direction` → `Process Direction` → `Build Notification`. Push titles become "🏠 Ana entered"; the vision prompt now names the person and explicitly forbids the model from inventing a name when recognition is empty (a 9B VLM cannot identify anyone — it has no reference photos). Requires enrolled faces: the library was empty (`/api/faces` → `{}`) and Frigate cannot bootstrap its own Train tab (`classify()` returns None with zero enrolled faces, so `write_face_attempt()` is never reached — v0.17.0 `face.py:279-296`), so `scripts/frigate-enroll-face.sh` was added to seed it via `POST /api/faces/<name>/register`. Applied live via `PATCH /rest/workflows/` and exported here. |
| 2026-08-06 | Vision fixed: base64 snapshot via new `Get Snapshot` node | Applying the `ollama/` model prefix surfaced the next failure: LiteLLM's `ollama_chat` provider returned `500 illegal base64 data at input byte 4` because it does not download the `http://frigate…/snapshot.jpg` URL, and the LiteLLM pod can't reach Frigate anyway. Added a `Get Snapshot` HTTP node (binary, `onError: continueRegularOutput`) between `Update Counter` and `Build Vision Request`; the latter now inlines the image as a base64 data URI. Verified end-to-end — live LLM summary ("A person has entered the entrance hall…") in the iOS push. Applied live via `PATCH /rest/workflows/` and exported here. |
| 2026-08-06 | Vision model → `ollama/qwen3.5-9b-nothink` | LiteLLM's model list now exposes Ollama models with an `ollama/` prefix; the unprefixed name returns `400 Invalid model name`. The workflow degrades gracefully (notification without LLM summary), so this failure was silent. Updated `Build Vision Request` in the repo JSON — remember to apply the same edit to the live workflow via UI or `PATCH /rest/workflows/`. |
| 2026-08-06 | Restored after 3-month network-policy outage | The entire workflow's HTTP calls (HA :8123, Frigate :5000, LiteLLM :4000) were blackholed since 2026-05-12: PR #468's `n8n-allow` GlobalNetworkPolicy contained a folded-scalar `namespaceSelector` with an embedded newline that Felix rejected (`Validation failed; treating as missing`), silently discarding the whole policy. MQTT (1883) kept working via `tools-deny-private` port exceptions, so executions looked healthy while every entrance event died at `Get Event Path`. Fixed in PR #778. |
| 2026-03-19 | Exit registration hotfix after strict-gate regression | Follow-up to overlap hardening: adjusted `path_data_strict` start-gate logic so real departures are still detected. `left` now requires crossing to deep outside (`lastX >= 0.64`) from any starting point below that gate (`firstX < 0.64`) with `dx >= 0.035`; `entered` mirrors this with deep inside gate (`firstX > 0.50` -> `lastX <= 0.50`, `dx <= -0.035`). This preserves overlap false-away protection while restoring true walk-out detection. |
| 2026-03-19 | Direction logic hardening for overlap precision | Reworked `Determine Direction` to require strong terminal-zone evidence before counting `left`/`entered` (`path_data_strict`). Added hysteresis around overlap (`dx` threshold `0.035`, deep-inside/deep-outside gates) and removed `likely_left` fallback. Ambiguous overlap-only tracks are now dropped instead of decrementing `people_home`, fixing false "left apartment" events while walking near the zone overlap boundary. |
| 2026-03-03 | Vision model → `gemma3-4b` | Replaced `llama3.2-vision:11b` (~8GB VRAM) with `gemma3:4b` (~3GB VRAM). Eliminates 30s model swap delay — gemma3:4b stays resident alongside 14B models on the 16GB GPU. Initially attempted via CLI import and direct DB update — both methods updated the database but n8n continued executing stale cached code (see [What NOT to Do](#what-not-to-do-lessons-learned)). Fixed via `PATCH /rest/workflows/` which properly invalidates the runtime cache. |
| 2026-03-05 | Vision model → `qwen3.5-9b-nothink` | Replaced `gemma3-4b` with `qwen3.5-9b-nothink` (Qwen3.5 9B without chain-of-thought). Since qwen3.5:9b is now permanently loaded in GPU memory with `keep_alive=-1`, there's zero model swap overhead and better vision analysis quality (~6.6GB vs ~3GB). Uses `nothink` variant for fast responses without reasoning overhead. |
