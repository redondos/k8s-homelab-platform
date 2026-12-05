# Home Assistant Terrace Roof Cover

Time-based template `cover.terrace_roof` wrapping a single-toggle sliding-glass-roof motor. Tracking issue: [#68](https://github.com/example/homelab/issues/68).

## Overview

The terrace roof is a sliding glass roof driven by a motor that exposes a single momentary "press" input. Each press cycles the motor through its own state machine (the motor controller decides what the press means based on current position/direction). HA wraps this in a position-aware `cover` entity so it can be operated like any other cover, integrated into automations, exposed to HomeKit/Google, and (eventually) recalibrated by endpoint sensors.

| Property | Value |
|---|---|
| HA entity | `cover.hot_tub_sliding_roof` (`device_class: awning`; modern `template:` cover, `unique_id: terrace_roof`, renamed in-registry from `cover.terrace_roof`). |
| Source switch | `switch.hot_tub_sliding_roof` (Matter) — the relay the package drives. Shelly native `switch.sliding_roof` is the **backup** (same physical relay). See [Driver & backup](#driver--backup). |
| Hardware | Shelly 1 Mini Gen 4 (MAC `D885ACEFFDFC`), 25 V single-button motor (replaced 2026-05 with a slower unit) |
| Travel time | ~24.3 s open, ~25.5 s close |
| Package file | `/config/packages/terrace_roof.yaml` (managed by `wyze-automations` configmap) |

## Driver & backup

The physical relay (Shelly 1 Mini Gen 4, MAC `D885ACEFFDFC`) is exposed to HA by
**two integrations at once**:

| Role | Integration | Switch entity | Notes |
|---|---|---|---|
| **Primary** | Matter | `switch.hot_tub_sliding_roof` | What the package's scripts/observer drive. Part of the home Matter migration. |
| **Backup** | Shelly native | `switch.sliding_roof` | Same relay over local HTTP RPC. Survives Matter fabric loss. |

The package's scripts and observer drive **`switch.hot_tub_sliding_roof`**
directly (14 references). The user-facing cover is **`cover.hot_tub_sliding_roof`**
— the modern `template:` cover, `unique_id: terrace_roof`, renamed in the entity
registry from `cover.terrace_roof` (the rename persists across reloads because
`unique_id` is stable). The two `switch_as_x` "Switch as cover" helpers that
previously squatted the `sliding_roof` / `hot_tub_sliding_roof` names were deleted
(via `DELETE /api/config/config_entries/entry/<id>`). **Internal** helper / script
/ automation / timer entity_ids keep the legacy `terrace_roof_*` prefix — they're
invisible plumbing, and renaming them would orphan registry entries for no gain.

> **Do not use `switch_as_x` "Switch as cover" helpers for this roof.** They
> produce a dumb on/off cover with no position, no stop, and no state machine —
> and they're actively wrong for a single-button momentary motor (their "close"
> sends `turn_off`, which the motor ignores). If `cover.hot_tub_sliding_roof` or
> `cover.sliding_roof` ever show up as platform `switch_as_x` (Settings → Devices
> & Services → Helpers), delete them; the real cover is the `template:` one above.

**Failover to the Shelly native integration** (e.g. after a Matter fabric loss —
the failure mode that originally took this roof offline; see
[matter-server.md](matter-server.md#fabric-loss-on-emptydir)): repoint the
package's `switch.hot_tub_sliding_roof` references to `switch.sliding_roof` (one
`sed`), or rename the native entity. Native is arguably more robust (no fabric to
lose, and it exposes `event.sliding_roof_input` for true manual-press observation
after the Phase-2 rewire); Matter is primary here as a deliberate test of the
platform.

## Motor state machine

The motor's behavior on each press depends on what it's currently doing:

| Current state | Press effect |
|---|---|
| `closed` | Start opening |
| `opening` | **Stop** (→ `stopped_was_opening`) |
| `stopped_was_opening` | Start closing (reverses) |
| `closing` | **Stop** (→ `stopped_was_closing`) |
| `stopped_was_closing` | Start opening (reverses) |
| `open` | Start closing |

> **Motor swap (2026-05).** The original motor had no native stop while closing — a press during close *flipped it to opening*. The replacement motor is **symmetric**: a press while moving stops it in either direction, and the next press reverses. The package's observer and scripts were rewritten for this; the `stopped_was_closing` state and the single-press stop-while-closing are new. If you ever revert to a flip-on-close motor, restore the old `closing → opening` branch in the observer and the 2-press stop-while-closing in `terrace_roof_stop`.

## Design

**Shelly fires its own relay on every press.** With the input set to Activation Switch mode (or equivalent — see Shelly settings below) and 1 s auto-off, every rising edge on the SW input closes the relay for 1 s. This drives the motor identically whether the press came from the wall button or from HA — and means the roof keeps working even when HA is down.

**HA observes** `switch.terrace_roof` rising edges and advances a single state machine. There is one observer automation that handles both HA-initiated and manual presses; the `open_cover`/`close_cover`/`stop_cover` scripts only decide *how many* presses to fire to reach a goal. This avoids the dual-source-of-truth bug where HA's scripts and a "physical button observer" would each try to update state and step on each other.

**Position is dead-reckoned** from the timer. At ~7 %/s (100 % over 14 s), an automation increments or decrements the position helper every second while moving, and snaps to 0 or 100 when the timer fires.

## Why not the obvious alternatives

- **TrueCharts cover_time_based / Sese-Schneider integration**: Both require separate open and close switches. The single-toggle motor is fundamentally incompatible.
- **Shelly Plus 2PM in cover mode**: Two-relay roller mode is for motors with two distinct power lines (one for up, one for down). Our motor takes a single momentary signal, so the second relay would do nothing.
- **HA's "Switch as cover" helper** (`switch_as_x`): Provides only on/off, no position, no time tracking, no state machine. Useful for true on/off motors but not for this case.
- **Polling / state inference from the motor**: There's no telemetry channel. The Shelly's relay state is all we get.

## Wiring

### Current (parallel)

The Shelly's relay is wired in parallel with the existing wall button across the motor's two 25 V command terminals. Either device can independently short the pair to fire the motor. **The Shelly cannot tell when the wall button is pressed manually** — pressing the button bypasses the Shelly entirely.

```
Motor command terminals (25 V signal pair)
   ┌────── Shelly relay (O ↔ L) ──────┐
   │                                  │
   └────── Wall button ───────────────┘
```

### Target (Path 1 — button on Shelly SW)

Repurposes the wall button as a 120 V mains-pilot button that signals the Shelly. The Shelly's relay remains the only thing that closes the motor's 25 V circuit. Tracked in [issue #68 phase 2](https://github.com/example/homelab/issues/68).

```
Motor command terminals
   ┌────── Shelly relay (O ↔ L) ──────┐
   │                                  │
   (button removed from this side)

120 V L ─── Wall button ──── Shelly SW
```

**Pre-rewire safety check** (multimeter, breaker on, button not pressed):

| Probe | Expected | Action if not |
|---|---|---|
| Either button terminal vs mains L | ~0 V | Stop — go to Path 2 (interposing relay) |
| Either button terminal vs mains N | ~0 V | Stop — go to Path 2 |
| Across the two button terminals | ~25 V (drops to ~0 on press) | Confirms it's a low-voltage signal pair |

The first two checks confirm the motor's 25 V circuit is floating relative to mains, which is what allows the Shelly to bridge it with a dry contact. If either reads real voltage, the controller's signal circuit is referenced to mains and a direct splice will short something — switch to Path 2 (interposing relay or Shelly i4 DC).

## Shelly settings

After Path 1 rewiring, configure the Shelly via the app:

| Setting | Value | Why |
|---|---|---|
| Input mode | Activation Switch / Button → single press → Activate | Rising edge on SW fires the relay locally; auto-off resets it. Works without HA. |
| Input type | Button (momentary) | Each press is a single edge, not a latching state. |
| Input voltage | AC | SW now sees 120 V mains. |
| Auto-off | 1 s | Long enough for the motor to register the press; short enough that consecutive presses don't run together. |

**Do not** keep "Detached" mode after rewiring — Detached intentionally decouples SW from the relay, which would defeat the "works without HA" property.

## HA package contents

Located in `argocd/home-assistant/home-assistant/values/microk8s.yaml` under `configmap.wyze-automations.data.terrace_roof.yaml`. Mounted at `/config/packages/terrace_roof.yaml` and loaded via `homeassistant.packages: !include_dir_named packages` in `configuration.yaml`.

| Component | Entity | Purpose |
|---|---|---|
| `input_number` | `terrace_roof_position` | 0–100 dead-reckoned position |
| `input_number` | `terrace_roof_target` | Target % a `set_cover_position` seek is heading to (only meaningful while seeking) |
| `input_select` | `terrace_roof_state` | `closed` / `opening` / `stopped_was_opening` / `open` / `closing` / `stopped_was_closing` |
| `input_boolean` | `terrace_roof_seeking` | On while `set_cover_position` is driving to a target (arms the stop-at-target automation). `initial: off` — transient, a restart aborts the seek |
| `timer` | `terrace_roof_travel` | 26 s default timer (per-move duration set explicitly: open `(100−pos)×0.243`, close `pos×0.255`); `restore: true` survives restarts |
| `script` | `terrace_roof_open` / `_close` / `_stop` | Decide how many presses to fire (0–3). Stop is 1 press in either direction; resuming after a stop reverses, so "open from stopped-while-opening" cycles close→stop→open (3 presses). Each cancels an in-flight seek first. |
| `script` | `terrace_roof_set_position` | Drive to a target %: start opening/closing the right way, then arm the seek. `target ≥ 100`/`≤ 0` = full open/close; within ±3% = no-op. |
| `automation` | `terrace_roof_advance_state` | The observer — fires on every `switch.hot_tub_sliding_roof` off→on, advances state (6 branches) |
| `automation` | `terrace_roof_tick_position` | 1 Hz tick while moving, ±4 %/s |
| `automation` | `terrace_roof_finalize_on_timer` | On timer end, snaps state to `open`/`closed` and position to 100/0 |
| `automation` | `terrace_roof_stop_at_target` | While seeking, stops the roof when position reaches the target (±1 tick ≈ ±4%) |
| `template` → `cover` | `cover.hot_tub_sliding_roof` | **Modern** `template:` cover (legacy `platform: template` removed in HA 2026.6); open/close/stop **and `set_cover_position`** (drag-to-%) |

## Operations

### Testing checklist

After deploy, with manual button still wired in parallel (pre-rewire):

1. From `closed`, hit Open in HA → roof opens, position ticks 0 → 100, ends at `open`.
2. Mid-open, hit Stop → motor stops, state becomes `stopped_was_opening`, position freezes.
3. From `stopped_was_opening`, hit Open → 2 presses (closes briefly, then flips to opening), state returns to `opening`.
4. From `open`, hit Close → roof closes, state ends at `closed` with position 0.

If any of these misbehave, the most likely cause is the motor's actual cycle differing from the table. Adjust `terrace_roof_advance_state` in the package YAML and re-deploy.

### Recalibration

Position drifts whenever:
- HA was down during a manual press (Phase 1).
- The motor takes slightly longer or shorter than 14 s in practice.
- A press is missed (Shelly auto-off timing, network blip, etc.).

**Manual recalibration**: do one full open or full close from HA. The timer will fire `terrace_roof_finalize_on_timer`, which snaps state and position to truth.

**Automatic recalibration** (Phase 3): two Zigbee reed sensors mounted at the rail's extreme positions trigger calibration automations on every full open or close. See issue #68 phase 3.

### Set position (drag-to-%)

The cover supports `set_cover_position`, so the dashboard slider (and
`cover.set_cover_position`) can send the roof to a specific opening. Because a
single-button motor has no native "go to %", it works by **seeking**:

1. `script.terrace_roof_set_position` starts the roof moving the correct
   direction (open if target > current, close if target < current) and sets
   `input_number.terrace_roof_target` + turns on `input_boolean.terrace_roof_seeking`.
2. The `terrace_roof_stop_at_target` automation watches the dead-reckoned
   position each tick and fires `script.terrace_roof_stop` once it reaches the
   target, then clears the seeking flag.

Notes:
- **Accuracy is ±1 tick (~±4%)** — the position ticks in 4% steps, so it stops at
  the first tick at/past the target. Fine for a glass roof; not millimetre-precise.
- `target ≥ 100` / `≤ 0` = full open/close (runs to the limit, no seek). Within
  ±3% of current = no-op.
- A manual open/close/stop **cancels** an in-flight seek (each script clears the
  seeking flag first), so you can always override.
- Like all position here, it's dead-reckoned — if it drifts, recalibrate with a
  full open/close.

### Troubleshooting

**Roof doesn't move when HA fires open/close.**
- Verify `switch.terrace_roof` actually toggled in Developer Tools → States.
- If the entity shows as `unavailable` in the dashboard, the Matter fabric was lost — see [Matter Server: Fabric loss on emptyDir](matter-server.md#fabric-loss-on-emptydir) for recovery without a factory reset.
- Verify Shelly's app shows the relay state changing (or its switch-state log).
- Confirm wiring across motor command terminals is intact.

**HA state and reality are out of sync.**
- Almost certainly a missed press or a manual press during HA downtime (in the
  current parallel wiring HA can't see the physical wall button — Phase 1).
- Fix manually via Developer Tools → Actions: set `input_select.terrace_roof_state`
  (e.g. `open`) and `input_number.terrace_roof_position` (e.g. `100`). The cover
  reads both. Don't use Developer Tools → States "Set state" — that's a temporary
  override that gets overwritten.
- Or recalibrate by doing a full open or close from HA (the timer finalizes to truth).

**State survives restarts.** The `input_number` / `input_select` have **no
`initial:`**, so they restore their last value across HA restarts and config-change
pod rolls. (They previously had `initial: 0` / `initial: closed`, which silently
reset the roof to "closed" on every restart — removed 2026-05.) A manually-set
`open`/`100` now persists; you only re-set it if a press is genuinely missed.

## Phase status

See [issue #68](https://github.com/example/homelab/issues/68) for the full task list.

| Phase | Status | Notes |
|---|---|---|
| 1. Software package | ✅ Deployed | Commits `6d56d84` (initial), `f0e4c13` (Helm tpl escape fix) |
| 2. Hardware rewiring (button → Shelly SW) | ⏳ Pending | Multimeter sanity check first; then disconnect button from motor, run new mains pilot wires, change Shelly to Activation Switch mode |
| 2-alt. Interposing relay | Conditional | Only if Phase 2 isolation check fails |
| 3. Endpoint sensors | ⏳ Pending | Two Zigbee reed sensors + coordinator. Calibration automations are TODO-stubbed in the package |
| 4. Motion sensing (CT clamp) | Optional | Catches mid-travel desync; not required |
| 5. Docs | ✅ This document | Plus link in CLAUDE.md |

## node1 network configuration

Used by the planned migration to `tuya-local` ([#587](https://github.com/example/homelab/issues/587)). The motor is on Google WiFi **Guest** (`198.18.0.0/24`), and Google WiFi enforces client isolation between Guest and the primary networks at the AP, so the only path from node1 into `198.18.0/24` is for node1 itself to be a Guest-network client.

Solution: a dedicated USB WiFi dongle (**TP-Link Archer T2U Nano**, RTL8821AU, USB `2357:011f`) joined to Guest, with `dhcp4-overrides.use-routes: false` so it never becomes a default route, and `use-dns: false` so it never injects Guest DNS into the node resolver. Calico's `natOutgoing` SNATs pod traffic to the dongle's Guest IP automatically, and `rp_filter=2` (already host-wide) lets asymmetric replies flow back.

### Driver (DKMS, out of tree)

The Ubuntu `rtl8812au-dkms` package source is from 2014 and crashes in `wiphy_register` on kernel 6.8 when fed this device's IDs. Use the aircrack-ng upstream master, which lists `2357:011f` and builds cleanly:

```bash
sudo apt install -y dkms build-essential bc git
git clone --depth 1 https://github.com/aircrack-ng/rtl8812au.git /tmp/rtl8812au
VERSION=5.6.4.2~20230501  # matches dkms.conf PACKAGE_VERSION
sudo rm -rf "/usr/src/realtek-rtl88xxau-$VERSION"
sudo cp -r /tmp/rtl8812au "/usr/src/realtek-rtl88xxau-$VERSION"
sudo dkms add    -m realtek-rtl88xxau -v "$VERSION"
sudo dkms build  -m realtek-rtl88xxau -v "$VERSION"
sudo dkms install -m realtek-rtl88xxau -v "$VERSION"
sudo modprobe 88XXau
```

Verify a `wlx<MAC>` interface appears bound to `rtl88XXau`:

```bash
ip -br link | grep wlx
readlink "/sys/class/net/wlx<MAC>/device/driver"   # → .../drivers/rtl88XXau
```

### Netplan stanza

The Guest interface lives in `/etc/netplan/network.yaml` (`0600 root:root`), alongside the existing <primary-ssid> (primary) WiFi. systemd-networkd's wifi backend requires a literal interface name, so we do **not** use `match:` + `set-name:` — we configure under the kernel's predictable `wlx<MAC>` name (stable across reboots).

```yaml
wifis:
  wlp6s0:
    dhcp4: true
    accept-ra: false      # see heads-up below
    access-points:
      "<primary-ssid>": { auth: { key-management: psk, password: "<primary>" } }

  # TP-Link Archer T2U Nano (RTL8821AU, USB 2357:011f). Guest-only client.
  wlx<MAC>:
    dhcp4: true
    accept-ra: false
    dhcp4-overrides:
      use-routes: false   # never install Guest's default route
      use-dns: false      # never push Guest DNS into the resolver
      route-metric: 800   # belt-and-suspenders fallback
    optional: true        # boot does not block waiting for this WiFi
    access-points:
      "Guest": { auth: { key-management: psk, password: "<guest-psk>" } }
```

Apply with `sudo netplan generate && sudo netplan try` (then `apply`).

> **Heads-up: `netplan apply` on this host used to cold-restart every pod.** The stop/start of `snap.microk8s.daemon-kubelite` seen during the initial rollout was not a `network-online.target` race — it was `snap.microk8s.daemon-apiserver-kicker` reacting to the host IP list changing (it regenerates the apiserver cert SANs from `hostname -I` and force-kills every container when they differ). Google WiFi also advertises IPv6 ULA prefixes on both SSIDs, and their SLAAC addresses coming and going fired the same path 18 times in 30 days. Both `accept-ra: false` lines above and the `no-cert-reissue` lock on the host are the fix; see [incident-2026-10-10-apiserver-kicker-ipv6-flap.md](../operations/incident-2026-10-10-apiserver-kicker-ipv6-flap.md). Confirm the lock exists before any `netplan apply`: `ls /var/snap/microk8s/current/var/lock/no-cert-reissue`.

### Verification

```bash
# Host: motor responds via the dongle path, ARP is the real device MAC.
sudo nmap -Pn -sS -p 6668 --host-timeout 20s -e wlx<MAC> 198.18.0.20
# → 6668/tcp open

# Pod: the gating check for #587. Calico SNAT does the rest.
kubectl run -n home-assistant netshoot-tuya --rm -i --restart=Never \
  --image=nicolaka/netshoot:v0.13 --command -- \
  nc -zv -w 5 198.18.0.20 6668
# → succeeded
```

`tcpdump -nni wlx<MAC> 'host 198.18.0.20'` during the pod test shows the SYN sourced from the dongle's Guest IP (e.g. `198.18.0.149`) and SYN-ACK returning from the motor.

## Gotchas

### TrueCharts configmap data is run through Helm `tpl`

The TrueCharts common chart's configmap class calls `tpl` on every value, which evaluates the value as a Helm template. Any `{{ ... }}` in the value is interpreted as Go template syntax, not literal text — and HA Jinja templates use `{{ ... }}` extensively.

**Symptom:** ArgoCD sync fails with `function "states" not defined` (or similar) coming from `error calling tpl: cannot parse template ...`.

**Fix:** escape every `{{` in the embedded YAML with Helm's backtick raw-string trick:

```
{{ states('foo') }}    →    {{`{{`}} states('foo') }}
```

The `}}` doesn't need escaping — orphan `}}` is literal text in Helm. After Helm renders, the configmap key contains the original `{{ states('foo') }}` for HA to consume.

This applies to **any** HA package YAML embedded in TrueCharts configmap values, not just this one.

### `cover.shelly_1_mini_gen4` `switch_as_x` helper

Before deploying this package the first time, **delete** any "Change device type of a switch" / "Switch as cover" helper that wraps `switch.terrace_roof` (visible in Settings → Devices & Services → Helpers). Two covers wrapping the same switch will fight, and the helper has no concept of position or state machine.

### Single observer for HA + manual presses

The `terrace_roof_advance_state` automation triggers on `switch.terrace_roof` going `off → on`. Both HA-initiated `switch.turn_on` calls and Shelly-local relay activations (after Phase 2 rewire) flip the entity, so both source paths drive the same state machine. Don't add per-source state-update logic — it'll race with the observer.

### Modern `template:` cover (not legacy `platform: template`)

HA removes the legacy `cover: - platform: template` syntax in **2026.6**. This
package uses the modern `template:` integration instead (`template: - cover:`,
with `state:`/`position:` and `action:`-style `open_cover`/`close_cover`/`stop_cover`).
Keep it that way. Notes:

- The package may hold only **one** `template:` key (it's a YAML map key). HA
  merges `template:` lists across *packages* and `configuration.yaml`, so adding
  more template entities elsewhere is fine — just not a second `template:` in
  this file.
- `unique_id: terrace_roof` makes `cover.terrace_roof` registry-tracked
  (renameable in the UI); the `name: Terrace Roof` slug fixes the entity id as
  `cover.terrace_roof`. The legacy version had no `unique_id`, so it never
  appeared in the entity registry.
