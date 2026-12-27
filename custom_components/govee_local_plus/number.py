"""Speed of live effects."""

from __future__ import annotations

from homeassistant.components.number import NumberMode, RestoreNumber
from homeassistant.core import HomeAssistant

from . import GoveeConfigEntry
from .light import device_info


async def async_setup_entry(hass: HomeAssistant, entry: GoveeConfigEntry, async_add_entities) -> None:
    """Add the speed slider."""
    if entry.runtime_data.profile.live:
        async_add_entities([LiveSpeed(entry)])


class LiveSpeed(RestoreNumber):
    """Speed multiplier; changes apply to a running effect at once."""

    _attr_has_entity_name = True
    _attr_name = "Live effect speed"
    _attr_icon = "mdi:speedometer"
    _attr_mode = NumberMode.SLIDER
    _attr_native_min_value = 0.1
    _attr_native_max_value = 5.0
    _attr_native_step = 0.1

    def __init__(self, entry: GoveeConfigEntry) -> None:
        """Set up."""
        self._device = entry.runtime_data.device
        self._attr_unique_id = f"{entry.entry_id}_live_speed"
        self._attr_device_info = device_info(entry)

    async def async_added_to_hass(self) -> None:
        """Restore the last speed."""
        if (last := await self.async_get_last_number_data()) and last.native_value:
            self._device.speed = last.native_value
        self._device.listeners.add(self.async_write_ha_state)

    async def async_will_remove_from_hass(self) -> None:
        """Stop following."""
        self._device.listeners.discard(self.async_write_ha_state)

    @property
    def native_value(self) -> float:
        """Current speed."""
        return self._device.speed

    async def async_set_native_value(self, value: float) -> None:
        """Change the speed."""
        self._device.speed = value
        self.async_write_ha_state()
