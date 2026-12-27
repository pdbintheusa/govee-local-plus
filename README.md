# Govee Local Plus

A Home Assistant integration for Govee lights over the LAN API, with the control
the built-in integration doesn't offer: segments, per-pod colors, Govee's scenes,
live effects and color palettes. Everything is local; no Govee account or cloud.

Made for and measured on the **H707C Permanent Outdoor Lights Prism** (the H707A
and H707B are the same lights in shorter kits). Other Govee models get on/off,
brightness, color and white until a profile is added in `models.py`.

Not affiliated with Govee.

## What you get

- **The whole run as one light**: on/off, brightness, RGB, white (2000–9000 K),
  and an effect list with 9 live effects and the 110 H707C scenes
- **Segment lights** (optional): one light entity per segment of 3 pods
- **Palette select**: re-colors the running scene or live effect, keeping its motion.
  Ten built in; save your own with `save_palette`
- **Live effect speed**: a slider for the live effects
- **Actions**: `set_segments`, `set_pixels`, `set_pattern`, `play_live_effect`,
  `play_scene`, `save_palette`, `delete_palette`, and `send_raw` for protocol experiments

The light is followed by its Govee device ID, so it keeps working when its IP
address changes. A DHCP reservation is still recommended: after a change, finding
the light again takes from one to about five minutes.

## Install

1. In the Govee Home app, turn on **LAN Control** for the light.
2. In HACS, add this repository as a custom repository of type **Integration**,
   install **Govee Local Plus**, and restart Home Assistant.
3. Remove the built-in **Govee lights local** integration and stop govee2mqtt if
   you run it. They use the same UDP port (4002), and only one program can read
   the lights' state.
4. Add **Govee Local Plus** under Settings → Devices & services. The address is
   filled in when a light is found; then give the number of pods plugged in.

The pod count can be changed later under **Configure**; segment entities are
added or removed to match.

## How it works

Govee documents `turn`, `brightness`, `colorwc`, `devStatus` and `scan`. Scenes,
segments and stored pictures use the undocumented `ptReal` command, and live
effects stream frames with `razer`, both worked out by the Govee community on
sibling models. `protocol.py` holds the encoders, with no I/O.

Controllers miss many packets, so documented commands are repeated until the
light reports the new state, and undocumented ones are sent three times.

## Tests

The protocol, scene and effect code runs without Home Assistant:

```
python3 tests/check.py custom_components/govee_local_plus
python3 tests/sim.py custom_components/govee_local_plus
```

`sim.py` runs a simulated light that changes IP address.

## Releases

Bump `version` in `custom_components/govee_local_plus/manifest.json`, commit, and
push a tag `v<version>`. The release workflow checks that the two match and
publishes a GitHub release, which HACS offers as an update.
