"""Tests dans un vrai Home Assistant (nécessite pytest-homeassistant-custom-component)."""

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant import config_entries  # noqa: E402
from homeassistant.data_entry_flow import FlowResultType  # noqa: E402

from custom_components.jstock.const import (  # noqa: E402
    CONF_PATH,
    CONF_QUOTE_SOURCE,
    CONF_SCAN_INTERVAL,
    DOMAIN,
    QUOTE_SOURCE_JSTOCK,
)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


async def _setup(hass, path):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "folder"})
    assert result["type"] is FlowResultType.FORM
    return await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_PATH: str(path), CONF_QUOTE_SOURCE: QUOTE_SOURCE_JSTOCK, CONF_SCAN_INTERVAL: 15},
    )


async def test_bad_folder(hass, tmp_path):
    result = await _setup(hass, tmp_path)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_PATH: "no_portfolio"}
    result = await _setup(hass, tmp_path / "absent")
    assert result["errors"] == {CONF_PATH: "folder_not_found"}


async def test_full_setup(hass, fixture_dir):
    # On donne le dossier parent : un seul portefeuille trouvé, pas de 2e étape.
    result = await _setup(hass, fixture_dir.parent)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "JStock for HA – portefeuille_exemple"
    await hass.async_block_till_done()

    value = hass.states.get("sensor.portefeuille_portefeuille_exemple_value")
    assert value is not None, [s.entity_id for s in hass.states.async_all()]
    assert float(value.state) == 3400 + 7500 + 925
    assert value.attributes["unit_of_measurement"] == "EUR"
    assert len(value.attributes["positions"]) == 3

    from homeassistant.helpers import device_registry as dr

    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert len(dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)) == 1

    price = hass.states.get("sensor.portefeuille_portefeuille_exemple_air_liquide_sa_price")
    assert price is not None, sorted(s.entity_id for s in hass.states.async_all())
    assert float(price.state) == 170.0
    # Capteurs secondaires par action : créés mais désactivés par défaut
    assert hass.states.get("sensor.portefeuille_portefeuille_exemple_air_liquide_sa_average_cost") is None
    from homeassistant.helpers import entity_registry as er

    ent = er.async_get(hass).async_get("sensor.portefeuille_portefeuille_exemple_air_liquide_sa_average_cost")
    assert ent is not None and ent.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    # 11 de synthèse actifs + fichiers + cours et valeur des 3 lignes
    assert len(hass.states.async_all("sensor")) == 11 + 1 + 3 * 2

    div = hass.states.get("sensor.portefeuille_portefeuille_exemple_dividends_this_year")
    assert float(div.state) == 60
    assert div.attributes["par_annee"]["2025"] == 150


async def test_choose_portfolio_and_options(hass, fixture_dir, tmp_path):
    import shutil

    for name in ("Actions", "PEA"):
        shutil.copytree(fixture_dir, tmp_path / "France" / "portfolios" / name)
    result = await _setup(hass, tmp_path)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "portfolio"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"portfolio": "PEA"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_PATH].endswith("PEA")
    await hass.async_block_till_done()

    entry = hass.config_entries.async_entries(DOMAIN)[0]
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_QUOTE_SOURCE: QUOTE_SOURCE_JSTOCK, CONF_SCAN_INTERVAL: 30}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.runtime_data.update_interval.total_seconds() == 1800


async def test_dashboard_templates_render(hass, fixture_dir):
    """Les cartes Markdown du tableau de bord fourni s'affichent sans erreur."""
    import os
    import time
    from pathlib import Path

    old = time.time() - 3 * 86400  # fichiers vieux de 3 jours : alerte attendue
    for f in fixture_dir.iterdir():
        os.utime(f, (old, old))

    import yaml
    from homeassistant.helpers.template import Template

    await _setup(hass, fixture_dir.parent)
    await hass.async_block_till_done()

    dashboard = yaml.safe_load((Path(__file__).parents[1] / "dashboards" / "jstock.yaml").read_text())
    cards = [
        card
        for section in dashboard["views"][0]["sections"]
        for card in section["cards"]
        if card["type"] == "markdown"
    ]
    rendered = [Template(card["content"], hass).async_render(parse_result=False) for card in cards]
    assert "Synthèse" in rendered[0]
    assert 'title="Encours total : 11 825 €"' in rendered[1]
    assert "\n\n<ha-alert" in rendered[1]  # ligne vide : l'alerte ne colle pas au tableau
    assert "fichiers JStock reçus le" in rendered[1]
    assert "dernière opération le 10/08/2026" in rendered[1]
    assert "pas mis à jour depuis plus de 2 jours" in rendered[1]
    assert "Cours :" not in rendered[0]
    assert 'title="Total des ventes : +580 € (+71.6 %)"' in rendered[2]
    assert "\n\n<ha-alert" in rendered[2]
    assert "Air Liquide SA" in rendered[1]
    assert "Ventes réalisées" in rendered[2]
    assert "Sopra Group" in rendered[2] and "+680 (+103.0 %)" in rendered[2]
    print(*rendered, sep="\n-----\n")



async def test_old_devices_removed(hass, fixture_dir):
    from pytest_homeassistant_custom_component.common import MockConfigEntry
    from homeassistant.helpers import device_registry as dr

    folder = str(fixture_dir)
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_PATH: folder, "portfolio": "x"},
        options={CONF_QUOTE_SOURCE: QUOTE_SOURCE_JSTOCK, CONF_SCAN_INTERVAL: 15},
        unique_id=folder,
    )
    entry.add_to_hass(hass)
    registry = dr.async_get(hass)
    registry.async_get_or_create(config_entry_id=entry.entry_id, identifiers={(DOMAIN, entry.entry_id)})
    old = registry.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, f"{entry.entry_id}_AI.PA")}
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert registry.async_get(old.id) is None
    assert len(dr.async_entries_for_config_entry(registry, entry.entry_id)) == 1


async def test_statistics_only_where_useful(hass, fixture_dir):
    await _setup(hass, fixture_dir.parent)
    await hass.async_block_till_done()
    with_stats = [s.entity_id for s in hass.states.async_all("sensor") if "state_class" in s.attributes]
    # 11 capteurs de synthèse actifs (espèces désactivé) + cours et valeur des 3 lignes
    assert len(with_stats) == 11 + 3 * 2, with_stats



def test_view_file_matches_dashboard():
    """La vue seule (jstock_view.yaml) reste identique à celle du tableau complet."""
    from pathlib import Path

    import yaml

    folder = Path(__file__).parents[1] / "dashboards"
    full = yaml.safe_load((folder / "jstock.yaml").read_text())
    view = yaml.safe_load((folder / "jstock_view.yaml").read_text())
    assert full["views"][0] == view



async def test_files_updated_sensor(hass, fixture_dir):
    import os
    import time

    for f in fixture_dir.iterdir():
        os.utime(f, (time.time(), time.time()))
    await _setup(hass, fixture_dir.parent)
    await hass.async_block_till_done()
    state = hass.states.get("sensor.portefeuille_portefeuille_exemple_jstock_files_updated")
    assert state is not None and state.state not in ("unknown", "unavailable")
    value = hass.states.get("sensor.portefeuille_portefeuille_exemple_value")
    assert value.attributes["fichiers_mis_a_jour"]



async def test_migration_disables_secondary_sensors(hass, fixture_dir):
    """Mise à jour depuis 0.5 : les capteurs secondaires existants sont désactivés une fois."""
    from pytest_homeassistant_custom_component.common import MockConfigEntry
    from homeassistant.helpers import entity_registry as er

    folder = str(fixture_dir)
    entry = MockConfigEntry(
        domain=DOMAIN, version=1, minor_version=1,
        data={CONF_PATH: folder, "portfolio": "x"},
        options={CONF_QUOTE_SOURCE: QUOTE_SOURCE_JSTOCK, CONF_SCAN_INTERVAL: 15},
        unique_id=folder,
    )
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    pru = registry.async_get_or_create("sensor", DOMAIN, f"{entry.entry_id}_AI.PA_pru", config_entry=entry)
    gain = registry.async_get_or_create("sensor", DOMAIN, f"{entry.entry_id}_AI.PA_gain", config_entry=entry)
    price = registry.async_get_or_create("sensor", DOMAIN, f"{entry.entry_id}_AI.PA_price", config_entry=entry)
    realized = registry.async_get_or_create("sensor", DOMAIN, f"{entry.entry_id}_realized_gain", config_entry=entry)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.minor_version == 2
    assert registry.async_get(pru.entity_id).disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert registry.async_get(gain.entity_id).disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert registry.async_get(price.entity_id).disabled_by is None
    assert registry.async_get(realized.entity_id).disabled_by is None
