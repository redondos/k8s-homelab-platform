# Home Assistant — Denon AVR-X2700H

The Denon AVR-X2700H is integrated via the built-in **`denonavr`** integration
(library v1.3.2 in the running pod). It exposes two media_player entities:

| Entity | Zone | Notes |
|--------|------|-------|
| `media_player.denon_avr_x2700h` | Main Zone | `device_class: receiver`. Source + sound-mode selection. The one to control. |
| `media_player.denon_avr_x2700h_2` | Zone 2 | Usually idle; no useful source list. Leave it alone. |

Both appear on the **Speakers** dashboard under *Downstairs → Living Room*.

## "All Zone Stereo" — it's a sound mode, not an option

On Denon/Marantz, **All Zone Stereo is a _sound mode_**, not a separate toggle.
The `denonavr` library maps the `ALL ZONE STEREO` sound mode to the receiver's
`ZST ON` / `ZST OFF` commands (`denonavr/soundmode.py → async_set_sound_mode`):

- Selecting sound mode `ALL ZONE STEREO` → sends `ZST ON`.
- Selecting **any other** sound mode while it's active → the library sends
  `ZST OFF` first, then sets that mode.

So you control it through HA's standard sound-mode selector. Three ways:

1. **Inline with the input picker** — open the receiver entity (more-info
   dialog). The same dialog that has the **Source** dropdown also has a
   **Sound mode** dropdown → pick `ALL ZONE STEREO` (and `STEREO` to turn off).
2. **Developer Tools → Actions** → `media_player.select_sound_mode`,
   entity `media_player.denon_avr_x2700h`, `sound_mode: ALL ZONE STEREO`.
3. **One-tap dashboard tile** — `switch.all_zone_stereo` (below).

### The `switch.all_zone_stereo` template switch

> **entity_id vs unique_id.** A modern `template:` switch derives its entity_id
> from `name:` (`All Zone Stereo` → `switch.all_zone_stereo`), while its
> `unique_id` is `denon_all_zone_stereo` (the stable registry key, used if you
> ever rename it in the UI). Reference `switch.all_zone_stereo` everywhere.

Defined in the **`denon.yaml`** package
(`configmap.wyze-automations.data."denon.yaml"` in
`argocd/home-assistant/home-assistant/values/microk8s.yaml`, mounted at
`/config/packages/denon.yaml`). It is a **modern `template:` switch** (not the
deprecated legacy `switch: - platform: template`), so it's:

- **Stateful** — `state:` is `is_state_attr(... 'sound_mode', 'ALL ZONE STEREO')`,
  so the tile reflects whether the receiver is actually in that mode (incl.
  changes made from the Denon remote / front panel).
- **turn_on** → `select_sound_mode: ALL ZONE STEREO`
- **turn_off** → `select_sound_mode: STEREO` (the pragmatic "single-zone" default;
  change it if you prefer a different fallback mode).

It is surfaced as a `tile` card next to the receiver on the Speakers dashboard,
and as a `tile` in the **Downstairs** dashboard's *Living Room* section.

## "Receiver: Music" — one-tap input → "Game"

A second `denon.yaml` template switch, **`switch.receiver_music`** (name
"Receiver: Music", icon `mdi:music`), switches the receiver's **input source**
to **"Game"** (the source wired up for music playback). Same modern `template:`
switch pattern as All Zone Stereo:

- **Stateful** — `state:` is `is_state_attr(... 'source', 'Game')`, so the tile
  reflects the receiver's actual current source (incl. remote / front-panel changes).
- **turn_on** → `select_source: Game`
- **turn_off** → `select_source: CBL/SAT` (the TV/AV source, as the pragmatic
  non-music default; change it if you prefer a different fallback).

`"Game"` is a verified entry in `media_player.denon_avr_x2700h`'s `source_list`
(live check, 2026-08-31). The switch targeted `"AUX"` until 2026-08-31; `AUX`
and the distinct `AUX2` still exist in the list but are no longer the music path.
Surfaced as a `tile` in the **Downstairs** dashboard's *Living Room* section, as
**"Receiver: Wiim"** (name override only; "Game" is the input the Living room WiiM
feeds) in the **Speakers (Kiosk)** dashboard's *Living Room* section, and
exposed to HomeKit (see below).

### Exposed to HomeKit

`switch.all_zone_stereo` and `switch.receiver_music` are exposed in Apple Home as
Switch accessories via the **"HASS Bridge AL"** bridge. That bridge's
`include_domains` does **not** list `switch`, so each entity is added explicitly
to the bridge's `include_entities` (mirroring `switch.bedroom_1_radiator`).
Because the bridge filter lives in `.storage/core.config_entries` (not a GitOps
configmap), the membership is enforced idempotently by the
`configure-homekit-wifi` init container: on every pod start it `jq`-merges the
Denon switch list into that bridge's `include_entities` (`+ … | unique`), so the
HomeKit export is reproducible across pod rebuilds / PVC restores.

> **Helm `tpl` gotcha.** This package lives in a TrueCharts configmap that is run
> through Helm `tpl`, so the `{{ }}` in the `state:` template is escaped as
> `` {{`{{`}} … }} `` (renders back to a literal Jinja open brace). See
> [project_truecharts_configmap_pod_roll] / `feedback_truecharts_configmap_tpl`.
> Editing this package rolls the HA pod, so HA reloads it automatically on sync.

No NetworkPolicy change is needed: the toggle only calls an existing HA service
on an entity that already talks to the receiver over the LAN (input switching
already works), so it introduces no new network path.

## Apple Home / HomeKit — exposing the input switcher

**Symptom:** in Apple Home the receiver shows only power / mute, not the input
(source) switcher — even though you *can* switch inputs from HA.

**This is not an HA capability gap.** HA's HomeKit dispatch
(`homekit/accessories.py → get_accessory`) maps a media_player by device class:

```python
if device_class == MediaPlayerDeviceClass.RECEIVER:
    a_type = "ReceiverMediaPlayer"     # ← our AVR (device_class: receiver)
elif device_class == MediaPlayerDeviceClass.TV:
    a_type = "TelevisionMediaPlayer"
```

`ReceiverMediaPlayer` extends `TelevisionMediaPlayer`, which **builds HomeKit
Input Source services from the entity's `source_list`** whenever `SELECT_SOURCE`
is supported. So HA is *already* publishing the inputs. Note: for a media_player
you **cannot** override the HomeKit accessory type with `type: tv` in
`entity_config` — the media_player branch only looks at `device_class`.

Two things explain a missing switcher in the **Home app**:

1. **Apple buries AVR/TV inputs.** The receiver tile's front face is power/mute;
   inputs are in the **accessory's detail/settings** and in the **Control
   Center TV remote**, not as a tile dropdown. Look there first.
2. **HomeKit caches the accessory.** If it was added to the bridge before it
   became a "receiver"-class accessory, Apple Home won't upgrade it in place.

### Fix (works with an inclusion-list bridge)

Our HomeKit bridge ("HASS Bridge AL") uses an **include** list, so you can't
"exclude" the entity to remove/re-add it. The clean, surgical path is the
**`homekit.reset_accessory`** service — it removes and re-adds *one* accessory,
forcing Apple Home to re-enumerate it:

> Developer Tools → Actions → **HomeKit: Reset Accessory** →
> `entity_id: media_player.denon_avr_x2700h`.

After it re-adds, open the accessory in the Home app and look for the input list
in its detail view (and the Control Center remote).

> Aside: HA's entity filter *does* allow `include_domains` **plus**
> `exclude_entities` together (`entityfilter.py` "Case 4 — domain includes may
> also have excludes"), so an include list is not actually mutually exclusive
> with excluding one entity. But `reset_accessory` is cleaner and needs no
> config change.

### Fallback — publish it as a Television

If Apple's Home app still won't surface inputs for the *receiver* category,
publish the AVR as a **Television** instead (Apple gives TVs a fuller input UI).
Since the HomeKit type follows `device_class`, override it via customize, then
`reset_accessory` again:

```yaml
# homeassistant: customize: (configuration.yaml or a package)
homeassistant:
  customize:
    media_player.denon_avr_x2700h:
      device_class: tv
```

## References

- Package: `argocd/home-assistant/home-assistant/values/microk8s.yaml`
  → `configmap.wyze-automations.data."denon.yaml"`
- Dashboard tile: same file → `configmap.dashboards.data."speakers-dashboard.yaml"`
  (Downstairs → Living Room)
- denonavr sound-mode logic: `denonavr/soundmode.py`, `denonavr/const.py`
  (`ALL_ZONE_STEREO = "ALL ZONE STEREO"`)
- HomeKit dispatch: `homeassistant/components/homekit/accessories.py`,
  `type_media_players.py` (`ReceiverMediaPlayer`)
