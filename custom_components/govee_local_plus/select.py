"""The palette that is layered onto scenes and live effects."""

from __future__ import annotations

import voluptuous as vol

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv, entity_platform
from homeassistant.helpers.dispatcher import async_dispatcher_connect, async_dispatcher_send
from homeassistant.helpers.restore_state import RestoreEntity

from . import GoveeConfigEntry
from .const import DOMAIN
from .light import RGB_LIST, async_play, device_info
from .palettes import ORIGINAL, PALETTES

SIGNAL = f"{DOMAIN}_palettes"


async def async_setup_entry(hass: HomeAssistant, entry: GoveeConfigEntry, async_add_entities) -> None:
    """Add the palette list and the actions that edit it."""
    profile = entry.runtime_data.profile
    if not (profile.live or profile.scenes):
        return
    async_add_entities([PaletteSelect(entry, await entry.runtime_data.palettes.async_load() or {})])
    platform = entity_platform.async_get_current_platform()
    platform.async_register_entity_service(
        "save_palette",
        {vol.Required("name"): cv.string, vol.Required("colors"): RGB_LIST},
        "async_save_palette",
    )
    platform.async_register_entity_service(
        "delete_palette", {vol.Required("name"): cv.string}, "async_delete_palette"
    )


class PaletteSelect(SelectEntity, RestoreEntity):
    """Choose a palette; a running scene or live effect changes at once."""

    _attr_has_entity_name = True
    _attr_name = "Palette"
    _attr_icon = "mdi:palette"
    _attr_should_poll = False
    _attr_current_option = ORIGINAL

    def __init__(self, entry: GoveeConfigEntry, saved: dict[str, list]) -> None:
        """Set up."""
        self._data = entry.runtime_data
        self._attr_unique_id = f"{entry.entry_id}_palette"
        self._attr_device_info = device_info(entry)
        self._use(saved)

    def _use(self, saved: dict[str, list]) -> None:
        self._saved = saved
        self._palettes = {**PALETTES, **{k: [tuple(c) for c in v] for k, v in saved.items()}}
        self._attr_options = [ORIGINAL, *self._palettes]
        if self._attr_current_option not in self._attr_options:
            self._attr_current_option = ORIGINAL
        self._data.device.palette = self._palettes.get(self._attr_current_option)

    async def async_added_to_hass(self) -> None:
        """Restore the choice, and follow edits made through other lights."""
        if (last := await self.async_get_last_state()) and last.state in self._attr_options:
            self._attr_current_option = last.state
            self._use(self._saved)

        @callback
        def changed(saved: dict[str, list]) -> None:
            self._use(saved)
            self.async_write_ha_state()

        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL, changed))

    async def async_select_option(self, option: str) -> None:
        """Change the palette and repaint what is playing."""
        self._attr_current_option = option
        device = self._data.device
        device.palette = self._palettes.get(option)
        if device.on:
            await async_play(device, self._data.scenes)
        self.async_write_ha_state()

    async def async_save_palette(self, name: str, colors: list) -> None:
        """Add or replace one of your own palettes. All lights share them."""
        name = name.strip()
        if not name or name == ORIGINAL or name in PALETTES:
            raise ServiceValidationError(f"'{name}' is empty or a built-in name")
        if not 1 <= len(colors) <= 8:
            raise ServiceValidationError("A palette has 1 to 8 colours")
        await self._store({**self._saved, name: [list(c) for c in colors]})

    async def async_delete_palette(self, name: str) -> None:
        """Remove one of your own palettes."""
        if name not in self._saved:
            raise ServiceValidationError(f"You have no saved palette called '{name}'")
        await self._store({k: v for k, v in self._saved.items() if k != name})

    async def _store(self, saved: dict[str, list]) -> None:
        await self._data.palettes.async_save(saved)
        async_dispatcher_send(self.hass, SIGNAL, saved)
