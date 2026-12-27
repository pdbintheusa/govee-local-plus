"""Setup and options screens."""

from __future__ import annotations

import ipaddress
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_HOST
from homeassistant.core import callback

from . import async_get_hub, async_release_hub
from .const import CONF_DEVICE, CONF_PODS, CONF_SEGMENT_ENTITIES, CONF_SKU, DOMAIN
from .models import Profile, profile_for


def _layout(profile: Profile, values: dict[str, Any]) -> vol.Schema:
    fields: dict = {
        vol.Required(CONF_PODS, default=values.get(CONF_PODS, profile.default_pods)): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=profile.max_pods)
        )
    }
    if profile.pods_per_segment:
        default = values.get(CONF_SEGMENT_ENTITIES, False)
        fields[vol.Required(CONF_SEGMENT_ENTITIES, default=default)] = bool
    return vol.Schema(fields)


class GoveeConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add a light."""

    VERSION = 1

    def __init__(self) -> None:
        """Start with nothing found."""
        self._suggested = ""
        self._data: dict[str, Any] = {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Search the network, then identify the chosen light."""
        errors: dict[str, str] = {}
        hub = await async_get_hub(self.hass)
        try:
            if not hub.can_listen:
                errors["base"] = "port_in_use"
            elif user_input is None:
                used = {e.data[CONF_HOST] for e in self._async_current_entries()}
                self._suggested = next((ip for ip in await hub.scan() if ip not in used), "")
            else:
                self._suggested = host = user_input[CONF_HOST].strip()
                try:
                    ipaddress.IPv4Address(host)
                except ValueError:
                    errors[CONF_HOST] = "invalid_host"
                else:
                    self._async_abort_entries_match({CONF_HOST: host})
                    if info := (await hub.scan(host, timeout=8)).get(host):
                        return await self._identified(host, info)
                    errors["base"] = "cannot_connect"
        finally:
            await async_release_hub(self.hass)
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({vol.Required(CONF_HOST, default=self._suggested): str}),
            errors=errors,
        )

    async def _identified(self, host: str, info: dict) -> ConfigFlowResult:
        await self.async_set_unique_id(info.get("device") or host)
        self._abort_if_unique_id_configured(updates={CONF_HOST: host})
        self._data = {
            CONF_HOST: host,
            CONF_SKU: str(info.get("sku", "")).upper(),
            CONF_DEVICE: str(info.get("device", "")).upper(),
        }
        if profile_for(self._data[CONF_SKU]).has_layout:
            return await self.async_step_layout()
        return self._create()

    async def async_step_layout(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask how long the run is."""
        if user_input is not None:
            self._data |= user_input
            return self._create()
        sku = self._data[CONF_SKU]
        return self.async_show_form(
            step_id="layout",
            data_schema=_layout(profile_for(sku), {}),
            description_placeholders={
                "model": f"{sku} {profile_for(sku).name}",
                "device": self._data[CONF_DEVICE] or "unknown",
            },
        )

    def _create(self) -> ConfigFlowResult:
        return self.async_create_entry(title=f"Govee {self._data[CONF_SKU]}", data=self._data)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options screen."""
        return GoveeOptionsFlow()


class GoveeOptionsFlow(OptionsFlow):
    """Change the layout later."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the layout form."""
        profile = profile_for(self.config_entry.data.get(CONF_SKU))
        if not profile.has_layout:
            return self.async_abort(reason="no_options")
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        values = {**self.config_entry.data, **self.config_entry.options}
        return self.async_show_form(step_id="init", data_schema=_layout(profile, values))
