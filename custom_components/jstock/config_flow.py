"""Assistant de configuration de l'intégration JStock."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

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
    DEFAULT_PATH,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    QUOTE_SOURCE_JSTOCK,
    QUOTE_SOURCE_YAHOO,
    SOURCE_DRIVE,
    SOURCE_FOLDER,
)
from .jstock_parser import find_portfolio_folders

CONF_REDIRECT_URL = "redirect_url"


def _options_schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(
                CONF_QUOTE_SOURCE,
                default=defaults.get(CONF_QUOTE_SOURCE, QUOTE_SOURCE_YAHOO),
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=[QUOTE_SOURCE_YAHOO, QUOTE_SOURCE_JSTOCK],
                    translation_key=CONF_QUOTE_SOURCE,
                )
            ),
            vol.Required(
                CONF_SCAN_INTERVAL,
                default=defaults.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
            ): selector.NumberSelector(
                selector.NumberSelectorConfig(
                    min=1, max=1440, step=1, unit_of_measurement="min",
                    mode=selector.NumberSelectorMode.BOX,
                )
            ),
            vol.Required(CONF_HISTORY, default=defaults.get(CONF_HISTORY, True)): bool,
        }
    )


def _clean_options(user_input: dict[str, Any]) -> dict[str, Any]:
    return {
        CONF_QUOTE_SOURCE: user_input[CONF_QUOTE_SOURCE],
        CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL]),
        CONF_HISTORY: bool(user_input.get(CONF_HISTORY, True)),
    }


class JStockConfigFlow(ConfigFlow, domain=DOMAIN):
    """Source « dossier » (fichiers copiés depuis le PC) ou « Google Drive »."""

    VERSION = 1
    MINOR_VERSION = 2

    def __init__(self) -> None:
        self._folders: dict[str, Path] = {}
        self._options: dict[str, Any] = {}
        self._client: dict[str, str] = {}
        self._verifier = ""
        self._auth_url = ""
        self._refresh_token = ""
        self._portfolios: list[tuple[str, str]] = []

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="user", menu_options=[SOURCE_FOLDER, SOURCE_DRIVE])

    # --- Source « dossier » -------------------------------------------------

    async def async_step_folder(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            self._options = _clean_options(user_input)
            if not await self.hass.async_add_executor_job(Path(user_input[CONF_PATH]).is_dir):
                errors[CONF_PATH] = "folder_not_found"
            else:
                self._folders = await self.hass.async_add_executor_job(
                    find_portfolio_folders, user_input[CONF_PATH]
                )
                if not self._folders:
                    errors[CONF_PATH] = "no_portfolio"
                elif len(self._folders) == 1:
                    return await self._create_folder_entry(next(iter(self._folders)))
                else:
                    return await self.async_step_portfolio()

        schema = vol.Schema(
            {vol.Required(CONF_PATH, default=DEFAULT_PATH): str}
        ).extend(_options_schema(user_input or {}).schema)
        return self.async_show_form(
            step_id="folder",
            data_schema=schema,
            errors=errors,
            description_placeholders={"example": "/share/jstock/My Portfolio/buyportfolio.csv"},
        )

    async def async_step_portfolio(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return await self._create_folder_entry(user_input[CONF_PORTFOLIO])
        return self.async_show_form(
            step_id="portfolio",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_PORTFOLIO): selector.SelectSelector(
                        selector.SelectSelectorConfig(options=sorted(self._folders))
                    )
                }
            ),
        )

    async def _create_folder_entry(self, name: str) -> ConfigFlowResult:
        folder = str(self._folders[name])
        await self.async_set_unique_id(folder)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=f"JStock for HA – {name}",
            data={CONF_SOURCE: SOURCE_FOLDER, CONF_PATH: folder, CONF_PORTFOLIO: name},
            options=self._options,
        )

    # --- Source « Google Drive » --------------------------------------------

    async def async_step_drive(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Identifiants OAuth fournis par l'utilisateur."""
        if user_input is not None:
            self._client = {
                CONF_CLIENT_ID: user_input[CONF_CLIENT_ID].strip(),
                CONF_CLIENT_SECRET: user_input[CONF_CLIENT_SECRET].strip(),
            }
            self._options = _clean_options(user_input)
            return await self.async_step_drive_auth()
        schema = vol.Schema(
            {vol.Required(CONF_CLIENT_ID): str, vol.Required(CONF_CLIENT_SECRET): str}
        ).extend(_options_schema({}).schema)
        return self.async_show_form(step_id="drive", data_schema=schema)

    async def async_step_drive_auth(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Connexion Google : l'utilisateur recolle l'adresse de la page d'arrivée."""
        errors: dict[str, str] = {}
        if user_input is not None:
            code = drive.extract_code(user_input[CONF_REDIRECT_URL])
            if not code:
                errors[CONF_REDIRECT_URL] = "no_code"
            else:
                session = async_get_clientsession(self.hass)
                try:
                    tokens = await drive.exchange_code(
                        session,
                        self._client[CONF_CLIENT_ID],
                        self._client[CONF_CLIENT_SECRET],
                        code,
                        self._verifier,
                    )
                    self._refresh_token = tokens.get("refresh_token", "")
                    if not self._refresh_token:
                        raise drive.DriveAuthError("pas de jeton de renouvellement")
                    backup = await drive.find_backup(session, tokens["access_token"])
                    if backup is None:
                        errors["base"] = "no_backup"
                    else:
                        content = await drive.download_backup(session, tokens["access_token"], backup.file_id)
                        self._portfolios = await self.hass.async_add_executor_job(drive.list_portfolios, content)
                        if not self._portfolios:
                            errors["base"] = "no_backup"
                except drive.DriveAuthError:
                    errors["base"] = "auth_failed"
                except drive.DriveError:
                    errors["base"] = "cannot_connect"
                if not errors:
                    if self.source == "reauth":
                        return self.async_update_reload_and_abort(
                            self._get_reauth_entry(),
                            data_updates={**self._client, CONF_REFRESH_TOKEN: self._refresh_token},
                        )
                    return await self.async_step_drive_portfolio()

        if not self._verifier or errors:
            # Nouveau lien à chaque essai : un code Google ne sert qu'une fois.
            self._verifier, challenge = drive.new_pkce()
            self._auth_url = drive.build_auth_url(self._client[CONF_CLIENT_ID], challenge)
        return self.async_show_form(
            step_id="drive_auth",
            data_schema=vol.Schema({vol.Required(CONF_REDIRECT_URL): str}),
            errors=errors,
            description_placeholders={"auth_url": self._auth_url, "redirect": drive.REDIRECT_URI},
        )

    async def async_step_drive_portfolio(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        labels = {f"{country} / {name}": (country, name) for country, name in self._portfolios}
        if user_input is None and len(labels) > 1:
            return self.async_show_form(
                step_id="drive_portfolio",
                data_schema=vol.Schema(
                    {
                        vol.Required(CONF_PORTFOLIO): selector.SelectSelector(
                            selector.SelectSelectorConfig(options=list(labels))
                        )
                    }
                ),
            )
        country, name = labels[user_input[CONF_PORTFOLIO]] if user_input else self._portfolios[0]
        await self.async_set_unique_id(f"drive:{country}/{name}")
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=f"JStock for HA – {name}",
            data={
                CONF_SOURCE: SOURCE_DRIVE,
                **self._client,
                CONF_REFRESH_TOKEN: self._refresh_token,
                CONF_COUNTRY: country,
                CONF_PORTFOLIO: name,
            },
            options=self._options,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """Autorisation Google expirée ou révoquée : nouvelle connexion."""
        self._client = {
            CONF_CLIENT_ID: entry_data[CONF_CLIENT_ID],
            CONF_CLIENT_SECRET: entry_data[CONF_CLIENT_SECRET],
        }
        return await self.async_step_drive_auth()

    @staticmethod
    @callback
    def async_get_options_flow(config_entry) -> OptionsFlow:
        return JStockOptionsFlow()


class JStockOptionsFlow(OptionsFlow):
    """Source des cours et fréquence de mise à jour."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=_clean_options(user_input))
        return self.async_show_form(
            step_id="init", data_schema=_options_schema(dict(self.config_entry.options))
        )
