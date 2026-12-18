"""Coordinateur : relit les fichiers JStock et met à jour les cours."""

from __future__ import annotations

from datetime import timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CONF_PATH,
    CONF_QUOTE_SOURCE,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    QUOTE_SOURCE_YAHOO,
)
from .jstock_parser import JStockParseError, read_portfolio
from .portfolio import PortfolioData, build_portfolio
from .quotes import fetch_quotes

_LOGGER = logging.getLogger(__name__)

type JStockConfigEntry = ConfigEntry[JStockCoordinator]


class JStockCoordinator(DataUpdateCoordinator[PortfolioData]):
    """Lit le portefeuille et calcule la synthèse à intervalle régulier."""

    config_entry: JStockConfigEntry

    def __init__(self, hass: HomeAssistant, entry: JStockConfigEntry) -> None:
        minutes = entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(minutes=minutes),
        )
        self.folder = entry.data[CONF_PATH]

    @property
    def quote_source(self) -> str:
        return self.config_entry.options.get(CONF_QUOTE_SOURCE, QUOTE_SOURCE_YAHOO)

    async def _async_update_data(self) -> PortfolioData:
        try:
            raw = await self.hass.async_add_executor_job(read_portfolio, self.folder)
        except (JStockParseError, OSError) as err:
            raise UpdateFailed(f"Lecture du portefeuille impossible : {err}") from err

        live = {}
        if self.quote_source == QUOTE_SOURCE_YAHOO:
            codes = sorted({lot.code for lot in raw.buys})
            live = await fetch_quotes(async_get_clientsession(self.hass), codes)
            missing = set(codes) - set(live)
            if missing:
                _LOGGER.debug("Cours JStock utilisés pour : %s", ", ".join(sorted(missing)))

        return build_portfolio(raw, live, today=dt_util.now().date())
