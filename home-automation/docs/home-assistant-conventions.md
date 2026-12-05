# Home Assistant Conventions & Preferences

Owner's standing preferences for areas, entity naming, and lighting/scene
behavior — captured so future decisions (new devices, new scenes, renames) are
quick and consistent instead of re-litigated each time. Sibling docs:
[home-assistant-scenes.md](home-assistant-scenes.md) (scene skip rules),
[home-assistant-dashboards.md](home-assistant-dashboards.md) (floor dashboards).

> Always resolve an entity's **area/floor from the HA registries
> (`core.entity_registry` → `core.device_registry` → `core.area_registry` /
> `core.floor_registry`), never from its name.** Several entities have
> misleading names (e.g. `light.accent_living_room_*` are area **Other**, not
> Living Room).

## Service data validation before merge

`validate` runs `python3 scripts/check-home-assistant-services.py` when a PR
changes `argocd/home-assistant/`. Local prerequisites are Python 3 with PyYAML,
Helm and uv. The script renders the chart/version from `app.yaml`, so Helm
removes the template escapes exactly as it does for deployment. It extracts
automation/script action roots from rendered ConfigMap YAML and the checked-in
`automations/` and `scripts/` snapshots, and parses `scenes/` snapshots.

The worker installs the exact `homeassistant` release named by `image.tag`
(currently 2026.10.4) in an isolated uv environment with Python 3.14.7. ARC
runners have no Docker socket; this uses the published HA core package rather
than starting a container or connecting to the live HA instance.

Coverage:

- Every service action envelope uses HA's `cv.SERVICE_SCHEMA`, including
  nested choose/default, if/then/else, repeat, parallel and sequence branches.
- Legacy `notify.*` calls use HA's `NOTIFY_SERVICE_SCHEMA` (excluding the
  separate entity service `notify.send_message`). `persistent_notification.create`
  and `.dismiss` use the schemas registered by the real integration's setup.
  No service handlers execute.
- Literal data keys are validated even when message/title values contain Jinja.
  `data_template` is merged with `data` as HA does before service validation.
- Every run proves that the incident fixture (a top-level `notification_id`
  under `notify.persistent_notification` data) fails, and its corrected nested
  form passes. To see the failing exit code directly:
  `python3 scripts/check-home-assistant-services.py --fixture scripts/fixtures/home-assistant/invalid-notification.yaml`.

Limits: this is an offline service check, not HA's full configuration/startup
check. It does not validate trigger/integration configuration, device or entity
existence, scene states, custom integration schemas, or PVC-only configuration.
It does not render Jinja using runtime state. Other service domains,
`notify.send_message`, dynamic service names and whole-data/whole-target
templates are reported as `UNCOVERED`, with counts, rather than claimed as
validated. The Loki `HomeAssistantAutomationActionError` alert remains the
runtime backstop for these gaps (#1868).

## Areas & floors

| Floor | Areas |
|-------|-------|
| **Upstairs** | Bedroom 1, Office, Upstairs hallway |
| **Downstairs** | Kitchen, Living Room, Terrace |
| **Stairs** | Stairs |
| *(no floor)* | **Other** — `floor_id: null` |

- The **Other** area belongs to no floor. Its devices are **excluded from the
  floor dashboards and from the "all the lights" scenes**. It currently holds
  the accent lights (`light.accent_*`) and `light.nightstand_*`.
- "Accent" is **not** an HA area — the Accent lights live in **Other**.

## Entity ID naming

Lowercase `snake_case`. Goal: the ID says **what the light is and where**, never
what hardware it happens to be.

1. **Area-prefix EVERY entity ID — no exceptions:** `light.<area_slug>_<descriptive>`
   — e.g. `light.living_room_moroccan_lamp`, `light.terrace_corner_led_floor_lamp`,
   `light.bedroom_1_night_table_lamp_left`,
   `light.living_room_white_couch_floor_light_1`,
   `light.terrace_red_couch_floor_light_1`.
   - Area slugs: `living_room`, `bedroom_1`, `kitchen`, `office`, `terrace`,
     `upstairs_hallway`. Stairs/Other: see below.
   - The **display name carries no area** (HA shows the area separately), so the
     human-facing strings stay short and readable — the area lives only in the ID.
2. **Functional / location names over hardware, brand, or model names.** Never
   leave device-default IDs. Prefer what the light *does* or *where it is*:
   - `light.terrace_cold_plunge_wall_lamp`, not `…_edison_…`
   - `light.office_monitor_lightstrip`, not `…_hue_lightstrip`
   - `light.white_couch_floor_light_1`, not `…_hue_play_1`
   - ❌ avoid `light.bulb_rgbcw_ec711e`, `light.smart_rgbtw_bulb*`,
     `light.yeelight_ct_bulb_0x…` (device-default — must be renamed).
4. **Multiples get `_1`, `_2`…** in a consistent order (e.g. left→right).
5. **Groups & Hue rooms:**
   - Light-**group** helpers = area-prefixed, named by what they group:
     `light.living_room_white_couch_floor_lights`,
     `light.terrace_red_couch_floor_lights`,
     `light.kitchen_ceiling_lamps`.
   - Hue **Room** grouped-lights would otherwise be the bare area slug
     (`light.kitchen`, `light.office`…) — **but we generally disable them**
     (see below).

### Hue Rooms are usually NOT useful here — disable them

This home mixes brands per room (Hue, Matter, Tuya, flux_led/MagicHome, TP-Link,
Lutron Caséta, Yeelight…). A Hue **Room** grouped-light only controls the **Hue**
bulbs in that area, so a `light.<room>` entity that *looks* like "all the lights
in this room" silently leaves out every non-Hue fixture — more confusing than
helpful. **Default to disabling Hue Room grouped-lights** (`disabled_by: user`).
When you genuinely want to control several bulbs at once, create an explicit,
brand-agnostic **light-group helper** that lists the exact member entities (e.g.
`light.kitchen_ceiling_lamps` grouping the two kitchen ceiling lamps) instead of
relying on the Hue room. Individual Hue bulbs keep their own entities regardless.

### Renaming entities — mechanism and what does NOT follow the rename

Bulk renames (entity_id + friendly name + area) are done through the HA
**WebSocket registry API**, one call per entity, authenticated with the
`home-assistant-prometheus-token` long-lived token (see
[home-assistant-scenes.md](home-assistant-scenes.md#editing-a-scene-by-hand-safe-procedure)
for the token-retrieval pattern):

```jsonc
// type: config/entity_registry/update
{ "entity_id": "light.smart_rgbtw_bulb_abc",   // current id
  "new_entity_id": "light.living_room_moroccan_lamp",
  "name": "Moroccan lamp",                      // friendly name (no area)
  "area_id": "living_room" }
```

A rename updates the registry entry **only**. Four things do **not** follow
automatically and must be fixed in the same change (each silently breaks
otherwise):

1. **Light-group helper members.** A `group` light helper stores its members by
   entity_id; renaming a member leaves the group pointing at the **old, now
   non-existent** id, so that bulb silently drops out of the group. Fix the
   member list through the **group helper's config-flow / options flow** (the UI
   "Group" helper editor, or the config-flow WS API) — there is no
   auto-migration. Re-verify members afterwards
   (`states.<group>.attributes.entity_id`). The
   [HA-upkeep cron](agent-reader.md#ha-upkeep-cron-scene--light-naming--dashboard-sync)
   auto-renames lights when `ha-upkeep.RENAME-LIVE` is set, but **detects — does
   not fix — group membership**: it prints a loud `!` warning when a renamed id
   was a group member, so the manual config-flow fixup is still on you.
2. **Scenes.** Scene blocks key on entity_id; a renamed light is no longer
   targeted by any scene until re-added. See
   [home-assistant-scenes.md](home-assistant-scenes.md) — the HA-upkeep cron
   re-adds renamed lights as clean blocks, but does **not** rewrite the old
   block's stale id.
3. **Floor dashboards.** Hand-enumerated tiles break — see
   [home-assistant-dashboards.md](home-assistant-dashboards.md).
4. **Deleting vs disabling.** You cannot make an integration-backed entity
   "go away" by deleting it — it is **re-created on the next integration reload
   or pod restart**. To retire one (e.g. the disabled Hue Rooms), set
   `disabled_by: user`, don't delete. Full detail in
   [home-assistant-scenes.md](home-assistant-scenes.md#4-skip-disabled-entities).

## Display (friendly) names

- **Clean and human-readable; do not repeat the area** — HA already shows the
  area as a separate column. ID `light.living_room_moroccan_lamp` → display
  "Moroccan lamp".
- Correct spelling, consistent casing (e.g. "Upstairs spot 1", not "Upsraits
  spot 1" / "Upstairs Spot 1").
- The display name must **match the ID's intent** — no three-way drift between
  entity ID, friendly name, and device name.

## Lighting & scene preferences

- **Dim scene = every (eligible) light at 1%.** HA brightness is 0–255, so
  **1% = `brightness: 3`**.
- **Scene skip rules** (full detail in
  [home-assistant-scenes.md](home-assistant-scenes.md)): when building/editing a
  "set all the lights" scene, skip the **Other** area (incl. Accent) ; skip
  `light.bedroom_1_closet_light`, `light.yeelight_ct_bulb_0x7d50ebe`,
  `light.terrace_mosquito_zapper_lamp`, `light.office_mushroom_lamp`; **never set `light.bedroom_1_galaxy_lamp` (galaxy lamp) `on`** — it's a manual lamp the owner switches on by hand (an `off` entry in a scene is fine); skip redundant
  group/Hue-room entities whose members are already in the scene individually;
  skip disabled entities; set non-dimmable (`onoff`) lights to **off**.
- **`scenes.yaml` is PVC-only** (not GitOps); reload with `scene.reload` via the
  `home-assistant-prometheus-token` Secret.
- **Floor dashboards must be updated on every device/entity change** (GitOps, in
  `configmap.dashboards`) — see
  [home-assistant-dashboards.md](home-assistant-dashboards.md).

## Derived ground-truth (easy to get wrong)

- The old "Hue Play" bulbs were **couch floor lights**, not media lights:
  `living_room_white_couch_floor_light_1/2` (white couch, Living Room);
  `terrace_red_couch_floor_light_1/2` (red couch — physically on the **Terrace**).
- The Office **"Hue lightstrip" is the monitor lightstrip** (`office_monitor_lightstrip`).
- **Couch *floor* lights** are distinct from the **mirror picture lights** above
  the other couch (`living_room_mirror_picture_light_1/2`) — don't merge them.
- The **6 Living Room "ceiling spots"** (`living_room_ceiling_spot_1..6`) are one
  continuous run; the old `light.ceiling_spot_3` was repurposed as the
  `living_room_niche_under_stairs` light.
- The **Kitchen ceiling lamps are on a motion-sensor automation** (on with
  motion, off otherwise) — so they read `unavailable` at rest and must be left
  **out of scenes** (a scene would fight the automation). The
  `light.kitchen_ceiling_lamps` group will likewise read unavailable when idle.
