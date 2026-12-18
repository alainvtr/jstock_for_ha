"""Intégration JStock : suivi d'un portefeuille boursier JStock dans Home Assistant."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from .const import DOMAIN
from .coordinator import JStockConfigEntry, JStockCoordinator

PLATFORMS = [Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: JStockConfigEntry) -> bool:
    coordinator = JStockCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _remove_old_devices(hass, entry)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: JStockConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_reload(hass: HomeAssistant, entry: JStockConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


def _remove_old_devices(hass: HomeAssistant, entry: JStockConfigEntry) -> None:
    """Supprime les appareils « une action = un appareil » des versions 0.1.x.

    Les capteurs sont désormais tous rattachés à l'appareil du portefeuille.
    """
    registry = dr.async_get(hass)
    keep = {(DOMAIN, entry.entry_id)}
    for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
        if not device.identifiers & keep:
            registry.async_update_device(device.id, remove_config_entry_id=entry.entry_id)
