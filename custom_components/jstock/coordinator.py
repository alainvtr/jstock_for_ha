"""Coordinateur : relit le portefeuille JStock et met à jour les cours."""

from __future__ import annotations

from datetime import timedelta
import logging
from pathlib import Path
import time

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from . import drive
from .const import (
    CONF_CLIENT_ID,
    CONF_CLIENT_SECRET,
    CONF_COUNTRY,
    CONF_PATH,
    CONF_PORTFOLIO,
    CONF_QUOTE_SOURCE,
    CONF_REFRESH_TOKEN,
    CONF_HISTORY,
    CONF_SCAN_INTERVAL,
    CONF_SOURCE,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    QUOTE_SOURCE_YAHOO,
    SOURCE_DRIVE,
    SOURCE_FOLDER,
)
from .history_import import HistoryImporter
from .jstock_parser import JStockParseError, read_portfolio
from .portfolio import PortfolioData, build_portfolio
from .quotes import fetch_quotes

_LOGGER = logging.getLogger(__name__)

type JStockConfigEntry = ConfigEntry[JStockCoordinator]


def drive_cache_dir(hass: HomeAssistant, entry_id: str) -> Path:
    """Dossier où l'on extrait la sauvegarde Drive (dans /config)."""
    return Path(hass.config.path(".jstock_cache", entry_id))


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
        self.source = entry.data.get(CONF_SOURCE, SOURCE_FOLDER)
        if self.source == SOURCE_DRIVE:
            self.folder = str(drive_cache_dir(hass, entry.entry_id))
        else:
            self.folder = entry.data[CONF_PATH]
        self._access_token: str | None = None
        self._token_expires = 0.0
        self._backup_name: str | None = None
        self._backup: drive.Backup | None = None
        self.history = HistoryImporter(
            hass, entry.entry_id, entry.data.get(CONF_PORTFOLIO, "JStock"), self.source
        )
        self.history.add_listener(self.async_update_listeners)

    @property
    def quote_source(self) -> str:
        return self.config_entry.options.get(CONF_QUOTE_SOURCE, QUOTE_SOURCE_YAHOO)

    async def _access(self) -> str:
        if self._access_token and time.monotonic() < self._token_expires - 60:
            return self._access_token
        data = self.config_entry.data
        self._access_token, expires_in = await drive.refresh_access_token(
            async_get_clientsession(self.hass),
            data[CONF_CLIENT_ID],
            data[CONF_CLIENT_SECRET],
            data[CONF_REFRESH_TOKEN],
        )
        self._token_expires = time.monotonic() + expires_in
        return self._access_token

    async def _sync_drive(self) -> None:
        """Télécharge la sauvegarde Drive si elle a changé depuis la dernière fois."""
        session = async_get_clientsession(self.hass)
        try:
            token = await self._access()
            backup = await drive.find_backup(session, token)
            if backup is None:
                raise UpdateFailed("Aucune sauvegarde JStock trouvée sur Google Drive")
            cache = Path(self.folder)
            already = await self.hass.async_add_executor_job((cache / "buyportfolio.csv").exists)
            if backup.name == self._backup_name and already:
                return
            content = await drive.download_backup(session, token, backup.file_id)
        except drive.DriveAuthError as err:
            raise ConfigEntryAuthFailed(f"Accès Google Drive refusé : {err}") from err
        except drive.DriveError as err:
            raise UpdateFailed(str(err)) from err

        data = self.config_entry.data
        count = await self.hass.async_add_executor_job(
            drive.extract_portfolio, content, data[CONF_COUNTRY], data[CONF_PORTFOLIO], Path(self.folder)
        )
        if not count:
            raise UpdateFailed(
                f"Portefeuille {data[CONF_COUNTRY]}/{data[CONF_PORTFOLIO]} absent de la sauvegarde Drive"
            )
        self._backup_name = backup.name
        self._backup = backup
        _LOGGER.debug("Sauvegarde Drive %s extraite (%s fichiers)", backup.name, count)

    async def _async_update_data(self) -> PortfolioData:
        if self.source == SOURCE_DRIVE:
            await self._sync_drive()
        try:
            raw = await self.hass.async_add_executor_job(read_portfolio, self.folder)
        except (JStockParseError, OSError) as err:
            raise UpdateFailed(f"Lecture du portefeuille impossible : {err}") from err
        if self.source == SOURCE_DRIVE and self._backup and self._backup.saved_at:
            # La date utile est celle de la sauvegarde JStock, pas celle de l'extraction.
            raw.files_updated = self._backup.saved_at

        live = {}
        if self.quote_source == QUOTE_SOURCE_YAHOO:
            codes = sorted({lot.code for lot in raw.buys})
            live = await fetch_quotes(async_get_clientsession(self.hass), codes)
            missing = set(codes) - set(live)
            if missing:
                _LOGGER.debug("Cours JStock utilisés pour : %s", ", ".join(sorted(missing)))

        data = build_portfolio(raw, live, today=dt_util.now().date())
        if self.config_entry.options.get(CONF_HISTORY, True):
            # Tâche de fond : calcul complet la première fois, puis un ajout par jour.
            self.history.schedule(raw, {c: p.price for c, p in data.positions.items() if p.price})
        else:
            self.history.status = "désactivé dans les options"
        return data
