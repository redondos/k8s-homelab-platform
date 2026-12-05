# Home Assistant Dashboards

> **⚠️ Keep the floor dashboards in sync with every device/entity change.**
> The **Upstairs** (`upstairs-dashboard.yaml`) and **Downstairs**
> (`downstairs-dashboard.yaml`) dashboards enumerate devices/entities **by hand**,
> one tile per entity. They do **not** auto-discover anything, so they silently
> drift whenever a device or entity is **added, removed, renamed, re-homed to a
> different area/floor, or has any attribute changed in HA**. A change is **not
> done** until both floor dashboards reflect it. Concrete failure modes:
> - **Renamed entity ID** → the old tile becomes a **dead/blank tile** (points
>   at a non-existent entity).
> - **New device, or a device moved to another area/floor** → it is **missing**
>   from the dashboard, or lands on the **wrong floor**.
> - **Deleted device** → leaves an **orphan tile** that will never light up.
>
> The dashboard source of truth is the `configmap.dashboards` data keys in
> [`argocd/home-assistant/home-assistant/values/microk8s.yaml`](../../argocd/home-assistant/home-assistant/values/microk8s.yaml)
> (keys `upstairs-dashboard.yaml` and `downstairs-dashboard.yaml`). Always
> resolve an entity's **area/floor from the HA registries, not its name** (see
> the [Floor dashboards list floor devices only](#current-dashboards) note
> below), and verify the area before adding/moving a tile.
>
> **Automated tile PRs:** the
> [HA-upkeep cron](agent-reader.md#ha-upkeep-cron-scene--light-naming--dashboard-sync)
> can open a PR adding missing tiles for tile-less, on-convention lights on an
> **Upstairs/Downstairs** floor (gate `ha-upkeep.PR-LIVE`; **Stairs-floor lights** map to the **downstairs** dashboard (Stairs grid)). It **never merges** — review and merge by
> hand. There is **no skip-list**, so a tile you deliberately omit is re-proposed
> each run until you add it or add a skip entry; close-and-ignore won't stick.
> It opens **one PR per run covering every missing tile**, not one PR per tile —
> all tiles edit this same values file, so separate PRs would conflict. While
> that PR is open the cron proposes nothing further, so **merge or close it** or
> new tiles keep queueing behind it.

## Overview

HA dashboards are managed through the Helm values file using three mechanisms:

1. **ConfigMap** (`configmap.dashboards` in values) — one data key per dashboard YAML
2. **Persistence mount** — mounts the ConfigMap into the HA container at `/config/dashboards/`
3. **Init container** (`register-dashboards`) — rewrites a *managed block* in `configuration.yaml` that registers every YAML dashboard plus the `frontend.themes` loader

## How It Works

```
values/microk8s.yaml
├── configmap:
│   ├── dashboards:                 # All dashboard YAMLs (one data key each)
│   │   ├── speakers-dashboard.yaml
│   │   └── upstairs-dashboard.yaml
│   └── themes:                     # All theme YAMLs (one data key each)
│       └── orange-glow.yaml
├── persistence:
│   ├── dashboards:                 # Mounts → /config/dashboards/
│   └── themes:                     # Mounts → /config/themes/
└── initContainers:
    └── register-dashboards:        # Rewrites managed block in configuration.yaml
```

On pod startup the `register-dashboards` init container:

1. Strips its own managed block (delimited by `# managed-by: register-dashboards-init START/END`) if present, **or** one-time-migrates any legacy un-marked top-level `lovelace:` / `frontend:` block from earlier versions of this script.
2. Re-appends the managed block fresh — so the set of registered dashboards and the themes loader are **fully declarative** (edit the init script, restart, done). This replaced the old "append once if `lovelace:` is missing" logic, which could not add a *second* dashboard.
3. Removes any stale `.storage/lovelace_dashboards` entries whose `url_path` collides with a YAML dashboard (the `.storage` form silently shadows the YAML registration).

The managed block looks like:

```yaml
# managed-by: register-dashboards-init START
lovelace:
  mode: storage
  dashboards:
    all-speakers: { mode: yaml, ..., filename: dashboards/speakers-dashboard.yaml }
    upstairs-dashboard: { mode: yaml, ..., filename: dashboards/upstairs-dashboard.yaml }
    downstairs-dashboard: { mode: yaml, ..., filename: dashboards/downstairs-dashboard.yaml }
frontend:
  themes: !include_dir_merge_named themes
# managed-by: register-dashboards-init END
```

## Key Constraints

- **YAML-mode dashboards must be registered in `configuration.yaml`**, not in `.storage/lovelace_dashboards`. The `.storage` approach only works for `mode: storage` dashboards.
- **Dashboard URL paths must contain a hyphen** (e.g., `all-speakers`, `upstairs-dashboard`, not `speakers`/`upstairs`). HA rejects paths without hyphens.
- **Use built-in card types** (e.g., `media-control`, `tile`, `heading`, `sections` view) unless the custom card is installed via HACS. `custom:` cards that aren't installed show "configuration error".
- **One ConfigMap per mount path.** Multiple `persistence` entries cannot share `/config/dashboards`; put every dashboard as a separate data key inside the single `dashboards` ConfigMap instead. (Same for `themes`.)
- **ConfigMaps referenced by `persistence`** must be defined in the `configmap:` section of the values file. Standalone ConfigMap resources in `resources/` are not recognized by the TrueCharts Helm chart.
- **Invalid `mdi:` icon names fail silently — blank space, no error.** HA does not validate dashboard `icon:` values; an unknown name just renders nothing, so a dashboard "with no icon" in the sidebar is almost always a typo'd or non-existent icon rather than a missing key. `mdi:speaker-group` is the trap we hit: it is a **Material Symbols** name (`speaker_group`), not a Material Design Icons one — MDI ships `speaker`, `speaker-multiple`, `speaker-wireless`, `speaker-bluetooth`, `speaker-off`/`-pause`/`-play`/`-stop`, but no `speaker-group`. Verify a name against the icon set shipped in the pod before using it:
  ```sh
  kubectl exec -n home-assistant deploy/home-assistant -c home-assistant -- sh -c \
    'D=$(python3 -c "import hass_frontend,os;print(os.path.dirname(hass_frontend.__file__))");
     grep -l "\"speaker-multiple\"" $D/static/mdi/*.json'
  ```

## Adding a New Dashboard

### 1. Add a data key to the `dashboards` ConfigMap

The mount already exists — just add another data key (the key becomes the
filename under `/config/dashboards/`). Use HA's built-in card types
(`tile`, `heading`, `media-control`, `entities`, `button`, `sections` view):

```yaml
configmap:
  dashboards:
    enabled: true
    data:
      speakers-dashboard.yaml: | ...
      my-dashboard.yaml: |          # ← add this
        title: My Dashboard
        views:
          - title: Main
            type: sections
            sections:
              - type: grid
                cards:
                  - type: tile
                    entity: light.living_room
```

No new `persistence` entry is needed — the `dashboards` mount already serves
every key in the ConfigMap.

### 2. Register it in the init container's managed block

Add an entry under `lovelace: dashboards:` inside the `register-dashboards`
init container heredoc (the key **must contain a hyphen**):

```yaml
my-dashboard:                  # Must contain a hyphen!
  mode: yaml
  title: My Dashboard
  icon: mdi:view-dashboard
  show_in_sidebar: true
  filename: dashboards/my-dashboard.yaml
```

Because the init container rewrites the whole managed block every start, this
is all that's required — no idempotency dance.

### 3. Commit and push

ArgoCD syncs the Helm chart, the pod restarts, the init container rewrites the
managed block, and the dashboard appears in HA's sidebar.

## Themes

Themes live in `configmap.themes` (one data key per theme), mounted at
`/config/themes/`, and loaded by `frontend: themes: !include_dir_merge_named themes`
(added to the managed block by the init container). Users select a theme
**per device** under **Profile → Themes** — so the wall tablet can run
`orange-glow` while your laptop stays on the default.

To add a theme: add a new data key under `configmap.themes.data` (e.g.
`blue-night.yaml`) with a top-level theme name and HA theme variables. No init
container change is needed — the `!include_dir_merge_named` loader picks up
every file in the directory.

| Theme | File | Look |
|-------|------|------|
| `orange-glow` | `themes/orange-glow.yaml` | Dark charcoal base, vibrant orange (`#FF6F00`) / amber (`#FFB300`) accents, rounded shadowed cards. Default for the Upstairs dashboard. |

## Wall Tablets

Wall tablets log in as a dedicated non-admin HA user and get the sidebar +
header hidden via the **kiosk-mode** plugin.

> **Note:** `?kiosk` is **not** a built-in Home Assistant feature — it only
> works because the **kiosk-mode** plugin (NemesisRE/kiosk-mode) is installed.
> Without the plugin the param is a no-op and the sidebar stays visible.

### How frontend plugins are installed (GitOps, no HACS)

A single `install-frontend-plugins` init container installs every
frontend plugin we depend on (currently **card-mod** and **kiosk-mode**).
For each plugin it:

1. Downloads the pinned `dist` JS to `/config/www/<plugin>.js` — served by HA
   at `/local/`.
2. **Verifies the SHA-256** against a digest pinned in the script. This is
   **fail-closed**: a mismatch aborts the init container (the pod will not
   start) rather than serving an unverified/tampered file. Verified against the
   immutable release tag; cross-checked at commit time via two independent
   fetch paths (raw.githubusercontent + GitHub API).
3. Registers it as a Lovelace **module resource** in
   `.storage/lovelace_resources` (storage-mode dashboards read resources from
   there). Idempotent + version-pinned: re-downloads only when the version or
   the on-disk checksum drifts.

**To upgrade a plugin:** bump its version *and* sha256 in the `install_plugin`
call (recompute with `shasum -a 256` against the pinned tag), commit, let
ArgoCD restart the pod.

| Plugin | Version | Purpose |
|--------|---------|---------|
| card-mod (thomasloven) | `v4.2.1` | CSS injection — full-screen responsive scene grid |
| kiosk-mode (NemesisRE) | `v15.0.0` | Hide sidebar/header for non-admin users |

### How hiding is scoped

Each tablet dashboard carries a root-level `kiosk_mode:` block scoped to
non-admin users:

```yaml
kiosk_mode:
  non_admin_settings:
    hide_header: true
    hide_sidebar: true
```

So the chrome is hidden **only** for the non-admin tablet sessions — admin
sessions are untouched, and no `?kiosk` URL param is required. (The param still
works as a manual override; the supported params are `?kiosk`, `?hide_header`,
`?hide_sidebar`, `?hide_menubutton`, `?disable_km`.)

The scene/floor dashboards are built for a **landscape** Fire HD 8 (1280×800)
running a fullscreen browser app. Tablet device setup (orientation lock, boot
behaviour) is device-runtime config, not GitOps, and is not covered here.

## Current Dashboards

| Dashboard | URL Path | Icon | Description |
|-----------|----------|------|-------------|
| Speakers | `/all-speakers` | `mdi:speaker-multiple` | Google Cast / WiiM / AirPlay speakers and the Denon receiver organized by upstairs/downstairs. **WiiM entity map (2026-10-06):** each WiiM shows up in HA several times — Living room WiiM Pro is `media_player.home_theater_speakers_4` (native `wiim` integration: source select + now-playing; the tile to use) and `media_player.wiim_pro_8940` (its Google Cast endpoint); `media_player.home_theater_speakers` (old cast identity, uuid changed) and `media_player.home_theater_speakers_2` (`linkplay` entry pinned to a stale IP) are dead and were removed; `media_player.home_theater_speakers_3` is the `dlna_dmr` twin, user-named "(unused)", deliberately not tiled. Bedroom 1 WiiM Pro Plus is `media_player.bedroom_1_wiim_2` (native `wiim`; since 2026-11-10 the plain `media_player.bedroom_1_wiim` is a stale leftover with no area that never updates, so both dashboards point at `_2`; originally added 2026-10-06 by confirming the pending zeroconf flow — a manual add aborts with `already_in_progress` while that flow is waiting) plus `media_player.wiim_pro_plus_205e` (cast). **Cast endpoints are blind to WiiM-native playback**: Spotify Connect / WiiM-app / LinkPlay multiroom audio never touches the cast stack, so those entities sit at `off` while the native entity says `playing`. A LinkPlay multiroom follower (grouped in the WiiM app) reports `playing` with its own volume on its native entity, but the native `wiim` integration (`wiim==0.1.2`) is read-only for grouping: no `join`/`unjoin`, no `GROUPING` feature, `group_members` only lists members also added to the integration. There is **no** "Wiims only" entity and there cannot be one from the WiiM app — a LinkPlay group is leader + followers, the leader's entity *is* the group. `media_player.bedroom_1_speakers` is the Chromecast Audio now named "Entrance speakers" (Downstairs → Individual). `media_player.office_speakers` ("Office speakers") sits under Upstairs → Individual (added 2026-11-09). Google devices that are offline but kept on purpose: kitchen, bar point, bathroom 1, bedroom 2 point. Verify a tile's entity against live state before adding: `curl -H "Authorization: Bearer $T" http://localhost:8123/api/states` from inside the pod, `pychromecast.discovery.discover_chromecasts()` for what the LAN actually advertises, and `https://<wiim-ip>/httpapi.asp?command=multiroom:getSlaveList` for the real multiroom topology. Without pod access, Prometheus lists every media player with its availability and friendly name: `last_over_time(homeassistant_entity_available{domain="media_player"}[1h])` (HA's `/api/prometheus`, scraped by `resources/servicemonitor.yaml`). |
| Speakers (Kiosk) | `/kiosk-speakers` | `mdi:speaker-wireless` | Fire HD 8 wall-tablet kiosk companion to **Speakers**. Same kiosk pattern as Upstairs/Downstairs: `sections` view, `orange-glow` theme, root-level `kiosk_mode:` block (sidebar+header hidden for non-admin users). Top section is the shared Back-rail + Scenes `horizontal-stack` (narrow **Back rail** → `/scenes-dashboard` + 4-col scene grid, `96px 1fr` card-mod grid). Then a **full-width Groups row** of six `tile` cards (`grid_options.columns: 4`, volume-slider feature, deliberately no heading — those ~40 px are what keep the page at 800), then **Upstairs** (1 column: Bedroom 1 WiiM `media-control`, then the Bed 1 right and Office slider tiles side by side, then the offline status tiles) and **Downstairs** (`column_span: 2`: three slider tiles with the two offline status tiles stacked in the 4th slot, then a **Living Room** subtitle with the Living room WiiM `media-control` pinned to `grid_options: {columns: 12, rows: 3}` so the Denon slider, `switch.all_zone_stereo` and Apple TV pack beside it). Re-laid out 2026-10-06 after rendering at the tablet's 1280×800: the original all-`media-control` layout was 1985 px tall with "All speakers" owning a whole column for one card; this one is exactly 800 px (no scroll). **Layout facts learned:** HA's sections view renders only **3 columns at 1280 px** and ignores `max_columns: 4`; `media-control` has no `name:` override but `tile` does — which is also how offline cast speakers (whose `unavailable` state carries no `friendly_name`, so `media-control` prints the lowercase entity id) get proper names; `rows: 2` on a `media-control` clips the transport buttons. Offline-but-kept speakers (kitchen, bar point, bathroom 1, bedroom 2 point) are status-only tiles (no feature) showing an "Unavailable" badge. Deliberately omitted here, still on `/all-speakers`: both WiiMs' cast twins (`wiim_pro_8940`, `wiim_pro_plus_205e`) and the Denon HEOS zone `media_player.denon_avr_x2700h_2`. To preview a layout change without a pod restart, push the YAML as a temporary storage dashboard over the websocket API (`lovelace/dashboards/create` + `lovelace/config/save`), screenshot at 1280×800 with `?kiosk`, then `lovelace/dashboards/delete`; the first page load after an HA restart can race card-mod and render the Back rail at 50/50 — reload before judging. Kiosk URL: `http://198.51.100.240:8123/kiosk-speakers/home?kiosk`. |
| Floor: Upstairs | `/upstairs-dashboard` | `mdi:home-floor-2` | Smart-device control for Bedroom 1, Office, and Upstairs Hallway: lights/switches (tile cards), scene row, climate sensors, upstairs speakers. `sections` view, `orange-glow` theme, designed for the Fire HD 8 wall tablet. Top section is a `horizontal-stack` — a narrow **Back rail** (→ `/scenes-dashboard`) on the left and the Scenes heading + 4-col scene grid on the right; card-mod forces a `96px 1fr` grid so Back stays a compact left rail (degrades to 50/50 if card-mod doesn't load, never wraps below). |
| Floor: Downstairs | `/downstairs-dashboard` | `mdi:home-floor-1` | Floor-mirror of **Upstairs** for the downstairs areas (Kitchen, Living Room, Terrace per the HA floor registry): same Back-rail + Scenes `horizontal-stack` top section, then one section per area (Living Room / Kitchen / Terrace) plus Climate sensors and `media_player.all_downstairs_speakers`. The Terrace section uses a single **`cover.hot_tub_sliding_roof`** tile (open/stop/close + position) instead of raw roof switches — see [home-assistant-terrace-roof.md](home-assistant-terrace-roof.md). Same `sections` view + `orange-glow` theme. |
| Doors | `/doors-dashboard` | `mdi:door` | Four-camera door surveillance for the Fire HD 8 wall tablet (kiosk-mode). Section per camera (`max_columns: 2`): **Building** + **Apartment** (Hikvision DS-KV8113 door-station cameras, view-only) and **Entrance Cam** + **Office Cam** (Wyze Pan V3, native RTSPS via the [go2rtc relay](wyze-cameras.md)). All four use `advanced-camera-card` with `live_provider: jsmpeg` against the **Frigate**-owned entity (see [Wyze entity-id collision](#wyze-entity-id-collision-with-advanced-camera-card) below for the `_2`-suffix gotcha that bit us in PR #464). Footer is a 4-tile "Last person seen" `picture-entity` strip pointing at `image.<cam>_person`. `orange-glow` theme. |
| Scenes | `/scenes-dashboard` | `mdi:auto-fix` | Full-viewport wall-tablet dashboard (panel mode + card-mod): a **left vertical nav column** of 3 darker tiles (Speakers → `/all-speakers`, Upstairs → `/upstairs-dashboard`, Downstairs → `/downstairs-dashboard`) + a responsive 3×3 grid of the 9 scene tiles. Single `grid` card (4 cols) with all 12 tiles placed explicitly via card-mod `#root` rules (`minmax(0,…)` tracks, nav in column 1 rows 1-3, scenes in columns 2-4). The **last-activated scene is highlighted** (orange ring + glow) live via a card-mod Jinja template. Promoted from the staging copy. `orange-glow` theme, built for the landscape Fire HD 8. |
| Scenes (staging) | `/scenes-staging-dashboard` | `mdi:test-tube` | Staging copy of **Scenes**, kept for testing layout changes before promoting them into `/scenes-dashboard`. Currently identical to Scenes (left nav column + 3×3 highlighted scene grid); differs only by title and the `scene_tile_staging` card-mod anchor name. |

> **Floor dashboards list floor devices only.** The Upstairs/Downstairs
> dashboards mirror their HA **floors** — **Upstairs** = Bedroom 1, Office,
> Upstairs Hallway; **Downstairs** = Kitchen, Living Room, Terrace. The area
> **"Other"** (`floor_id: null`) belongs to neither floor, so its devices must
> not appear on either floor dashboard. Beware: some "Other" entities have
> `living_room` in their id (e.g. `light.accent_living_room_*`) but are
> area=**Other**, not Living Room — verify the area via the registries, not the
> entity name. (Removed `fireplace_glass_light` + `piano_mushroom_big` from
> Downstairs on 2026-05-22.)

> **⚠️ These dashboards must be reviewed on every device/entity change.**
> Because the per-area tiles are hand-enumerated in `configmap.dashboards`
> (keys `upstairs-dashboard.yaml` / `downstairs-dashboard.yaml` in
> [`values/microk8s.yaml`](../../argocd/home-assistant/home-assistant/values/microk8s.yaml)),
> any add / remove / rename (friendly name **or** entity ID) / area move / other
> attribute change in HA can silently desync them. After such a change, review
> both floor dashboards and fix: **renamed entity ID → dead/blank tile**,
> **new or re-homed device → missing or wrong-floor tile**, **deleted device →
> orphan tile**. Scene tiles drift the same way — see
> [home-assistant-scenes.md](home-assistant-scenes.md), which has the matching
> registry-not-name caveat for the "all the lights" scenes. The standing
> areas/floors, entity-naming, and lighting conventions that govern which tiles
> belong where live in
> [home-assistant-conventions.md](home-assistant-conventions.md).

> **Highlighting the last-activated scene.** Scene entities store their last
> activation time as their `state` (an ISO timestamp). The Scenes (and staging)
> dashboards' scene tiles share one card-mod `style` (a YAML anchor) whose Jinja template
> finds the scene with the max `as_timestamp(states(s))` and highlights the tile
> whose `config.entity` matches. Each scene tile therefore sets `entity:` (so
> `config.entity` resolves) and `state_color: false` (so the button doesn't
> auto-color from the timestamp state). The template uses **only `{% %}`
> statements, no `{{ }}` output**, so it survives the TrueCharts ConfigMap Helm
> `tpl` pass unescaped — if you add a `{{ }}` expression, escape it as
> `` {{`{{`}} … }} ``.

### Scenes dashboard: card-mod / kiosk-mode silent-no-op workaround

On the wall-mounted Fire HD tablet (logged in as the non-admin tablet user), the
`/scenes-dashboard` and `/scenes-staging-dashboard` `card_mod` blocks silently
no-op — card-mod is registered, the selectors are valid, but the rules just
don't apply to `hui-grid-card #root`. Same dashboards render correctly on a
desktop browser as an admin user. Root cause is the
`card-mod` + `kiosk-mode` + `panel: true` + `hui-grid-card` combo on this
WebView; no upstream fix in card-mod v4.2.1 or its pre-release.

**Live workaround:** a Lovelace JS-module resource named
`scenes-dashboard-fix.js` that re-implements the YAML's layout + nav-tile
backgrounds + last-activated-scene highlight imperatively. Ships from HA, not
from the tablet, so every client gets it (tablet, phone, desktop browser as
the tablet user).

- **Source-of-truth:** `argocd/home-assistant/home-assistant/values/microk8s.yaml`
  → `configmap.frontend-src.scenes-dashboard-fix.js`.
- **Install plumbing:** the `install-frontend-plugins` init container's
  `install_local_plugin` helper copies the JS to `/config/www/` and registers
  `/local/scenes-dashboard-fix.js?v=<sha8>` in `.storage/lovelace_resources`.
  Content-hash version-string → automatic cache-bust on every edit.
- **Full diagnosis, red herrings, and gotchas** (recursive shadow-DOM walker
  required for HA 2026.4+; `requestAnimationFrame` burst on `location-changed`
  to avoid the ~1s flash of unstyled layout): see
  [`home-tablet/SETUP.md` Phase 11](../../home-tablet/SETUP.md#phase-11--scenes-dashboard-layout-workaround-2026-05-27).
- **Keep the YAML `card_mod` block** — it's the canonical intent and works on
  unaffected clients. If a future card-mod release fixes the silent no-op,
  remove the `install_local_plugin scenes-dashboard-fix` call and the YAML
  starts taking over.

The pattern (`configmap.frontend-src.<name>.js` + `install_local_plugin <name>`)
is reusable for any other dashboard that hits the same silent-no-op trap.

## Wyze Entity-ID Collision with advanced-camera-card

When wiring **Wyze** cameras into any dashboard via `advanced-camera-card`
(`live_provider: jsmpeg`), do NOT use the canonical `camera.<name>` entity —
use the `_2`-suffixed Frigate entity instead.

For every Wyze camera there are three competing `camera.*` entities in HA's
registry:

```
camera.entrance_cam              platform=wyzeapi   ← snapshot-only HACS integration
camera.entrance_cam_2            platform=frigate   ← what jsmpeg needs
camera.entrance_cam_entrance_cam platform=mqtt      ← wyze-bridge MQTT autodiscovery (orphaned since the bridge's 2026-10-25 retirement)
```

`wyzeapi` registers first and grabs the canonical name, pushing Frigate's entity
to `_2`. `live_provider: jsmpeg` only works against the **Frigate**-owned entity
(jsmpeg WebSocket endpoint); pointing it at the unsuffixed `camera.entrance_cam`
silently renders nothing (snapshot endpoint only).

Always verify platform ownership before wiring a dashboard:

```sh
kubectl exec -n home-assistant deploy/home-assistant -c home-assistant -- \
  python3 -c "import json; d=json.load(open('/config/.storage/core.entity_registry')); \
  [print(e['entity_id'],e['platform']) for e in d['data']['entities'] \
   if e['entity_id'].startswith('camera.') and 'YOURCAM' in e['entity_id']]"
```

Hikvision cameras (`camera.building`, `camera.apartment`) don't hit this —
nothing else competes with Frigate for those names. **Wyze-only gotcha.** Add a
source comment in the dashboard YAML so the next reader doesn't try to "tidy"
the `_2` away. Full detail: [wyze-cameras.md → HA Camera Entity Collision](wyze-cameras.md#home-assistant-camera-entity-collision).

## Resources Directory

Files in `resources/` (e.g., `media-dashboard.yaml`) are **not deployed by ArgoCD**. They must be applied manually:

```bash
kubectl apply -f argocd/home-assistant/home-assistant/resources/media-dashboard.yaml
```

For dashboards that should be auto-deployed, use the `configmap:` + `persistence:` + `configuration.yaml` pattern described above instead.
