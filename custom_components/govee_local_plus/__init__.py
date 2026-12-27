"""Local control of Govee lights."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import timedelta
import json
from pathlib import Path
import time

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store

from .const import CONF_DEVICE, CONF_PODS, CONF_SKU, DOMAIN
from .hub import Hub, GoveeDevice
from .models import Profile, profile_for

PLATFORMS = [Platform.LIGHT, Platform.NUMBER, Platform.SELECT]
HUB = "hub"
LOCK = "lock"
MISSED_POLLS_BEFORE_SEARCH = 3  # one poll every 20 s
SECONDS_BETWEEN_SEARCHES = 300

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
    options: dict = field(default_factory=dict)  # as loaded, to tell option changes from address updates


type GoveeConfigEntry = ConfigEntry[GoveeData]


def _read_scenes(name: str) -> dict[str, list]:
    return json.loads((Path(__file__).parent / "scenes" / f"{name}.json").read_text("utf-8"))


async def async_setup_entry(hass: HomeAssistant, entry: GoveeConfigEntry) -> bool:
    """Set up one controller."""
    hub = await async_get_hub(hass)
    options = {**entry.data, **entry.options}
    profile = profile_for(entry.data.get(CONF_SKU))
    pods = int(options.get(CONF_PODS, profile.default_pods))
    host = entry.data[CONF_HOST]
    # Entries made before the ID was stored kept it as their unique ID.
    device_id = entry.data.get(CONF_DEVICE) or (
        entry.unique_id if entry.unique_id and entry.unique_id != host else ""
    )
    device = GoveeDevice(
        hub, host, pods * profile.beams_per_pod, profile.segments(pods), device_id
    )

    def moved(new_host: str) -> None:
        """The light got a new IP address: remember it."""
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_HOST: new_host, CONF_DEVICE: device.device_id}
        )

    device.on_moved = moved
    hub.add(device)
    if hub.can_listen and not await device.refresh(attempts=20):
        # Not at its last address: look for it by ID, which moves it if it answers.
        if device.device_id:
            await hub.scan()
        if not (device.device_id and await device.refresh(attempts=10)):
            hub.remove(device)
            await async_release_hub(hass)
            raise ConfigEntryNotReady(f"No answer from {device.host}; is LAN Control on?")

    scenes = {}
    if profile.scenes:
        scenes = await hass.async_add_executor_job(_read_scenes, profile.scenes)
    entry.runtime_data = GoveeData(
        device, profile, scenes, Store(hass, 1, f"{DOMAIN}.palettes"), dict(entry.options)
    )
    missed, last_search = 0, 0.0

    async def poll(_now) -> None:
        nonlocal missed, last_search
        if await device.refresh():
            missed = 0
            return
        device.notify()
        missed += 1
        # Silent for a minute: it may have a new address. Search by ID, not too often.
        if (
            hub.can_listen
            and device.device_id
            and missed >= MISSED_POLLS_BEFORE_SEARCH
            and time.monotonic() - last_search > SECONDS_BETWEEN_SEARCHES
        ):
            last_search = time.monotonic()
            await hub.scan()

    entry.async_on_unload(async_track_time_interval(hass, poll, timedelta(seconds=20)))
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_reload(hass: HomeAssistant, entry: GoveeConfigEntry) -> None:
    """Reload for new options (such as the pod count) or an address set by hand.

    Not when the light moved by itself: the device already follows it.
    """
    data = entry.runtime_data
    if dict(entry.options) != data.options or entry.data[CONF_HOST] != data.device.host:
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
