# Zigbee pool-table button → Hue lamp

**Status (2026-10-14): done, in service.** A **SMLIGHT SLZB-06 (CC2652P, "No
PoE")** runs in Wi-Fi mode at `198.51.100.224`, driven by **HA's native ZHA
integration** (no Zigbee2MQTT pod) on **channel 15**. One Tuya `TS0041`
(`_TZ3000_yj6k7vfo`) is paired as *Pool table button* and the
`Pool table button` automation drives the lamp. Of the three buttons tried,
the first never joined anything (DOA), the second joined but ZHA never
credited it with a frame (see *As built*), the third worked first time.

Both open items from 2026-10-13 are closed:

- **Child aging** — not reproduced. Button 3 has worked across a 16 h span
  (through 2026-10-14) with no self-rejoin. The one observation
  stays recorded below in case it returns.
- **Wi-Fi link hang** — happened for real overnight (3 h of dead button, see
  *Link hang, 2026-10-14*) and is now self-healed by the
  `ZHA coordinator link watchdog` automation.

Residual, accepted: link quality at the final placement is **LQI ~50** (0–255).
Housekeeping: button 2 (`0x73B5` — the one that joined but stayed invisible to
ZHA, *not* the DOA button 1, which never transmitted at all) was deleted from
HA but still tries to rejoin; last heard 2026-10-14. Pull its cell.

Expect `sensor.pool_table_button_battery` to read `unavailable` most of the
day: ZHA flags a battery device after **6 h** without a frame, and a sleepy
Tuya button only transmits when pressed (a press, then `unavailable` about 6 h later).
Presses still work in that state and the next one restores it. Raise
*Consider unavailable after* on the ZHA device page if the flapping is
annoying.

Accepted risk (owner decision, 2026-10-13): the SLZB-06 web-UI / SMLIGHT
integration password was echoed into a Claude Code transcript while reading
HA's config-entry store; the owner chose not to rotate it. The UI is
LAN-only (`198.51.100.224`, no Ingress) and the credential controls only the
coordinator's admin page.

## Goal

A single Zigbee button next to the pool table:

| Press | Action on `light.living_room_pool_table_lamp` |
|---|---|
| single | on, 100 %, cold white (6500 K) |
| double | on, 30 %, warm white (2700 K) |
| hold (~3 s, until the LED acknowledges) | off |

## Hardware facts

### The lamp

- `light.living_room_pool_table_lamp` — Signify **Hue color lamp**, paired
  to the **Hue Bridge**, exposed in HA by the `hue` integration.
- Supports `color_temp` 2000–6535 K and `xy`. Hue zone `Pool zone` exists but
  is not needed (see
  [home-assistant-conventions.md](home-assistant-conventions.md#hue-rooms-are-usually-not-useful-here--disable-them)).
- One `light.turn_on` with `brightness_pct: 100, color_temp_kelvin: 4000`
  does the "bright white" part.

### The button

- AliExpress item `1005005394532393`, seller SKU "22WZ" (not a Zigbee model
  id). Round, Ø50 × 14 mm, CR2032, single red LED.
- Manual: *"ZigBee gateway needs to be added before adding devices"*;
  single click = scene 1, double click = scene 2, hold = third action;
  **hold 10 s → fast red blink = pairing mode**.
- Confirmed at pairing: Tuya **`TS0041`**, manufacturer `_TZ3000_yj6k7vfo`.
  ZHA matches `zhaquirks.tuya.ts0041.TuyaSmartRemote0041TOPlusA`, which
  exposes device triggers `remote_button_short_press` /
  `remote_button_double_press` / `remote_button_long_press` on `button_1`.
  Single/double are decided on release; hold fires while held once the
  firmware's threshold passes. **Holding ≥10 s factory-resets it.**
- The listing's "Wi-Fi" / "5V/2A" copy is auto-generated filler. The
  device is battery Zigbee only.

### Zigbee radios already in the house (2026-09-17 inventory)

| Radio | Can host this button? | Why |
|---|---|---|
| Hue Bridge | **No** | Only pairs Hue / Friends-of-Hue switches; refuses Tuya. |
| Aeotec SmartThings V3 hub (`smartthings` integration) | **Tried, failed** | See below. Had never had a Zigbee device paired. |
| Tuya Zigbee gateway | **Not owned** | All 14 Tuya devices in HA are Wi-Fi. A gateway would route presses via Tuya cloud; HA's `tuya` integration handles wireless scene switches unreliably. Rejected. |
| HA ZHA / Zigbee2MQTT | **Not deployed** | No coordinator attached to node1. This is the chosen path. |

## What was tried on the SmartThings hub (all failed, 2026-09-17)

Order of attempts, each followed by a fresh *Scan nearby* + 10 s hold within
1 m of the hub, tapping the button periodically to keep it awake:

1. Plain scan — nothing appeared, not even a generic "Thing".
2. Checked [my.smartthings.com/advanced](https://my.smartthings.com/advanced):
   **Zigbee channel 24** (fine; 25/26 are the Tuya-hostile ones), no new
   device.
3. Enrolled the hub in Mariano Colmenarejo's shared Edge channel
   (<https://api.smartthings.com/invitation-web/accept?id=6b68563b-1905-4654-8d2b-e677a2997424>,
   from the README of
   [Mariano-Github/Edge-Drivers-Beta](https://github.com/Mariano-Github/Edge-Drivers-Beta))
   and installed **Zigbee Button Mc** and **Zigbee Thing Mc** (catch-all).
   Still nothing.
4. Swapped in a fresh CR2032. Still nothing. (A blinking LED does *not*
   prove the cell can sustain a Zigbee TX burst, but a fresh cell removes
   that doubt.)

Conclusion: the join itself never completes, and SmartThings surfaces zero
diagnostics for a failed join. Either the hub's Zigbee radio is unproven /
unhappy with this device, or the button is DOA. Only a coordinator with
join logging (Zigbee2MQTT) can tell these apart. Stop spending time on
SmartThings.

## Decision: SLZB-06 in Wi-Fi mode + ZHA (not Zigbee2MQTT)

Constraint from the owner: **node1 and the network switches are far
from the pool table; the SmartThings hub is near it.** A USB stick on
node1 is therefore ruled out (a new Zigbee network has no routers —
Hue bulbs are on the Hue Bridge's PAN and will not relay). An Ethernet
coordinator has no drop nearby. The SLZB-06 family does Ethernet, USB **and
Wi-Fi**; in Wi-Fi mode it only needs a USB-C charger next to the lamp and
exposes the CC2652P as serial-over-TCP on `:6638`.

### Why ZHA and not a Zigbee2MQTT pod

The first draft of this plan deployed Zigbee2MQTT in-cluster. Dropped,
because for one `TS0041` ZHA does the whole job with zero new cluster
surface:

- **No new app / Ingress / PVC / NetworkPolicy.** ZHA runs inside the HA
  pod. The HA pod already has `eth1 = 198.51.100.240/24` (Multus ipvlan on
  `wlp6s0`, [`values/microk8s.yaml`](../../argocd/home-assistant/home-assistant/values/microk8s.yaml)
  lines 16–18), and the SLZB-06 in Wi-Fi mode lands on the same Google
  WiFi `/24` — L2-direct, no Calico path involved, no NAT via the ISP
  router.
- **No MQTT hop.** `TS0041` has a `zha-quirks` entry (`tuya.ts0041`); its
  presses surface as device triggers (*short press* / *double press*) in
  the automation editor.
- **Same diagnostic.** The "does it ever interview?" question that justified
  Z2M is answered just as well by ZHA's *Add device* log (and
  `logger: zigpy: debug` for the raw join).

What Z2M would still buy: a network map, OTA, faster support for odd Tuya
variants, config in a file that could live in git. Irrelevant for one
button. **Fallback rule:** if the button does not complete an interview on
ZHA either, deploy Z2M (plan preserved at the end of this doc) — the richer
join log is then worth the pod.

### What was bought

Prices checked 2026-09-17, Amazon US, delivered to a US address:

| Option | Price | Verdict |
|---|---|---|
| **[SMLIGHT SLZB-06 "No PoE"](https://www.amazon.com/dp/B0D6W46P7Z)** (CC2652P) | **$55.99** | **Bought 2026-10.** PoE is useless in Wi-Fi mode. |
| [SLZB-06U](https://www.amazon.com/dp/B0BL6DQSB3) | $72.99 | Same radio + PoE. Only if the cheaper one is out of stock. |
| [SONOFF ZBDongle-E](https://www.amazon.com/dp/B0FNLP58JS) | $36.99 | USB only → must sit on node1 → ruled out by placement. |

### Wi-Fi-mode caveats (accepted)

- Both ZHA and Zigbee2MQTT discourage Wi-Fi-attached coordinators
  (serial-over-TCP tolerates loss badly). Fine for a handful of devices; ZHA
  reconnects on drop. Give it a **DHCP reservation** and strong signal.
- It will join Google WiFi (`198.51.100.0/24`). HA reaches it through its
  Multus `eth1` (`198.51.100.240`), which rides node1's `wlp6s0` — **a
  NIC with a known firmware-hang history** —
  [incident-2026-10-07-wifi-nic-firmware-hang.md](../operations/incident-2026-10-07-wifi-nic-firmware-hang.md).
  A hang takes the button down together with HomeKit, Lutron and every
  other `198.51.100.x` integration, so it is not a new failure mode, just
  one more passenger. The `NodeWifiUplinkDown` alert covers it.
- Zigbee and 2.4 GHz Wi-Fi overlap: set the Zigbee **channel to 15 or 20**
  (between Wi-Fi 1/6/11; avoids 25/26).

## As built (2026-10-13)

### SLZB-06

- Bootstrapped over Ethernet (got `192.0.2.5` from the ISP router; the
  laptop on Google WiFi reaches `192.0.2.x` through the NAT, mDNS does
  not cross it, so find the lease rather than `slzb-06.local`). Then
  *Mode → Wi-Fi*, joined Google WiFi → **`198.51.100.224`**, MAC
  `<mac>`. Reserve that IP in Google Home. Ethernet mode drops
  as soon as Wi-Fi mode is saved.
- USB-C from the laptop is power only (the CP2102 serial is the Zigbee UART,
  not the config UI; a C-to-C cable carries no data per SMLIGHT). Ships in
  Ethernet mode and raises no Wi-Fi AP, so a cable is required once.
- The side button toggles the LEDs off (long press) — if all LEDs go dark
  while the unit still answers on `:80`/`:6638`, that is why; the web UI's
  *LEDs settings* page does not reflect it. Toggle *Disable all LEDs*
  on→save→off→save to resync.
- HA autodiscovered the box's admin side as the **SMLIGHT** integration
  (device renamed *Zigbee coordinator admin*). That is not ZHA.
- Reachability from the HA pod, which is L2-adjacent via `eth1`:

  ```bash
  kubectl exec -n home-assistant deploy/home-assistant -- nc -vz 198.51.100.224 6638
  ```

### ZHA

- Config entry: radio `znp`, path `socket://198.51.100.224:6638`, 115200.
- First *form network* attempt failed with ZNP's "too much RF interference";
  the retry formed on channel 25 (PAN `0x4560`), then the channel was changed
  to **15** in *ZHA → Configure → Network settings* before anything was
  paired. Reasons for not staying on 25: regulatory TX back-off on 25/26
  cripples battery Tuya devices (the SmartThings hub was on 24 and never got
  a join either), and the ESP32's own Wi-Fi sits centimetres from the Zigbee
  antenna.
- Pairing a sleepy Tuya button needs it **awake for the whole interview**:
  after the fast blink stops, tap once every ~2 s for ~45 s. Button 3's
  first attempt stalled at *Requesting Node Descriptor* ×5 because it slept;
  the second attempt with tapping completed in 50 s.
- **Button 2 failure mode, for the record:** it joined (`0x73B5`), its
  interview completed with `device_fully_initialized` emitted **twice**, and
  from then on every press reached `zigpy` (`TuyaSmartRemoteOnOffCluster:
  press_type`) but ZHA's device wrapper never saw it — `last_seen` stayed at
  the join time, no `zha_event`, automation never fired, and ZHA declared it
  `device_offline` at join + 16 min. The diagnostic that separates the two
  layers: `zha.zigbee.cluster_handlers … received 'press_type' command` and
  `[zha] Emitting event zha_event` appear per press on a healthy device
  (button 3) and were absent for button 2. Deleting it from HA and pairing a
  fresh unit was faster than root-causing; if it recurs, delete the device
  and re-pair rather than retrying *Reconfigure*.
- **Child aging, observed once:** button 2's frames stopped reaching the
  coordinator at join + 16 min (`NWK_NO_ROUTE` outbound, nothing inbound,
  red LED still lit on press) and it issued a fresh trust-center join on its
  own three minutes later. Sleepy end devices that never poll get aged out
  of a Z-Stack parent's child table; this network has no routers (Hue bulbs
  are on the Hue Bridge's PAN) so the coordinator is the only parent. Not
  yet seen on button 3: a press 22 min after its
  join went through (with a coordinator power-cycle 2 min before the press,
  so not a clean test; a press the next day settles it).
  The SLZB-06's core and CC2652P firmware were already current on
  2026-10-13, so a firmware update is not a remedy. If it recurs: add any
  mains-powered Zigbee router near the table (a Zigbee smart plug; the
  button re-parents to it and the coordinator's child table stops
  mattering), or write a custom quirk based on
  `TuyaSmartRemote0041PollControl` for `_TZ3000_yj6k7vfo` so the button
  polls periodically.
- ZHA's *Enable debug logging* toggle is timed and switches itself off; when
  tailing `kubectl logs` for frames and nothing appears, check for `DEBUG`
  lines before concluding the radio is silent. `POST
  /api/services/logger/set_level` with `{"zigpy.zcl":"debug","zha":"debug"}`
  re-enables it without the UI; set them back to `warning` afterwards.

### Automation

`Pool table button` (id `pool_table_button`), created via
`POST /api/config/automation/config/pool_table_button` with the
`home-assistant-prometheus-token` bearer and snapshotted in
[`automations/automations.yaml`](../../argocd/home-assistant/home-assistant/automations/automations.yaml):

```yaml
alias: Pool table button
mode: single
triggers:
  - {trigger: device, domain: zha, device_id: 66f0a364f4f4309a5d13e339be50a63f, type: remote_button_short_press,  subtype: button_1, id: single}
  - {trigger: device, domain: zha, device_id: 66f0a364f4f4309a5d13e339be50a63f, type: remote_button_double_press, subtype: button_1, id: double}
  - {trigger: device, domain: zha, device_id: 66f0a364f4f4309a5d13e339be50a63f, type: remote_button_long_press,   subtype: button_1, id: hold}
actions:
  - choose:
      - conditions: [{condition: trigger, id: single}]
        sequence: [{action: light.turn_on,  target: {entity_id: light.living_room_pool_table_lamp}, data: {brightness_pct: 100, color_temp_kelvin: 6500}}]
      - conditions: [{condition: trigger, id: double}]
        sequence: [{action: light.turn_on,  target: {entity_id: light.living_room_pool_table_lamp}, data: {brightness_pct: 30,  color_temp_kelvin: 2700}}]
      - conditions: [{condition: trigger, id: hold}]
        sequence: [{action: light.turn_off, target: {entity_id: light.living_room_pool_table_lamp}}]
```

The `device_id` is the HA device-registry id of the button. Re-pairing the
*same* button keeps it (same IEEE); pairing a *different* button needs all
three triggers updated, otherwise the automation loads as `unavailable`.

After moving both to their final spots the button reports at
**LQI 50–53** (0–255; >100 comfortable, <40 is where presses start dropping).
Works, little margin: keep the SLZB-06 antenna vertical and off metal, the
button off the slate. If presses go missing, a Zigbee smart plug midway
fixes range and child-aging at once. Unplugging the coordinator costs
~100 s of dead button (ZHA watchdog → reconnect), not a re-pair.

Verified 2026-10-13 by subscribing to `zha_event`,
`automation_triggered` and the lamp's state over the HA websocket: single →
`brightness 255 / 6535 K`, double → `brightness 76 / 2702 K`, automation run
on every press. Hold was not exercised in that window. Expect ~300–500 ms on
*single* — the button waits to rule out a double.

## Link hang, 2026-10-14 (and the watchdog that now fixes it)

The night after it went live the button was dead for three hours, and
nothing in the stack said so.

| Time (W = Wi-Fi blip) | Event |
|---|---|
| W −3.5 h | last frame from the button |
| W+0 | several `198.51.100.x` devices time out at once (tplink too) — a Google WiFi blip |
| W+9 s | `WARNING [zigpy.application] Watchdog failure` — `SYS.Ping` to the coordinator timed out |
| W+19 min | coordinator's last successful contact; the ZNP session then hung **silently** |
| ~W+3 h | reported broken; ZHA still reported `loaded`, `nc … 6638` still open |
| 2 min later | `POST /api/config/config_entries/entry/<id>/reload` → link restored |
| next day | normal press, lamp responds — button itself was never at fault |

**Why nothing caught it.** ZHA talks ZNP over a TCP socket. When Wi-Fi
hiccups the ESP32 drops its side, but HA's socket stays `ESTABLISHED` —
nothing is written, so nothing errors. Every surface reads healthy:
`nc -z … 6638` succeeds (the ESP32 accepts *new* sockets, which says nothing
about the old one), the config entry stays `loaded` (set up once, never
re-checked), and the ZHA device list shows the coordinator `available: true`.
The only component that actually probes is zigpy's 30 s `SYS.Ping` watchdog.

**Diagnostic caveat found while writing this up:** a stale coordinator
`last_seen` is **not** proof of a hang. It advances on *received frames*, not
on watchdog pings, so on an idle network it can legitimately sit hours
behind. On 2026-10-14 it read 90 minutes behind and the link was fine — a
`zha.permit` call round-tripped in 0.1 s and advanced it immediately. Probe
with a radio round-trip (`POST /api/services/zha/permit {"duration":5}`)
before concluding anything.

**The fix** is the `ZHA coordinator link watchdog` automation (full
description in
[`automations/README.md`](../../argocd/home-assistant/home-assistant/automations/README.md)):
trigger on the `system_log_event` carrying zigpy's `Watchdog failure`, wait
60 s so zigpy's own reconnect gets its chance, then
`homeassistant.reload_config_entry` on the ZHA entry and raise a
notification. `mode: single` + a trailing 10-minute delay caps it at one
reload per 10 min.

Verified 2026-10-14 by firing a synthetic `system_log_event` with
the real payload shape (`name: zigpy.application`, `message:
["Watchdog failure"]`): the automation triggered immediately, reloaded the
entry about two minutes later, the coordinator's `last_seen` jumped to match, and the
`zha_watchdog_reload` notification appeared. The real trigger path — zigpy
emitting the warning during an actual outage — is evidenced by the W+9 s
log line but has not been observed end-to-end in one incident.

Limits, stated plainly: this is reactive (≈90–100 s of dead button per
incident, versus an indefinite hang), it only catches hangs that trip the
watchdog, and it treats the symptom. The cause is the Wi-Fi hop — Ethernet
to the coordinator removes the class entirely, and is the right fix if a
drop ever reaches its final location.

## Fallback: Zigbee2MQTT pod (not needed; kept in case ZHA ever has to go)

New app dir `argocd/home-assistant/zigbee2mqtt/`: `app.yaml` +
`values/microk8s.yaml`; `serial.port: tcp://<ip>:6638`,
`serial.adapter: zstack`, `advanced.channel: 15`, `homeassistant: true`,
`mqtt.server: mqtt://mosquitto.home-assistant:1883` (anonymous — see
[mosquitto.md](mosquitto.md)); PVC on `nfs` (storage rule #10); Ingress with
both `zigbee2mqtt.example.home` and `zigbee2mqtt.example.com`;
NetworkPolicy egress to Mosquitto `1883/tcp`, coordinator `6638/tcp`, DNS,
ingress from ingress-nginx — the Z2M pod has **no** `eth1`, so the
`198.51.100.0/24` destination goes through Calico and the ISP NAT; check
the deny exceptions. Label the PR `needs-deep-review`. Remove the ZHA
integration first: two coordinators' worth of config on one radio is not a
thing. Automation then triggers on MQTT topic
`zigbee2mqtt/pool_table_button/action` with payload `single` / `double`.

## Related

- [home-assistant-scenes.md](home-assistant-scenes.md) — the lamp's scene memberships.
- [home-assistant-terrace-roof.md](home-assistant-terrace-roof.md) — the
  planned Zigbee reed sensors (`TODO(issue-68 phase 3)`) will ride the same
  coordinator.
- [mosquitto.md](mosquitto.md), [network-topology.md](../infrastructure/network-topology.md).
