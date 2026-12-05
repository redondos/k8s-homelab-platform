# LED wall panels in Home Assistant and Apple Home

The two MatrixPortal LED panels — **M4** (64×32, the wide one) and **S3**
(64×64, the square one) — appear in Apple Home as two **TV accessories**,
`LED M4` and `LED S3`:

- **Power** (tap the tile): led-visualsgen's `POST /p/<panel>/power`. Off =
  the panel goes black; on = whatever the server remembers was up before it
  went black — from any client (Apple Home, the web UI's power button,
  agent-reader), including a running scene or random mix (on draws a fresh mix).
  Nothing remembered → the server's loop.
- **Input** (long-press the tile, or the Remote in Control Center):
  everything the panel can switch to without a flash write: `Server`, the
  panel's led-visualsgen scenes (`… scene`), every effect/gif slot on the
  board, and presets that add knobs or a stream. The checked one is what the
  panel is showing (the playing scene, if one is). See
  [Which inputs a panel has](#which-inputs-a-panel-has).

Home Assistant is one more client of `led-visualsgen` (ns `visuals`), next to
agent-reader' `led-display` skill and the web UI at `visuals.example.home`. It
never talks to the boards: every command is `POST /p/<panel>/show`, which
waits for the board to prove the change. Server-side docs:
`~/src/projects/visuals/ledwall/README.md` → "Server (led-visualsgen)".

The led-visualsgen pod disables ServiceAccount token automounting; its renderer and board HTTP/TCP clients do not use the Kubernetes API.

```mermaid
flowchart LR
  phone[Apple Home / Siri] -->|HAP, eth1 198.51.100.240:21068/21069| ha[HA: media_player.led_s3 / led_m4]
  ha -->|POST /p/panel/show, /scene · GET /status, /presets, /scenes, /p/panel/gifs| vg[led-visualsgen :8080]
  vg -->|CTL line on the held /stream| boards[MatrixPortal M4 / S3]
```

## Server image and scene editor

The GitOps image pin is `docker.example.home/led-visualsgen:0.22.1`, the
first release built by CI: tag `v0.22.1` on ledwall commit `9e44724`, digest
`sha256:040465618d752942c752119115388373154d115d7ec802535f1f73f241cab513`. It carries
[ledwall PR #9](https://github.com/example/ledwall/pull/9),
[thumbnail follow-up PR #10](https://github.com/example/ledwall/pull/10) and
[M4 parked-on-black reload PR #11](https://github.com/example/ledwall/pull/11).
The scene editor marks
existing selections, expands compatible presets into independent steps, and
tunes FX inside the draft without changing the live panel. Repeated pattern
shows reuse their current bake, including stochastic `fire`; explicit
`/pattern` still renders afresh. The top previews now use the physical scale:
M4 640×320 and S3 320×320 on desktop, with responsive shrinking on mobile.
HomeKit's power/input APIs and all network paths are unchanged.

Since #11, a `gif`/`server` switch that the M4 answers by reconnecting on
**black** (out of heap for the decoder after a while dark — the sunset
power-on failure in #1506) gets one `reload` from the server, which boots the
board into the slot it saved. The response shows `recovery` and
`queued: [..., "reload"]`; the panel is dark for ~2–8 s longer than a normal
switch, so HA's `ledwall_power` may see a 202 while it lands.

Since 0.23.2 ([ledwall #20](https://github.com/example/ledwall/pull/20)) a
**scene** step gets the same reload. Steps used to go up with no wait, so the
board's black report came after the scene had moved on and nothing recovered
it. On 2026-11-03 an M4 scene went black three times in one evening, once for
50 min, with the entity reading `off`
([incident](../operations/incident-2026-11-03-m4-scene-black-no-reload.md)).
Each step now waits up to 8 s for landing evidence before its dwell starts.

Since 0.24.0 ([ledwall #21](https://github.com/example/ledwall/pull/21)) the
cause is gone from the M4's side: CircuitPython's compiler was fragmenting the
heap (a source import left one ~25 KB hole for a decoder that needs 24 KB in
one piece; measured off the board, ledwall `scripts/m4-heap-probe`). The
board now runs its firmware **precompiled**: the image serves `code.py` as a
loader with the compiled program appended, the loader writes it to
`/m4app.mpy` and imports it, leaving ~95 KB in one piece. The board took it
over the air like any other firmware (one extra reset the first time, for a
`CIRCUITPY_PYSTACK_SIZE` line the loader adds to `settings.toml`). The reload
recovery above stays as the net.

Images are released by tag from the ledwall repo (its `release.yml` on the
cluster's `ledwall-build` runners, see
[ARC runners](../infrastructure/arc-self-hosted-runners.md#ledwall-runner-sets)
and ledwall `docs/visualsgen-deploy.md` "Release"). Pin only versions that
workflow published. Rollback is the previous `0.22.0-9bb3db2` image pin in
both Helm values files.


## How a new visual becomes an input

The whole path is documented in the ledwall repo, next to the server:
`~/src/projects/visuals/ledwall/docs/visual-lifecycle.md`
([GitHub](https://github.com/example/ledwall/blob/main/docs/visual-lifecycle.md)).
It covers where each kind of visual lives, how a library show lands, which
presets become inputs, the limits, and a troubleshooting chain from the
library to the Home app. This page is the Home Assistant half: the entities
below, [Which inputs a panel has](#which-inputs-a-panel-has), and how the
TVs are rebuilt ([Adding, renaming or removing a preset](#adding-renaming-or-removing-a-preset)).

## Where it lives

All of it is the `ledwall.yaml` package in the `wyze-automations` ConfigMap
(`argocd/home-assistant/home-assistant/values/microk8s.yaml`, mounted at
`/config/packages`). It runs through Helm `tpl`, so every Jinja `{{` is
written `` {{`{{`}} `` there (same as `denon.yaml`).

| Entity | What it is |
|---|---|
| `sensor.ledwall_s3_status`, `sensor.ledwall_m4_status` | `rest`, `GET /status` every 30 s. State `kind:name` of what is on the panel; attributes `now`, `streams`, `slots`, `scene`, `device`. |
| `sensor.ledwall_presets` | `rest`, `GET /presets` every 300 s. State = count; attribute `presets`. |
| `sensor.ledwall_scenes` | `rest`, `GET /scenes` every 300 s. State = count; attribute `scenes` (each with its `model`: a scene plays on boards of that model only). |
| `sensor.ledwall_s3_gifs`, `sensor.ledwall_m4_gifs` | `rest`, `GET /p/<panel>/gifs` every 300 s: the gif slots the server installed. State = count; attribute `slots`. Only used while the board has not reported its own slots (`/status` `slots` is null, e.g. the M4 offline). |
| `sensor.ledwall_s3_input`, `sensor.ledwall_m4_input` | Trigger-based template. State = the input on the panel now (`none` when nothing matches, e.g. black); attributes `source_list` = that panel's inputs in Apple Home order, `inputs` = label → what selecting it POSTs. |
| `binary_sensor.ledwall_s3_scene_dark`, `…_m4_…` | Template. `on` while a led-visualsgen scene is playing (`scene.playing`) and the panel shows black (`now.kind == black`). No scene has a black step, and any manual show (power-off included) stops the scene, so `on` means the board parked on black out of heap: the 2026-11-03 M4 failure that ran 50 min with `media_player.led_m4` reading `off` (#1669). Exported to Prometheus for the alert. |
| `input_text.ledwall_s3_last_preset`, `…_m4_…` | The last input selected from HA — only the tie-break for which input is checked when two inputs show the same thing. Power on does not read it. |
| `input_text.ledwall_s3_away_since`, `…_m4_…` | When the panel last dropped off led-visualsgen (ISO timestamp); emptied when it comes back. Empty or `unknown` = not away. Written only by `LED wall — follow scenes`; a helper because it survives an HA restart. |
| `media_player.led_s3`, `media_player.led_m4` | `universal`, `device_class: tv`. State, source and source_list come from the sensors above; `turn_on`/`turn_off` call `script.ledwall_power`, `select_source` calls `script.ledwall_select_preset`. |
| `script.ledwall_show`, `script.ledwall_select_preset`, `script.ledwall_power` | The command path, all through `rest_command.ledwall_post` (`POST /p/<panel>/<verb>` with `{…body, "wait": 8}`). Each **stops with an error** on anything but `200`/`202` (the status is in the script trace: Settings → Automations & Scenes → Scripts → Traces). |
| `automation.led_wall_refresh_apple_home_inputs_after_a_panel_comes_back` (id `ledwall_homekit_inputs_refresh`) | Two minutes after a TV comes back from `unavailable`, and for both TVs two minutes after HA starts, runs `homekit.reset_accessory`: the cases where HA does not rebuild a TV's inputs by itself. Skips an unavailable TV and an empty list. See [Adding, renaming or removing a preset](#adding-renaming-or-removing-a-preset). |
| `automation.led_wall_follow_scenes` (id `ledwall_follow_scenes`) | Powers the panels from the house scenes — see [Panels follow the house scenes](#panels-follow-the-house-scenes). |
| `homekit:` entries `LED S3` (port 21068) and `LED M4` (port 21069) | Accessory mode, `advertise_ip: 198.51.100.240`. HomeKit only gives a TV its power/input UI as an accessory-mode Television. **Created from YAML — configure them in YAML only, never in the UI.** |

`HASS Bridge AL` includes the `media_player` domain, and HA publishes a
tv-class media_player on a bridge too (it only warns), so the
`configure-homekit-wifi` init container adds both TVs to that bridge's
`exclude_entities` on every pod start. Without it each panel appears twice.

### Which inputs a panel has

Nothing is listed by hand: each panel's inputs are rebuilt from
led-visualsgen on every `/status`, `/presets`, `/scenes` and slot poll, in
this order in Apple Home:

| Input | Selecting it sends | When it is an input |
|---|---|---|
| `Server` | `POST /p/<panel>/show {"kind": "server"}` | always: the board's server slot, whatever loop is baked there |
| `Random mix` | `POST /p/<panel>/scene {"random": true}` | S3 only (it streams; the M4 has no frame port). led-visualsgen's random mode (0.28.0): a weighted mix of everything the server can stream, every category at equal share, a new pick every 1–5 min, no flash writes. Listed right after `Server`. To weight categories or items, start it from the web UI's Random sheet or a led-visualsgen schedule rule instead |
| `<Name> scene`, e.g. `Evening scene`, `M4 slots scene` | `POST /p/<panel>/scene {"scene": NAME}` | every led-visualsgen scene of the panel's model (`M4-slots` on the M4; `evening`, `eye of sauron`, … on the S3). Listed right after `Server`. The suffix is the scene marker; not `(Scene)`, because HA's HomeKit turns parentheses into hyphens (`cleanup_name_for_homekit`) |
| one per slot, e.g. `Lava lamp`, `Jellyfish drift` | `POST /p/<panel>/show {"kind": "fx"\|"gif", "name": SLOT}` | every fx/gif slot the board reports (S3: effects and gifs; M4: gifs). While the board has not reported, the gif slots in the server's manifest |
| presets with knobs or a stream, e.g. `Caustic V`, `Caustic V - Live` | `POST /p/<panel>/show {"preset": NAME}` | an fx/gif preset with knobs on a slot the panel has, or (S3 only, the M4 has no frame port) a `stream`/`live` preset; not pinned to the other panel |

A slot is labelled with the name of a plain (knob-less) preset for it when
there is one, else from its slot name (`lava_lamp` → `Lava lamp`,
`jellyfish-drift` → `Jellyfish drift`). So the 2026-10-26 presets (`Aurora`,
`Lava lamp`, `Neon tunnel`, `Ripples`; `Caustics`, `Chladni`, `Particles`,
`Rain`, `Sunrise`, `Jellyfish drift`) kept their input names, and HomeKit
kept their instance IDs. To rename a slot's input, save a knob-less preset
for it under the new name.

`pattern` and `catalog` are never inputs: each one is a bake the board
downloads and writes to flash, and a phone tile is the wrong place for that
(README → "Flash wear"). Black is not an input either: it is the power-off
state.

**The checked input** is, in order: `Random mix` while a random mix runs (paused or not); the playing led-visualsgen scene; else the
input showing what the board shows, preferring a preset whose knobs equal the
board's, then the plain slot, then a preset of the same piece with other
knobs. If two inputs still match, the last one selected from HA wins.

Until 2026-11-06 the inputs were only the presets (6 of the S3's 15 effects
and gifs, 6 of the M4's 11 gifs, no scenes), and a panel showing anything
without a preset (any scene step, `blink_eye`, `lips`, …) had no current
input. HA's HomeKit then marks **input 0** as active
(`type_remotes.py` `_async_update_input_state`), so Apple Home showed the
alphabetically first preset (`Aurora` / `Caustics`) as what the panel was
playing. With every slot and scene an input, that fallback now only happens
when nothing is known, and input 0 is `Server`.

Apple Home only knows the input list it last read (see
[Adding, renaming or removing a preset](#adding-renaming-or-removing-a-preset)), so
`script.ledwall_select_preset` looks the label up in the input sensor's
current `inputs`: a label that has since gone (slot deleted, preset re-pinned,
scene removed) stops the script with an error (see its trace) and never
reaches the board.

`Particles` first pointed at `0-particles`, one of five files a USB copy
(`scripts/sync-gifs.sh`) had left on the M4's flash outside the server's slot
manifest — the web UI's Slots tab did not list them. Since led-visualsgen
0.16.0 the server owns the M4's `/gifs`, and since 0.22.2 the S3's too: the
Slots tab lists any file it did not put there as "other files" and can delete
it (`sync-gifs.sh` is gone). The five were dropped from the M4 on 2026-10-26,
and `particles` was reinstalled from the catalog as a managed slot, with the
preset pointing at it. Because Apple Home kept the input name, the HomeKit
input did not change.

### State mapping

| `media_player` state | When | Apple Home |
|---|---|---|
| `unavailable` | `/status` unreachable, or the board holds no `/stream` and is not taking a stream/live script (checked first: `/status` keeps a gone board's last picture) | No Response |
| `off` | the panel shows `black` | Off |
| `on` | anything else | On, input checked if it is a preset |

`unavailable` is deliberate: with no held stream every command answers `409`,
so a tile that looked alive would lie. A powered-off or USB-attached board
shows **No Response** until it reconnects (the M4 had been off since
2026-10-26 03:33Z when this landed).

## Operations

### Pairing (once per panel, and after any reset)

HA posts a persistent notification per entry with the setup code and QR
(**Settings → Notifications**). In the Home app: **+ → Add Accessory → More options…**, pick
`LED S3` / `LED M4`, enter the code. Pairing keys live in
`/config/.storage/homekit.*.state` on the PVC, like every other HomeKit entry
here: a PVC loss means pairing again.

### Adding, renaming or removing a preset

HA's HomeKit rebuilds a TV accessory by itself whenever the media_player's
`source_list` changes (`type_remotes.py` adds it to `_reload_on_change_attrs`):
add, rename, delete or re-pin a preset, add or delete a scene, or install or
drop a slot on either board, and the input list is in Apple Home once HA sees
it — up to 5 min for the `/presets`, `/scenes` and `/p/<panel>/gifs` polls,
30 s for `/status`. Force-quit the Home app if it still shows the old
list.

**Except while the panel is `unavailable`.** HA skips the rebuild when the old
*or* new state is `unavailable` (`accessories.py`, HA 2026.10.4). A panel is
unavailable whenever its board holds no stream, and the M4 reboots in the
middle of every slot install. So a list that changes while a panel shows
**No Response** would stay stale indefinitely.
`automation.ledwall_homekit_inputs_refresh` closes that gap: two minutes
after a TV comes back from `unavailable`, it runs `homekit.reset_accessory`
on it.

**And across an HA restart.** At boot HomeKit builds each TV from the
restored (previous) `source_list`; the recomputed list arrives while the TV
is still `unavailable` (no `/status` yet), and the `unavailable` → `on` edge
happens before automations run. So a list that changed across a restart —
e.g. a deploy of this package — was never rebuilt: after #1798 landed on
2026-11-06, Apple Home kept showing the old six S3 inputs. Since then the
same automation also fires on HA start and resets both TVs after two
minutes (each skipped if `unavailable` or with an empty list).

When nothing changed, the reset costs nothing. HA compares the accessory
hash, logs `HomeKit accessories hash is unchanged`, and neither bumps the
config number nor re-advertises, so Apple Home never notices.

Verified 2026-10-26 in a throwaway HA 2026.10.4 against the live API, with a
proxy that forced `panels.m4.streams` to 0 while the server stayed up:

1. M4 went `unavailable`, then a preset was added.
2. `source_list` changed while the panel was unavailable, and HA did not
   reload.
3. The M4 came back `on` with the new list. HA still did not reload.
4. The automation's reset 20 s later (test delay) added the input, with
   `Updating HomeKit accessories hash`.

The ordinary path (a preset added or deleted while the panel is `on`)
reloaded natively within milliseconds.

What a rebuild does to the Home app, from HA 2026.10.4
(`homekit/__init__.py` `_async_reload_accessories_in_accessory_mode`): the
accessory is rebuilt **in place** on the same pairing. Existing inputs keep
their instance IDs (keyed by preset name in `homekit.<entry>.iids`), new ones
are appended, and the config number goes up, which is what makes Apple Home
re-read it.

Tested on `LED M4` on 2026-10-26 by adding `Sunrise`, followed by a manual
reset:

- Config version 3 → 4, still 2 paired controllers.
- Instance IDs 16–43 unchanged; Sunrise at 44–50.
- In the Home app, the room (Living room), the Home-view position, the tile
  name and an input the owner had renamed all stayed put. Sunrise appeared
  and worked.

The config version wasn't read between the preset and the reset, so HA had
probably already rebuilt the accessory itself and the manual reset found it
unchanged.

Two limits:

- **Renaming a preset is a new input.** The instance ID follows the name, so
  a rename made in the Home app for the old name does not carry over.
- **HA never saves a rename made in the Home app.** `type_remotes.py` sets
  each input's `ConfiguredName` to the preset name on every build. The
  owner's rename survived the test because Apple Home kept its own copy.

By hand, e.g. to skip the poll: **Developer Tools → Actions →
`homeassistant.update_entity`** on `sensor.ledwall_presets`. If the panel was
unavailable when the list changed, also run **HomeKit: Reset Accessory**
(`homekit.reset_accessory`) on `media_player.led_s3` / `media_player.led_m4`.

### A TV with no inputs (first boot without data)

The restored `source_list` only protects boots *after* the first successful
fetch. If HA starts with no restored state **and** led-visualsgen
unreachable, HomeKit builds both TVs with no Input Source services. They stayed
that way, most likely because the TVs were `unavailable` when the list arrived:
the one case HA's own rebuild skips (see above). That happened when #1384 landed: the three Applications
synced independently, HA rolled at 14:26:31Z and `visuals-allow` (the
ingress side) only at 14:31:52Z, so every fetch in between timed out.
Check, from the HA pod — one line per TV, empty = no inputs:

```bash
kubectl exec -n home-assistant deploy/home-assistant -c home-assistant -- sh -c '
  for t in "LED S3:21068" "LED M4:21069"; do
    id=$(jq -r --arg t "$t" ".data.entries[]|select(.title==\$t)|.entry_id" /config/.storage/core.config_entries)
    jq -r "[.data.allocations[]|keys[]|select(startswith(\"D9\"))]|map(split(\"_\")[0:2]|join(\"_\"))|unique|join(\" \")" /config/.storage/homekit.$id.iids
  done'
# one D9_<input> per input, e.g. D9_Server D9_Evening scene D9_Aurora …
```

Fix once the fetches succeed: the refresh automation does it two minutes after
the TV comes back from `unavailable`; by hand, `homekit.reset_accessory`
on the TV, or delete
the HA pod (`kubectl delete pod`, not `rollout restart` — ArgoCD self-heal
would revert the annotation and roll it again). Both were unpaired at the
time, so the pod delete cost nothing.

### A panel is disconnected

Alert `LedPanelDisconnected` (warning, Discord): `media_player.led_<panel>`
has been `unavailable` for 15 min. While it is, nothing (Apple Home, the scene
automation, agent-reader) can command the board. A board that only lost the server
keeps playing from its own flash; a board whose program stopped is **blank**
and stays blank until it is reset, because neither board resets itself yet
(2026-11-10, ledwall `docs/operations/incident-2026-11-10-boards-dark-after-0.28.0.md`).

1. **Board or server?** If both panels are down and
   `sensor.ledwall_<panel>_status` is `unavailable` too, HA cannot reach
   led-visualsgen: `kubectl -n visuals get pod`, then the Calico
   `home-assistant → visuals:8080` path ([Network](#network)).
2. Otherwise it is the board. When it was last heard, from the HA pod:
   `curl -s http://led-visualsgen.visuals.svc.cluster.local:8080/status | jq '.panels.m4.device.last_seen'`.
   Power-cycle it or check the Google WiFi; it reconnects on its own.
3. **Nothing to do afterwards.** On reconnect `LED wall — follow scenes`
   applies any scene it missed while away
   ([catch-up](#panels-follow-the-house-scenes)).

Short drops are normal: the S3 drops its stream ~15 times a day for a median
30 s. The alert waited an hour until 2026-11-10, when both boards were
silent for 50–63 min and it never fired; in the 7 days before, no drop other
than real outages lasted 10 min, so it now waits 15 min. First real case: the M4,
2026-10-28, 14.5 h, found only because it stayed lit
through the sunrise Lights out.

### A scene shows black

Alert `LedSceneDark` (warning): `binary_sensor.ledwall_<panel>_scene_dark` has
been `on` for 10 min, meaning a led-visualsgen scene is playing while the board
shows black. No scene has a black step, and any manual show (power-off included)
stops the scene, so this is the board parked on black out of heap. HA shows the
panel `off`, the same as a power-off, and the board stays connected, so
`LedPanelDisconnected` cannot see it. led-visualsgen 0.23.2+ reloads a parked
board within seconds; 10 minutes means the reload is not keeping up. Re-select
the scene to reload the board, and power-cycle it if it stays black
([incident 2026-11-03](../operations/incident-2026-11-03-m4-scene-black-no-reload.md), #1669).

### Panels follow the house scenes

`LED wall — follow scenes` (owner's table, 2026-10-26). Only these scenes touch
the panels; every other one (Lights up, Sunset, Resident B Chills, and
`scene.pool_zone_cool_bright` — an empty scene not in `scenes.yaml`) leaves
them as they are.

| Scene | M4 | S3 | Also fired automatically |
|---|---|---|---|
| Movie time (`scene.movie_time`) | off | — | — |
| Movie & dinner (`scene.movie_dinner`) | off | — | — |
| Dim (`scene.dim`) | off | off | — |
| Lights out (`scene.lights_out`) | off | off | **daily, sunrise −10 min** (`Lights out at sunrise`) |
| Normal (`scene.normal`) | on | on | **daily, sunset −15 min** (`Lights normal at sunset`, only if `people_home` > 0; else on the first arrival after that) |
| Nighttime (`scene.nighttime`) | on | on | — |
| Bedtime (`scene.bedtime`) | on | on | — |

So on a normal day the panels are dark from sunrise until the sunset Normal,
and come back with whatever they showed before (power-on restores the
server's memory, see the top of this page).

"Off" is the same path as tapping the tile in Apple Home:
`media_player.turn_off` → `script.ledwall_power` (`on: false`) →
`POST /p/<panel>/power {"on": false, "wait": 8}` to led-visualsgen, which
sends the board a control line on its held `/stream` to show black. The board
stays powered and connected (that is why "on" can bring the show back, and
why the entity reads `off`, not `unavailable`); nothing cuts its electricity.

Behaviour worth knowing:

- **Only panels in the opposite state are commanded.** A panel already off is
  not sent `off` again, a lit one is not sent `on`, and an `unavailable` one
  (board not holding its stream) is skipped, so a missing panel never fails
  the run. The state comes from the 30 s `/status` poll (the power script
  refreshes it after HA's own commands), so a panel switched from the web UI
  or agent-reader in the last ~30 s can be skipped.
- **A panel that missed a scene catches up when it reconnects.** When a
  panel goes `on`/`off` → `unavailable`, the automation stores the time in
  `input_text.ledwall_<panel>_away_since`. When it comes back, it clears
  that helper and takes the newest scene in the table that names the panel —
  and applies it **only if that scene fired after the stored drop time**.
  Added 2026-10-28 after the M4 was disconnected through the sunrise Lights
  out and stayed lit. The condition matters because the S3 drops its stream
  for ~30 s many times a day: re-applying on every reconnect would undo any
  manual on/off made since the last scene. A reconnect with no missed scene
  does nothing. The drop time is a helper rather than the panel's own
  `last_changed` because helpers survive an HA restart and the panel entity
  does not, so a scene missed before a restart is still caught up after it,
  and a panel that was connected across a restart replays nothing.

  **`input_text`, not `input_datetime`** (worked failure, 2026-10-28): the
  first version used `input_datetime` and treated "before 2000" as unset,
  assuming a never-set helper reads 1970. It reads **today 00:00**. On the
  deploy restart the S3 reconnected, the automation saw "away since
  midnight, missed Lights out at sunrise", and turned the S3 off — undoing a
  manual turn-on from earlier that morning. Turned back on by hand ~5 min later. An empty
  `input_text` has no timestamp to misread.
- **Triggers on the scene entity's state** (the last-activation timestamp),
  so it fires on any activation — dashboard tile, Apple Home, the sun
  automations, agent-reader. The `unavailable` edge of an HA restart is excluded.
- **Change the table here:** the `rules` variable at the top of the
  automation (scene → `{panel: on|off}`) **and** the scene trigger's
  `entity_id` list — both must name the same scenes. Match scenes by
  entity_id, not display name ([scenes doc](home-assistant-scenes.md)).

### Commands from automations

```yaml
- action: media_player.select_source
  target: {entity_id: media_player.led_s3}
  data: {source: Aurora}
- action: script.ledwall_show          # anything /show takes, no preset needed
  data: {panel: s3, spec: {kind: fx, name: ripples, knobs: {SPEED: 2}}}
```

Never call `ledwall_show` with `pattern`/`catalog` on a timer (flash wear).
A manual show from HA cancels a running led-visualsgen scene on that panel —
by design, server-side.

## Network

| Policy | Rule |
|---|---|
| `home-assistant-deny-private` (order 50) | `8080` added to `notPorts` |
| `home-assistant-allow` (order 100) | egress TCP 8080 → `app.kubernetes.io/name == 'led-visualsgen'` in ns `visuals` |
| `visuals-allow` (order 100) | ingress TCP 8080 ← `app.kubernetes.io/name == 'home-assistant'` in ns `home-assistant` (the HA pod only) |

Apple devices reach the two HomeKit ports on the pod's Multus `eth1`
(`198.51.100.240`), the same way as the existing three entries
(21065–21067).

## Verification

```bash
# HA can reach the API (from the HA pod)
kubectl exec -n home-assistant deploy/home-assistant -c home-assistant -- \
  curl -s -o /dev/null -w '%{http_code}\n' http://led-visualsgen.visuals.svc.cluster.local:8080/healthz
# 200

# Both TV entries exist, in accessory mode, on the new ports
kubectl exec -n home-assistant deploy/home-assistant -c home-assistant -- sh -c \
  'jq -c "[.data.entries[]|select(.domain==\"homekit\")|{title,source,mode:.options.mode}]" /config/.storage/core.config_entries'
# … {"title":"LED S3:21068","source":"import","mode":"accessory"}, {"title":"LED M4:21069",…}

# Bridge AL excludes them
kubectl exec -n home-assistant deploy/home-assistant -c home-assistant -- sh -c \
  'jq -c ".data.entries[]|select(.title|startswith(\"HASS Bridge AL\"))|.options.filter.exclude_entities" /config/.storage/core.config_entries'
# a list containing "media_player.led_m4" and "media_player.led_s3"

# The inputs HomeKit built
kubectl logs -n home-assistant deploy/home-assistant -c home-assistant | grep -E 'led_s3: Added source|led_m4: Added source'
```

Before landing, the package was run in a throwaway HA 2026.10.4 container
against the live API (port-forward): both accessories were built as
`TelevisionMediaPlayer` with the inputs above, `led_s3` came up `on` /
`Lava lamp`, `led_m4` `unavailable` (board offline), and `select_source`
`Lava lamp` (already on the panel, so nothing visible changed) got `200`.

## Related

- [home-assistant-denon-receiver.md](home-assistant-denon-receiver.md) — the
  other HomeKit TV-class accessory here, and `reset_accessory`
- [agent-reader.md → LED display](agent-reader.md#led-display-led-visualsgen)
- [multus-troubleshooting.md](../infrastructure/multus-troubleshooting.md) — the `eth1` address HomeKit advertises
