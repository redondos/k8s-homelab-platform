# Omi pendant capture (`omi` namespace)

Self-hosted capture for the owner's Omi pendant. The official Omi app cannot
run without Omi's cloud, so an own iOS app (`github.com/example/omi-capture`,
private) pulls audio from the pendant over BLE and uploads it here. Plan,
decisions and later stages: [docs/plans/omi-pendant-capture.md](../plans/omi-pendant-capture.md).

Recordings and transcripts are in the **journal privacy tier**: written by the
`omi` namespace, readable only by reader-agent (`agent-reader`, transcripts only, read-only), never
by other agents or the operator
([CLAUDE.md → Data Boundary](../../CLAUDE.md#absolute-likewise-never-read-omi-pendant-recordings-transcripts-or-speaker-data)).

| | |
|---|---|
| Namespace | `omi` (PSA `restricted` enforced) |
| Applications | `omi-omi-ingest-resources` (+ `omi-omi-ingest-secrets`), `omi-omi-transcribe-resources`, `omi-omi-archive-resources`, `omi-omi-dashboard-resources` (+ `-secrets`) |
| Ingest | Deployment `omi-ingest`, image `docker.example.home/omi-ingest` (`docker/omi-ingest/`) |
| Transcription | Deployment `omi-worker` (same image, `worker.py`), via the shared `speech` pod's port 8001 |
| Dashboard | Deployment `omi-dashboard`, image `docker.example.home/omi-dashboard` (`docker/omi-dashboard/`, source in omi-capture `dashboard/`), `https://omi.example.com/` (every path but the two upload routes), owner only ([Dashboard](#dashboard)) |
| Endpoint | `POST https://omi.example.com/v2/chunks` and `/v2/heartbeat` (LAN: `omi.example.home`); every other path on these hosts is the owner dashboard ([Dashboard](#dashboard)) |
| Storage | Static NFS PV `omi-data-writer` -> `192.0.2.4:/volume1/data/microk8s/omi`, `Retain` |
| Guard | `ClusterPolicy/omi-nfs-guard` (PV binding + inline-NFS denial) |
| Metrics | PodMonitors `omi-ingest`, `omi-worker` (:9090); Grafana "Omi ingest", "Omi transcribe" |
| Alerts | PrometheusRule `omi-ingest`: `OmiDeviceSilent`, `OmiPendantBatteryLow`; `omi-transcribe`: `OmiCanaryStale`, `OmiTranscribeBacklog`, `OmiChunkQuarantined`, `OmiWorkerDown`; `omi-archive`: `OmiArchiveStale`, `OmiArchiveVerifyFailed`; `omi-dashboard`: `OmiDashboardDown` |

## Status

| Stage | State |
|---|---|
| `omi-nfs-guard` Kyverno policy | live (2026-11-20) |
| Ingest | live (2026-11-20) |
| Transcription (Parakeet + diarization, speaker names), canary, alerts | live (2026-11-20) |
| B2 archive and its verification job | live (2026-11-20) |
| Upload contract v2 (sender-authenticated chunks, MAC'd acks, #2114) | `omi-ingest` 0.4.0; the canary moves to v2 in the PR after it. 0.4.1 (ingest only) answers a negative `Content-Length` with 411 instead of reading to EOF (#2115) |
| App heartbeat (`POST /v2/heartbeat`), its metrics and `OmiDeviceSilent` | `omi-ingest` 0.5.0; the app sends it from milestone M4 |
| Pendant battery in the heartbeat (`battery`), `omi_ingest_pendant_battery_percent`, `OmiPendantBatteryLow` | `omi-ingest` 0.5.1; 0.5.0 ignores the key, so the app ships independently |
| Pendant charging in the heartbeat (`charging`), `omi_ingest_pendant_charging`, battery alert quiet while charging, Grafana "Pendant battery" panel | `omi-ingest` 0.7.1; older images ignore the key, so the app ships independently |
| reader-agent read-only view of `transcripts/`, skill | PR 4 (see [hermes-reader-agent.md](hermes-reader-agent.md#omi-pendant-transcripts-read-only)) |
| `omi-digest` (transcripts -> `memories/omi/<date>.md`, file tools only) and `omi-recap` (daily 21:30 recap to `#omi`, zero tools) | live (2026-12-02): installed after the owner's prompt-injection test passed (#2182, closed) |
| Owner deletions (`deletions/` tombstones honoured by worker, archiver and verifier), Transcribe now (`control/transcribe-now`), B2 delete job | `omi-ingest` 0.6.0; `omi-archive-delete` ships suspended until the owner adds `secret/omi-archive-b2-delete` (see [Deletion](#deletion)). The dashboard that writes both files is the next PR |
| Owner dashboard (`omi-dashboard`: day sheet, reader with audio, search, delete, Transcribe now; passkey + TOTP) | `omi-dashboard` 0.1.0; needs the owner's `secret/omi-dashboard` and first passkey enrollment ([Dashboard](#dashboard)) |

## Owner setup (one time, before the first sync)

1. **NAS directory: done.** `/volume1/data/microk8s/omi/inbox` was created on
   2026-11-18 from a throwaway pod, owned by `10001:10001`, mode `0750`. It is
   a subpath of the `/volume1/data` export (node1 only), so it needs no
   DSM change. The five media apps that mount all of `/volume1/data`
   read-write (#2108) run as uid 568 and cannot enter it: tested with a uid 568
   pod on the whole share (denied at `omi/`), and uid 10001 on a direct mount
   of the path (list, write and hard link OK). A root container with the
   whole-share mount could, which is why `omi-nfs-guard` limits that mount to
   `media`. The intended end state is a dedicated Synology share once #2108 is
   resolved.
2. **Cloudflare Access.** A dedicated Access application for
   `omi.example.com` with a **service-token** policy and its own service
   token (not the `photos` token; that policy stays on `photos` only, see
   [cloudflared.md](../infrastructure/cloudflared.md#cloudflare-access)).
   The app sends `CF-Access-Client-Id` / `CF-Access-Client-Secret`. The
   tunnel's `*.example.com` catch-all already routes the host to
   ingress-nginx. Two expiries to set up on purpose:
   - The org disables service tokens after 30 days of inactivity.
     Cloudflare's documentation exempts a token that an Access policy names
     directly, as this one is; confirm it on the token after creating it.
     The canary (next PR) cannot keep it in use: it runs in the cluster,
     where the name resolves to ingress-nginx, and never crosses Cloudflare.
   - The token's own duration, chosen at creation. Pick it deliberately and
     turn on Cloudflare's "Expiring Access Service Token" notification.
3. **Pairing.** The app needs three values, and the owner reads them himself:
   - HPKE public key (not secret):
     `kubectl -n omi exec deploy/omi-ingest -- python /app/ingest.py pubkey`
   - device token for `device_id` `iphone`: in `secret/omi-ingest`, key
     `device-iphone`. An agent never prints it. It is the HPKE pre-shared
     key and never leaves the phone in any request.
   - the Access service token from step 2.

## Upload contract v2

The server enforces it; the app pins this version. Code: `docker/omi-ingest/wire.py`.
v2 replaced v1 on 2026-11-20, before any app used it (#2114): in v1 the
device token was an HTTP header that Cloudflare and ingress-nginx see, so
the edge could inject chunks, and the ack was plain JSON it could forge.
v1 is gone; `/v1/chunks` returns 404.

- `POST /v2/chunks`, header `Omi-Device: <device_id>` (not secret), body
  `application/octet-stream`, at most 4 MiB. No `Authorization` header: the
  token never travels.
- Body = HPKE `enc` (32 bytes) || ciphertext. HPKE **PSK mode**,
  DHKEM(X25519, HKDF-SHA256), HKDF-SHA256, ChaCha20-Poly1305, `info` =
  `omi-ingest/v2`, `aad` = `omi-chunk`, `psk` = the device token's bytes,
  `psk_id` = the device id's bytes (`iphone`). On iOS that is CryptoKit
  `HPKE.Sender(recipientKey:ciphersuite:info:presharedKey:presharedKeyIdentifier:)`
  with `HPKE.Ciphersuite.Curve25519_SHA256_ChachaPoly` (iOS 17+). A body
  sealed without the token does not open, so only the phone can submit
  chunks for `iphone`.
- Ack key = HPKE `export("omi-ack/v2", 32)` from the same context
  (CryptoKit `exportSecret(context:outputByteCount:)`). It depends on this
  request's `enc` and the token, so nobody on the path can compute it.
- Plaintext = `OMI2` || u32be header length || header JSON || packets.
  Packets are `u16be length || Opus packet`, repeated, exactly as the pendant
  sent them (16 kHz mono).
- Header: `{"v":2,"device_id":"iphone","session_id":"<uuid4>","seq":0,"start_ts":<unix seconds UTC>,"codec":"opus","source":"live"|"offline","bookmarks":[<unix seconds UTC>, ...]}`.
  `device_id` must match `Omi-Device`. `start_ts` comes from the pendant's
  record timestamp (the app writes the epoch to characteristic `19B10031` on
  every connect).
- `bookmarks` is optional and only live chunks carry it: ascending floats
  (ms precision), each the moment the owner single-tapped the pendant.
  Firmware 3.0.19 notifies a single tap on characteristic `23BA7925`
  (`button.c`, event 1, about 300 ms after the press), so a tap made while
  the phone is not connected does not exist anywhere. The microphone sleeps
  in silence, so a tap made while no live chunk is open rides on the next
  chunk and can precede its `start_ts`. A bad value never costs audio: the
  chunk is stored (`201`) and the server drops, and counts in
  `omi_ingest_bookmarks_total{result="dropped"}`, a non-list value, entries
  that are not finite numbers (booleans included) or fall outside
  `[start_ts - 3600, start_ts + 600]`, and everything past 100. Kept entries
  are sorted and rounded to 3 decimals; the sidecar has no `bookmarks` key
  when none are kept.
- Responses: `201 {"ack":"<session>/<seq>","result":"stored","mac":"<base64>"}`;
  `200` with `"result":"duplicate"` for a retry of an already stored
  `(device, session, seq)`. `mac` = HMAC-SHA256(ack key,
  `omi-ack/v2` `\n` `<ack>` `\n` `<result>`), base64.
- **The app deletes its local copy only on a verified ack**: `ack` equals
  the `<session>/<seq>` it just sent, `result` is `stored` or `duplicate`,
  and `mac` verifies (constant-time compare). Anything else, including a
  2xx without a valid `mac`, means "not stored, retry later".
- Errors are not authenticated, so they never cause a deletion: `400` bad
  chunk (keep it, flag it, do not retry unchanged), `401` unknown device or
  a body that does not open with that device's token (wrong token or old
  public key: re-pair), `413` too large, `503` storage unavailable (retry
  later). A replayed request gets `200 duplicate` and stores nothing new.

## Heartbeat contract

The app reports that it is alive and whether it is capturing, so
`OmiDeviceSilent` can tell "stopped on purpose" from "died mid-capture".
Code: `wire.py` (`decode_heartbeat`) and `ingest.py`.

- `POST /v2/heartbeat` on the same host and port as chunks, header
  `Omi-Device: <device_id>`, plus the Cloudflare Access headers. Body at
  most 4096 bytes; a larger `Content-Length` gets `413` before the body is
  read.
- Body = HPKE `enc` || ciphertext, the same suite, recipient key, `psk`
  (device token) and `psk_id` (device id) as chunks, but **`info` =
  `omi-heartbeat/v2` and `aad` = `omi-heartbeat`**. The different `info`
  makes a chunk body fail to open as a heartbeat and the other way round
  (`401` both ways). There is no ack and no MAC: a lost heartbeat costs
  nothing.
- Plaintext = UTF-8 JSON object:
  `{"sent_at": <unix seconds, float>, "capturing": <bool>, "journal_chunks": <int >= 0>, "journal_bytes": <int >= 0>, "battery": <int 0..100, optional>, "charging": <bool, optional>}`.
  Unknown keys are ignored. `capturing` must be a JSON boolean and the
  counts JSON integers.
- `battery` (since 0.5.1) is the pendant's battery in percent, as the app
  reads it from the standard BLE Battery Service (`0x180F` / `0x2A19`;
  firmware `Omi_CV1_v3.0.19` notifies it every 5 s while connected and
  powers off below 3500 mV). The app leaves it out when it has no reading
  (pendant not connected); JSON `null` means the same. Otherwise it must be
  a JSON integer in 0..100: `101`, `-1`, `50.5`, `true` or `"50"` get
  `400 {"error": "bad battery"}` and change nothing. 0.5.0 ignores the key.
- `charging` (since 0.7.1) is whether the pendant is on its charger, from
  the firmware's settings service (`19B10010-...`, characteristic
  `19B10013-E8F2-537E-4F6C-D104768A1214`: one byte, 1 or 0, read and
  notify). Left out or `null` when the app has no reading; otherwise a JSON
  boolean (`1`, `0`, `"true"` get `400 {"error": "bad charging"}`).
  While it is true, `battery` is not live: firmware 3.0.19's
  `battery_get_percentage` returns `-ESPIPE` above 4200 mV, so
  `broadcast_battery_level` skips `bt_bas_set_battery_level` and the level
  stays at its last pre-charger value (or Zephyr's initial 100 after a
  restart). Older images ignore the key.
- `sent_at` must lie in [now - 24 h, now + 300 s] on the server's clock,
  else `400`. A heartbeat applies only if its `sent_at` is newer than the
  stored one for that device; an older or equal one (iOS delivering a
  queued request late) gets `204` and changes nothing.
- Responses: `204` accepted or ignored as older; `400` malformed or
  outside the window; `401` unknown device or a body that does not open
  (logged `heartbeat unauthorized device=... reason=decryption failed`);
  `411` no or negative `Content-Length`; `413` too large; `503` the state
  could not be written.
- Logs: `heartbeat accepted device=... capturing=... journal_chunks=...
  battery=<n|none> charging=<True|False|none>`, counts only.

## Storage layout

```
/volume1/data/microk8s/omi/        # 10001:10001, 0750
  inbox/<device>/<YYYY-MM-DD>/<HHMMSS>_<session8>_<seq6>.ogg   # Ogg Opus, packets untouched
  inbox/<device>/<YYYY-MM-DD>/<HHMMSS>_<session8>_<seq6>.json  # header + received_at, sizes, sha256
  inbox/.heartbeat/<device>.json                  # newest heartbeat: sent_at, capturing, journal counts, battery and charging (null if none), received_at
  audio/<YYYY-MM-DD>/<device>_<stem>.ogg          # hard link of the inbox file, once transcribed
  transcripts/<YYYY-MM-DD>/<device>_<stem>.json   # words, turns, speakers, model, sidecar fields; bookmarks: offsets in s from start_ts (may be negative), absent when none; media: {"probable": true} on probably-media chunks, absent otherwise
  transcripts/<YYYY-MM-DD>/<device>_<stem>.md     # **Owner** [10:32:05]: ...  and **Bookmark** [10:32:41] lines in time order (America/New_York); a "> **Probably media**" line under the heading when flagged
  transcripts/<YYYY-MM-DD>/_manifest.json        # per chunk: ogg + transcript sha256, seconds, counts, device, start_ts, media_candidate, media
  speakers/registry.json                          # enrolled voice prints, written only by omi-worker; absent until the first "This is me"
  failed/<device>/<YYYY-MM-DD>/...                # chunks that failed 3 times, moved untouched
  archive/<YYYY-MM-DD>.json                       # B2 archive records: object names, fileIds, SHA-1s (omi-archiver only)
  deletions/<device>_<stem>.json                  # owner deletion tombstone: chunk id, UTC date, archived?, requested_at; b2_deleted_at once B2 is clean
  control/transcribe-now                          # present = run a batch now; the worker removes it after the batch
  control/voice/<id>.json                         # owner voice-print requests from the dashboard (enroll / remove)
  control/voice-results/<id>.json                 # the worker's answers, kept 7 days
  speakers/relabel.json                           # relabel progress after a registry change (chunk ids and counts only)
  dashboard/auth.json                             # omi-dashboard: passkey public keys, encrypted TOTP secret, session hashes (0600)
  dashboard/envelopes/<YYYY-MM-DD>/<id>.json      # omi-dashboard: per-second loudness cache (derived, safe to delete)
  canary/{audio,transcripts}/...                  # synthetic canary output only (its uploads land in inbox/canary/), pruned after 7 days
```

- Dates and times are UTC, from `start_ts`. Names carry no titles or text;
  timestamps are acceptable operator-visible metadata (owner, 2026-11-17).
- The `.ogg` is linked first and the `.json` second. The sidecar marks a
  complete chunk, and the transcriber (next PR) only picks up chunks that
  have one.
- `inbox/.heartbeat/` holds one small JSON per device, replaced atomically
  and read back at startup, so a restart keeps `OmiDeviceSilent`'s state. It
  is in the inbox because that is the only directory `omi-ingest` can write:
  a new `subPath` would be created by the kubelet as root on this
  non-squashing export, and uid 10001 could not write to it. It is not
  content and nothing else picks it up: the worker and the archiver take
  only `inbox/<device>/<date>/*.json` (one level deeper, and a device id
  cannot start with a dot), reader-agent's PV sees only `transcripts/`, and no
  PV or Kyverno rule changes.
- `omi-ingest` mounts only `inbox/` (`subPath`), so it cannot see later
  stages' `audio/` and `transcripts/`. `omi-worker` mounts the whole
  directory; the canary mounts `canary/` read-only.
- All raw audio is kept for now (~14 MB/h); retention review is #2106.

## Transcription

`omi-worker` (`docker/omi-ingest/worker.py`) drains the inbox every 30 min
(owner, 2026-11-20), so the shared Parakeet can unload in between; a batch
costs one ~4 s cold load. Per chunk, oldest first, one request at a time with
a 2 s pause:

1. checks the `.ogg` against the sidecar's sha256 (a mismatch is never sent);
2. `POST speech.ai.svc:8001/v1/audio/transcriptions`, `verbose_json` with word
   timestamps;
3. `POST .../v1/audio/diarization` with `include_speaker_profiles=true` and
   **no** `include_text` (that mode drops turns past ~30 s,
   [speech.md](speech.md#diarization-omi));
4. gives each word the diarized speaker it overlaps most (the nearest turn
   if none), and groups consecutive words into turns;
5. names speakers: each speaker's 256-d embedding is compared (cosine) with
   the voice prints in `speakers/registry.json`; the best match at or above
   0.5 (`OMI_SPEAKER_THRESHOLD`) takes the enrolled name, each name at most
   once per chunk, everyone else is `Speaker N`. A registry from a different
   encoder (its `encoder` field vs the response's) matches nothing;
6. files audio (hard link), transcript `.json` and `.md`, and the manifest
   entry, then removes the chunk from the inbox. Each pendant bookmark becomes
   an offset in the `.json` (`bookmarks`, seconds from `start_ts`, negative for
   a tap made before the chunk's audio) and a `**Bookmark** [HH:MM:SS]` line in
   the `.md`, after every turn that starts at or before it. A relabel keeps
   them. reader-agent's `omi` skill 1.3.0 reads those lines as moments the owner
   marked: a `## You marked` block in the day's note, first in the 21:30
   recap ([hermes-reader-agent.md](hermes-reader-agent.md#omi-pendant-transcripts-read-only)).
   A crash at any step leaves
   the chunk in the inbox, and re-running it is safe;
7. re-marks **probably media** (owner, 2026-12-04) for that device over the
   chunk's UTC day and both neighbours: a run of back-to-back chunks (at most
   2 s apart) in which every chunk has only unknown speakers and speech edge to
   edge with no pause over 2 s between words, lasting 10 min or more, is TV, a
   film or a podcast. Every chunk in the run gets `"media": {"probable": true}`
   in its `.json` and a `> **Probably media**` line in its `.md`; a chunk that
   leaves a run (a relabel found a known voice) loses both. Nothing is flagged
   until someone is enrolled, since every voice is unknown before that. Chunks
   arrive out of order, so a late chunk can join two halves into one run. Each
   change rewrites the transcript, so the archiver uploads it again. Reader-agent's
   omi skill leaves flagged chunks out of digests and recaps and never treats
   them as real speech; the dashboard marks them on the day sheet and in the
   reader. Counter: `omi_worker_media_marks_total{result="marked|unmarked"}`.

Failures: if the speech pod does not answer (5xx, timeout, 404/408/429) the
batch stops and retries after a backoff (1 min doubling, at most 30 min); the
chunk stays in the inbox and `OmiTranscribeBacklog` fires after 2 h. A chunk
the API rejects (other 4xx) or whose audio fails its hash is retried on the
next two batches, then moved untouched to `failed/` (`OmiChunkQuarantined`).
The worker never deletes a chunk on its own; only an owner deletion
([Deletion](#deletion)) removes one.

**Transcribe now.** A file at `control/transcribe-now` makes the next scan
(every 30 s) run a full batch at once; the worker removes the file when the
batch completes, so a batch cut short by a speech outage retries.

Every transcript records `model.label` (`OMI_MODEL_LABEL` in the Deployment,
which must follow `argocd/ai/speech/speech-chart`; port 8001 does not expose
the model), the speaker encoder's identity, the threshold, whether a
registry was present and its version (`model.registry`, a sha256 prefix of
`registry.json`, or `none`), so history can be re-transcribed or re-labelled.

**Speaker profiles are biometric data of everyone recorded.** The worker
holds them in memory for the comparison and never writes or logs them; the
transcript keeps only each speaker's best score (for tuning the threshold).
`speakers/registry.json` is the owner's voice print and sits in the absolute
area with the rest of the directory. omi-worker is its only writer:

```json
{"version": 1, "encoder": "sha256:72040372...29da", "speakers": [{"name": "Alex", "embeddings": [[0.01, "...256 floats"]], "sources": [{"chunk": "<chunk id>", "date": "YYYY-MM-DD", "speaker": 1, "added_at": 1796200000.0}]}]}
```

Until it exists, every speaker is `Speaker N`. Match scores on real audio
are unmeasured; the 0.5 threshold comes from synthetic voices (0.95 same
voice, below 0.1 others).

**Voice enrollment ("This is me").** In the dashboard reader the owner picks
a speaker of a transcribed chunk and a name; the dashboard writes
`control/voice/<32 hex>.json` (`{"op": "enroll", "date", "chunk", "speaker",
"name"}`) and never touches the registry. Each scan, before any batch, the
worker diarizes that chunk again, maps the picked speaker to the fresh
diarization by time overlap (at least half of that speaker's turns, or the
request is refused), and appends the embedding to the name, at most 20
prints per name; the same chunk and speaker replaces its old print. A
registry from another encoder is replaced. The chunk is renamed at once.
`{"op": "remove", "name"[, "chunk"]}` drops a name or one print. Answers go to
`control/voice-results/<id>.json` (status, reason, print count), kept 7 days.
A speech outage leaves the request for the next scan.

**Relabel.** When `registry.json` changes, scans with no real chunk waiting
re-check older transcripts, newest first, at most 5 diarizations per scan.
A transcript is rewritten (`.json`, `.md`, manifest sha) only when a name
changes; its turns and words stay. Transcripts with nothing that could change
(no named speaker, or no prints to match) cost no speech call. Progress is in
`speakers/relabel.json` (registry version, checked chunk ids, counts, done),
which the dashboard shows. A rewritten transcript is archived again under a
new object name (Archive, below), and reader-agent's notes made before the
relabel keep the old names.

**Canary** (`omi-canary`, hourly at :23): encrypts `canary.ogg` (13.6 s, two
synthetic Kokoro voices) as device `canary`, posts it to
`http://omi.example.home/v1/chunks` through ingress-nginx, and waits up to
10 min for `canary/transcripts/.../canary_<stem>.json` with two speakers and
the words garden, weekend, tomatoes, kitchen. The worker takes canary chunks
at once, outside the 30 min batch. Its token is `device-canary` in
`secret/omi-ingest`, mounted alone. It does not cross Cloudflare.

## Duplicates with WhatsApp voice notes

When the owner records or plays a WhatsApp voice note near the pendant, the
pendant transcribes the same speech (#2271). The WhatsApp audio is the cleaner
copy, so reader-agent cites that transcript, marks the pendant chunk as a
duplicate in its notes and recap, keeps both, and reports a daily count.

- **Same model.** `speech.ai.svc` :8000 and :8001 are two nginx server blocks
  proxying `/v1/audio/transcriptions` to one LocalAI and one `stt` model
  config (Parakeet TDT 0.6B v3). Quality differs by audio and request options
  (`verbose_json` plus diarization here, `json` in `wa transcribe`), not by model.
- **Who matches.** Only code on reader-agent's pod: `scripts/omi-wa-dupes.py`
  (agent-reader `scripts/`, installed at `/opt/data/scripts/`). The digest has
  no tool to open SQLite, so the helper prints ids, scores and a verdict,
  never text. It reads `/opt/data/omi/<UTC date>/*.json|md` and
  `/opt/data/whatsapp/mirror.sqlite` (`messages`, `media`, `transcripts`),
  both read-only, and writes nothing.
- **Rule.** A note is a candidate for a chunk when the chunk's interval
  `[start_ts, start_ts + audio_seconds]` overlaps the note's recording window
  (`sent_at - duration_s - 120 s` to `sent_at + 120 s`) when the owner sent
  it, or when the chunk starts between `sent_at - 120 s` and 24 h after it when
  he received it (`sent_at` is arrival time, and he can play it aloud later).
  The text decides: word 3-gram containment of the note in the chunk,
  at least 0.60 sent, 0.70 received, 0.75 for notes of 8 to 20 words; notes
  under 8 words never match. A note matches at most one chunk. A chunk whose
  matched notes explain at least 80 % of its 3-grams is `duplicate`, otherwise
  `partial-duplicate`. Constants are first guesses, not tuned: calibrate on
  pairs the owner confirms by hand, false positives first (a wrong mark hides
  real pendant speech).
- **What reader-agent writes.** The `omi` skill 1.2.0 note format gains a
  `duplicate:` line per section and a `Duplicates: N` header (N = chunks marked
  `duplicate`, not `partial`). The 21:30 recap copies that number into one
  line. Nothing is deleted or moved: the pendant `.md`, `.json` and `.ogg` stay,
  and reader-agent's mount is read-only anyway.
- **Not covered.** WhatsApp calls are not mirrored (`scripts/whatsapp-reader-agent-sync/README.md`
  "What is mirrored"), and public sources say WhatsApp keeps no call audio
  (vendor blog, secondary), so calls stay pendant-only. Notes nobody ran
  `wa transcribe` on have no text and cannot match; the helper lists them as
  `untranscribed-candidate` and the digest ignores them.
- **Open.** Both crons are installed (2026-12-02), but how the helper's output
  reaches the digest prompt (a second `--script`, or appended to
  `omi-manifest.sh`) is untested on hermes v0.23.1; see
  `argocd/agent-reader/hermes-agent/scripts/cron-omi-digest.md`. The real
  meaning of `sent_at` for a received voice note is unverified.

## Archive

`argocd/omi/omi-archive/` (design: [the plan](../plans/omi-pendant-capture.md),
"B2 archive tier"). Code: `docker/omi-ingest/archiver.py`, in the same image.

- **Bucket** `homelab-omi`: private, no lifecycle rule, so B2 keeps every
  version, encrypted at rest by B2. Object Lock should be enabled with
  default retention off; the archiver's key cannot read that setting, so the
  owner checks it in the web UI.
- **Key** (`secret/omi-archive-b2`, `secrets/omi-archive-b2.yaml`): scoped to
  the bucket with `listBuckets`, `listFiles`, `writeFiles` only, no expiry.
  Tested 2026-11-20: upload works, download and version delete return 401,
  and an overwrite or a `b2_hide_file` leaves the earlier version listed.
  The archiver refuses to run with a key that holds `readFiles` or
  `deleteFiles`. The test objects sit under `_selftest/`, which the verifier
  skips; the owner may delete them with the master key.
- **Format.** One object per file: HPKE base mode, DHKEM(X25519,
  HKDF-SHA256), HKDF-SHA256, ChaCha20-Poly1305, `info` = `omi-archive/v1`,
  empty `aad`, sealed to the owner's archive public key (ConfigMap
  `omi-archive`). Object = `enc` (32 bytes) || ciphertext; the plaintext is
  the NAS file's bytes unchanged. Names are
  `<device>/<YYYY-MM-DD>/<32 hex random>.{ogg,json}.hpke`. The private key
  exists only in the owner's password manager (generated offline
  2026-11-20), so the cluster can write the archive and never read it.
  iOS CryptoKit: `HPKE.Ciphersuite.Curve25519_SHA256_ChachaPoly`.
- **`omi-archiver`**, hourly at :41. For every complete chunk in `inbox/`
  or `failed/` it uploads the `.ogg` and the sidecar `.json`; for every
  transcript it uploads the `.ogg` (if not yet archived) and the transcript
  `.json`. A transcript whose bytes change is uploaded again under a new
  name, never over the old object. Canary chunks and `.md` files (derived)
  are skipped, and so is `speakers/` (the voice print is biometric and
  re-enrollable). An audio file whose sha256 does not match its sidecar is
  not uploaded; the verifier then reports it.
- **Records**, `archive/<YYYY-MM-DD>.json`, written only by the archiver:
  per chunk id, each object's name, plaintext sha256, B2 `fileId`, SHA-1
  and size. The name is recorded before the upload and the rest after it,
  so after a crash or a B2 error the next run looks the name up in the
  bucket and either adopts the upload or drops the entry and uploads again.
  The worker's `_manifest.json` stays the worker's: two writers on one file
  would race.
- **`omi-archive-verify`**, daily at 04:17 UTC, read-only on the share. It
  lists every file version in the bucket and fails on: a recorded object
  missing or with a different fileId, size or SHA-1; a hide marker or a
  second version under any name; an object with no record; a record still
  pending after 1 h; a chunk or transcript older than 3 h with no archived
  copy. The last log line has the counts. The records live in the same
  cluster as the archiver, so this catches bugs and accidents, not a
  compromised cluster; the owner's quarterly restore drill (decrypt a random
  sample with the private key) is the check that trusts nothing here.
- **Alerts** (`prometheusrule.yaml`, from kube-state-metrics): `OmiArchiveStale`
  (no successful archiver run for 3 h) and `OmiArchiveVerifyFailed` (no
  passing verification for 26 h). No dashboard: the jobs export no metrics
  of their own.
- **Logs** carry counts only (`uploaded_ogg=3 uploaded_transcript=2 ...`).

## Dashboard

`omi-dashboard` (`argocd/omi/omi-dashboard/`): the owner's private page.
Source of truth is the omi-capture repo, `dashboard/` (Svelte + Vite app,
Python API, `API.md` contract); `docker/omi-dashboard/` is a copy made by its
`dev/sync-to-homelab.sh` and built in-cluster with `build.sh`.

- **What it shows.** Status (heartbeat file, inbox counts, and Prometheus:
  battery history, firing omi alerts, last batch, archive job times), today
  as a 24-row helicorder sheet of per-second loudness (decoded with libopus,
  cached under `dashboard/envelopes/`), a reader per chunk with audio
  (Range-served from the NAS) and the transcript, search over transcripts,
  Days and Storage views.
- **What it writes.** Only `deletions/` tombstones ([Deletion](#deletion)),
  `control/transcribe-now`, and `dashboard/`. It never edits a manifest or
  an archive record.
- **Where.** It shares the omi hosts with the upload endpoint: its Ingress
  takes `/` (Prefix) on `omi.example.com` and `omi.example.home`, and
  `omi-ingest`'s Exact routes `/v2/chunks` and `/v2/heartbeat` win over it,
  so uploads never reach the dashboard. `restrict-public-hostnames` already
  pins `omi.example.com` to this namespace.
- **Who can use it.** The owner only. On the tunnel a path-scoped Access
  application (GitHub + MFA, owner step below) gates it first; at home
  Pi-hole sends `*.example.com` straight to ingress-nginx, so the app's own
  login is the gate there: passkeys (WebAuthn, user verification required,
  bound to `omi.example.com`) with a TOTP fallback (5 failures lock it for
  15 min). Sessions are server-side, 12 h idle, 7 days max. Deleting needs a
  sign-in within the last 15 min. `omi.example.home` (dashboard paths
  only) answers with a 308 to the example.com origin.
- **Privacy.** Logs carry method, path and status only; search terms never
  reach a log. Agents never open the dashboard or read `dashboard/`.
- **Calico** (`resources/global-network-policy.yaml`): ingress only from
  ingress-nginx :8080; egress to Prometheus :9090 and DNS.

Owner setup, once:

1. Create `secret/omi-dashboard` as in
   `argocd/omi/omi-dashboard/secrets/omi-dashboard.yaml.example`
   (`session-key`, `enrollment-token`).
2. Cloudflare Access (Zero Trust dashboard), so the tunnel path works:
   - edit the existing `omi` application (service-token policy) so its
     destinations are the paths `omi.example.com/v2/chunks` and
     `omi.example.com/v2/heartbeat` instead of the whole host;
   - add an application for `omi.example.com` (no path) with
     `allow-github-owner` and MFA, as `onecli` has.
   The most specific path wins, so uploads keep the service token and every
   other path asks for GitHub + MFA. Until this is done, the dashboard works
   at home only (remote requests still need the pendant's service token).
   Check from outside the LAN: `curl -sI https://omi.example.com/` should
   redirect to the Access login, and an upload from the app must still be
   acked.
3. Open `https://omi.example.com` on the iPhone, paste the enrollment
   token (read it on your own machine:
   `kubectl -n omi get secret omi-dashboard -o jsonpath='{.data.enrollment-token}' | base64 -d`),
   create the passkey, and save the TOTP secret it shows once in an
   authenticator; confirm one code. Enrollment closes after the first
   passkey; add more passkeys (the Mac) from Settings while signed in.

## Deletion

The owner deletes a recording in the dashboard (next PR); nothing else
deletes. One tombstone per chunk, `deletions/<chunk id>.json`, is written
**before** any file is removed, and every stage honours it:

- **NAS, at once.** The dashboard removes the audio, the transcript `.json`
  and `.md`, and any inbox or `failed/` copy. NAS snapshots keep a copy until
  they expire; the dashboard says so before confirming.
- **omi-worker** never transcribes a tombstoned chunk: it drops one still in
  the inbox (a late re-upload included), checks again just before filing
  (a chunk deleted mid-transcription is not filed), and removes tombstoned
  ids from the day `_manifest.json` (it stays the manifest's only writer).
- **omi-archiver** skips tombstoned chunks.
- **omi-archive-delete** (hourly at :53) deletes every B2 version of an
  archived chunk's objects, at least 2 h after the request so an archiver
  run that was mid-upload has recorded it, then sets `b2_deleted_at`. Its
  key (`secret/omi-archive-b2-delete`) holds `listBuckets`, `listFiles`,
  `deleteFiles` only; the job refuses a key with `readFiles` or
  `writeFiles`. The archiver's key still cannot delete. The archive records
  keep the names (the archiver is their only writer).
- **omi-archive-verify** excuses a tombstoned chunk's missing objects and
  reports `deletion_overdue` when an archived chunk's B2 copy is still there
  a day after the request (failing the job, so `OmiArchiveVerifyFailed`).

Not covered: what reader-agent already wrote in `memories/omi/` from that
transcript (agent-reader), and B2 objects under Object Lock retention, if
ever enabled (the deletion then fails and the verifier reports it).

Enabling the B2 half (owner): create the key and the SopsSecret as in
`argocd/omi/omi-archive/secrets/omi-archive-b2-delete.yaml.example`, then
set `suspend: false` in `cronjob-delete.yaml`. Until then, archived copies of
deleted chunks stay in B2 and the verifier reports them overdue after a day.

Restore one object (owner, on a trusted machine, with a read key and the
private key): download it, then open it with any HPKE implementation of the
suite above, e.g. Python `pyhpke` as in `wire.py`'s `open_sealed` with
`info=b"omi-archive/v1"` and `aad=b""`.

## Security

- **Cloudflare sees ciphertext only.** Cloudflare terminates TLS, so the body
  is end-to-end encrypted to a key only `omi-ingest` holds. Cloudflare still
  sees request timing and sizes.
- **Sender and ack are authenticated (v2, #2114).** The device token is the
  HPKE pre-shared key and is never sent, so the edge cannot submit chunks,
  and the ack carries a MAC under a key only the phone and `omi-ingest` can
  derive, so the edge cannot make the phone drop audio. The edge can still
  drop, delay or replay requests (a replay is a no-op `duplicate`), and it
  sees `Omi-Device`, timing and sizes.
- **Write-only service.** Only `POST /v2/chunks` and `POST /v2/heartbeat`
  exist. Every other method and path returns 404, and `omi-ingest`'s
  Ingress routes those two paths only (every other path on the host goes to
  `omi-dashboard`, never to `omi-ingest`). Logs
  carry result, device, bytes and audio seconds, never session ids or
  content.
- **Calico** (`resources/global-network-policy.yaml`): ingress only from
  ingress-nginx (:8080) and Prometheus (:9090); egress DNS only.
  `omi-transcribe/resources/global-network-policy.yaml`: `omi-worker` may
  reach only the speech pod's port 8001 (plus DNS) and is scraped on :9090;
  `omi-canary` may reach only ingress-nginx :80. On the `ai` side,
  `ai-allow` admits `app.kubernetes.io/name: omi-worker` from this namespace
  to port 8001 and nothing else.
  `omi-archive/resources/global-network-policy.yaml`: `omi-archiver` and
  `omi-archive-verify` and `omi-archive-delete` may reach public IPv4 :443
  only (B2 publishes no address list for its upload hosts), never the LAN
  or cluster ranges.
- **NFS.** The kubelet mounts the share on the host, out of Calico's reach,
  so `omi-nfs-guard` is what keeps other namespaces' mounts off it. It does
  not cover a pod that speaks NFS itself: the export admits node1's
  address, which pod traffic also carries, and the client states its own
  uid. Calico blocks that in most namespaces but not all (#2113). This
  namespace's own policy allows DNS egress only.
- **Limit.** On a single node, root can read anything. As for the journal,
  this tier is policy plus "operators never need to look".

## Operations

```bash
kubectl -n omi get pods,pvc
kubectl -n omi logs deploy/omi-ingest --tail=20          # result/device/bytes lines only
# counts without names (shape-only is allowed):
kubectl -n omi exec deploy/omi-ingest -- sh -c 'find /data/inbox -path "*/.heartbeat" -prune -o -name "*.json" -print | wc -l'
```

Metrics (`:9090/metrics`):

| Metric | Type | Meaning |
|---|---|---|
| `omi_ingest_chunks_total{result}` | counter | stored, duplicate, unauthorized, invalid, too_large, error |
| `omi_ingest_bytes_total` | counter | encrypted bytes of stored chunks |
| `omi_ingest_audio_seconds_total` | counter | audio duration stored |
| `omi_ingest_last_chunk_timestamp_seconds{device}` | gauge | last stored chunk per device (resets on restart) |
| `omi_ingest_bookmarks_total{result}` | counter | stored, dropped: pendant bookmarks of newly stored chunks (a duplicate upload is not counted again); dropped = invalid entries, the chunk itself is still stored |
| `omi_ingest_heartbeats_total{result}` | counter | accepted, ignored_older, unauthorized, invalid, too_large, error |
| `omi_ingest_heartbeat_sent_timestamp_seconds{device}` | gauge | `sent_at` (phone clock) of the newest accepted heartbeat; survives restarts |
| `omi_ingest_heartbeat_capturing{device}` | gauge | 1 if that heartbeat said capturing, else 0 |
| `omi_ingest_device_journal_chunks{device}`, `omi_ingest_device_journal_bytes{device}` | gauge | chunks / bytes still in the app's local journal at that heartbeat |
| `omi_ingest_pendant_battery_percent{device}` | gauge | pendant battery (0-100) from that heartbeat; **no series** when it carried no `battery` (pendant not connected), so an old value never lingers. A record written by 0.5.0 loads with no battery |
| `omi_ingest_pendant_charging{device}` | gauge | 1 if that heartbeat said the pendant is on its charger, else 0; **no series** when it carried no `charging`. While 1 the battery gauge is frozen (firmware 3.0.19). Grafana "Omi ingest" shows both on the 7-day "Pendant battery" panel |

`omi-worker` (`:9090/metrics`):

| Metric | Type | Meaning |
|---|---|---|
| `omi_worker_chunks_total{result}` | counter | transcribed, speech_error, failed, quarantined |
| `omi_worker_audio_seconds_total` | counter | audio duration transcribed |
| `omi_worker_speech_request_seconds_{sum,count}{endpoint}` | summary | time in `transcriptions` / `diarization` calls |
| `omi_worker_speakers_total{result}` | counter | diarized speakers, matched / unmatched to an enrolled voice |
| `omi_worker_voice_requests_total{result}` | counter | owner voice-print requests: enrolled, removed, rejected |
| `omi_worker_relabel_total{result}` | counter | older transcripts re-diarized after a registry change: changed, unchanged, failed |
| `omi_worker_pending_chunks`, `omi_worker_pending_audio_seconds` | gauge | real chunks waiting in the inbox (canary excluded) |
| `omi_worker_oldest_pending_age_seconds` | gauge | age of the oldest waiting chunk; under ~35 min normally |
| `omi_worker_last_batch_timestamp_seconds` | gauge | last full batch (0 until the first one) |

Take the slope of the counters (`rate()`), not their value.

```bash
kubectl -n omi logs deploy/omi-worker --tail=20          # counts per chunk, no ids or text
kubectl -n omi logs -l app.kubernetes.io/name=omi-canary --tail=5
kubectl -n omi create job --from=cronjob/omi-canary omi-canary-manual
```

The canary's output under `canary/` is synthetic speech, the one omi
transcript an operator may read.

Troubleshooting:
- Pod not Ready: `/healthz` fails when `/data/inbox` is missing or not
  writable. Check the share exists, its NFS rule, and `chown 10001:10001`.
- `401`: `Omi-Device` names no `device-*` key in `secret/omi-ingest`, or
  the body does not open with that device's token: the app holds an old
  token or an old public key (the HPKE key was rotated). The log says
  `unauthorized device=... reason=decryption failed` for the second case.
  Re-pair. After adding or changing a token, `kubectl -n omi rollout
  restart deploy/omi-ingest` (tokens are read at startup).
- `OmiDeviceSilent` (critical): the newest heartbeat said capturing and
  none has come for 30 min (`for: 5m`). Owner decision 2026-12-02: alert
  only when the app died mid-capture, so `capturing=false` never fires and
  no audio alone is not an alert. Usual causes: force-quit, crash, dead
  battery, or the phone offline while capturing (its audio is still in the
  journal and uploads later). Check the phone first; then the
  `heartbeat ...` log lines and `omi_ingest_heartbeats_total` by result.
  A retired device keeps its last state until its `device-*` token is
  removed from `secret/omi-ingest` and the pod restarts (only devices with
  a token are loaded).
- `OmiPendantBatteryLow` (critical): the newest heartbeat says capturing
  and the pendant is under 15% for 10 min. At ~10-14 h of runtime that is
  roughly 1.5-2 h left before the firmware powers off (below 3500 mV).
  Charge the pendant. Critical rather than warning because warnings go to
  Discord only, which is not read ([alerting.md](../infrastructure/alerting.md)).
  It cannot fire while the pendant is disconnected: the app then sends no
  `battery`, and the gauge has no series. If the phone stops sending
  heartbeats altogether, the last value stays until the next heartbeat;
  `OmiDeviceSilent` covers that case. Since 0.7.1 it also stays quiet while
  the heartbeat says `charging` (the frozen level is not a reading).
- Worker backlog: `speech_error` climbing means the speech pod is down or
  out of VRAM ([speech.md](speech.md)); the worker retries on its own.
- Quarantined chunk: the log says `quarantined device=... after 3 attempts:
  <reason class>`. Do not open the file. The owner moves it back to `inbox/`
  to retry.

## Verification (after merge)

```bash
kubectl -n argocd get application omi-omi-ingest-resources -o jsonpath='{.status.sync.status} {.status.health.status}{"\n"}'
kubectl get pv omi-data-writer -o jsonpath='{.spec.persistentVolumeReclaimPolicy} {.status.phase}{"\n"}'   # Retain Bound
curl -s -o /dev/null -w '%{http_code}\n' -X GET  http://omi.example.home/v2/chunks    # 404
curl -s -o /dev/null -w '%{http_code}\n' -X POST http://omi.example.home/v2/chunks    # 401
curl -s -o /dev/null -w '%{http_code}\n' -X POST http://omi.example.home/v1/chunks    # 404 (v1 is gone)
curl -s -o /dev/null -w '%{http_code}\n' -X POST -H 'Omi-Device: iphone' --data-binary x http://omi.example.home/v2/heartbeat  # 401 (routed, does not open)
curl -s -o /dev/null -w '%{http_code}\n' -X GET  http://omi.example.home/v2/heartbeat # 404
curl -s -o /dev/null -w '%{http_code}\n' http://omi.example.home/metrics              # 404 (not routed)
# battery (0.5.1+): rule loaded, and the gauge per device (empty while the pendant is not connected)
curl -sk https://prometheus.example.home/api/v1/rules | jq -r '.data.groups[] | select(.name=="omi.ingest") | .rules[].name'   # OmiDeviceSilent, OmiPendantBatteryLow
curl -sk https://prometheus.example.home/api/v1/query --data-urlencode 'query=omi_ingest_pendant_battery_percent' | jq -r '.data.result[] | "\(.metric.device) \(.value[1])"'
kubectl -n omi logs deploy/omi-ingest --since=10m | grep -oE 'heartbeat accepted device=[a-z0-9-]+ .* battery=[0-9a-z]+' | tail -1
# charging (0.7.1+): gauge per device, once the app sends it
curl -sk https://prometheus.example.home/api/v1/query --data-urlencode 'query=omi_ingest_pendant_charging' | jq -r '.data.result[] | "\(.metric.device) \(.value[1])"'
```

End to end with a throwaway device token: run `docker/omi-ingest/client.py`
from a throwaway pod (`--seconds 5`), expect `201`, then `200 duplicate` for
the same `--session/--seq`; `client.py` exits non-zero unless the ack's
`mac` verifies.

Transcription (`omi-transcribe`):

```bash
kubectl -n argocd get application omi-omi-transcribe-resources -o jsonpath='{.status.sync.status} {.status.health.status}{"\n"}'
kubectl -n omi get deploy omi-worker cronjob omi-canary
kubectl -n omi create job --from=cronjob/omi-canary omi-canary-verify
kubectl -n omi wait --for=condition=complete job/omi-canary-verify --timeout=900s
kubectl -n omi logs job/omi-canary-verify          # OK speakers=2 words=...
kubectl -n omi delete job omi-canary-verify
```

Calico, from throwaway pods carrying each label in `omi` (the restricted PSA
needs a full securityContext): `omi-worker` reaches `speech.ai.svc:8001` and
not `:8000` or `litellm.ai.svc:4000`; an unlabelled pod reaches none of them.

Archive (`omi-archive`):

```bash
kubectl -n argocd get application omi-omi-archive-secrets omi-omi-archive-resources -o custom-columns=NAME:.metadata.name,SYNC:.status.sync.status,HEALTH:.status.health.status
kubectl -n omi create job --from=cronjob/omi-archiver omi-archiver-manual
kubectl -n omi wait --for=condition=complete job/omi-archiver-manual --timeout=1800s
kubectl -n omi logs job/omi-archiver-manual        # archive run uploaded_...=N (no b2_error)
kubectl -n omi create job --from=cronjob/omi-archive-verify omi-archive-verify-manual
kubectl -n omi wait --for=condition=complete job/omi-archive-verify-manual --timeout=900s
kubectl -n omi logs job/omi-archive-verify-manual  # verify ... problems=0
kubectl -n omi delete job omi-archiver-manual omi-archive-verify-manual
```

Calico: a throwaway pod labelled `omi-archiver` in `omi` reaches
`https://api.backblazeb2.com` and not `192.0.2.4:443` or
`speech.ai.svc:8001`.
