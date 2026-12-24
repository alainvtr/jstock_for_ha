"""Import de la valeur historique du portefeuille dans les statistiques de HA.

Le calcul complet n'a lieu qu'une fois (ou quand vos opérations changent) ;
ensuite, un seul passage par jour ajoute les derniers jours. Les cours Yahoo
déjà téléchargés sont gardés dans ``.storage`` : on ne télécharge que les
jours manquants. Ouvrir le tableau de bord ne déclenche aucun calcul.
"""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
import logging

import aiohttp

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util, slugify

from . import history
from .const import DOMAIN, SOURCE_DRIVE
from .jstock_parser import RawPortfolio

_LOGGER = logging.getLogger(__name__)
STORE_VERSION = 1
REFRESH_DAYS = 7  # derniers jours recalculés à chaque passage (cotations tardives)
MAX_PARALLEL = 3


def statistic_id(portfolio: str, source: str) -> str:
    """Identifiant lisible et stable, à reporter dans la carte du tableau de bord."""
    suffix = "_drive" if source == SOURCE_DRIVE else ""
    return f"{DOMAIN}:valeur_{slugify(portfolio) or 'portefeuille'}{suffix}"


class HistoryImporter:
    """Tient à jour la statistique externe « valeur du portefeuille »."""

    def __init__(self, hass: HomeAssistant, entry_id: str, portfolio: str, source: str) -> None:
        self.hass = hass
        self.entry_id = entry_id
        self.portfolio = portfolio
        self.statistic_id = statistic_id(portfolio, source)
        self._store: Store = Store(hass, STORE_VERSION, f"{DOMAIN}_history_{entry_id}")
        self._data: dict | None = None
        self._running = False
        self.approximated: list[str] = []
        self.status = "en attente"
        self._listeners: list = []

    def add_listener(self, callback) -> None:
        """Appelé à chaque changement d'état du calcul (pour rafraîchir le capteur)."""
        self._listeners.append(callback)

    def _set_status(self, status: str) -> None:
        self.status = status
        for callback in self._listeners:
            callback()

    async def _load(self) -> dict:
        if self._data is None:
            self._data = await self._store.async_load() or {}
            self._data.setdefault("closes", {})
            self._data.setdefault("unavailable", [])
            self.approximated = self._data.get("approximated", [])
            if self._data.get("done_on"):
                self.status = f"terminé le {self._data['done_on']}"
        return self._data

    async def _statistic_exists(self) -> bool:
        from homeassistant.components.recorder import get_instance
        from homeassistant.components.recorder.statistics import get_metadata

        metadata = await get_instance(self.hass).async_add_executor_job(
            lambda: get_metadata(self.hass, statistic_ids={self.statistic_id})
        )
        return bool(metadata)

    async def async_needs_update(self, raw: RawPortfolio) -> bool:
        data = await self._load()
        today = dt_util.now().date()
        return data.get("hash") != history.transactions_hash(raw) or data.get("done_on") != today.isoformat()

    def schedule(self, raw: RawPortfolio, current_prices: dict[str, float]) -> None:
        """Lance la mise à jour en tâche de fond si besoin (n'attend pas)."""
        if self._running:
            return
        if "recorder" not in self.hass.config.components:
            _LOGGER.debug("Historique JStock : recorder absent, rien à faire")
            self.status = "recorder absent"
            return
        self._running = True
        self.hass.async_create_background_task(
            self._run(raw, current_prices), f"{DOMAIN} history {self.entry_id}"
        )

    async def _run(self, raw: RawPortfolio, current_prices: dict[str, float]) -> None:
        try:
            needed = await self.async_needs_update(raw)
            if not needed and not await self._statistic_exists():
                _LOGGER.debug("Historique JStock : statistique %s absente, recalcul complet", self.statistic_id)
                self._data.pop("imported_until", None)
                needed = True
            if needed:
                await self._update(raw, current_prices)
            else:
                _LOGGER.debug("Historique JStock : déjà à jour aujourd'hui")
        except Exception as err:  # noqa: BLE001 - une erreur ici ne doit pas gêner le reste
            _LOGGER.exception("Reconstitution de l'historique du portefeuille impossible")
            self._set_status(f"erreur : {err}")
        finally:
            self._running = False

    async def _update(self, raw: RawPortfolio, current_prices: dict[str, float]) -> None:
        data = await self._load()
        today = dt_util.now().date()
        new_hash = history.transactions_hash(raw)
        full = data.get("hash") != new_hash or not data.get("imported_until")
        _LOGGER.debug("Historique JStock : début du calcul (%s)", "complet" if full else "ajout")
        self._set_status("en cours : cours Yahoo")

        await self._fetch_missing_closes(data, raw, today)
        self._set_status("en cours : calcul et import")

        points, approximated = await self.hass.async_add_executor_job(
            history.build_series, raw, data["closes"], current_prices, today
        )
        if not points:
            self._set_status("aucune opération à reconstituer")
            return
        if not full:
            since = date.fromisoformat(data["imported_until"]) - timedelta(days=REFRESH_DAYS)
            points = [p for p in points if p[0] >= since]
        self._import(points)

        if approximated != self.approximated:
            _LOGGER.info(
                "Historique JStock : cours approximés (pas d'historique Yahoo) pour %s",
                ", ".join(approximated) or "aucune action",
            )
        self.approximated = approximated
        data.update(
            hash=new_hash,
            imported_until=today.isoformat(),
            done_on=today.isoformat(),
            approximated=approximated,
        )
        await self._store.async_save(data)
        self._set_status(f"terminé le {today.isoformat()}")
        _LOGGER.debug("Historique JStock : %s jours importés (%s)", len(points), "complet" if full else "ajout")

    async def _fetch_missing_closes(self, data: dict, raw: RawPortfolio, today: date) -> None:
        session = async_get_clientsession(self.hass)
        semaphore = asyncio.Semaphore(MAX_PARALLEL)
        unavailable = set(data["unavailable"])

        async def one(code: str, start: date, end: date) -> None:
            cached = data["closes"].get(code, {})
            if cached:
                last = max(date.fromisoformat(d) for d in cached)
                first = min(date.fromisoformat(d) for d in cached)
                # Les jours déjà connus ne sont pas retéléchargés.
                if first <= start + timedelta(days=7):
                    start = max(start, last - timedelta(days=REFRESH_DAYS))
            if start > end:
                return
            async with semaphore:
                try:
                    closes = await history.fetch_closes(session, code, start, end)
                except (aiohttp.ClientError, TimeoutError, ValueError) as err:
                    _LOGGER.debug("Historique Yahoo indisponible pour %s : %s", code, err)
                    return
            if closes is None or (not closes and not cached):
                _LOGGER.debug("Historique Yahoo absent pour %s : cours approximé", code)
                unavailable.add(code)
                return
            _LOGGER.debug("Historique Yahoo pour %s : %s cours", code, len(closes))
            data["closes"].setdefault(code, {}).update(closes)

        await asyncio.gather(
            *(
                one(code, start, min(end, today))
                for code, (start, end) in history.needed_ranges(raw, today).items()
                if code not in unavailable
            )
        )
        data["unavailable"] = sorted(unavailable)

    def _import(self, points: list[tuple[date, float]]) -> None:
        from homeassistant.components.recorder.models import StatisticData, StatisticMetaData
        from homeassistant.components.recorder.models.statistics import StatisticMeanType
        from homeassistant.components.recorder.statistics import async_add_external_statistics

        metadata = StatisticMetaData(
            source=DOMAIN,
            statistic_id=self.statistic_id,
            name=f"Portefeuille {self.portfolio} – valeur (historique)",
            unit_of_measurement="EUR",
            unit_class=None,
            mean_type=StatisticMeanType.ARITHMETIC,
            has_sum=False,
        )
        stats = [
            StatisticData(start=dt_util.start_of_local_day(day), mean=value, min=value, max=value)
            for day, value in points
        ]
        async_add_external_statistics(self.hass, metadata, stats)



async def async_remove_history(hass: HomeAssistant, entry_id: str, stat_id: str) -> None:
    """Supprime le cache et la statistique quand l'intégration est retirée."""
    await Store(hass, STORE_VERSION, f"{DOMAIN}_history_{entry_id}").async_remove()
    if "recorder" in hass.config.components:
        from homeassistant.components.recorder import get_instance

        get_instance(hass).async_clear_statistics([stat_id])
