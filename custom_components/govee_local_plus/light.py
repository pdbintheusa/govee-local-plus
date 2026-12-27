"""The whole run as one light, and optionally one light per segment."""

from __future__ import annotations

from collections.abc import Sequence
import contextlib
from typing import Any

import voluptuous as vol

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_EFFECT,
    ATTR_RGB_COLOR,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv, entity_platform, entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.restore_state import RestoreEntity

from . import GoveeConfigEntry, protocol
from .const import CONF_SEGMENT_ENTITIES, CONF_SKU, DOMAIN
from .effects import EFFECTS
from .hub import GoveeDevice

PARALLEL_UPDATES = 0
EFFECT_OFF = "off"
LIVE = "Live: "

RGB_LIST = vol.All(cv.ensure_list, [vol.All(vol.ExactSequence((cv.byte,) * 3), vol.Coerce(tuple))])
UNIT = vol.In(["pod", "beam"])
METHOD = vol.In(["picture", "stream"])
SPEED = vol.All(vol.Coerce(int), vol.Range(min=0, max=100))


def device_info(entry: GoveeConfigEntry) -> DeviceInfo:
    """Describe the controller."""
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name=entry.title,
        manufacturer="Govee",
        model=entry.data.get(CONF_SKU),
    )


async def async_setup_entry(hass: HomeAssistant, entry: GoveeConfigEntry, async_add_entities) -> None:
    """Add the lights and the actions."""
    device = entry.runtime_data.device
    entities: list[LightEntity] = [GoveeLight(entry)]
    if {**entry.data, **entry.options}.get(CONF_SEGMENT_ENTITIES):
        entities += [GoveeSegment(entry, device, i) for i in range(device.segments)]
    _remove_old_segments(hass, entry, {e.unique_id for e in entities})
    async_add_entities(entities)

    platform = entity_platform.async_get_current_platform()
    platform.async_register_entity_service(
        "set_segments",
        {
            vol.Required("segments"): cv.string,
            vol.Exclusive("rgb_color", "color"): vol.All(
                vol.ExactSequence((cv.byte,) * 3), vol.Coerce(tuple)
            ),
            vol.Exclusive("color_temp_kelvin", "color"): vol.All(
                vol.Coerce(int), vol.Range(min=2000, max=9000)
            ),
            vol.Optional("brightness_pct"): SPEED,
        },
        "async_set_segments",
    )
    platform.async_register_entity_service(
        "set_pixels",
        {
            vol.Required("pixels"): cv.string,
            vol.Optional("unit", default="pod"): UNIT,
            vol.Optional("speed", default=0): SPEED,
            vol.Optional("method", default="picture"): METHOD,
        },
        "async_set_pixels",
    )
    platform.async_register_entity_service(
        "set_pattern",
        {
            vol.Required("colors"): RGB_LIST,
            vol.Optional("width", default=1): cv.positive_int,
            vol.Optional("unit", default="pod"): UNIT,
            vol.Optional("speed", default=0): SPEED,
            vol.Optional("method", default="picture"): METHOD,
        },
        "async_set_pattern",
    )
    platform.async_register_entity_service(
        "play_live_effect",
        {
            vol.Required("effect"): vol.In(list(EFFECTS)),
            vol.Optional("colors"): RGB_LIST,
            vol.Optional("speed"): vol.All(vol.Coerce(float), vol.Range(min=0.1, max=5)),
        },
        "async_play_live_effect",
    )
    platform.async_register_entity_service(
        "play_scene",
        {vol.Required("scene"): cv.string, vol.Optional("colors"): RGB_LIST},
        "async_play_scene",
    )
    platform.async_register_entity_service(
        "send_raw", {vol.Required("frames"): vol.All(cv.ensure_list, [cv.string])}, "async_send_raw"
    )


def _remove_old_segments(hass: HomeAssistant, entry: GoveeConfigEntry, keep: set) -> None:
    """Drop segment entities left over from a longer run, or from turning them off."""
    registry = er.async_get(hass)
    prefix = f"{entry.entry_id}_segment_"
    for old in er.async_entries_for_config_entry(registry, entry.entry_id):
        if old.domain == "light" and old.unique_id.startswith(prefix) and old.unique_id not in keep:
            registry.async_remove(old.entity_id)


async def async_play(
    device: GoveeDevice, scenes: dict[str, list], name: str | None = None
) -> None:
    """Play a live effect or a Govee scene in the chosen palette; no name repaints.

    One at a time, so that an effect and a palette set together end up combined.
    """
    async with device.play_lock:
        if name := name or device.effect:
            await _play(device, scenes, name)


async def _play(device: GoveeDevice, scenes: dict[str, list], name: str) -> None:
    if name in scenes:
        code, param = scenes[name]
        # Some scenes have fixed colors (no parameters, or another layout): play them as they are.
        if device.palette and param:
            with contextlib.suppress(ValueError):
                param = protocol.recolor_scene(param, device.palette)
        await device.play_scene(name, code, param)
    else:
        await device.play_live(name, device.palette)


class GoveeLight(LightEntity):
    """The whole run."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_should_poll = False
    _attr_supported_color_modes = {ColorMode.RGB, ColorMode.COLOR_TEMP}
    _attr_min_color_temp_kelvin = 2000
    _attr_max_color_temp_kelvin = 9000

    def __init__(self, entry: GoveeConfigEntry) -> None:
        """Set up."""
        data = entry.runtime_data
        self._device, self._profile, self._scenes = data.device, data.profile, data.scenes
        self._attr_unique_id = entry.entry_id
        self._attr_device_info = device_info(entry)
        live = [LIVE + name for name in EFFECTS] if data.profile.live else []
        if live or self._scenes:
            self._attr_supported_features = LightEntityFeature.EFFECT
            self._attr_effect_list = [EFFECT_OFF, *live, *self._scenes]
        self._attr_assumed_state = not self._device.hub.can_listen

    async def async_added_to_hass(self) -> None:
        """Follow the device."""
        self._device.listeners.add(self.async_write_ha_state)

    async def async_will_remove_from_hass(self) -> None:
        """Stop following."""
        self._device.listeners.discard(self.async_write_ha_state)

    @property
    def available(self) -> bool:
        """Whether the controller answers."""
        return self._device.available

    @property
    def is_on(self) -> bool:
        """Whether it is on."""
        return self._device.on

    @property
    def brightness(self) -> int:
        """Brightness, 0-255."""
        return round(self._device.brightness * 2.55)

    @property
    def color_mode(self) -> ColorMode:
        """White or color."""
        return ColorMode.COLOR_TEMP if self._device.kelvin else ColorMode.RGB

    @property
    def rgb_color(self) -> tuple[int, int, int]:
        """Current color."""
        return self._device.rgb

    @property
    def color_temp_kelvin(self) -> int | None:
        """Current white."""
        return self._device.kelvin or None

    @property
    def effect(self) -> str | None:
        """Current scene or live effect."""
        if not self._attr_supported_features:
            return None
        name = self._device.effect
        return EFFECT_OFF if name is None else LIVE + name if name in EFFECTS else name

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn on, with optional brightness and color or effect."""
        device = self._device
        if not device.on:
            await device.turn(True)
        if ATTR_BRIGHTNESS in kwargs:
            await device.set_brightness(round(kwargs[ATTR_BRIGHTNESS] / 2.55))
        # Saved Home Assistant scenes send the effect and the color together: the effect wins.
        effect = kwargs.get(ATTR_EFFECT)
        if effect and effect not in (self._attr_effect_list or []):
            raise ServiceValidationError(f"Unknown effect: {effect}")
        if effect and effect != EFFECT_OFF:
            await async_play(device, self._scenes, effect.removeprefix(LIVE))
        elif ATTR_RGB_COLOR in kwargs:
            await device.set_color(kwargs[ATTR_RGB_COLOR])
        elif ATTR_COLOR_TEMP_KELVIN in kwargs:
            await device.set_white(kwargs[ATTR_COLOR_TEMP_KELVIN])
        elif effect:
            await device.stop_stream()
            if device.kelvin:
                await device.set_white(device.kelvin)
            else:
                await device.set_color(device.rgb if any(device.rgb) else (255, 255, 255))
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn off."""
        await self._device.turn(False)
        self.async_write_ha_state()

    def _need(self, feature: object, what: str) -> None:
        if not feature:
            raise ServiceValidationError(f"{what} not set up for this model yet (see models.py)")

    async def async_set_segments(
        self,
        segments: str,
        rgb_color: tuple | None = None,
        color_temp_kelvin: int | None = None,
        brightness_pct: int | None = None,
    ) -> None:
        """Color some segments."""
        self._need(self._profile.pods_per_segment, "Segments are")
        try:
            chosen = protocol.parse_ranges(segments, self._device.segments)
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err
        frames = []
        if rgb_color is not None:
            frames.append(protocol.segment_rgb(chosen, rgb_color))
        if color_temp_kelvin is not None:
            frames.append(protocol.segment_white(chosen, color_temp_kelvin))
        if brightness_pct is not None:
            frames.append(protocol.segment_brightness(chosen, brightness_pct))
        if not frames:
            raise ServiceValidationError("Give a color, a color temperature or a brightness")
        await self._device.send_frames(frames, segments=chosen)
        self._device.effect = None
        self.async_write_ha_state()

    async def async_set_pixels(self, pixels: str, unit: str, speed: int, method: str) -> None:
        """Color individual pods or beams."""
        size = self._profile.beams_per_pod if unit == "pod" else 1
        try:
            chosen = protocol.parse_pixels(pixels, self._device.lights // size)
            colors = [color for color in chosen for _ in range(size)]
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err
        await self._show(colors, speed, method)

    async def async_set_pattern(
        self, colors: list, width: int, unit: str, speed: int, method: str
    ) -> None:
        """Repeat colors along the run."""
        if not colors:
            raise ServiceValidationError("Give at least one color")
        width = max(1, width) * (self._profile.beams_per_pod if unit == "pod" else 1)
        await self._show(protocol.pattern(colors, width, self._device.lights), speed, method)

    async def _show(self, colors: list, speed: int, method: str) -> None:
        if method == "stream":
            self._need(self._profile.live, "Live streaming is")
            if speed:
                raise ServiceValidationError("speed only works with method: picture")
            await self._device.stream_still(colors)
        else:
            self._need(self._profile.pictures, "Stored pictures are")
            try:
                await self._device.show_picture(colors, speed)
            except ValueError as err:
                raise ServiceValidationError(str(err)) from err
        self.async_write_ha_state()

    async def async_play_live_effect(
        self, effect: str, colors: list | None = None, speed: float | None = None
    ) -> None:
        """Stream an effect with your own colors and speed."""
        self._need(self._profile.live, "Live streaming is")
        await self._device.play_live(effect, colors or self._device.palette, speed)
        self._device.notify()

    async def async_play_scene(self, scene: str, colors: list | None = None) -> None:
        """Play a Govee scene, optionally in your own colors."""
        if scene not in self._scenes:
            raise ServiceValidationError(f"This model has no scene called {scene}")
        code, param = self._scenes[scene]
        if colors:
            if not param:
                raise ServiceValidationError(f"The colors of {scene} are fixed")
            try:
                param = protocol.recolor_scene(param, colors)
            except ValueError as err:
                raise ServiceValidationError(f"Can't recolor {scene}: {err}") from err
        await self._device.play_scene(scene, code, param)
        self.async_write_ha_state()

    async def async_send_raw(self, frames: list[str]) -> None:
        """Send hand-made frames, for protocol experiments."""
        try:
            packed = [protocol.frame(bytes.fromhex(f)) for f in frames]
        except ValueError as err:
            raise ServiceValidationError(f"Bad frame: {err}") from err
        await self._device.send_frames(packed)


class GoveeSegment(LightEntity, RestoreEntity):
    """One segment. The controller doesn't report segments, so state is assumed."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_assumed_state = True
    _attr_supported_color_modes = {ColorMode.RGB, ColorMode.COLOR_TEMP}
    _attr_color_mode = ColorMode.RGB
    _attr_min_color_temp_kelvin = 2000
    _attr_max_color_temp_kelvin = 9000

    def __init__(self, entry: GoveeConfigEntry, device: GoveeDevice, index: int) -> None:
        """Set up."""
        self._device, self._index = device, index
        self._attr_name = f"Segment {index + 1:02}"
        self._attr_unique_id = f"{entry.entry_id}_segment_{index + 1}"
        self._attr_device_info = device_info(entry)
        self._attr_is_on = False
        self._attr_brightness = 255
        self._attr_rgb_color = (255, 255, 255)

    async def async_added_to_hass(self) -> None:
        """Restore the last known state, then follow the run."""
        self._device.listeners.add(self.async_write_ha_state)
        self._device.run_listeners.add(self._run_changed)
        if not (last := await self.async_get_last_state()):
            return
        self._attr_is_on = {"on": True, "off": False}.get(last.state)
        self._attr_brightness = last.attributes.get(ATTR_BRIGHTNESS) or 255
        if last.attributes.get("color_mode") == ColorMode.COLOR_TEMP:
            self._attr_color_mode = ColorMode.COLOR_TEMP
            self._attr_color_temp_kelvin = last.attributes.get(ATTR_COLOR_TEMP_KELVIN) or 4000
        elif rgb := last.attributes.get(ATTR_RGB_COLOR):
            self._attr_rgb_color = tuple(rgb)

    async def async_will_remove_from_hass(self) -> None:
        """Stop following."""
        self._device.listeners.discard(self.async_write_ha_state)
        self._device.run_listeners.discard(self._run_changed)

    @property
    def available(self) -> bool:
        """Available when the controller is."""
        return self._device.available

    def _run_changed(self, how: str, segments: Sequence[int] | None) -> None:
        """Something other than this entity changed these lights."""
        if segments is not None and self._index not in segments:
            return
        device = self._device
        if how == "off":
            self._attr_is_on = False
        elif how == "solid":
            # One color over the whole run, so this segment has it too.
            self._attr_is_on = True
            self._attr_brightness = round(device.brightness * 2.55)
            if device.kelvin:
                self._attr_color_mode = ColorMode.COLOR_TEMP
                self._attr_color_temp_kelvin = device.kelvin
            else:
                self._attr_color_mode, self._attr_rgb_color = ColorMode.RGB, device.rgb
        else:
            # A scene, effect, picture or segment action: what it shows can't be read back.
            self._attr_is_on = None
        self.async_write_ha_state()

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Light this segment."""
        self._attr_brightness = kwargs.get(ATTR_BRIGHTNESS, self._attr_brightness)
        if ATTR_RGB_COLOR in kwargs:
            self._attr_color_mode, self._attr_rgb_color = ColorMode.RGB, kwargs[ATTR_RGB_COLOR]
        elif ATTR_COLOR_TEMP_KELVIN in kwargs:
            self._attr_color_mode = ColorMode.COLOR_TEMP
            self._attr_color_temp_kelvin = kwargs[ATTR_COLOR_TEMP_KELVIN]
        where = [self._index]
        if self._attr_color_mode == ColorMode.COLOR_TEMP:
            color = protocol.segment_white(where, self._attr_color_temp_kelvin)
        else:
            color = protocol.segment_rgb(where, self._attr_rgb_color)
        percent = max(1, round(self._attr_brightness / 2.55))
        await self._device.send_frames(
            [color, protocol.segment_brightness(where, percent)], segments=where, tell=False
        )
        self._attr_is_on = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Black out this segment. Leaves an unlit run alone."""
        if self._device.on:
            await self._device.send_frames(
                [protocol.segment_rgb([self._index], (0, 0, 0))], segments=[self._index], tell=False
            )
        self._attr_is_on = False
        self.async_write_ha_state()
