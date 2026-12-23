"""Source Google Drive : fonctions pures et parcours complet dans Home Assistant."""

import importlib
import io
from pathlib import Path
import zipfile

import pytest

from conftest import FIXTURE, PKG

drive = importlib.import_module(f"{PKG}.drive")

BACKUP_NAME = "jstock-fe78440e-e0fe-4efb-881d-264a01be483c-checksum=123-date=1797602886338-version=1107.zip"


def make_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        for f in FIXTURE.iterdir():
            archive.write(f, f"France/portfolios/My Portfolio/{f.name}")
        archive.writestr("UnitedState/portfolios/My Portfolio/buyportfolio.csv", '"Code","Symbol"\n')
        archive.writestr("config/options.xml", "<x/>")
    return buf.getvalue()


def test_extract_code():
    assert drive.extract_code("http://127.0.0.1:8765/?state=x&code=4/abc-DEF&scope=y") == "4/abc-DEF"
    assert drive.extract_code("127.0.0.1:8765/?code=xyz") == "xyz"
    assert drive.extract_code("  4/rawcode ") == "4/rawcode"
    assert drive.extract_code("http://127.0.0.1:8765/?error=access_denied") is None
    assert drive.extract_code("") is None


def test_backup_date():
    assert drive.parse_backup_date(BACKUP_NAME).year == 2026
    assert drive.parse_backup_date("autre.zip") is None


def test_list_and_extract(tmp_path):
    content = make_zip()
    assert drive.list_portfolios(content) == [("France", "My Portfolio"), ("UnitedState", "My Portfolio")]
    (tmp_path / "sellportfolio.csv").write_text("périmé")
    assert drive.extract_portfolio(content, "France", "My Portfolio", tmp_path) == 5
    assert "SOP.PA" in (tmp_path / "sellportfolio.csv").read_text()


def test_auth_url_has_pkce():
    verifier, challenge = drive.new_pkce()
    url = drive.build_auth_url("id.apps.googleusercontent.com", challenge)
    assert "code_challenge=" + challenge in url and "drive.appdata" in url and len(verifier) > 43


pytest.importorskip("pytest_homeassistant_custom_component")

import custom_components.jstock  # noqa: E402,F401  (rend l'intégration visible du chargeur HA)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


def _mock_google(aioclient_mock, token_status=200):
    aioclient_mock.post(
        drive.TOKEN_URL,
        status=token_status,
        json={"access_token": "acc", "refresh_token": "ref", "expires_in": 3600}
        if token_status == 200
        else {"error": "invalid_grant"},
    )
    aioclient_mock.get(drive.FILES_URL, json={"files": [{"id": "f1", "name": BACKUP_NAME}]})
    aioclient_mock.get(f"{drive.FILES_URL}/f1", content=make_zip())


async def _drive_flow(hass):
    from homeassistant import config_entries

    result = await hass.config_entries.flow.async_init("jstock", context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "drive"})
    assert result["step_id"] == "drive"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"client_id": "id", "client_secret": "secret", "quote_source": "jstock", "scan_interval": 15},
    )
    assert result["step_id"] == "drive_auth"
    assert "accounts.google.com" in result["description_placeholders"]["auth_url"]
    return result


async def test_drive_full_setup(hass, aioclient_mock):
    from homeassistant.data_entry_flow import FlowResultType

    _mock_google(aioclient_mock)
    result = await _drive_flow(hass)
    bad = await hass.config_entries.flow.async_configure(result["flow_id"], {"redirect_url": "http://127.0.0.1:8765/?error=x"})
    assert bad["errors"] == {"redirect_url": "no_code"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"redirect_url": "http://127.0.0.1:8765/?code=4/xyz&scope=s"}
    )
    assert result["step_id"] == "drive_portfolio"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"portfolio": "France / My Portfolio"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["refresh_token"] == "ref"
    await hass.async_block_till_done()

    value = hass.states.get("sensor.portefeuille_my_portfolio_value")
    assert value is not None, sorted(s.entity_id for s in hass.states.async_all())
    assert float(value.state) == 3400 + 7500 + 925
    assert value.attributes["source_donnees"] == "drive"
    assert value.attributes["fichiers_mis_a_jour"].startswith("2026-12-18")  # date de la sauvegarde
    assert Path(hass.config.path(".jstock_cache")).is_dir()


async def test_drive_auth_revoked_starts_reauth(hass, aioclient_mock):
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    _mock_google(aioclient_mock, token_status=400)
    entry = MockConfigEntry(
        domain="jstock",
        data={"source": "drive", "client_id": "id", "client_secret": "s", "refresh_token": "old",
              "country": "France", "portfolio": "My Portfolio"},
        options={"quote_source": "jstock", "scan_interval": 15},
        unique_id="drive:France/My Portfolio",
    )
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress()
    assert any(f["context"]["source"] == "reauth" for f in flows)


async def test_drive_dashboard_label(hass, aioclient_mock):
    """Pour la source Drive : « sauvegarde JStock du », et pas d'alerte de fraîcheur."""
    import yaml
    from homeassistant.helpers.template import Template

    _mock_google(aioclient_mock)
    result = await _drive_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"redirect_url": "?code=abc"})
    await hass.config_entries.flow.async_configure(result["flow_id"], {"portfolio": "France / My Portfolio"})
    await hass.async_block_till_done()
    dashboard = yaml.safe_load((Path(__file__).parents[1] / "dashboards" / "jstock.yaml").read_text())
    card = dashboard["views"][0]["sections"][1]["cards"][0]
    text = Template(card["content"], hass).async_render(parse_result=False)
    assert "sauvegarde JStock du" in text
    assert "pas mis à jour" not in text


def test_extract_code_variants():
    assert drive.extract_code("?code=abc") == "abc"
    assert drive.extract_code("http://127.0.0.1:8765/?code=4%2Fabc&scope=x") == "4/abc"


async def test_dashboard_choice_between_two_sources(hass, aioclient_mock, fixture_dir):
    """Deux intégrations : 'auto' affiche Google Drive, 'folder' force le dossier."""
    import yaml
    from homeassistant import config_entries
    from homeassistant.helpers.template import Template

    _mock_google(aioclient_mock)
    result = await _drive_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"redirect_url": "?code=abc"})
    await hass.config_entries.flow.async_configure(result["flow_id"], {"portfolio": "France / My Portfolio"})
    result = await hass.config_entries.flow.async_init("jstock", context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "folder"})
    await hass.config_entries.flow.async_configure(
        result["flow_id"], {"path": str(fixture_dir), "quote_source": "jstock", "scan_interval": 15}
    )
    await hass.async_block_till_done()
    assert len(hass.config_entries.async_entries("jstock")) == 2

    dashboard = yaml.safe_load((Path(__file__).parents[1] / "dashboards" / "jstock.yaml").read_text())
    cards = [c for sec in dashboard["views"][0]["sections"] for c in sec["cards"] if c["type"] == "markdown"]

    def render(card, source):
        content = card["content"].replace("set source = 'auto'", f"set source = '{source}'")
        return Template(content, hass).async_render(parse_result=False)

    assert "sauvegarde JStock du" in render(cards[1], "auto")
    assert "fichiers JStock reçus le" in render(cards[1], "folder")
    assert "Sopra Group" in render(cards[2], "auto") and "Sopra Group" in render(cards[2], "folder")
    assert "Synthèse" in render(cards[0], "folder")
