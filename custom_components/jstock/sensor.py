"""Capteurs : une synthèse du portefeuille et un appareil par valeur détenue."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_PORTFOLIO, DEFAULT_CURRENCY, DOMAIN
from .coordinator import JStockConfigEntry, JStockCoordinator
from .portfolio import PortfolioData, Position, Summary

MONEY = "money"
PERCENT = "percent"


@dataclass(frozen=True, kw_only=True)
class SummaryDescription(SensorEntityDescription):
    value_fn: Callable[[Summary], float | None]
    kind: str = MONEY


@dataclass(frozen=True, kw_only=True)
class PositionDescription(SensorEntityDescription):
    value_fn: Callable[[Position], float | None]
    kind: str = MONEY
    # Statistiques long terme (une ligne par heure, jamais purgée) :
    # seulement pour le cours et la valeur, pour limiter la taille de la base.
    statistics: bool = False
    # Les autres capteurs par action sont désactivés par défaut : leurs valeurs
    # restent disponibles dans les attributs du capteur « Valeur » du portefeuille.
    entity_registry_enabled_default: bool = False


SUMMARY_SENSORS: tuple[SummaryDescription, ...] = (
    SummaryDescription(key="value", translation_key="value", value_fn=lambda s: s.value),
    SummaryDescription(key="cost", translation_key="cost", value_fn=lambda s: s.cost),
    SummaryDescription(key="unrealized_gain", translation_key="unrealized_gain", value_fn=lambda s: s.unrealized_gain),
    SummaryDescription(key="unrealized_gain_percent", translation_key="unrealized_gain_percent", kind=PERCENT, value_fn=lambda s: s.unrealized_gain_percent),
    SummaryDescription(key="day_change", translation_key="day_change", value_fn=lambda s: s.day_change_value),
    SummaryDescription(key="day_change_percent", translation_key="day_change_percent", kind=PERCENT, value_fn=lambda s: s.day_change_percent),
    SummaryDescription(key="realized_gain", translation_key="realized_gain", value_fn=lambda s: s.realized_gain),
    SummaryDescription(key="dividends_total", translation_key="dividends_total", value_fn=lambda s: s.dividends_total),
    SummaryDescription(key="dividends_year", translation_key="dividends_year", value_fn=lambda s: s.dividends_year),
    SummaryDescription(key="dividends_12_months", translation_key="dividends_12_months", value_fn=lambda s: s.dividends_12_months),
    SummaryDescription(key="total_return", translation_key="total_return", value_fn=lambda s: s.total_return),
    SummaryDescription(key="cash", translation_key="cash", entity_registry_enabled_default=False, value_fn=lambda s: s.cash),
)

POSITION_SENSORS: tuple[PositionDescription, ...] = (
    PositionDescription(key="price", translation_key="position_price", statistics=True, entity_registry_enabled_default=True, value_fn=lambda p: p.price),
    PositionDescription(key="value", translation_key="position_value", statistics=True, entity_registry_enabled_default=True, value_fn=lambda p: p.value),
    PositionDescription(key="units", translation_key="position_units", kind="units", value_fn=lambda p: p.units),
    PositionDescription(key="pru", translation_key="position_pru", value_fn=lambda p: p.pru),
    PositionDescription(key="gain", translation_key="position_gain", value_fn=lambda p: p.gain),
    PositionDescription(key="gain_percent", translation_key="position_gain_percent", kind=PERCENT, value_fn=lambda p: p.gain_percent),
    PositionDescription(key="day_change_percent", translation_key="position_day_change_percent", kind=PERCENT, value_fn=lambda p: p.day_change_percent),
    PositionDescription(key="dividends", translation_key="position_dividends", value_fn=lambda p: p.dividends_total),
)


def _r(value: float | None, digits: int = 2) -> float | None:
    return None if value is None else round(value, digits)


def portfolio_currency(data: PortfolioData) -> str:
    counts = Counter(p.currency for p in data.positions.values() if p.currency)
    return counts.most_common(1)[0][0] if counts else DEFAULT_CURRENCY


async def async_setup_entry(
    hass: HomeAssistant,
    entry: JStockConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(JStockSummarySensor(coordinator, d) for d in SUMMARY_SENSORS)
    async_add_entities([JStockFilesUpdatedSensor(coordinator)])

    known: set[str] = set()

    @callback
    def add_new_positions() -> None:
        new_codes = [c for c in coordinator.data.positions if c not in known]
        if not new_codes:
            return
        known.update(new_codes)
        async_add_entities(
            JStockPositionSensor(coordinator, code, d)
            for code in new_codes
            for d in POSITION_SENSORS
        )

    add_new_positions()
    entry.async_on_unload(coordinator.async_add_listener(add_new_positions))


class _Base(CoordinatorEntity[JStockCoordinator], SensorEntity):
    _attr_has_entity_name = True

    def _apply_kind(self, kind: str, currency: str, statistics: bool = True) -> None:
        if kind == MONEY:
            self._attr_device_class = SensorDeviceClass.MONETARY
            self._attr_native_unit_of_measurement = currency
            state_class = SensorStateClass.TOTAL
            self._attr_suggested_display_precision = 2
        elif kind == PERCENT:
            self._attr_native_unit_of_measurement = PERCENTAGE
            state_class = SensorStateClass.MEASUREMENT
            self._attr_suggested_display_precision = 2
        else:
            state_class = SensorStateClass.MEASUREMENT
            self._attr_suggested_display_precision = 0
        self._attr_state_class = state_class if statistics else None

    @property
    def portfolio_device(self) -> tuple[str, str]:
        return (DOMAIN, self.coordinator.config_entry.entry_id)


class JStockSummarySensor(_Base):
    entity_description: SummaryDescription

    def __init__(self, coordinator: JStockCoordinator, description: SummaryDescription) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={self.portfolio_device},
            name=f"Portefeuille {entry.data.get(CONF_PORTFOLIO, 'JStock')}",
            manufacturer="JStock for HA",
            entry_type=DeviceEntryType.SERVICE,
        )
        self._apply_kind(description.kind, portfolio_currency(coordinator.data))

    @property
    def native_value(self) -> float | None:
        return _r(self.entity_description.value_fn(self.coordinator.data.summary))

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        data = self.coordinator.data
        key = self.entity_description.key
        if key == "value":
            return {
                "positions": [
                    {
                        "code": p.code,
                        "nom": p.name,
                        "quantite": p.units,
                        "pru": _r(p.pru, 4),
                        "cours": p.price,
                        "valeur": _r(p.value),
                        "plus_value": _r(p.gain),
                        "plus_value_pct": _r(p.gain_percent),
                        "variation_jour_pct": _r(p.day_change_percent),
                        "dividendes": _r(p.dividends_total),
                        "source_cours": p.quote_source,
                    }
                    for p in sorted(data.positions.values(), key=lambda p: -(p.value or 0))
                ],
                "synthese": {
                    "valeur": _r(data.summary.value),
                    "prix_de_revient": _r(data.summary.cost),
                    "plus_value_latente": _r(data.summary.unrealized_gain),
                    "plus_value_latente_pct": _r(data.summary.unrealized_gain_percent),
                    "variation_jour": _r(data.summary.day_change_value),
                    "variation_jour_pct": _r(data.summary.day_change_percent),
                    "plus_values_realisees": _r(data.summary.realized_gain),
                    "dividendes_total": _r(data.summary.dividends_total),
                    "dividendes_annee": _r(data.summary.dividends_year),
                    "dividendes_12_mois": _r(data.summary.dividends_12_months),
                    "performance_totale": _r(data.summary.total_return),
                },
                "nombre_lignes": data.summary.positions_count,
                "fichiers_mis_a_jour": data.files_updated.isoformat() if data.files_updated else None,
                "statistique_historique": self.coordinator.history.statistic_id,
                "historique_approxime": self.coordinator.history.approximated,
                "historique_etat": self.coordinator.history.status,
                "derniere_operation": data.last_operation.isoformat() if data.last_operation else None,
                "cours_manquants": data.summary.missing_prices,
                "dossier": self.coordinator.folder,
                "source_donnees": self.coordinator.source,
                "source_cours": self.coordinator.quote_source,
            }
        if key == "realized_gain":
            return {
                "ventes": [
                    {
                        "code": t.code,
                        "nom": t.name,
                        "quantite": t.units,
                        "prix_de_revient": _r(t.purchase_value),
                        "montant_vente": _r(t.selling_value),
                        "plus_value": _r(t.gain),
                        "plus_value_pct": _r(t.gain_percent),
                        "derniere_vente": t.last_sale.isoformat() if t.last_sale else None,
                        "dividendes": _r(t.dividends_total),
                        "encore_detenue": t.still_held,
                    }
                    for t in data.sales.values()
                ]
            }
        if key.startswith("dividends"):
            return {"par_annee": {str(y): _r(v) for y, v in data.dividends_by_year.items()}}
        return None


class JStockPositionSensor(_Base):
    entity_description: PositionDescription

    def __init__(self, coordinator: JStockCoordinator, code: str, description: PositionDescription) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self.code = code
        position = coordinator.data.positions[code]
        entry_id = coordinator.config_entry.entry_id
        self._attr_unique_id = f"{entry_id}_{code}_{description.key}"
        # Toutes les lignes sont rattachées à l'appareil du portefeuille.
        self._attr_device_info = DeviceInfo(identifiers={self.portfolio_device})
        self._attr_translation_placeholders = {"stock": position.name}
        self._apply_kind(
            description.kind,
            position.currency or portfolio_currency(coordinator.data),
            description.statistics,
        )

    @property
    def _position(self) -> Position | None:
        return self.coordinator.data.positions.get(self.code)

    @property
    def available(self) -> bool:
        return super().available and self._position is not None

    @property
    def native_value(self) -> float | None:
        position = self._position
        if position is None:
            return None
        digits = 4 if self.entity_description.key in ("price", "pru") else 2
        return _r(self.entity_description.value_fn(position), digits)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        position = self._position
        if position is None or self.entity_description.key != "value":
            return None
        return {
            "code": position.code,
            "lots": position.lots,
            "premier_achat": position.first_purchase.isoformat() if position.first_purchase else None,
            "dividendes_annee": _r(position.dividends_year),
            "plus_value_realisee": _r(position.realized_gain),
            "variation_jour": _r(position.day_change_value),
            "source_cours": position.quote_source,
        }


class JStockFilesUpdatedSensor(_Base):
    """Date de la dernière copie des fichiers JStock : permet de repérer une copie en panne."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_translation_key = "files_updated"

    def __init__(self, coordinator: JStockCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_files_updated"
        self._attr_device_info = DeviceInfo(identifiers={self.portfolio_device})

    @property
    def native_value(self):
        return self.coordinator.data.files_updated
