# Home Assistant Scenes

Scenes live on the HA config PVC at `/config/scenes.yaml` (created/edited via the
HA UI scene editor, or by direct file edit + `scene.reload`) — the **PVC is the
source of truth** so the UI editor keeps working. A **version-controlled snapshot**
is tracked in git at
[`argocd/home-assistant/home-assistant/scenes/scenes.yaml`](../../argocd/home-assistant/home-assistant/scenes/scenes.yaml)
for review and disaster recovery; it is **not auto-deployed**. Refresh it after
UI edits and restore it per
[that directory's README](../../argocd/home-assistant/home-assistant/scenes/README.md).
This doc records the conventions for **which lights to include when building or
editing a scene** (notably the "set all the lights" scenes like **Dim**,
**Normal**, **Nighttime**, **Bedtime**, etc.).

> **Both-sides rule.** Every scene change is two writes that nothing automates
> for you: (a) push the file into the pod and `scene.reload` with the long-lived
> HA token, and (b) commit + push the same file to `main`. Skip (a) and the
> diff sits in git while the lights don't change; skip (b) and the next
> snapshot refresh / restore-from-git will silently revert your change.
> The full procedure (with the diff-check that prevents clobbering UI drift)
> lives in
> [the scenes README → Apply a repo edit to live HA](../../argocd/home-assistant/home-assistant/scenes/README.md#apply-a-repo-edit-to-live-ha).

> **Scenes also drive things that are not in them.** Two automations react to
> scene activations: the kitchen lamps
> ([home-assistant-kitchen-lights.md](home-assistant-kitchen-lights.md)) and
> the LED wall panels — Movie time / Movie & dinner black the M4, Dim / Lights
> out black both, Normal / Nighttime / Bedtime bring both back
> ([home-assistant-ledwall.md → Panels follow the house scenes](home-assistant-ledwall.md#panels-follow-the-house-scenes)).
> Never add `media_player.led_*` to a scene; renaming or deleting a scene
> means updating those automations' trigger lists.

## Skip rules when setting scenes

When adding lights to a scene that is meant to cover "all the lights", apply
these exclusions **in order**. Always resolve area/membership from the
registries (`/config/.storage/core.entity_registry`, `core.device_registry`,
`core.area_registry`, `core.config_entries`) — **never from the entity name**.

### 1. Skip these areas entirely

| Area | Notes |
|------|-------|
| **Other** | `floor_id: null` — belongs to no floor. Several entities have misleading IDs (e.g. `light.accent_living_room_*` say "living_room" but are area **Other**, not Living Room). Verify via the registry. |
| **Accent** | There is **no HA area named "Accent"**. The Accent lights (`light.accent_living_room_back`, `light.accent_living_room_first_half`, `light.accent_living_room_second_half`) are all in the **Other** area, so rule 1 already excludes them — but treat "Accent" as an explicit skip group regardless. |

### 2. Skip these specific lights (always)

These are excluded from scenes by owner preference, independent of area:

| Entity | Friendly name | Area | Why |
|--------|---------------|------|-----|
| `light.bedroom_1_closet_light` | Closet light | Bedroom 1 | Owner preference |
| `light.yeelight_ct_bulb_0x7d50ebe` | Yeelight Ct Bulb 0x7d50ebe | Other | Owner preference (unconfigured/stray bulb) |
| `light.terrace_mosquito_zapper_lamp` | Mosquito zapper lamp | Terrace | Owner preference; also non-dimmable (`onoff`) |
| `light.office_mushroom_lamp` | Mushroom lamp | Office | Owner preference; also non-dimmable (`onoff`) |

### 2b. Motion-automated lights — never in a scene

Lights controlled by a **motion-sensor automation** read `unavailable` at rest,
so they look "missing" in an audit when they are simply idle — **do not
auto-add them as missing, and do not add them by hand either.** Their
automation owns them; a scene block would override it.

| Entity | Area | Note |
|--------|------|------|
| `light.kitchen_ceiling_lamp_left` / `_right` (and the `light.kitchen_ceiling_lamps` group) | Kitchen | Hue bulbs behind a **Lutron Caseta motion sensor** wired into the kitchen ceiling circuit. The Caseta sensor cuts power to the bulbs after ~**10 minutes** of no motion, so they routinely read `unavailable` in HA — **this is normal, not a fault**. The Caseta sensor is *not* paired into HA (it lives entirely on the Caseta side of the wiring), so HA only sees the lamps power-cycle. **Never put them in a scene** (owner decision, 2026-10-26): the `Kitchen ceiling lamps - match brightness to active scene` automation is their only owner — it sets them on power-on, on every tracked scene activation, and at sunrise/sunset. Full explanation: [home-assistant-kitchen-lights.md](home-assistant-kitchen-lights.md). A scene block for them would override it; the one in `scene.normal` dimmed the kitchen to ~51 % orange 15 min before sunset. The HA-upkeep cron already skips them (`MOTION_LIGHTS` and group helpers in `upkeep.py`). |

### 2c. Manual-on lamps — never set ON by a scene

Some lamps are turned on **by hand only**; a scene must never switch them on.
Unlike rule 2's hard-skip list, it's fine for these to appear with
`state: 'off'` in a scene — just never `on`.

| Entity | Friendly name | Area | Rule |
|--------|---------------|------|------|
| `light.bedroom_1_galaxy_lamp` | Galaxy lamp | Bedroom 1 | Owner turns it on manually whenever needed; **never `on` in any scene**. Its `off` entries in **Lights out** / **Nighttime** are intentional and fine to keep. The HA-upkeep cron lists it in `SKIP_LIGHTS`, so it is never auto-added; pre-existing `off` entries are left untouched. |

### 3. Skip redundant group / room entities

Do **not** add a group or grouped-light entity to a scene when its member
lights are already present individually (and vice-versa — don't add the
individual members if you're using the group). Mixing both puts conflicting
target states for the same physical bulbs into one scene.

- **Light-group helpers** (platform `group`): `light.living_room_bar_ceiling`,
  `light.terrace_red_couch_floor_lights`, `light.living_room_white_couch_floor_lights`,
  `light.living_room_mirror_picture_lights` — their members are already in the
  "all lights" scenes individually, so skip the group.
- **Hue Room grouped-lights** (platform `hue`, device model `Room`) — these are
  now **all disabled** (see [home-assistant-conventions.md](home-assistant-conventions.md#hue-rooms-are-usually-not-useful-here--disable-them));
  a disabled entity can't be in a scene anyway. Historically: `light.kitchen`,
  `light.office`, `light.terrace`, `light.bedroom_1_hue_lights`,
  `light.living_room_hue_lights`.

### 4. Skip disabled entities

Entities with `disabled_by` set (e.g. `light.terrace_floor_lamp`, disabled at
the device level) can't be controlled — never add them.

> **Deleting a light doesn't stick if its integration still provides it.**
> `config/entity_registry/remove` only works for orphaned entities (the device
> is gone). For a broken-but-still-present cloud device (e.g. a Tuya bulb that
> reports to the Tuya cloud), the entity is **re-created on the next integration
> reload / HA pod restart**. To make it stay gone, **disable it**
> (`disabled_by: user`) rather than delete, or remove the device from the
> integration/bridge. Bit us with `light.terrace_wall_edison_lamp_right`.

### 5. Non-dimmable switches

Lights whose only supported color mode is `onoff` (typically `switch_as_x`
entities) can't take a brightness. If included in a "dim" scene they should be
set to `state: 'off'`, not a brightness. (Currently the two `onoff` lights
— mosquito zapper and mushroom lamp — are skipped outright per rule 2.)

### 6. Recycled entity IDs leave stale attributes baked into scenes

When an old entity is removed and its **ID is later reused** for a different
light (HA frees a deleted ID and a new device/group can claim it), any scene that
still lists that ID keeps the **old light's serialized attributes** — HA does not
re-derive them. This bit the lighting overhaul: `light.kitchen_ceiling_lamps`
used to be the **Hue _Kitchen_ Room** grouped-light and is now a brand-agnostic
**`group` helper**. The `Nighttime` / `Movie time` scene blocks for
`light.kitchen_ceiling_lamps` carried the dead Hue-room snapshot
(`friendly_name: Kitchen`, `is_hue_group: true`, `hue_type: room`,
`hue_scenes: […]`) until all kitchen blocks were removed from the scenes on
2026-10-26. The group still actuated (HA applies `state`/`brightness`), but
the rest of the block was meaningless for the new entity and misled anyone
reading the scene.

When you recycle an ID, **rewrite that entity's scene blocks from scratch** (or
let the [HA-upkeep cron](agent-reader.md#ha-upkeep-cron-scenelight-sync) re-add a
clean block) — don't trust the inherited attributes. The same applies to the
floor dashboards: a recycled ID can keep an old tile pointing at the new entity
with a stale name. (Conventions doc records one such recycle: the old
`light.ceiling_spot_3` became `light.living_room_niche_under_stairs` — see
[home-assistant-conventions.md](home-assistant-conventions.md#derived-ground-truth-easy-to-get-wrong).)

> **Scene entity_id can diverge from its display name.** A scene's `entity_id`
> is fixed from its **first** name; renaming the scene changes only the friendly
> name. The scene displayed as **"Normal"** (id `1765041753502`) actually has
> entity_id **`scene.sunset`**, and a second scene named "Normal" is
> `scene.normal`. Match scenes by `id`/`entity_id`, never by display name — this
> is why the HA-upkeep `SCENES` allowlist lists `scene.sunset` for a "Normal"
> tile.

## Brightness convention

HA stores `brightness` as 0–255. **1% = `brightness: 3`** (`round(255 × 0.01)`),
which matches the other ~1% lights already in the Dim scene. Use
`state: 'on'` + `brightness: N` per light.

## Editing a scene by hand (safe procedure)

`scenes.yaml` is a YAML list of scenes (each `- id:` / `name:` / `entities:`).
To add entities to an existing scene without reformatting the whole file:

1. **Back up first:** `cp /config/scenes.yaml /config/scenes.yaml.bak-$(date +%Y%m%d-%H%M%S)`.
2. Insert the new entity blocks (4-space indent for the `light.*:` key, 6-space
   for attributes) immediately after the target scene's `  entities:` line —
   match on the scene `id`, not its name (names can repeat).
3. Re-parse to validate: `python3 -c "import yaml; yaml.safe_load(open('/config/scenes.yaml'))"`.
4. **Reload** so the change goes live (no pod restart needed):

   ```sh
   # Long-lived token lives in secret home-assistant/home-assistant-prometheus-token (key: token)
   TOKEN=$(kubectl get secret -n home-assistant home-assistant-prometheus-token \
     -o go-template='{{ index .data "token" }}' | base64 -d)
   printf '%s' "$TOKEN" | kubectl exec -i -n home-assistant deploy/home-assistant -c home-assistant -- sh -c '
     read -r T; curl -s -o /dev/null -w "%{http_code}\n" -X POST \
       -H "Authorization: Bearer $T" http://127.0.0.1:8123/api/services/scene/reload'
   ```

   The `home-assistant-prometheus-token` long-lived access token (provisioned
   for the Prometheus integration) also authorizes `scene.reload` and other
   service calls — useful because there is otherwise no shell-usable HA API
   token. Never echo the token to the terminal/chat; pipe it via stdin as above.

> The edit survives reloads/restarts because it's on the PVC. A TrueCharts
> deploy does **not** roll the pod for a `scenes.yaml` change (it's not a
> checksummed ConfigMap), so an explicit `scene.reload` is required to pick up
> hand edits.

## Related

- [home-assistant-dashboards.md](home-assistant-dashboards.md) — the Scenes
  dashboards, last-activated-scene highlight, and the same **Other-area** /
  `light.accent_living_room_*` caveat for floor dashboards.
