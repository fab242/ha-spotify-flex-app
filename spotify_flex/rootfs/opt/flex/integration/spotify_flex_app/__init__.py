"""Spotify Flex Player: Home Assistant entities for the Spotify Flex app."""
from __future__ import annotations

from pathlib import Path

from homeassistant.components import frontend
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .client import FlexClient
from .const import CONF_TOKEN, DOMAIN, VERSION
from .coordinator import FlexCoordinator
from .services import async_setup_services
from .ws import async_setup_ws

PLATFORMS = [Platform.MEDIA_PLAYER, Platform.SELECT]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the services and the WebSocket commands for the player card (anchor subscription, ping)."""
    async_setup_services(hass)
    async_setup_ws(hass)
    # B3.2: mitgelieferte Karte (www/, ES-Module ohne Build) unter einem versionierten Pfad bereitstellen
    # und als Frontend-Modul laden lassen; der Versionspfad sorgt nach Updates für frischen Browser-Cache.
    await hass.http.async_register_static_paths(
        [StaticPathConfig(f"/spotify_flex_app/card/{VERSION}", str(Path(__file__).parent / "www"), True)])
    frontend.add_extra_js_url(hass, f"/spotify_flex_app/card/{VERSION}/spotify-flex-flow-card.js")
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    client = FlexClient(async_get_clientsession(hass), entry.data[CONF_HOST], entry.data[CONF_PORT],
                        entry.data[CONF_TOKEN])
    coordinator = FlexCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    coordinator.start_push()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        await entry.runtime_data.stop_push()
    return ok
