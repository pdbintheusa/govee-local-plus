"""Local control of Govee lights."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import timedelta
import json
from pathlib import Path

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store

from .const import CONF_PODS, CONF_SKU, DOMAIN
from .hub import Hub, GoveeDevice
from .models import Profile, profile_for

PLATFORMS = [Platform.LIGHT, Platform.NUMBER, Platform.SELECT]
HUB = "hub"
LOCK = "lock"

async def async_get_hub(hass: HomeAssistant) -> Hub:
    """Return the shared socket, opening it on first use."""
    data = hass.data.setdefault(DOMAIN, {})
    if HUB not in data:
        data[HUB] = Hub()
    hub: Hub = data[HUB]
    hub.users += 1
    async with data.setdefault(LOCK, asyncio.Lock()):
        if not hub.is_open:
            await hub.open()
    return hub


async def async_release_hub(hass: HomeAssistant) -> None:
    """Give the socket back; the last user closes it."""
    data = hass.data[DOMAIN]
    async with data[LOCK]:
        hub: Hub = data[HUB]
        hub.users -= 1
        if not hub.users:
            await hub.close()


@dataclass
class GoveeData:
    """What the entities of one light share."""

    device: GoveeDevice
    profile: Profile
    scenes: dict[str, list]  # {name: [code, parameters]}
    palettes: Store


type GoveeConfigEntry = ConfigEntry[GoveeData]


def _read_scenes(name: str) -> dict[str, list]:
    return json.loads((Path(__file__).parent / "scenes" / f"{name}.json").read_text("utf-8"))


async def async_setup_entry(hass: HomeAssistant, entry: GoveeConfigEntry) -> bool:
    """Set up one controller."""
    hub = await async_get_hub(hass)
    options = {**entry.data, **entry.options}
    profile = profile_for(entry.data.get(CONF_SKU))
    pods = int(options.get(CONF_PODS, profile.default_pods))
    device = GoveeDevice(
        hub, entry.data[CONF_HOST], pods * profile.beams_per_pod, profile.segments(pods)
    )
    hub.add(device)
    if hub.can_listen and not await device.refresh(attempts=20):
        hub.remove(device)
        await async_release_hub(hass)
        raise ConfigEntryNotReady(f"No answer from {device.host}; is LAN Control on?")

    scenes = {}
    if profile.scenes:
        scenes = await hass.async_add_executor_job(_read_scenes, profile.scenes)
    entry.runtime_data = GoveeData(device, profile, scenes, Store(hass, 1, f"{DOMAIN}.palettes"))

    async def poll(_now) -> None:
        if not await device.refresh():
            device.notify()

    entry.async_on_unload(async_track_time_interval(hass, poll, timedelta(seconds=20)))
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_reload(hass: HomeAssistant, entry: GoveeConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: GoveeConfigEntry) -> bool:
    """Unload one controller."""
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    device = entry.runtime_data.device
    await device.stop_stream()
    device.hub.remove(device)
    await async_release_hub(hass)
    return True
