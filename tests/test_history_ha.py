"""Import de l'historique dans les statistiques de Home Assistant."""

import re

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

import custom_components.jstock  # noqa: E402,F401
from homeassistant import config_entries  # noqa: E402

from custom_components.jstock.const import (  # noqa: E402
    CONF_PATH,
    CONF_QUOTE_SOURCE,
    CONF_SCAN_INTERVAL,
    DOMAIN,
    QUOTE_SOURCE_JSTOCK,
)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(recorder_mock, enable_custom_integrations):
    yield


def _chart(closes):
    return {
        "chart": {
            "result": [
                {
                    "meta": {"gmtoffset": 0},
                    "timestamp": [ts for ts, _ in closes],
                    "indicators": {"quote": [{"close": [c for _, c in closes]}]},
                }
            ]
        }
    }


async def test_history_imported_as_statistics(hass, aioclient_mock, fixture_dir):
    from homeassistant.components.recorder.statistics import list_statistic_ids
    from homeassistant.components.recorder.util import get_instance

    # AI.PA connu de Yahoo (une clôture), les autres inconnus : approximés.
    aioclient_mock.get(
        re.compile(r"https://query1\.finance\.yahoo\.com/v8/finance/chart/AI\.PA.*"),
        json=_chart([(1735804800, 120.0)]),
    )
    aioclient_mock.get(re.compile(r"https://query1\.finance\.yahoo\.com/.*"), status=404)

    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "folder"})
    await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_PATH: str(fixture_dir.parent), CONF_QUOTE_SOURCE: QUOTE_SOURCE_JSTOCK, CONF_SCAN_INTERVAL: 15},
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    await get_instance(hass).async_block_till_done()

    ids = await get_instance(hass).async_add_executor_job(list_statistic_ids, hass)
    stat = next(i for i in ids if i["statistic_id"] == "jstock:valeur_portefeuille_exemple")
    assert stat["source"] == DOMAIN
    assert stat["statistics_unit_of_measurement"] == "EUR"

    from datetime import datetime, timezone

    from homeassistant.components.recorder.statistics import statistics_during_period

    rows = await get_instance(hass).async_add_executor_job(
        statistics_during_period,
        hass,
        datetime(2014, 1, 1, tzinfo=timezone.utc),
        None,
        {"jstock:valeur_portefeuille_exemple"},
        "day",
        None,
        {"mean"},
    )
    days = rows["jstock:valeur_portefeuille_exemple"]
    assert len(days) > 3000  # un point par jour depuis le premier achat (2014)
    assert days[0]["mean"] == 660.0  # 10 SOP.PA au prix d'achat

    value = hass.states.get("sensor.portefeuille_portefeuille_exemple_value")
    assert value.attributes["statistique_historique"] == "jstock:valeur_portefeuille_exemple"
    assert "SOP.PA" in value.attributes["historique_approxime"]
    assert "AI.PA" not in value.attributes["historique_approxime"]
    assert value.attributes["historique_etat"].startswith("terminé le")

    # Un second rafraîchissement le même jour ne retélécharge rien.
    calls = aioclient_mock.call_count
    coordinator = hass.config_entries.async_entries(DOMAIN)[0].runtime_data
    await coordinator.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert aioclient_mock.call_count == calls


async def test_history_redone_if_statistic_missing(hass, aioclient_mock, fixture_dir):
    """Cache « fait aujourd'hui » mais statistique effacée : on recalcule."""
    from homeassistant.components.recorder.util import get_instance

    aioclient_mock.get(re.compile(r"https://query1\.finance\.yahoo\.com/.*"), status=404)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "folder"})
    await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_PATH: str(fixture_dir.parent), CONF_QUOTE_SOURCE: QUOTE_SOURCE_JSTOCK, CONF_SCAN_INTERVAL: 15},
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    stat_id = "jstock:valeur_portefeuille_exemple"
    get_instance(hass).async_clear_statistics([stat_id])
    await get_instance(hass).async_block_till_done()

    coordinator = hass.config_entries.async_entries(DOMAIN)[0].runtime_data
    await coordinator.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    await get_instance(hass).async_block_till_done()
    assert await coordinator.history._statistic_exists()
