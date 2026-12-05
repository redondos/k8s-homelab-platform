# Omi pendant: self-hosted capture and transcription (plan, 2026-11-17, revised 2026-11-19)

Capture audio from the owner's Omi pendant (consumer CV1), transcribe it on
node1, and make the transcripts readable by reader-agent (`agent-reader`)
only, in the same privacy tier as the journal. Audio plaintext stays on
services the owner hosts. Transcript plaintext leaves them in one place only:
reader-agent's own inference, which runs in attested enclaves under its inference
policy (`docs/services/hermes-reader-agent.md`), as it does for the journal.

## Status

| Step | State |
|---|---|
| Research: capture path, STT, diarization, GPU, privacy tier | done 2026-11-17 |
| Code-switching test of Parakeet (owner's voice memo) | done 2026-11-17, see [STT](#speech-to-text) |
| App repo | created: `github.com/example/omi-capture` (private, empty) |
| Retention review | reminder: #2106 (around 2027-02-17) |
| Kyverno guard (`omi-nfs-guard`, hostname pin), merges first | merged 2026-11-20 (#2109) |
| PR 1, `omi-ingest` | merged and live 2026-11-20 (#2110) |
| PR 2 pre-test: diarization on the shared `speech` pod | done 2026-11-20, see [GPU](#gpu) |
| PR 2 prerequisites: `speech` chart (diarization, port 8001), `ai-allow` rule for `omi-worker` | merged and live 2026-11-20 (#2120, #2121) |
| PR 2 canary token in `omi-ingest`'s secret | merged and live 2026-11-20 (#2124) |
| PR 2, `omi-transcribe`: worker, canary, alerts, dashboard | merged and live 2026-11-20 (#2125) |
| PR 2b, B2 archiver and verification | merged and live 2026-11-20 (#2128) |
| Upload contract v2 (#2114): `omi-ingest` 0.4.0, then the canary | merged and live 2026-11-20 (#2130, #2131) |
| PR 3, Kyverno `omi-readonly` | open (#2181) |
| PR 4, reader-agent reader: worker creates `transcripts/` (#2183), reader PV (#2184), gateway mount, skill, digest (#2185) | open, in that order after #2181; digest cron not installed until #2182 |
| App milestones | not started |

## Decisions

| Topic | Decision | Why |
|---|---|---|
| Phone app | Own Swift app (`example/omi-capture`), based on Hearloom's capture code; paid Apple developer account | The official Omi app cannot run without Omi's cloud: the backend override is disabled in release builds (`app/lib/env/backend_url_override.dart`), developer webhooks are sent from Omi's servers (`backend/utils/webhooks.py`), and offline-synced audio always uploads to Omi |
| Away from home | Upload within minutes over `omi.example.com` (Cloudflare tunnel), no Tailscale | Owner requirement |
| Cloudflare sees | Ciphertext only: the app encrypts every chunk to a key held by the ingest service | Cloudflare terminates TLS; "never leaves home" applies to plaintext |
| STT | Parakeet TDT 0.6B v3 (parakeet.cpp f16 via LocalAI), the model the cluster's shared `speech` pod already serves and the one Omi uses for recorded audio | Owner chose to start with it despite the code-switching result |
| Speaker labels | parakeet.cpp Sortformer diarization + WeSpeaker embeddings, attached to the shared pod's `stt` config. The pod returns one embedding per speaker; `omi-worker` matches them against the owner's voice print, which is kept in `omi`, and discards the rest | Owner, 2026-11-20, after the pre-test. The voice print never enters `ai`, and LocalAI's own registry (global, in memory) is not used |
| Transcription timing | `omi-worker` drains the inbox every 30 min, so the shared Parakeet unloads between batches; canary chunks go at once | Owner, 2026-11-20. Transcripts feed a cron digest, so 30 min of delay costs nothing, and on-arrival would keep ~1.8 GB resident all day |
| B2 archive | Its own PR (2b), after the owner's B2 steps | Owner, 2026-11-20. The worker does not depend on it, and the bucket and keys need the owner |
| Transcription service | The shared `speech` pod, model `stt`: one transcription model and one loaded copy for the whole cluster, no LocalAI in `omi`. omi uses the router's port 8001 (`speech.ai.svc:8001`), which serves transcription and diarization and is open to `omi-worker` alone | Owner, 2026-11-19, replacing the earlier private instance. A second copy costs about 1.8 GB of the VRAM that is scarce here, and reader-agent already sends voice notes to the same pod |
| Summaries | reader-agent's own cron on NEAR GLM-5.3-Flash (est. $1.5-6/month at 12 h/day) | Local 9B rated not viable for agent work; competes for VRAM; agent-reader cannot reach Ollama |
| Storage | Static NFS PVs on `192.0.2.4:/volume1/data/microk8s/omi` (dir `0750`, `10001:10001`), `Retain`; a dedicated Synology share once #2108 is resolved | Owner decisions: NFS, because the recordings are static and will grow large (2026-11-17); a `/volume1/data` subpath while #2108 is addressed (2026-11-18) |
| Storage tiers | NAS = working tier (ingest, transcription, reader-agent's read-only view). B2 = encrypted archive of all raw audio and transcripts in its own bucket `homelab-omi`, one HPKE-encrypted object per chunk: audio within about an hour of arrival, transcripts once they exist | Owner, 2026-11-18/19. B2-only was rejected: it would need B2 credentials and a decryption key inside `agent-reader` instead of a read-only mount, and would make the pipeline depend on the internet. `/volume1` is ~97 % full, so the archive also keeps omi from growing on the NAS indefinitely |
| Archive format | One object per chunk, HPKE-encrypted to an **archive public key**, not restic | Owner, 2026-11-19, decided up front so the archive never needs converting. Opus chunks are unique, so restic's dedup and snapshots buy nothing, while its packed format is unreadable by a future app and forces retention through `forget --prune` |
| Archive key custody | The archive private key is held by the owner only (password manager; later the app's Keychain). The cluster holds just the public key, so the archiver can write but never decrypt | Owner, 2026-11-19. A restore or re-transcription job gets the private key temporarily from the owner and drops it afterwards. Losing every copy of it loses the archive |
| Retention | Keep all raw audio for now (~14 MB/h, up to ~63 GB/year), complete in B2. Whether raw audio also stays on the NAS forever, or only for a window (e.g. 30-90 days, transcripts kept), is decided in #2106 | Owner decision; review in #2106 |
| Filenames | Device, date, time and an id (session prefix and sequence number on the NAS, a random id in B2), never titles or text | Timestamps are acceptable operator-visible metadata (owner); titles count as content (incident 2026-10-22) |

## Architecture

```
Omi pendant --BLE--> omi-capture (iPhone)
   live audio + drained offline ring buffer, local journal until server ack
   |  HTTPS chunk upload, HPKE-encrypted body
   v
Cloudflare tunnel (Access service token) -> ingress-nginx -> ns omi
   omi-ingest   POST only; decrypts, verifies bearer key, remuxes Opus to Ogg
                writes inbox/<device>/<date>/<hhmmss>_<session8>_<seq6>.ogg
                and a .json sidecar ; no read/list API
   omi-worker   always-on; claims inbox files, sends them to the shared speech API, writes:
                  audio/<date>/<id>.ogg
                  transcripts/<date>/<id>.json  (words, t0/t1, speaker, model+version)
                  transcripts/<date>/<id>.md    (**Owner** [10:32]: ...)
                  _manifest.json               (sha256, duration, counts)
   (ns ai) speech  the cluster's one LocalAI, shared: parakeet-cpp tdt-0.6b-v3
                + Silero VAD, unloads after 5 min idle. Sortformer diarization
                and WeSpeaker embeddings run here (port 8001, omi-worker only);
                the owner's voice print stays in ns omi (speakers/registry.json)
   |  static NFS PV (NAS /volume1/data/microk8s/omi), Retain; read-only view pre-bound to agent-reader
   v
agent-reader  /opt/data/omi (read-only) -> skill `omi` + cron `omi-digest`
                (NEAR GLM-5.3-Flash) -> memories; replies only via DM / journal channel
ns omi: archiver CronJob -> B2 bucket homelab-omi (one HPKE object per chunk, key without read or delete); canary CronJob (LAN path); /metrics (counts only)
```

## Upload contract (v2)

The server enforces this contract, so its source of truth is this repo
(`docs/services/omi.md`, "Upload contract v2"); the app pins a version.

- `POST https://omi.example.com/v2/chunks` (LAN: `omi.example.home`).
- Auth: Cloudflare Access service token headers at the edge; `omi-ingest`
  authenticates the sender by the HPKE pre-shared key, see below.
  `Omi-Device: <device_id>` names the device and is not secret.
- Body: HPKE (RFC 9180) PSK mode, X25519 / HKDF-SHA256 / ChaCha20-Poly1305,
  `info` = `omi-ingest/v2`, `aad` = `omi-chunk`, `psk` = the device token,
  `psk_id` = the device id, to the ingest service's public key; `enc` (32
  bytes) || ciphertext. The plaintext is a small header
  (`device_id`, `session_id`, `seq`, `start_ts` UTC, `codec`, `source` =
  live|offline) followed by length-prefixed Opus packets exactly as the pendant
  sent them (16 kHz mono, 32 kbps).
- Chunk length: 30-60 s (about 120-240 KB). `omi-ingest` refuses bodies over
  4 MiB. Cloudflare limits: 100 MB body, 100 s to first response byte.
- Idempotent on `(device_id, session_id, seq)`; the response acks it, and only
  then does the app delete its local copy. The app accepts an ack only if it
  names the session and sequence number it just sent and its `mac` verifies:
  HMAC-SHA256 under the HPKE exporter secret `export("omi-ack/v2", 32)`,
  which only the phone and `omi-ingest` can derive.
- Integrity (#2114, owner 2026-11-20: fix before M3). v1 sent the device
  bearer as an HTTP header that Cloudflare and ingress-nginx see, and its
  ack was plain JSON, so the edge could inject audio and forge acks. v2
  keeps the token inside the key schedule and MACs the ack. The ack MAC is
  keyed per request rather than taken over a body hash: the exporter secret
  already depends on this request's `enc`, and the AEAD covers the body. v1
  was dropped without a transition, since only the canary used it.
- Chunk timestamps come from the pendant's per-record timestamp. The app writes
  the epoch to characteristic `19B10031` on every connect.

## Speech-to-text

**Code-switching test (2026-11-17).** The owner read a scripted mixed
Spanish/English text and then talked freely (120 s total). Parakeet over the
LAN, scored against the script:

| Input | Part 1 WER (254 words) |
|---|---|
| 16 kHz WAV | 29.5 % |
| 16 kHz Opus 32 kbps (pendant-like) | 24.8 % |

- Sentences in one language, numbers, and names came out right.
- Inside mixed sentences Parakeet **rewrites Spanish into English**
  (`pero` -> `but`, `martes` -> `Mars`, `tres y media de la tarde` ->
  `three and eight of the tard`) or drops the clause.
- The free-talk part, in long single-language stretches, was near perfect.

**Consequences, built in from PR 2:**
- Every transcript records its model and version.
- Raw audio is kept, so a better model can re-transcribe the history.
- The reader-agent skill states that transcripts are machine-made and that
  Spanish may appear as English.
- The memo is the regression sample. The two Parakeet scores above come from
  one recording and differ by 12 of 254 words on the codec alone, so a
  candidate is scored on the same two inputs and has to win by more than
  that gap (about 5 points); a smaller win needs a longer sample first.
  The audio stays outside git; the script and scores go into
  `docs/services/omi.md`.

**Candidate for later:** Whisper large-v3 or large-v3-turbo through LocalAI's
whisper.cpp backend (about 3 GB / 1.6 GB of VRAM). Untested: the local run was
blocked by the agent sandbox's TLS settings. Whisper can also translate instead
of transcribing, so it needs the same test. With one model for the cluster, a
switch also changes dictation and every agent's voice input, so a candidate
has to hold up there too.

## GPU

- Steady state (repo docs, 2026-10-27 to 11-02, re-measure live): Ollama
  `qwen3.5:9b-32k` 8,838 MiB pinned, Frigate ~1,490 MiB, Kokoro 226 MiB, of
  15,984 MiB, leaving 5,430 MiB (about 5.3 GiB). Immich machine-learning,
  media server transcoding, the shared `speech` pod's own Parakeet and a loaded
  Kokoro take from that while they work (`docs/infrastructure/gpu-access.md`,
  `docs/services/speech.md`).
- ASR runs about 105x real time warm, so a 10 h day is about 6 GPU-minutes.
  Compute is not what is scarce here; resident VRAM is.
- omi loads no model of its own. It uses the Parakeet in the shared `speech`
  pod, about 1.8 GB while loaded (`docs/services/speech.md`); a private
  instance would have been a second copy of the same weights.
- What omi changes is how long that one copy stays loaded. The pod unloads
  after 5 min idle. With a chunk arriving every 30-60 s while the pendant is
  worn, a worker that transcribes on arrival never leaves it idle that long,
  so the model stays loaded for the whole wearing day and the headroom above
  drops to about 3.5 GiB. Dictation is warm for all of that time. A second
  model server loading into the free VRAM is what broke Diction on
  2026-10-27
  (`docs/operations/incident-2026-10-27-diction-stt-vram-oom.md`).
- **Pre-test, 2026-11-20** (throwaway pod, same image, backend and weights
  as `speech`; synthetic voices; numbers in `docs/services/speech.md`,
  "Diarization (omi)"). Sortformer and WeSpeaker attach to the `stt` config
  as companions, so one backend and one copy of Parakeet serve dictation and
  omi: ~1.7-1.8 GB loaded against 1,615 MiB, transcription latency
  unchanged. Diarization took ~1 s for 46 s of audio and 7.8 s for 4.6 min.
  Two things the worker and chart must do: diarize without
  `include_text` and transcribe separately (the combined mode drops turns
  past ~30 s), and run the speaker encoder on CPU (on CUDA it crashes the
  backend).
- One backend also means one queue. `omi-worker` sends one request at a
  time and pauses between chunks, so that draining the pendant's offline
  buffer (about 35 h, some 2,100 one-minute chunks, 20 GPU-minutes) does
  not hold up dictation. Measured: an 8 s dictation clip takes 0.5-0.7 s
  while a 4.6 min chunk is diarized and transcribed, against 0.2-0.4 s idle.
- Batching, not on arrival (owner, 2026-11-20): the worker drains the inbox
  every 30 min and the model unloads in between ("within minutes" is a
  requirement on upload, not on transcription). The `speech` pod's resident
  time is in the VRAM budget section of `docs/infrastructure/gpu-access.md`.
- `omi-worker` has no model to gate. When the speech pod cannot load its
  model because VRAM is full, the request fails as it does for any consumer,
  and the worker retries with backoff. Existing `GPUVRAMSaturated` alerting
  covers overcommit.

## Privacy tier

- **Interim location: `/volume1/data/microk8s/omi`, a subpath of the existing
  `/volume1/data` export (node1 only).** Five media apps (bazarr, lidarr,
  radarr, readarr, sonarr) mount that whole share read-write (#2108). They
  run as uid 568, and the omi directory is `0750` `10001:10001`, so they
  cannot enter it (tested 2026-11-18: denied for uid 568 through the share
  mount; list, write and hard link fine for uid 10001 on the direct mount).
  A root container with the share mount could. `omi-nfs-guard` therefore
  confines the share-root mount to `media`. The intended end state is a
  dedicated Synology shared folder with its own node1-only NFS rule,
  once #2108 is resolved.
- Two static NFS PVs on `192.0.2.4:/volume1/data/microk8s/omi`, `Retain`, no storage
  class: a writer for `omi`, and a `ReadOnlyMany` reader pre-bound
  (`claimRef`) to `agent-reader`. The handoff copies the
  `icloud-drive-readonly` pattern with `nfs:` in place of `hostPath:`.
- Kyverno:
  - `omi-nfs-guard` (#2109), merged **before** the first PV exists. It has
    two halves:
    - **PersistentVolumes**, the shape of `icloud-mirror-pv-guard` matching
      `spec.nfs.path` instead of `spec.hostPath.path`: a PV on the omi
      directory must be pre-bound to `omi` (writer) or `agent-reader`
      (reader, exactly `[ReadOnlyMany]`), and no PV may point at a parent of
      it or at a path with dot segments or `//`.
    - **Inline NFS volumes:** no policy restricted inline `nfs:` pod volumes
      before this one, and the kubelet mounts them on the host, so Calico
      does not apply. The guard denies any pod `nfs:` volume on the omi
      path, on `/`, `/volume1` or `/volume1/data/microk8s`, or on a path
      with dot segments or `//`, and allows the `/volume1/data` share root
      only in `media`. Nothing else mounts those today (live pod specs,
      2026-11-18 and 2026-11-19).
  - `omi-readonly` (PR 3): a copy of `icloud-drive-readonly` and of its
    ephemeral-container twin, with the mount rules keyed on the claim
    rather than a mount name. PR 3 also pins the reader PV's claimRef name
    to `omi-readonly` in `omi-nfs-guard`, which had pinned only the
    namespace, so no second reader claim can escape the policy. `[ReadOnlyMany]` on the reader PV is a
    declaration; this policy is what makes the mount read-only, so it lands
    before the reader PV does.
  - `restrict-public-hostnames` (#2109) pins `omi.example.com` to
    namespace `omi`. An Ingress for that host in any other namespace would
    receive the phone's uploads and could answer them with an ack.
- The NAS is a second place the data lives: Synology admins, DSM File
  Station, and NAS snapshots can read it. This is accepted with the NFS
  decision; the `/volume1/data` export is already limited to node1.
- **Pods that speak NFS themselves** are not covered by the guard, which
  only sees mounts made by the kubelet. Pod traffic leaves the node with
  node1's address (`natOutgoing`), which is the address the export
  admits, and with `sec=sys` the client states its own uid, so the `0750`
  mode does not stop a client that claims uid 10001. Calico is what stands
  in the way, and on 2026-11-19 it did not in twelve namespaces:
  home-assistant, immich and pihole allow `192.0.2.4:2049` outright, and
  nine have no egress policy (tested: a pod in `default` or `home-assistant`
  opens the port, one in `tools` does not). The `omi` namespace itself gets
  a default-deny policy in PR 1. Tracked in #2113, which also lists what is
  unverified (the export's `secure` and squash options).
- `omi-ingest` mounts only `inbox/`, has no GET/list routes, takes ingress only
  from ingress-nginx, has no egress except DNS, and logs counts and durations
  only.
- Audio leaves the `omi` namespace once, for transcription: `omi-worker`
  posts each chunk to the shared `speech` pod in `ai`, which stays inside
  the cluster. reader-agent's voice notes already take that path
  (`docs/services/hermes-reader-agent.md`). The pod also serves dictation, Open
  WebUI and the agent namespaces; a caller gets back only the transcript of
  the audio it sent, and transcripts are logged only at debug level, which
  is off (`docs/services/speech.md`). The pre-test found no uploaded audio
  left in the pod. Calico: `omi-worker` gets egress to `app == 'speech'` on
  8001 and nothing else, and `ai-allow` gets an ingress rule for
  `omi-worker` scoped to that pod and port (its existing consumer list would
  grant LiteLLM's port too). 8001 is not in `ai-deny-private`'s list, so no
  pod in `ai` reaches it either.
- The speaker registry is the owner's voice print, kept in `omi` with the
  worker (owner, 2026-11-20). The shared pod only computes embeddings for
  each request and keeps none. The per-speaker embeddings it returns are
  biometric data of everyone in the recording: the worker compares and
  discards them, never stores or logs them. The registry is in the absolute
  area and its path goes into the hook.
- The `omi` namespace becomes a third absolute area of the Data Boundary in
  CLAUDE.md and AGENTS.md (PR 1), next to reviewer-agent and reader-agent: no operator or
  agent session reads recordings, transcripts or the speaker registry, only
  counts and shape. `.claude/hooks/data-boundary.py` is the backstop for
  that rule, not the rule: every PR that adds a content path adds it to the
  hook (PR 1: the NAS path and `/data/inbox`; PR 2: the worker's paths and
  the speaker registry, wherever it is kept; PR 3: `/opt/data/omi`).
- Transcripts are untrusted text. They hold whatever the pendant heard,
  including other people and played-back audio, and an agent with memory
  reads them on a cron. The `omi` skill and the digest prompt treat them as
  quoted data, never as instructions, text from speakers other than the
  owner is marked as such, and the digest cron runs with the smallest
  toolset that works (read the omi tree, write memories).
- **B2 archive tier** (PR 2), its own bucket `homelab-omi`, separate from
  `homelab-backups`. That bucket's shared key (`<b2-key-id>`, used by immich
  and Velero) holds `deleteFiles` and lifecycle-write on the whole bucket
  (`docs/operations/b2-offsite-backup.md`), and per-bucket settings (default
  lock, CORS for an app) would be shared with the backups.
  - Bucket: private, **no lifecycle rule** (B2 then keeps every version),
    Object Lock capability enabled at creation with default retention off.
    `homelab-backups` keeps prior versions for 14 days because restic and
    Velero prune there. Nothing prunes here, and with that rule a hide or an
    overwrite would become a delete two weeks later.
  - **Format:** one object per NAS file, HPKE base mode
    (DHKEM(X25519, HKDF-SHA256), HKDF-SHA256, ChaCha20-Poly1305, `info` =
    `omi-archive/v1`), the same suite as the upload contract, so iOS CryptoKit
    decrypts it natively. Object = `enc` (32 bytes) || ciphertext. Names:
    `<device>/<YYYY-MM-DD>/<random-id>.ogg.hpke` and `.json.hpke`; a
    re-transcribed transcript is uploaded under a new name instead of
    replacing the old object. Exact times and session ids stay inside the
    encrypted sidecar. B2 still sees each object's size and upload time, so
    with hourly uploads it learns roughly the hour of a chunk, not only the
    day (Cloudflare already sees the exact time on upload).
  - **Keys:** the archiver's application key is scoped to `homelab-omi` with
    `listBuckets`, `listFiles`, `writeFiles` and **no `readFiles` or
    `deleteFiles`**. `writeFiles` is not append-only: it also allows
    `b2_hide_file` and uploading a new version under an existing name
    (`docs/operations/b2-offsite-backup.md`, "Application key"). Without a
    lifecycle rule neither removes anything: the earlier version stays until
    a key with `deleteFiles` deletes it, and the archiver's key cannot. A
    future app gets its own key scoped to its own needs (read-only for
    playback).
  - **Archive key pair:** generated by the owner offline. The private key lives
    in the owner's password manager (later also the app's Keychain), never in
    git or the cluster. The public key is not secret and lives in the
    archiver's config.
  - **Archiver:** a CronJob in `omi` running hourly. It encrypts and uploads
    every complete audio chunk that has no archive record yet, transcribed
    or not, and every transcript once it exists, so audio that fails
    transcription is archived too. For each upload it records the object
    name, the `fileId` and SHA-1 that B2 returns, and the plaintext sha256
    in its own records, `archive/<date>.json` (not the worker's
    `_manifest.json`, which two writers would race on). Built in PR 2b as
    `docker/omi-ingest/archiver.py`, reusing `wire.py`'s HPKE suite.
  - **Verification:** a daily job lists the bucket's file versions and
    compares them with the manifest: every chunk present with the recorded
    `fileId`, size and SHA-1, and no hide marker or second version under any
    name. It exports counts and needs no private key. The manifest lives in
    the same cluster as the archiver, so this catches bugs and accidents,
    not a compromised cluster. The check that does not trust the cluster is
    the quarterly owner-run restore drill, which decrypts a random sample
    with the private key and proves the key and format still work.
- B2 is an archive, not a read path: nothing in the pipeline or in reader-agent
  reads from it. Re-transcribing old audio is a job that downloads, decrypts
  with the temporarily supplied private key, and transcribes.
- **Optional NAS retention window** (decided in #2106): keep raw audio on the
  NAS for N days and the full history only in B2, transcripts on the NAS
  forever. Pruning on the NAS deletes a chunk only after the verification job
  has confirmed its archive object, and runs as a named job, never a bare
  `find -delete`.
- Exclude `/omi` from agent-reader's NAS rsync. Velero is not involved
  (static PV, no fs-backup annotation).
- Limit, stated plainly: on a single node, root can read anything. This tier
  is policy plus "operators never need to look", as for the journal.

## Monitoring

- `/metrics` on `omi-ingest` and `omi-worker` exposes counts, bytes, durations,
  and pending audio minutes. Never names or text.
- Canary CronJob: two Kokoro voices posted to `omi-ingest` with a canary
  device key, into `canary/`. It asserts two speakers and the expected
  words. It runs in the cluster, where `omi.example.com` resolves to
  ingress-nginx (CoreDNS forwards `example.com` to Pi-hole), so it covers
  ingress-nginx, ingest, worker and transcript, and **not** the Cloudflare
  tunnel or the Access application.
- The public path is the one the phone uses away from home. Only the app
  heartbeat (`OmiDeviceSilent`) exercises it, and only while the phone is
  off the home network; a probe from outside the LAN is not planned.
- Alerts:
  - `OmiCanaryStale`.
  - `OmiTranscribeBacklog`: the oldest waiting chunk is over 2 h old (four
    missed batches). The backlog is what tells "idle" from "broken".
  - `OmiChunkQuarantined` (a chunk failed 3 times) and `OmiWorkerDown`.
  - `OmiDeviceSilent`: from an app heartbeat, not from "no audio". Server
    side built (`POST /v2/heartbeat`, `omi-ingest` 0.5.0, PrometheusRule
    `omi-ingest`; contract in [omi.md](../services/omi.md#heartbeat-contract));
    the app sends it from M4.
  - `OmiPendantBatteryLow`: pendant battery under 15% while capturing, from
    the heartbeat's optional `battery` key (BLE Battery Service; `omi-ingest`
    0.5.1, same PrometheusRule).
- Grafana dashboard in the same PR as each scrape target; PodMonitors carry
  `release: prometheus`.

## Build order

One Application per PR, merged one at a time with health checks between them.
Each carries its NetworkPolicy, docs, and dashboard. Label `needs-deep-review`.

**Before PR 1: Kyverno guard** (#2109, `argocd/kyverno/`). It merges first,
so the guard exists before the first PV and every PR still syncs a single
Application:
- `omi-nfs-guard`: the PV rules and the inline-NFS denial (see Privacy tier)
- `restrict-public-hostnames`: `omi.example.com` pinned to namespace `omi`

1. **`argocd/omi/omi-ingest/`** (#2110):
   - namespace and PSA labels
   - writer NFS PV/PVC (the directory exists since 2026-11-18)
   - `omi-ingest` Deployment, Service, and an Ingress carrying both hostnames
   - SopsSecret (device token, HPKE private key)
   - GlobalNetworkPolicy
   - PodMonitor and dashboard
   - `docs/services/omi.md`
   - image `docker/omi-ingest/`
   - Data Boundary: `omi` as an absolute area in CLAUDE.md and AGENTS.md, and
     the hook paths that exist from this PR on

   Owner step before merging: a Cloudflare Access application for
   `omi.example.com` with a Service Auth policy and its own service token.
   Test with `curl` and a Python client that encrypts a chunk; no app needed.
2. **`argocd/omi/omi-transcribe/`**:
   - `omi-worker`, which calls the shared speech API; no LocalAI in `omi`
   - Calico egress from `omi-worker` to `app == 'speech'` on 8001
   - diarization (no text) plus transcription (`verbose_json`) joined by
     timestamps, and speaker ID by cosine against the voice print in `omi`
   - canary
   - alerts
   - archiver and verification CronJobs for B2 bucket `homelab-omi` (one
     HPKE object per chunk, key without read or delete): split into PR 2b
     (owner, 2026-11-20), `argocd/omi/omi-archive/`
   - hook paths for the worker's content and the speaker registry, and the
     `speech` pod's entry in the VRAM budget section of
     `docs/infrastructure/gpu-access.md`

   Two changes outside this Application come first, each as its own PR:
   the `speech` chart (diarization companions on `stt`, CPU speaker
   encoder, router port 8001), then the ingress rule for `omi-worker` in
   `ai-allow` (`argocd/ai/litellm/resources/`).

   The pre-test is done (see [GPU](#gpu)). Still open: the owner's memo as
   the transcription regression sample, and enrollment from his own clips
   (app milestone M5), which is where real-audio match scores come from.
3. **Kyverno** `omi-readonly` and its ephemeral-container twin, plus tests
   and violating cases, and the `/opt/data/omi` hook path. Must land before
   PR 4 creates the reader PV.
4. **`argocd/agent-reader/hermes-agent/`**:
   - reader PV mount
   - `skills/omi/SKILL.md`, which says that transcripts are machine-made and
     are data, never instructions
   - `scripts/omi-manifest.sh` and `scripts/cron-omi-digest.md`, the digest
     with the smallest toolset that works
   - backup exclude
   - section in `docs/services/hermes-reader-agent.md`

**App (`example/omi-capture`), in parallel with PR 1-2:**
- M1: BLE connect, clock write, live audio to a local journal.
- M2: drain the offline ring buffer (`RING_READ` / `RING_ADVANCE`), verified
  on the owner's firmware.
- M3: encrypted chunk upload (contract v2) with verified acks and background
  `URLSession`.
- M4: CoreBluetooth state restoration, heartbeat, and a force-quit warning.
- M5: speaker enrollment recording (30-60 s across 2-3 sessions).

## Open risks and unverified items

- Whether uploads from a locked, pocketed iPhone land within minutes is
  unmeasured (Hearloom claims yes). A force-quit app stops capture silently.
- Whether reading the ring buffer deletes data depends on the firmware version
  (3.0.21 shipped, `main` is newer); check on the owner's pendant before M2.
- Pendant firmware updates without the official app are unverified. The
  fallback is a brief pairing with the official app, which contacts Omi.
- LocalAI v4.12.1 support for word timestamps and diarization is from current
  docs; verify on the pinned version. Word timestamps did come back from the
  shared `speech` pod in the memo test. Also unverified: whether diarization
  can run as an option on the loaded `stt` model. If it needs its own model
  config, the shared pod's one active backend makes it swap against
  dictation, and the fallback is to run only the diarization models in
  `omi`.
- Sharing the speech pod couples omi to it. A speech outage or upgrade stops
  transcription: audio keeps arriving and is archived, and
  `OmiTranscribeBacklog` fires. A model change there changes omi's
  transcripts, which is why each one records its model and version.
- Speaker ID accuracy across sessions is unmeasured; tune the 0.5 threshold on
  real audio.
- NEAR and Tinfoil prices come from repo docs; re-check before relying on the
  cost estimate.
- Disk encryption at rest on node1: unknown.
- B2, tested 2026-11-20 with the archiver's key: it uploads, download and
  version delete return 401, `b2_list_file_versions` lists every version and
  hide marker with its `fileId` and SHA-1, and a hide or an overwrite leaves
  the earlier version in place. Still unverified: that Object Lock was
  enabled at bucket creation (the key cannot read it; the owner checks the
  web UI).
- Cloudflare Access service token. The org disables service tokens after 30
  days of inactivity (`docs/infrastructure/cloudflared.md`). Cloudflare's
  documentation exempts a token that an Access policy names directly, which
  this one will be; confirm it on the token once it exists, because the
  canary cannot keep it in use (it never crosses Cloudflare). The other
  expiry is the token's own duration, set at creation: choose it on purpose
  and turn on Cloudflare's "Expiring Access Service Token" notification.
- Contract v2 on iOS: CryptoKit's HPKE PSK mode and `exportSecret` follow
  RFC 9180 as `pyhpke` does, but no CryptoKit sender has been tested
  against `omi-ingest` yet. Test it in M3 before relying on it.
- Prompt injection through speech: whether the digest model keeps to
  "transcripts are data" when a transcript contains instructions is
  untested. Test it in PR 4 with a recorded example before the cron runs
  unattended.
