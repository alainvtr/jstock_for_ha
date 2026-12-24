"""Intégration JStock : suivi d'un portefeuille boursier JStock dans Home Assistant."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .const import DOMAIN
from .const import CONF_PORTFOLIO, CONF_SOURCE, SOURCE_FOLDER
from .coordinator import JStockConfigEntry, JStockCoordinator
from .history_import import async_remove_history, statistic_id

PLATFORMS = [Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: JStockConfigEntry) -> bool:
    coordinator = JStockCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _remove_old_devices(hass, entry)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: JStockConfigEntry) -> bool:
    """1.2 : désactive les capteurs par action secondaires (quantité, PRU...).

    Seuls le cours et la valeur de chaque action restent actifs ; un capteur que
    l'utilisateur a lui-même réactivé ensuite n'est plus touché.
    """
    if entry.version > 1:
        return False
    if entry.minor_version < 2:
        from .sensor import POSITION_SENSORS, SUMMARY_SENSORS

        registry = er.async_get(hass)
        summary_ids = {f"{entry.entry_id}_{d.key}" for d in SUMMARY_SENSORS}
        secondary = tuple(f"_{d.key}" for d in POSITION_SENSORS if not d.entity_registry_enabled_default)
        for ent in er.async_entries_for_config_entry(registry, entry.entry_id):
            uid = ent.unique_id
            if uid in summary_ids or ent.disabled_by is not None or not uid.endswith(secondary):
                continue
            registry.async_update_entity(ent.entity_id, disabled_by=er.RegistryEntryDisabler.INTEGRATION)
        hass.config_entries.async_update_entry(entry, minor_version=2)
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


async def async_remove_entry(hass: HomeAssistant, entry: JStockConfigEntry) -> None:
    """Retire le cache des cours historiques et la statistique reconstituée."""
    await async_remove_history(
        hass,
        entry.entry_id,
        statistic_id(entry.data.get(CONF_PORTFOLIO, "JStock"), entry.data.get(CONF_SOURCE, SOURCE_FOLDER)),
    )
